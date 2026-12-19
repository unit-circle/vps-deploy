"""Add an independent HTTPS publisher to an existing seoul-sub machine."""

import hashlib
import json
import os
import secrets
import socket
import stat
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import mobile

HERE = Path(__file__).resolve().parent
SUB = Path("/etc/seoul-sub")
APP = Path("/opt/seoul-meta")
HOME = Path("/root/seoul-meta-acme")
SYSTEM = Path("/etc/systemd/system")
RECORD = HOME / "mobile.json"
ACME = HOME / "acme.sh"
URL = "https://raw.githubusercontent.com/acmesh-official/acme.sh/3.1.8/acme.sh"
SHA = "b605e8d65db2002d4c54d1f065d67c3317b7758cf1fe2ebb61bbefc5635d2c7b"
UNITS = {
    "seoul-meta.service": "[Unit]\nDescription=Seoul mobile Clash Meta subscription\nAfter=network-online.target\nWants=network-online.target\n\n[Service]\nType=simple\nDynamicUser=yes\nSupplementaryGroups=seoul-sub\nLoadCredential=tls.pem:/root/seoul-meta-acme/tls.pem\nExecStart=/usr/bin/python3 -I -B /opt/seoul-meta/mobile.py\nUMask=0077\nNoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateTmp=yes\nPrivateDevices=yes\nInaccessiblePaths=/etc/seoul-sub/settings.json\nRestrictAddressFamilies=AF_INET AF_UNIX\nProtectKernelTunables=yes\nProtectKernelModules=yes\nProtectControlGroups=yes\nRestrictSUIDSGID=yes\nCapabilityBoundingSet=\nMemoryMax=64M\nTasksMax=12\nLimitNOFILE=128\nRestart=on-failure\nRestartSec=4s\n[Install]\nWantedBy=multi-user.target\n",
    "seoul-meta-cert.service": "[Unit]\nDescription=Validate and renew mobile subscription IP certificate\nAfter=network-online.target\nWants=network-online.target\n[Service]\nType=oneshot\nExecStart=/usr/bin/python3 -I -B /opt/seoul-meta/renew.py\nTimeoutStartSec=10min\nUMask=0077\n",
    "seoul-meta-cert.timer": "[Unit]\nDescription=Check short-lived IP certificate twice daily\n[Timer]\nOnCalendar=*-*-* 02,14:15:00\nRandomizedDelaySec=15min\nPersistent=yes\n[Install]\nWantedBy=timers.target\n",
}
SERVICE = "seoul-meta.service"
TIMER = "seoul-meta-cert.timer"


def check(ok):
    if not ok:
        raise ValueError("Unexpected standalone publisher state")


def execute(*args, timeout=40):
    subprocess.run(args, capture_output=True, check=True, timeout=timeout)


def validate(profile, ip):
    nodes = profile["proxies"]
    check(len(nodes) == 2 and {n["type"] for n in nodes} == {"hysteria2", "vless"})
    check(all(n["server"] == ip and int(n["port"]) == 443 for n in nodes))
    import yaml

    return yaml.safe_load(mobile.render(profile))


def verify(ip, route, expected):
    import yaml

    for _ in range(15):
        try:
            check(yaml.safe_load(mobile.request(ip, route)) == expected)
            return
        except OSError:
            time.sleep(0.5)
    raise ValueError("HTTPS startup failed")


def download():
    with urllib.request.urlopen(URL, timeout=30) as response:
        body = response.read(1024 * 1024)
        check(response.url == URL and hashlib.sha256(body).hexdigest() == SHA)
    return body


def safe(path):
    check(path.resolve() == path)
    if path.exists():
        meta = path.stat()
        check(meta.st_uid == 0 and not meta.st_mode & 0o022)
        check(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1)


