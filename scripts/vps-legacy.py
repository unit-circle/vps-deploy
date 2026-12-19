#!/usr/bin/env python3
"""In-place upgrade for legacy Xray/Hysteria nodes with a dual-format Hysteria publisher."""
import argparse
import base64
import contextlib
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import legacy_host
import legacy_runtime

XRAY = Path('/usr/local/etc/xray/config.json')
HY = Path('/etc/hysteria/config.yaml')
BACKUPS = Path('/root/vps-backups')
CONFIGS = (XRAY, HY)
HELPERS = ('legacy_profiles.py', 'legacy_publisher.py', 'mobile.py')


class Stop(Exception):
    """Only fixed, non-sensitive operator diagnostics should reach the terminal."""


def require(ok, why):
    if not ok:
        raise Stop(why)


def ipv4(value):
    ip = ipaddress.IPv4Address(value)
    if not ip.is_global or ip.is_multicast:
        raise ValueError('Use a public unicast IPv4 address')
    return str(ip)


def output(*args, data=None):
    return subprocess.run(args, input=data, capture_output=True, timeout=15, check=True).stdout


def address(requested):
    interfaces = json.loads(output('ip', '-j', '-4', 'address', 'show', 'scope', 'global'))
    ips = set()
    for interface in interfaces:
        for ip in interface.get('addr_info', []):
            with contextlib.suppress(ValueError):
                ips.add(ipv4(ip['local']))
    if requested:
        require(requested in ips, '--ip must be assigned to this VPS')
        return requested
    require(len(ips) == 1, 'Cannot select a unique public IPv4. Specify --ip')
    return ips.pop()


def public_key(encoded):
    # Pass the existing X25519 private key to OpenSSL on stdin, never as an argument.
    secret = base64.b64decode(encoded + '=' * (-len(encoded) % 4), altchars=b'-_', validate=True)
    require(len(secret) == 32, 'Unexpected REALITY key format')
    pkcs8 = bytes.fromhex('302e020100300506032b656e04220420') + secret
    der = output('openssl', 'pkey', '-inform', 'DER', '-pubout', '-outform', 'DER', data=pkcs8)
    require(len(der) == 44 and der.startswith(bytes.fromhex('302a300506032b656e032100')),
            'Could not derive REALITY public key')
    return base64.urlsafe_b64encode(der[-32:]).decode().rstrip('=')


def identity(ip, xray, hy):
    inbound, = [entry for entry in xray['inbounds']
                if entry['protocol'] == 'vless' and entry['port'] == 443]
    client, = inbound['settings']['clients']
    stream = inbound['streamSettings']
    require(stream.get('security') == 'reality' and stream.get('network', 'tcp') in ('tcp', 'raw')
            and client.get('flow') == 'xtls-rprx-vision', 'Expected one VLESS REALITY Vision user')
    reality = stream['realitySettings']
    names = [n for n in reality['serverNames'] if n]
    ids = [sid for sid in reality['shortIds'] if sid]
    require(names and ids, 'Expected nonempty REALITY server names and short IDs')
    require(hy['auth']['type'] == 'password' and hy['auth']['password']
            and str(hy['listen']).rsplit(':', 1)[-1] == '443', 'Expected HY2 password auth on UDP 443')
    return {'ip': ip, 'port': 443, 'flow': client['flow'], 'uuid': client['id'],
            'password_sha256': hashlib.sha256(hy['auth']['password'].encode()).hexdigest(),
            'public_key': public_key(reality['privateKey']),
            'short_id': ids[0], 'short_ids': ids, 'sni': names[0], 'server_names': names}


def read_node(ip):
    try:
        import yaml
    except ImportError:
        raise Stop('Missing python3-yaml on the node') from None
    for path in CONFIGS:
        require(path.resolve() == path and path.is_file() and path.stat().st_uid == 0
                and not path.stat().st_mode & 0o022, 'Expected protected legacy server configs')
    try:
        xray = json.loads(XRAY.read_bytes())
        hy = yaml.safe_load(HY.read_bytes())
        node = identity(ip, xray, hy)
        cert = hy['tls']['cert']
        require(Path(cert).is_absolute(), 'Expected a trusted HY2 IP certificate')
        output('openssl', 'verify', '-purpose', 'sslserver', '-verify_ip', ip,
               '-untrusted', cert, cert)
        output('openssl', 'x509', '-in', cert, '-noout', '-checkend', '1800')
        output('/usr/local/bin/xray', 'run', '-test', '-config', str(XRAY))
    except (OSError, ValueError, KeyError, IndexError, AttributeError, TypeError,
            subprocess.SubprocessError, yaml.YAMLError):
        raise Stop('Check active Xray/HY2 configs, single user and trusted IP certificate') from None
    return node


