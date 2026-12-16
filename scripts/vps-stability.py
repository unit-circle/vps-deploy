#!/usr/bin/env python3
"""Optional per-service DNS, certificate checks and local health samples."""
import argparse
import concurrent.futures
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

UNITS = {'xray': '-lnt', 'hysteria-server': '-lnu'}
SYSTEM = Path('/etc/systemd/system')
DNS = Path('/etc/resolv.conf')
PRIVATE = Path('/etc/vps-deploy-dns/resolv.conf')
PROGRAM = Path('/usr/local/sbin/vps-stability')
CERT = '/etc/hysteria/server.crt'
KEY = '/etc/hysteria/server.key'
TIMER = 'vps-node-health.timer'


def run(*args, timeout=20):
    result = subprocess.run(args, timeout=timeout, capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f'{args[0]} failed ({result.returncode})')
    return result.stdout.strip()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def resolver(text):
    """Preserve the provider list, search domains and unrelated resolver options."""
    require(re.search(r'(?m)^\s*nameserver\s+\S+', text), 'No nameservers found')
    lines = []
    for line in text.splitlines():
        if re.match(r'^\s*options\s', line):
            line = re.sub(r'(?<!\S)(?:timeout|attempts):\d+(?=\s|$)', '', line).rstrip()
            if line.strip() == 'options':
                continue
        lines.append(line)
    return ('\n'.join(lines).rstrip() + '\noptions timeout:1 attempts:2\n').encode()


def properties(unit):
    raw = run('systemctl', 'show', unit, '-p', 'MainPID,ActiveState,NRestarts,User', timeout=4)
    return dict(line.split('=', 1) for line in raw.splitlines() if '=' in line)


def listening(unit, pid):
    return pid > 0 and f'pid={pid},' in run('ss', '-H', UNITS[unit] + 'p', 'sport', '=', '443')


def check_new(path, data):
    require(not path.is_symlink() and not path.parent.is_symlink(), 'Refusing symlink')
    if path.exists():
        require(path.is_file() and path.read_bytes() == data, f'Review existing {path} first')
        return False
    return True


def create(path, data):
    path.parent.mkdir(mode=0o755, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fchmod(stream.fileno(), 0o644)
        os.fsync(stream.fileno())


def dns(unit, apply):
    original = DNS.read_bytes()
    data = resolver(original.decode())
    drop = SYSTEM / (unit + '.service.d') / '95-vps-dns.conf'
    binding = f'BindReadOnlyPaths={PRIVATE}:/etc/resolv.conf'
    config = f'[Service]\n{binding}\n'.encode()
    new_file = check_new(PRIVATE, data)
    new_drop = check_new(drop, config)
    previous = properties(unit)
    pid = int(previous['MainPID'])
    require(listening(unit, pid), 'Expected a running node on port 443')
    current = Path(f'/proc/{pid}/root/etc/resolv.conf').read_bytes()
    if not new_drop and not new_file and current == data:
        print(unit, 'already using the requested resolver settings')
        return
    require(new_drop and current == original, 'Existing override or inactive drop-in. Review first.')
    print(unit, 'will restart with a private DNS snapshot, timeout 1s and two attempts.')
    if not apply:
        return
    if new_file:
        create(PRIVATE, data)
    # Prove the bind works under this service account before touching the service.
    probe = run('systemd-run', '--quiet', '--wait', '--pipe', '--collect',
                '-p', 'User=' + (previous.get('User') or 'root'), '-p', binding,
                '/bin/cat', str(DNS))
    require(probe.encode() == data.strip(), 'Private DNS preflight failed')
    create(drop, config)
    restarted = False
    try:
        run('systemd-analyze', 'verify', unit + '.service')
        run('systemctl', 'daemon-reload')
        restarted = True
        run('systemctl', 'restart', unit)
        for _ in range(40):
            new_pid = int(properties(unit)['MainPID'])
            if new_pid != pid and listening(unit, new_pid):
                break
            time.sleep(0.25)
        else:
            raise ValueError('New listener did not start')
        require(Path(f'/proc/{new_pid}/root/etc/resolv.conf').read_bytes() == data,
                'Resolver not visible in service namespace')
        require(DNS.read_bytes() == original, 'Host resolver changed during apply')
        run('nsenter', '--target', str(new_pid), '--mount', '--', 'getent', 'ahostsv4', 'www.gstatic.com')
        print(unit, 'listener and private DNS verified')
    except BaseException:
        require(drop.read_bytes() == config, 'Drop-in changed during apply')
        drop.unlink()
        run('systemctl', 'daemon-reload')
        if restarted:
            run('systemctl', 'restart', unit)
        raise


def check_cert(ip):
    """Call after acme.sh has installed both files. Never restart the proxy."""
    addr = str(ipaddress.IPv4Address(ip))
    unit = properties('hysteria-server')
    user = unit.get('User') or 'root'
    for path in (CERT, KEY):
        run('runuser', '-u', user, '--', 'test', '-r', path)
    run('openssl', 'verify', '-purpose', 'sslserver', '-verify_ip', addr, '-untrusted', CERT, CERT)
    run('openssl', 'x509', '-in', CERT, '-noout', '-checkend', '3600')
    pub = run('openssl', 'x509', '-in', CERT, '-pubkey', '-noout')
    require(pub and pub == run('openssl', 'pkey', '-in', KEY, '-pubout', '-passin', 'pass:'),
            'Certificate and key differ')
    require(unit['ActiveState'] == 'active', 'HY2 is inactive')


def probe(host):
    command = ['curl', '-q', '-4', '--noproxy', '*', '--silent', '--max-time', '6',
               '--connect-timeout', '4', '--output', '/dev/null', '--write-out',
               '%{http_code} %{time_namelookup} %{time_connect} %{time_appconnect} %{time_total}']
    if host.startswith('https://') and host.endswith('/'):
        command.append('--head')
    try:
        result = subprocess.run(command + [host], capture_output=True, text=True, timeout=8)
        status, *values = result.stdout.split()
        ms = [round(float(value) * 1000) for value in values]
        ok = result.returncode == 0 and status in ('200', '204', '301', '302') and len(ms) == 4
        return dict(ok=ok, curl=result.returncode, http=status, ms=ms)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return dict(ok=False, curl=-1)


def sample(reality):
    targets = {'cf': 'https://www.cloudflare.com/cdn-cgi/trace',
               'google': 'https://www.gstatic.com/generate_204',
               'reality': f'https://{reality}/'}
    record = {}
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        results = {k: pool.submit(probe, url) for k, url in targets.items()}
        for name, flag in UNITS.items():
            try:
                fields = properties(name)
                fields.pop('User', None)
                fields['listener'] = bool(run('ss', '-H', flag, 'sport', '=', '443', timeout=3))
                record[name] = fields
            except (OSError, ValueError, subprocess.TimeoutExpired):
                record[name] = {'listener': False}
        record['out'] = {k: f.result() for k, f in results.items()}
    lines = Path('/proc/net/snmp').read_text().splitlines()
    for proto, keys in [('Udp:', ['InErrors', 'RcvbufErrors', 'SndbufErrors']),
                        ('Tcp:', ['OutSegs', 'RetransSegs'])]:
        rows = [line.split()[1:] for line in lines if line.startswith(proto)]
        record.update({k: int(v) for k, v in zip(*rows) if k in keys})
    record['cert_12h'] = subprocess.run(
        ['openssl', 'x509', '-in', CERT, '-noout', '-checkend', '43200'],
        capture_output=True, timeout=4).returncode == 0
    record['ok'] = (record['cert_12h'] and all(x['ok'] for x in record['out'].values())
                    and all(record[n].get('ActiveState') == 'active' and record[n]['listener']
                            for n in UNITS))
    print(json.dumps(record, separators=(',', ':')))


def host_name(value):
    if len(value) > 253 or not all(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9-]{0,62}', label)
                                    for label in value.split('.')):
        raise argparse.ArgumentTypeError('Expected a plain DNS name')
    return value