def atomic(path, data, mode):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.fchmod(f.fileno(), mode)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def install(ip, apply=False):
    """Keep port 8080 and the original HY2 certificate untouched, including on rollback."""
    import yaml

    print("Standalone seoul-sub: HTTPS mobile subscription only. No proxy binary upgrades.")
    for directory in (APP, HOME, SUB):
        check(directory.resolve() == directory)
        if directory.exists():
            check(directory.stat().st_uid == 0 and not directory.stat().st_mode & 0o022)
    for f in (
        SUB / "settings.json",
        SUB / "clash.yaml",
        RECORD,
        ACME,
        APP / "mobile.py",
        APP / "phone.sha256",
        APP / "access.sha256",
        APP / "address",
    ):
        safe(f)
    execute("systemctl", "is-active", "--quiet", "seoul-sub")
    token = json.loads((SUB / "settings.json").read_bytes())["token"]
    original = (SUB / "clash.yaml").read_bytes()
    expected = validate(yaml.safe_load(original), ip)
    old = "/" + token + "/clash.yaml"
    check(mobile.request("127.0.0.1", old, False) == original)
    if RECORD.exists():
        record = json.loads(RECORD.read_bytes())
        check(record["host"] == ip)
        verify(ip, mobile.mobile_path(token + ":" + record["salt"]), expected)
        print("Existing mobile link verified. Retrieve with mobile-link.")
        return
    existing = (APP / "mobile.py").exists()
    if existing:
        # Adopt the original single-digest service only. Never rotate its bearer path.
        backend = (APP / "mobile.py").read_bytes()
        check(b"Path('/opt/seoul-meta/access.sha256')" in backend and b"compare_digest" in backend)
        check(len((APP / "access.sha256").read_text().strip()) == 64)
        check((HOME / "tls.pem").is_file())
        for name in (SERVICE, TIMER):
            execute("systemctl", "is-active", "--quiet", name)
    else:
        for name in UNITS:
            check(not os.path.lexists(SYSTEM / name))
            check(subprocess.run(["systemctl", "cat", name], capture_output=True, timeout=10).returncode != 0)
        for port in (80, 8443):
            with socket.socket() as sock:
                sock.bind(("0.0.0.0", port))
    check(not (APP / "phone.sha256").exists())
    print("Preview: preserve original HTTP URL. Add HTTPS 8443, IP renewal via TCP 80.")
    if not apply:
        return
    os.umask(0o077)
    HOME.mkdir(mode=0o700, exist_ok=True)
    check(not HOME.stat().st_mode & 0o077)
    APP.mkdir(mode=0o755, exist_ok=True)
    APP.chmod(0o755)
    if not existing:
        # Retain protected ACME state for retries. Do not issue another order on rerun.
        if not ACME.exists():
            atomic(ACME, download(), 0o700)
        check(hashlib.sha256(ACME.read_bytes()).hexdigest() == SHA)
    salt = secrets.token_hex(32)
    route = mobile.mobile_path(token + ":" + salt)
    targets = {
        APP / "address": ip.encode(),
        APP / "phone.sha256": hashlib.sha256(route.encode()).hexdigest().encode(),
        APP / "mobile.py": (HERE / "seoul_server.py").read_bytes(),
    }
    if not existing:
        targets[APP / "renew.py"] = (HERE / "seoul_renew.py").read_bytes()
        targets.update({SYSTEM / name: unit.encode() for name, unit in UNITS.items()})
    for path in targets:
        safe(path)
        check(not path.exists() or (existing and path == APP / "mobile.py"))
    snapshot = Path(tempfile.mkdtemp(dir=HOME, prefix="before-"))
    if existing:
        (snapshot / "mobile.py").write_bytes(backend)
    print("Private snapshot:", snapshot)
    created = []
    activated = False
    try:
        for path, data in targets.items():
            atomic(path, data, 0o700 if path == APP / "renew.py" else 0o644)
            created.append(path)
        if not existing:
            execute("/usr/bin/python3", "-I", "-B", str(APP / "renew.py"), timeout=600)
            execute("systemctl", "daemon-reload")
            activated = True
            execute("systemctl", "enable", "--now", SERVICE, TIMER)
        else:
            execute("systemctl", "restart", SERVICE)
        verify(ip, route, expected)
        check(mobile.request("127.0.0.1", old, False) == original)
        atomic(RECORD, json.dumps(dict(host=ip, salt=salt)).encode(), 0o600)
    except BaseException:
        if activated:
            execute("systemctl", "disable", "--now", TIMER, SERVICE)
        for path in reversed(created):
            check(path.read_bytes() == targets[path])
            if existing and path == APP / "mobile.py":
                atomic(path, backend, 0o644)
            else:
                path.unlink()
        execute("systemctl", "daemon-reload")
        if existing:
            execute("systemctl", "restart", SERVICE)
        raise
    print("Verified both subscriptions. Retrieve the HTTPS link with mobile-link.")
