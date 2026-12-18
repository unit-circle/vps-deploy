#!/usr/bin/env python3
"""Publish the loopback subscription over HTTPS with a short-lived IPv4 certificate."""
import argparse
import hashlib
import http.client
import importlib.util
from importlib.machinery import SourceFileLoader
import ipaddress
import os
from pathlib import Path
import socket
import ssl
import stat
import subprocess
import sys
import time
import urllib.request


def maintenance():
    # Installed scripts have no .py suffix. Share the same paths, locks and probes.
    here = Path(__file__)
    loader = SourceFileLoader('vps_manage', str(here.with_name('vps-manage' + here.suffix)))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


manage = maintenance()
ACME_HOME = '/root/vps-ip-acme'
ACME_URL = 'https://raw.githubusercontent.com/acmesh-official/acme.sh/3.1.8/acme.sh'
ACME_SHA256 = 'b605e8d65db2002d4c54d1f065d67c3317b7758cf1fe2ebb61bbefc5635d2c7b'
CADDY = '/usr/local/bin/caddy'
TLS = '/etc/vps-sub-https'
UNITS = '/etc/systemd/system/'
FRONT = 'vps-sub-https.service'
RENEW = 'vps-ip-cert.service'
TIMER = 'vps-ip-cert.timer'
LINK = '/root/vps-nodes/subscription.txt'

RENEW_UNIT = b'''[Unit]
Description=Renew and verify the VPS IP subscription certificate
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
UMask=0077
TimeoutStartSec=12min
ExecStart=/usr/bin/python3 -I /usr/local/sbin/vps-ip-https --renew
'''

TIMER_UNIT = b'''[Unit]
Description=Check the short-lived VPS IP certificate twice daily
[Timer]
OnCalendar=*-*-* 04,16:17:00 UTC
RandomizedDelaySec=15min
Persistent=true
Unit=vps-ip-cert.service
[Install]
WantedBy=timers.target
'''


def caddyfile(ip):
    # Most TLS clients omit SNI for IP literals. Caddy needs a default certificate name.
    return ('''{
    admin off
    auto_https off
    default_sni ''' + ip + '''
    log {
        output discard
    }
    servers {
        protocols h1 h2
        timeouts {
            read_header 10s
            read_body 10s
            write 20s
            idle 45s
        }
    }
}
https://''' + ip + ''':8443 {
    tls /etc/vps-sub-https/chain.pem /etc/vps-sub-https/privkey.pem
    reverse_proxy 127.0.0.1:8080
}
''').encode()


def native_ip():
    addresses = {node['server'] for node in manage.load('/root/vps-nodes/local-nodes.json')['proxies']}
    if len(addresses) != 1:
        raise ValueError('Expected exactly one native public IPv4 address')
    ip = ipaddress.IPv4Address(addresses.pop())
    if not ip.is_global or ip.is_multicast:
        raise ValueError('The native server must have a public unicast IPv4 address')
    return str(ip)


def download_acme():
    with urllib.request.urlopen(ACME_URL, timeout=30) as response:
        data = response.read(1024 * 1024)
        if response.url != ACME_URL or hashlib.sha256(data).hexdigest() != ACME_SHA256:
            raise ValueError('Official acme.sh download failed checksum verification')
        return data


def install_acme():
    # Isolate account state, renewals and hook settings from any existing ~/.acme.sh.
    home = manage.regular(ACME_HOME)
    home.mkdir(mode=0o700, exist_ok=True)
    if home.stat().st_uid != 0 or stat.S_IMODE(home.stat().st_mode) != 0o700:
        raise ValueError('ACME state must be root-owned with mode 0700')
    client = manage.regular(ACME_HOME + '/acme.sh')
    if client.exists():
        if manage.file_hash(client) != ACME_SHA256:
            raise ValueError('Unexpected private acme.sh digest, inspect the existing installation')
    else:
        if any(home.iterdir()):
            raise ValueError('Refusing to adopt an existing unrecognized ACME directory')
        manage.atomic(ACME_HOME + '/acme.sh', download_acme(), 0o700)
    return client


