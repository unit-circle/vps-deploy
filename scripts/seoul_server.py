"""Read-only phone configuration endpoint. Never log subscription paths."""

import asyncio
import hashlib
import hmac
import os
import ssl
import sys
from pathlib import Path

import yaml

IP = Path("/opt/seoul-meta/address").read_text().strip()
CONF = Path("/etc/seoul-sub/clash.yaml")


def render():
    obj = yaml.safe_load(CONF.read_bytes())
    nodes = obj["proxies"]
    if len(nodes) != 2 or {n["type"] for n in nodes} != {"vless", "hysteria2"}:
        raise ValueError("unexpected proxy layout")
    for n in nodes:
        if n["server"] != IP or int(n["port"]) != 443:
            raise ValueError("unexpected address")
        if n["type"] == "vless":
            n["reality-opts"].setdefault("support-x25519mlkem768", True)
    obj["allow-lan"] = False
    body = yaml.safe_dump(obj, sort_keys=False, allow_unicode=True, width=1024).encode("utf-8")
    if yaml.safe_load(body) != obj:
        raise ValueError("invalid serialization")
    return body


async def handle(reader, writer):
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        method, path, version = head.split(b"\r\n", 1)[0].split(b" ")
        ok = (
            method in (b"GET", b"HEAD")
            and version in (b"HTTP/1.0", b"HTTP/1.1")
            and any(hmac.compare_digest(hashlib.sha256(path).hexdigest(), item) for item in expected)
        )
        if ok:
            data = render()
            top = b'HTTP/1.1 200 OK\r\nContent-Type: text/yaml; charset=utf-8\r\nContent-Disposition: attachment; filename="Seoul-Clash-Meta.yaml"\r\n'
        else:
            data = b""
            top = b"HTTP/1.1 404 Not Found\r\n"
        writer.write(
            top
            + b"Cache-Control: private, no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\nContent-Length: "
            + str(len(data)).encode()
            + b"\r\n\r\n"
        )
        if method == b"GET":
            writer.write(data)
        await asyncio.wait_for(writer.drain(), 5)
    except Exception:
        pass
    finally:
        writer.close()


async def main():
    global expected
    expected = [Path("/opt/seoul-meta/phone.sha256").read_text().strip()]
    previous = Path("/opt/seoul-meta/access.sha256")
    if previous.exists():
        expected.append(previous.read_text().strip())
    if not all(len(item) == 64 for item in expected):
        sys.exit(2)
    render()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(Path(os.environ["CREDENTIALS_DIRECTORY"]) / "tls.pem", password="")
    ctx.set_alpn_protocols(["http/1.1"])
    server = await asyncio.start_server(
        handle, "0.0.0.0", 8443, ssl=ctx, limit=16384, ssl_handshake_timeout=6, backlog=32
    )
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
