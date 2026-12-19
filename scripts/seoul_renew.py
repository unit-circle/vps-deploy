#!/usr/bin/python3
import fcntl
import hashlib
import os
import re
import ssl
import subprocess as sp
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

os.umask(0o077)
IP = Path("/opt/seoul-meta/address").read_text().strip()
home = Path("/root/seoul-meta-acme")
web = home / "www"
web.mkdir(mode=0o700, exist_ok=True)
pem = home / "tls.pem"
lock = (home / "renew.lock").open("a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
acme = home / "acme.sh"
if (
    hashlib.sha256(acme.read_bytes()).hexdigest()
    != "b605e8d65db2002d4c54d1f065d67c3317b7758cf1fe2ebb61bbefc5635d2c7b"
):
    sys.exit("ACME checksum error")


def call(*a, timeout=60):
    return sp.run(a, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=timeout).returncode


class Challenge(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass

    def do_GET(self):
        if not re.fullmatch(r"/\.well-known/acme-challenge/[A-Za-z0-9_-]{16,160}", self.path):
            self.send_error(404)
            return
        try:
            body = (web / self.path.lstrip("/")).read_bytes()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class QuietHTTP(HTTPServer):
    request_queue_size = 32

    def handle_error(self, r, a):
        pass


def valid(p, seconds):
    return (
        p.is_file()
        and call("openssl", "x509", "-in", p, "-noout", "-checkend", str(seconds)) == 0
        and call("openssl", "verify", "-purpose", "sslserver", "-verify_ip", IP, "-untrusted", p, p) == 0
    )


if valid(pem, 3 * 86400):
    print("Certificate valid, no renewal due")
    sys.exit(0)
base = [str(acme), "--home", str(home), "--server", "letsencrypt", "-d", IP]
action = [
    "--issue",
    "--webroot",
    str(web),
    "--certificate-profile",
    "shortlived",
    "--days",
    "3",
    "--keylength",
    "ec-384",
]
if pem.exists():
    action = ["--renew", "--ecc"]
with QuietHTTP(("0.0.0.0", 80), Challenge) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        result = call(*base, *action, timeout=400)
    finally:
        server.shutdown()
if result not in (0, 2):
    sys.exit("IP ACME validation failed " + str(result))
cert = home / "fullchain.pem"
key = home / "privkey.pem"
if call(*base, "--install-cert", "--ecc", "--fullchain-file", cert, "--key-file", key) != 0:
    sys.exit("Certificate export failed")
if not valid(cert, 43200):
    sys.exit("Certificate validation failed")
new = home / "tls.next"
new.write_bytes(key.read_bytes().rstrip() + b"\n" + cert.read_bytes())
ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(new, password="")
old = pem.read_bytes() if pem.exists() else None
if new.read_bytes() != old:
    os.replace(new, pem)
    if call("systemctl", "is-active", "--quiet", "seoul-meta.service") == 0:
        ok = call("systemctl", "restart", "seoul-meta.service") == 0
        for _ in range(15):
            time.sleep(1)
            if (
                ok
                and call(
                    "curl",
                    "-q",
                    "--noproxy",
                    "*",
                    "--max-time",
                    "3",
                    "--connect-to",
                    IP + ":8443:127.0.0.1:8443",
                    "-sS",
                    "https://" + IP + ":8443/",
                )
                == 0
            ):
                break
        else:
            if old:
                new.write_bytes(old)
                os.replace(new, pem)
                call("systemctl", "restart", "seoul-meta.service")
            sys.exit("Mobile TLS reload failed")
else:
    new.unlink()
print("TLS IP and system trust verified")