def certificate(ip, renew):
    client = install_acme()
    command = [str(client), '--home', ACME_HOME, '--server', 'letsencrypt', '-d', ip]
    if renew:
        action = ['--renew', '--ecc']
    else:
        action = ['--issue', '--standalone', '--listen-v4', '--certificate-profile',
                  'shortlived', '--days', '3', '--keylength', 'ec-384']
    # Exit code 2 means acme.sh already has a certificate which is not due yet.
    result = subprocess.run(command + action, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=480, check=False)
    if result.returncode not in (0, 2):
        raise ValueError('IP certificate request failed. Check public TCP 80, ACME limits and connectivity')
    chain = manage.regular(ACME_HOME + '/chain.pem')
    key = manage.regular(ACME_HOME + '/privkey.pem')
    # Use the supported export interface. Re-export on a skipped renewal so a failed
    # activation can be retried without placing another certificate order.
    manage.command(command + ['--install-cert', '--ecc', '--fullchain-file', chain, '--key-file', key],
                   timeout=60)
    manage.command(['openssl', 'verify', '-purpose', 'sslserver', '-verify_ip', ip,
                    '-untrusted', chain, chain])
    manage.command(['openssl', 'x509', '-in', chain, '-noout', '-checkend', '43200'])
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(chain, key, password='')
    return chain.read_bytes(), key.read_bytes()


def verify_https(ip):
    for attempt in range(12):
        try:
            manage.https_test(ip)
            return
        except (OSError, ValueError, http.client.HTTPException):
            if attempt == 11:
                raise ValueError('HTTPS trust, IP or subscription verification failed on TCP 8443') from None
            time.sleep(1)


def snapshot(name):
    path = manage.regular(name)
    if not path.exists():
        return None
    meta = path.stat()
    return path.read_bytes(), stat.S_IMODE(meta.st_mode), (meta.st_uid, meta.st_gid)


def restore(applied, previous, running, enabled):
    # Disable new units before removing their definitions. A failed systemctl
    # command must not prevent restoration of a previously working certificate.
    errors = []
    for unit in (TIMER, FRONT):
        try:
            if not enabled[unit] and manage.enabled(unit):
                manage.command(['systemctl', 'disable', unit])
            if not running[unit] and manage.active(unit):
                manage.command(['systemctl', 'stop', unit])
        except (OSError, ValueError, subprocess.SubprocessError):
            errors.append(unit)
    for name in reversed(applied):
        try:
            if previous[name] is None:
                manage.regular(name).unlink(missing_ok=True)
            else:
                manage.atomic(name, *previous[name])
        except (OSError, ValueError):
            errors.append(name)
    manage.command(['systemctl', 'daemon-reload'])
    if running[FRONT]:
        manage.command(['systemctl', 'restart', FRONT])
    if errors:
        raise ValueError('HTTPS rollback incomplete, inspect: ' + ', '.join(errors)) from None


def activate(ip, settings, chain, key):
    # Only the subscription service and its timer may be restarted or rolled back.
    # The general maintenance transaction would restart the proxy services, too.
    group = manage.regular(manage.SETTINGS).stat().st_gid
    changed = {}
    previous = {}

    def stage(name, data, mode, gid=0):
        old = snapshot(name)
        new = (data, mode, (0, gid))
        if new != old:
            previous[name] = old
            changed[name] = new

    stage(TLS + '/Caddyfile', caddyfile(ip), 0o644)
    stage(TLS + '/chain.pem', chain, 0o640, group)
    stage(TLS + '/privkey.pem', key, 0o640, group)
    stage(UNITS + FRONT, manage.HTTPS_UNIT, 0o644)
    stage(UNITS + RENEW, RENEW_UNIT, 0o644)
    stage(UNITS + TIMER, TIMER_UNIT, 0o644)
    install = dict(changed)
    updated = dict(settings, https_domain=ip, https_port=8443)
    stage(manage.SETTINGS, manage.encode(updated), 0o640, group)
    stage(LINK, f"https://{ip}:8443/{settings['token']}/clash.yaml\n".encode(), 0o600)
    running = {unit: manage.active(unit) for unit in (FRONT, TIMER)}
    enabled = {unit: manage.enabled(unit) for unit in (FRONT, TIMER)}
    if not changed and all(running.values()) and all(enabled.values()):
        verify_https(ip)
        return
    applied = []
    try:
        for name, spec in install.items():
            manage.atomic(name, *spec)
            applied.append(name)
        if install:
            manage.command([CADDY, 'validate', '--config', TLS + '/Caddyfile', '--adapter', 'caddyfile'])
            manage.command(['systemctl', 'daemon-reload'])
        if install or not running[FRONT]:
            manage.command(['systemctl', 'restart', FRONT])
        verify_https(ip)
        if not all(enabled.values()) or not running[TIMER]:
            manage.command(['systemctl', 'enable', '--now', FRONT, TIMER])
        for name in (manage.SETTINGS, LINK):
            if name in changed:
                manage.atomic(name, *changed[name])
                applied.append(name)
    except BaseException:
        restore(applied, previous, running, enabled)
        raise