# Only these two public Python sources cross SSH. The fixed launcher imports them
# from a temporary private directory. The separate request line is never a file.
LAUNCH = """import json, os, pathlib, sys, tempfile
if os.geteuid() != 0:
    sys.exit(1)
os.umask(0o077)
sources = json.loads(input())
with tempfile.TemporaryDirectory(dir='/root', prefix='vps-publisher-') as d:
    for name in ('legacy_profiles.py', 'legacy_publisher.py', 'mobile.py'):
        (pathlib.Path(d) / name).write_text(sources[name], encoding='utf8')
    sys.path.insert(0, d)
    import legacy_publisher
    sys.exit(legacy_publisher.main())
"""


class Publisher:
    """Use one SSH session, keeping all other nodes' credentials on the publisher."""
    def __init__(self, node, args):
        self.sent_commit = False
        self.committed = False
        self.remote = args.publisher and args.publisher != node['ip']
        self.request = {'publisher': args.publisher or node['ip'], 'node': node,
                        'apply': args.apply, 'previous': args.previous_ip, 'mobile': True}
        if self.remote:
            self.cmd = ['ssh', '-T', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no',
                        '-o', 'ForwardAgent=no', '-o', 'ClearAllForwardings=yes',
                        '-o', 'ConnectTimeout=12', '-o', 'ServerAliveInterval=15',
                        '-p', str(args.publisher_port), 'root@' + args.publisher,
                        'python3 -I -B -c ' + shlex.quote(LAUNCH)]
        else:
            self.cmd = [sys.executable, '-I', '-B', '-c', LAUNCH]

    def send(self, value):
        self.proc.stdin.write(value + '\n')
        self.proc.stdin.flush()

    def receive(self, timeout=75):
        if sys.platform == 'linux':
            require(select.select([self.proc.stdout], [], [], timeout)[0],
                    'Publisher timed out. Check its private backup')
        line = self.proc.stdout.readline(2048)
        require(line, 'Publisher stopped. Check SSH host key, root access and python3-yaml')
        message = json.loads(line)
        if 'error' in message:
            raise Stop('Publisher: ' + message['error'])
        return message

    def open(self):
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, encoding='utf8')
        self.send(json.dumps({name: (HERE / name).read_text(encoding='utf8') for name in HELPERS}))
        self.send(json.dumps(self.request))
        return self.receive()['changes']

    def publish(self):
        self.send('publish')
        directory = self.receive()['backup']
        if directory:
            require(re.fullmatch(r'legacy-sub-[\w-]+', directory), 'Unexpected backup location')
            print('Publisher private backup', BACKUPS / directory)

    def test(self, protocol):
        self.send(protocol)
        require(self.receive().get('ok'), 'Publisher or protocol verification failed')
        print(protocol, 'HTTP 204 and expected exit IP verified. Both subscriptions match over TLS.')

    def commit(self):
        self.sent_commit = True
        self.send('commit')
        require(self.receive(timeout=35).get('ok'), 'Subscription verification failed')
        self.committed = True

    def close(self):
        if not hasattr(self, 'proc'):
            return
        # EOF without a commit requests compensation, including on SSH disconnect.
        with contextlib.suppress(OSError):
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            print('Check publisher recovery against the private snapshot.', file=sys.stderr)
        finally:
            self.proc.stdout.close()
        if self.sent_commit and not self.committed:
            print('Lost publisher commit confirmation. Verify both original URLs before retrying.',
                  file=sys.stderr)
        if self.proc.returncode:
            print('Publisher exited with an error. Verify the subscriptions and private backup.',
                  file=sys.stderr)


def snapshot():
    require(BACKUPS.resolve() == BACKUPS, 'Unsafe backup path')
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix='legacy-node-', dir=BACKUPS))
    for path in CONFIGS:
        # These are for inspection only. Never roll back a live certificate, key or user account.
        target = directory / path.name
        shutil.copyfile(path, target)
        target.chmod(0o600)
        require(target.read_bytes() == path.read_bytes(), 'Config snapshot failed')
    return directory