def monitor(host, apply):
    require(PROGRAM.is_file() and Path(__file__).samefile(PROGRAM), 'Install vps-stability first')
    group = '' if Path(CERT).group() == 'root' else 'SupplementaryGroups=' + Path(CERT).group()
    require(not group or re.fullmatch('SupplementaryGroups=[a-zA-Z0-9_-]+', group), 'Unexpected group')
    service = f"""[Unit]
Description=Node listeners and outbound HTTPS checks
After=network-online.target

[Service]
Type=oneshot
User=nobody
Group=nogroup
{group}
ExecStart=/usr/bin/python3 -I -B {PROGRAM} sample --reality-host {host}
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
InaccessiblePaths=/etc/hysteria/server.key /etc/hysteria/config.yaml /usr/local/etc/xray -/etc/hysteria/sub
Nice=10
TimeoutStartSec=30
SyslogIdentifier=vps-node-health
"""
    timer = """[Unit]
Description=Periodic node health checks

[Timer]
OnBootSec=2min
OnUnitActiveSec=2min
AccuracySec=5s

[Install]
WantedBy=timers.target
"""
    files = {SYSTEM / 'vps-node-health.service': service.encode(), SYSTEM / TIMER: timer.encode()}
    pending = {p: data for p, data in files.items() if check_new(p, data)}
    print('Two-minute health samples to the system journal. No automated restarts.')
    if not apply:
        return
    created = []
    try:
        for p, data in pending.items():
            create(p, data)
            created.append(p)
        run('systemd-analyze', 'verify', *map(str, files))
        run('systemctl', 'daemon-reload')
        run('systemctl', 'start', 'vps-node-health.service', timeout=35)
        run('systemctl', 'enable', '--now', TIMER)
    except BaseException:
        if SYSTEM / TIMER in created:
            subprocess.run(['systemctl', 'disable', '--now', TIMER], capture_output=True)
        for p in created:
            if p.read_bytes() == files[p]:
                p.unlink()
        run('systemctl', 'daemon-reload')
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    d = actions.add_parser('dns')
    d.add_argument('unit', choices=UNITS)
    d.add_argument('--apply', action='store_true')
    for name in ('monitor', 'sample'):
        p = actions.add_parser(name)
        p.add_argument('--reality-host', type=host_name, default='www.cloudflare.com')
        if name == 'monitor':
            p.add_argument('--apply', action='store_true')
    actions.add_parser('check-cert').add_argument('ip', type=ipaddress.IPv4Address)
    args = parser.parse_args()
    if args.action == 'sample':
        return sample(args.reality_host)
    require(os.geteuid() == 0, 'Run as root')
    if args.action == 'check-cert':
        return check_cert(args.ip)
    import fcntl
    with open('/run/lock/vps-deploy.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == 'dns':
            dns(args.unit, args.apply)
        else:
            monitor(args.reality_host, args.apply)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