def configure(renew=False):
    ip = native_ip()
    settings = manage.load(manage.SETTINGS)
    if settings.get('listen') != '127.0.0.1':
        raise ValueError('This workflow requires a subscription backend bound to 127.0.0.1:8080')
    if settings.get('https_domain') not in (None, ip):
        raise ValueError('An existing domain or a different IP is already configured')
    if renew and settings.get('https_domain') != ip:
        raise ValueError('Run the initial IP HTTPS setup before renewing')
    if not manage.regular(CADDY).is_file():
        raise ValueError('Install verified Caddy before enabling IP HTTPS')
    expected = {TLS + '/Caddyfile': caddyfile(ip), UNITS + FRONT: manage.HTTPS_UNIT,
                UNITS + RENEW: RENEW_UNIT, UNITS + TIMER: TIMER_UNIT}
    for name, content in expected.items():
        current = manage.regular(name)
        if current.exists() and current.read_bytes() != content:
            raise ValueError('Existing HTTPS file is not managed by this workflow: ' + name)
    if not manage.regular(TLS + '/Caddyfile').exists():
        if renew:
            raise ValueError('Run the initial IP HTTPS setup before renewing')
        if any(manage.regular(TLS + '/' + f).exists() for f in ('privkey.pem', 'chain.pem')):
            raise ValueError('Existing unmanaged TLS certificate files found')
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(('0.0.0.0', 8443))
    sockets = manage.command(['ss', '-H', '-lnt', 'sport = :8080']).splitlines()
    if len(sockets) != 1 or sockets[0].split()[3:4] != ['127.0.0.1:8080']:
        raise ValueError('Expected a private subscription listener on 127.0.0.1:8080')
    manage.subscription_test()
    chain, key = certificate(ip, renew)
    activate(ip, settings, chain, key)
    print('Verified HTTPS IP subscription and renewal timer. Private URL: /root/vps-nodes/subscription.txt')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--apply', action='store_true', help='issue and verify a public IPv4 certificate')
    action.add_argument('--renew', action='store_true', help='check renewal and deploy a verified certificate')
    args = parser.parse_args()
    if not args.apply and not args.renew:
        print('Preview: Let’s Encrypt HTTP-01 on TCP 80, HTTPS subscription on TCP 8443. '
              'Use --apply to enable IP HTTPS and twice-daily renewal checks.')
        return 0
    try:
        if sys.platform != 'linux' or os.geteuid() != 0:
            raise ValueError('Run as root on the managed Linux VPS')
        os.umask(0o077)
        manage.managed()
        with manage.locked():
            configure(args.renew)
        return 0
    except ValueError as error:
        print('IP HTTPS:', error, file=sys.stderr)
    except (OSError, KeyError, TypeError, subprocess.SubprocessError, http.client.HTTPException):
        print('IP HTTPS failed. Check permissions, TCP 80/8443, network and service state.', file=sys.stderr)
    print('Retry: vps-ip-https --apply', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