def execute(pub, node, directory):
    runtime = legacy_runtime.Runtime(directory)
    tuning = legacy_host.Tuning(directory)
    try:
        runtime.prepare()
        if 'xray' in runtime.plan:
            output(str(directory / 'runtime' / 'xray.new'), 'run', '-test', '-config', str(XRAY))
        require(read_node(node['ip']) == node, 'Node changed since preflight')
        tuning.apply()
        pub.publish()
        for binary, protocol in [('xray', 'vless'), ('hysteria', 'hysteria2')]:
            print('Checking', binary, flush=True)
            changed = runtime.apply(binary)
            print(binary, 'restarted' if changed else 'already at target version')
            pub.test(protocol)
        require(legacy_runtime.inspect(allow_trial=True) == legacy_runtime.VERSIONS, 'Unexpected live versions')
        require(read_node(node['ip']) == node, 'Configuration changed during upgrade')
        runtime.commit(pub.commit)
    except BaseException:
        failures = []
        for label, undo in [('programs', runtime.rollback), ('host settings', tuning.rollback)]:
            try:
                undo()
            except Exception:
                failures.append(label)
        if pub.committed:
            with contextlib.suppress(OSError):
                print('Publisher already committed. Verify its profiles after runtime recovery.', file=sys.stderr)
        if failures:
            raise Stop('Manual recovery required for ' + ', '.join(failures)) from None
        raise


def upgrade(args):
    ip = address(args.ip)
    if not args.publisher and Path('/etc/seoul-sub/settings.json').is_file():
        require(not args.previous_ip and not Path('/etc/hysteria/sub').exists(),
                'Ambiguous publisher or address migration. Review seoul-sub manually')
        import seoul_mobile
        seoul_mobile.install(ip, args.apply)
        return
    versions = legacy_runtime.inspect()
    if not args.publisher or args.publisher == ip:
        require(Path('/etc/hysteria/sub').is_dir(),
                'Separate publisher? Specify --publisher with its trusted public IPv4')
    else:
        require(args.publisher != args.previous_ip, 'Previous node IP cannot be the remote publisher')
    node = read_node(ip)
    print('Legacy node', ip, 'publisher', args.publisher or ip)
    for name, target in legacy_runtime.VERSIONS.items():
        print(name, versions[name], '->', target)
    changes = legacy_host.plan()
    for line in changes:
        print(line)
    pub = Publisher(node, args)
    try:
        count = pub.open()
        print('Subscription files requiring edits', count)
        if not args.apply:
            print('Preview complete. Use --apply to back up and upgrade with client checks.')
            return
        if not count and not changes and versions == legacy_runtime.VERSIONS:
            # Still run both probes, without taking additional snapshots or restarting services.
            pub.publish()
            pub.test('vless')
            pub.test('hysteria2')
            pub.commit()
            print('Already current. No deployment files changed.')
            return
        directory = snapshot()
        print('Node private backup', directory, flush=True)
        execute(pub, node, directory)
        print('Upgrade verified. Refresh clients using the existing URLs.')
    finally:
        pub.close()


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='apply the verified plan, default preview')
    parser.add_argument('--ip', type=ipv4, help='public IPv4 assigned to this node')
    parser.add_argument('--publisher', type=ipv4, help='trusted remote publisher IPv4 (SSH as root)')
    parser.add_argument('--publisher-port', type=int, default=22, help='publisher SSH port')
    parser.add_argument('--previous-ip', type=ipv4, help='also match a known previous IP of this node')
    args = parser.parse_args(argv)
    if not 1 <= args.publisher_port <= 65535:
        parser.error('Invalid SSH port')
    return args


def interrupted(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    args = arguments(argv)
    try:
        require(sys.platform == 'linux' and os.geteuid() == 0, 'Run as root on the target Linux node')
        os.umask(0o077)
        if args.apply:
            import fcntl
            for sig in (signal.SIGHUP, signal.SIGTERM):
                signal.signal(sig, interrupted)
            with open('/run/lock/vps-deploy.lock', 'a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                upgrade(args)
        else:
            upgrade(args)
        return 0
    except (Stop, legacy_runtime.LegacyRuntimeError, legacy_host.HostError) as error:
        print('Stopped:', error, file=sys.stderr)
    except BlockingIOError:
        print('Another deployment is active.', file=sys.stderr)
    except (KeyboardInterrupt, Exception) as error:
        # Errors from subprocesses, parsers and file APIs can contain a credential or URL.
        print('Upgrade stopped:', type(error).__name__, 'Check the services and private backups.',
              file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
