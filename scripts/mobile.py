"""Mobile Clash Meta profile and private link lookup. No credentials in logs."""

import base64
import copy
import hashlib
import hmac
import http.client
import json
import os
import re
import socket
import ssl
import sys
from pathlib import Path

NAME = "clash-meta.yaml"
STATIC = re.compile(r"[A-Za-z0-9_-]{43}")
BACKEND = "/opt/vps-sub/server.py"
MODULE = "/opt/vps-sub/mobile.py"


def mobile_path(token):
    # Separate, stable bearer URL. The mobile URL cannot be used as the original token.
    raw = hmac.digest(token.encode(), b"vps-deploy/mobile/v1", "sha256")
    return "/" + base64.urlsafe_b64encode(raw).decode().rstrip("=") + "/" + NAME


def render(profile):
    """Block YAML with quoted JSON-compatible values, also on stdlib-only hosts."""
    obj = copy.deepcopy(profile)
    if not all(isinstance(obj.get(k), list) and obj[k] for k in ("proxies", "proxy-groups", "rules")):
        raise ValueError("Expected a complete Clash profile")
    obj["allow-lan"] = False
    for node in obj["proxies"]:
        if node.get("type") == "vless" and isinstance(node.get("reality-opts"), dict):
            node["reality-opts"].setdefault("support-x25519mlkem768", True)
    lines = []

    def quote(value):
        return (
            json.dumps(value, ensure_ascii=False, allow_nan=False)
            .replace("\x85", "\\u0085")
            .replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029")
        )

    for key, value in obj.items():
        field = key if re.fullmatch("[a-z]+(?:-[a-z]+)*", key) else quote(key)
        if isinstance(value, list) and value:
            lines.append(field + ":")
            lines.extend("  - " + quote(entry) for entry in value)
        else:
            lines.append(field + ": " + quote(value))
    return ("\n".join(lines) + "\n").encode("utf-8")


def patch_backend(source):
    """Patch only the two known lines of the project backend, preserving audit hooks."""
    marker = "# vps-deploy mobile v1"
    if marker in source:
        return source
    guard = "        if not hmac.compare_digest(self.path.encode(),expected.encode()):"
    read = "        data = Path('/etc/vps-sub/clash.yaml').read_bytes()"
    if source.count(guard) != 1 or source.count(read) != 1 or source.index(read) < source.index(guard):
        raise ValueError("Unrecognized subscription handler. Review it before migration")
    source = source.replace(
        guard,
        """        # vps-deploy mobile v1
        phone = (self.client_address[0] == '127.0.0.1' and
                 hmac.compare_digest(self.path.encode(), phone_path))
        if not phone and not hmac.compare_digest(self.path.encode(),expected.encode()):""",
    )
    source = source.replace(
        read,
        read
        + """
        if phone:
            try:
                data = phone_module['render'](json.loads(data))
            except Exception:
                self.send_error(503)
                return""",
    )
    start = "class Handler("
    if source.count(start) != 1:
        raise ValueError("Unknown subscription server class")
    source = source.replace(
        start,
        """import runpy
phone_module = runpy.run_path('/opt/vps-sub/mobile.py')
phone_path = phone_module['mobile_path'](settings['token']).encode()
class Handler(""",
    )
    compile(source, BACKEND, "exec")
    return source


def request(host, path, tls=True):
    """Never pass a bearer URL to curl, environment variables or a remote SSH shell."""
    port = 8443 if tls else 8080
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
    try:
        if tls:
            with socket.create_connection(("127.0.0.1", port), timeout=6) as sock:
                conn.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        conn.request("GET", path, headers={"Host": host + ":" + str(port)})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Mobile endpoint unavailable")
        return response.read()
    finally:
        conn.close()


def verify(settings, profile, tls):
    domain = settings.get("https_domain") if tls else "127.0.0.1"
    path = mobile_path(settings["token"])
    if request(domain, path, tls) != render(profile):
        raise ValueError("Mobile profile verification failed")
    return "https://" + domain + ":8443" + path if tls else None


def static_route(root, record):
    """Only the directory digest is copied into the private inventory."""
    folder, = [d for d in root.iterdir() if STATIC.fullmatch(d.name)
               and hashlib.sha256(d.name.encode()).hexdigest() == record['directory']]
    if folder.is_symlink() or not folder.is_dir() or [p.name for p in folder.iterdir()] != [NAME]:
        raise ValueError('Unexpected mobile subscription directory')
    return '/' + folder.name + '/' + NAME


def lookup():
    settings = Path("/etc/vps-sub/settings.json")
    if settings.is_file():
        cfg = json.loads(settings.read_bytes())
        if not cfg.get("https_domain"):
            raise ValueError("No public HTTPS configured")
        return verify(cfg, json.loads(settings.with_name("clash.yaml").read_bytes()), True)
    for location in ("/root/seoul-meta-acme", "/root/vps-backups/legacy-mobile"):
        record = Path(location) / "mobile.json"
        if record.is_file():
            data = json.loads(record.read_bytes())
            host = data["host"]
            if "salt" in data:
                secret = json.loads(Path("/etc/seoul-sub/settings.json").read_bytes())["token"]
                route = mobile_path(secret + ":" + data["salt"])
            else:
                route = static_route(Path('/etc/hysteria/sub'), data)
            if not request(host, route):
                raise ValueError("Empty mobile profile")
            return "https://" + host + ":8443" + route
    raise ValueError("No mobile link on this host")


if __name__ == "__main__":
    if os.geteuid() != 0 or not sys.stdout.isatty():
        sys.exit("Run mobile-link as root in a private interactive terminal on the publisher.")
    try:
        print(lookup())
    except Exception:
        sys.exit("No verified mobile HTTPS link. Check the publisher, certificate and migration.")
