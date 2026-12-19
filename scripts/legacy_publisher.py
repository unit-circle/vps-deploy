"""Legacy Hysteria file publisher. No URL, UUID or password goes to the terminal."""
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote

import legacy_profiles as profiles
import mobile

ROOT = Path('/etc/hysteria/sub')
BACKUPS = Path('/root/vps-backups')
LIMIT = 1024 * 1024


class PublisherError(ValueError):
    """Non-sensitive diagnostic for the upgrade operator."""


def require(condition, why):
    if not condition:
        raise PublisherError(why)


def check_listener():
    pid = subprocess.check_output(['systemctl', 'show', 'hysteria-server', '-p', 'MainPID', '--value'],
                                  timeout=8, text=True).strip()
    sockets = subprocess.check_output(['ss', '-H', '-lntp', 'sport = :8443'], timeout=8, text=True)
    require(pid.isdecimal() and int(pid) > 1 and re.search(r'\bpid=' + pid + ',', sockets),
            'Expected Hysteria to own TCP 8443')


def download(address, name):
    """Keep paths out of process arguments. Validate the actual public IP certificate."""
    conn = http.client.HTTPConnection('127.0.0.1', 8443, timeout=5)
    try:
        with socket.create_connection(('127.0.0.1', 8443), timeout=5) as sock:
            conn.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=address)
            conn.request('GET', '/' + quote(name, safe='/'),
                         headers={'Host': address + ':8443', 'Cache-Control': 'no-cache'})
            response = conn.getresponse()
            if not name and response.status in (401, 403, 404):
                return b''
            require(response.status == 200, 'Subscription HTTPS request failed')
            return response.read(LIMIT + 1)
    finally:
        conn.close()


def inspect(path):
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_size <= LIMIT, 'Unexpected subscription file')
    if meta.st_size:
        require(meta.st_uid == 0 and not meta.st_mode & 0o037 and meta.st_nlink == 1
                and not os.listxattr(path), 'Review file ownership, permissions, ACL or links')
    return meta


def replace(path, expected, data):
    meta = inspect(path)
    # Stage outside the web root. An incomplete download must never become public.
    fd, tmp = tempfile.mkstemp(dir=ROOT.parent, prefix='.legacy-')
    try:
        with os.fdopen(fd, 'wb') as output:
            os.fchown(fd, meta.st_uid, meta.st_gid)
            os.fchmod(fd, stat.S_IMODE(meta.st_mode))
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        current = inspect(path)
        require(os.path.samestat(current, meta) and current.st_ctime_ns == meta.st_ctime_ns
                and path.read_bytes() == expected,
                'Concurrent subscription edit. Refusing to overwrite')
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def create_private(path, data, reference=None):
    # Publish a complete file, without replacing a concurrent operator edit.
    parent = ROOT.parent if reference else path.parent
    fd, tmp = tempfile.mkstemp(dir=parent, prefix='.legacy-')
    try:
        with os.fdopen(fd, 'wb') as f:
            if reference:
                meta = inspect(reference)
                os.fchown(fd, meta.st_uid, meta.st_gid)
                os.fchmod(fd, stat.S_IMODE(meta.st_mode))
            f.write(data)
            f.flush()
            os.fsync(fd)
        os.link(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


class Publication:
    def __init__(self, address, node, previous, enable_mobile=False):
        self.address, self.node = address, node
        self.applied = []
        require(ROOT.resolve() == ROOT and ROOT.is_dir() and not ROOT.stat().st_mode & 0o002,
                'Expected a private Hysteria subscription directory')
        self.before = {}
        record = BACKUPS / 'legacy-mobile' / 'mobile.json'
        self.created = {}
        self.phone = None
        if record.exists():
            require(record.resolve() == record and record.is_file(), 'Invalid mobile record')
            meta = json.loads(record.read_bytes())
            require(meta['host'] == address, 'Unexpected mobile record')
            self.phone = mobile.static_route(ROOT, meta)[1:]
        for path in sorted(ROOT.iterdir()):
            if self.phone and path == (ROOT / self.phone).parent:
                continue
            if inspect(path).st_size:
                require(len(self.before) < 2, 'More than two nonempty subscription files')
                self.before[path.name] = path.read_bytes()
        require(len(self.before) == 2, 'Expected a Clash profile and a Base64 subscription')
        self.verify(self.before)
        self.after = profiles.plan(self.before, node, previous)
        require(self.before.keys() == self.after.keys(), 'Unexpected path change')
        self.pair = profiles.resolve(self.after, node)
        self.new_phone = False
        if enable_mobile or self.phone:
            index = download(address, '')
            require(len(index) <= LIMIT and not any(quote(name, safe='').encode() in index
                                                     for name in self.before),
                    'Subscription directory exposes file names. Disable directory listing')
            self.source, = [key for key, value in self.after.items() if b':' in value]
            try:
                profile = profiles.yaml.load(self.after[self.source].decode(), Loader=profiles._Loader)
                body = mobile.render(profile)
            except Exception:
                raise PublisherError('Invalid mobile profile') from None
            require(len(body) <= LIMIT, 'Mobile profile too large')
            if self.phone:
                path = ROOT / self.phone
                require(inspect(path).st_size, 'Missing mobile subscription')
                self.before[self.phone] = path.read_bytes()
                self.verify(self.before)
            else:
                self.new_phone = True
                self.phone = secrets.token_urlsafe(32) + '/' + mobile.NAME
                self.record = record
            self.after[self.phone] = body
        self.changed = [key for key in self.after if self.after[key] != self.before.get(key)]

    def verify(self, expected=None):
        for name, body in (self.after if expected is None else expected).items():
            path = ROOT / name
            inspect(path)
            require(path.read_bytes() == body == download(self.address, name),
                    'Local file or HTTPS subscription body differs')

    def publish(self):
        self.verify(self.before)
        if self.changed:
            require(BACKUPS.resolve() == BACKUPS, 'Unsafe backup path')
            BACKUPS.mkdir(exist_ok=True, mode=0o700)
            backup = Path(tempfile.mkdtemp(dir=BACKUPS, prefix='legacy-sub-'))
            for name, data in self.before.items():
                dest = backup / name
                dest.parent.mkdir(mode=0o700, exist_ok=True)
                dest.write_bytes(data)
                dest.chmod(0o600)
                require(dest.read_bytes() == data, 'Subscription backup failed')
            for name in self.changed:
                with defer_interrupt():
                    if self.new_phone and name == self.phone:
                        require(self.record.parent.resolve() == self.record.parent, 'Unsafe link record path')
                        self.record.parent.mkdir(mode=0o700, exist_ok=True)
                        folder = (ROOT / name).parent
                        digest = hashlib.sha256(folder.name.encode()).hexdigest()
                        link = json.dumps({'host': self.address, 'directory': digest}).encode()
                        create_private(self.record, link)
                        self.created[self.record] = link
                        folder.mkdir(mode=0o700)
                        self.created[folder] = None
                        if os.name == 'posix':
                            os.chown(folder, -1, inspect(ROOT / self.source).st_gid)
                            folder.chmod(0o710)
                        create_private(ROOT / name, self.after[name], ROOT / self.source)
                        self.created[ROOT / name] = self.after[name]
                        continue
                    replace(ROOT / name, self.before[name], self.after[name])
                    self.applied.append(name)
        self.verify()
        return backup.name if self.changed else None

    def rollback(self):
        errors = 0
        for path, data in reversed(list(self.created.items())):
            try:
                if data is None:
                    path.rmdir()
                    del self.created[path]
                    continue
                require(not path.is_symlink() and path.read_bytes() == data, 'Concurrent mobile edit')
                path.unlink()
                del self.created[path]
            except Exception:
                errors += 1
        for name in reversed(self.applied):
            try:
                replace(ROOT / name, self.after[name], self.before[name])
            except Exception:
                errors += 1
        require(not errors, 'Subscription rollback incomplete. Inspect private backup')
        self.applied.clear()


def client(pair, kind, port):
    """Build native client settings from the cross-checked two formats."""
    n = pair[kind]
    listen = '127.0.0.1'
    if kind == 'vless':
        opts = n['reality-opts']
        user = {'id': n['uuid'], 'flow': n['flow'], 'encryption': 'none'}
        reality = {'serverName': n['servername'], 'fingerprint': n['client-fingerprint'],
                   'publicKey': opts['public-key'], 'shortId': opts['short-id']}
        outbound = {'protocol': 'vless', 'settings': {'vnext': [
            {'address': n['server'], 'port': int(n['port']), 'users': [user]}]},
            'streamSettings': {'network': 'tcp', 'security': 'reality', 'realitySettings': reality}}
        return {'log': {'loglevel': 'warning'}, 'inbounds': [
            {'listen': listen, 'port': port, 'protocol': 'http', 'settings': {}}],
            'outbounds': [outbound]}
    require(str(n.get('skip-cert-verify', False)).lower() in ('false', '0')
            and not n.get('obfs'), 'Expected trusted HY2 IP TLS')
    return {'server': f"{n['server']}:{n['port']}", 'auth': n['password'],
            'tls': {'sni': n.get('sni') or n['server']}, 'http': {'listen': f'{listen}:{port}'}}


def probe(pair, kind):
    """One isolated process per protocol. Never allow a fallback or direct egress."""
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    config = client(pair, kind, port)
    with tempfile.TemporaryDirectory() as tmp:
        cmd = ['/usr/local/bin/xray', 'run', '-config', 'stdin:']
        if kind == 'hysteria2':
            # Hysteria infers YAML from the filename. Only the pipe holds credentials.
            cfg = Path(tmp) / 'probe.yaml'
            cfg.symlink_to('/proc/self/fd/0')
            cmd = ['/usr/local/bin/hysteria', 'client', '--disable-update-check', '-c', str(cfg)]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, cwd=tmp)
        try:
            with proc.stdin:
                proc.stdin.write(json.dumps(config).encode())
            for _ in range(60):
                require(proc.poll() is None, 'Native client exited')
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=0.25):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise PublisherError('Client startup timed out')
            curl = ['curl', '-q', '--noproxy', '', '--proxy', f'http://127.0.0.1:{port}',
                    '--max-time', '12', '--silent', '--fail']
            status = subprocess.check_output(curl + ['-o', '/dev/null', '-w', '%{http_code}',
                'https://cp.cloudflare.com/generate_204'], timeout=15)
            require(status == b'204', 'Proxy did not return HTTP 204')
            trace = subprocess.check_output(curl + ['https://www.cloudflare.com/cdn-cgi/trace'],
                                            timeout=15)
            require(proc.poll() is None and b'ip=' + pair[kind]['server'].encode() in trace.splitlines(),
                    'Unexpected proxy exit')
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


@contextlib.contextmanager
def locked(apply):
    if not apply:
        yield
        return
    import fcntl
    with open('/run/lock/vps-legacy-publisher.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


@contextlib.contextmanager
def defer_interrupt():
    # Do not let a disconnect land between a file rename and its rollback record.
    if not hasattr(signal, 'pthread_sigmask'):
        yield
        return
    old = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGHUP, signal.SIGTERM, signal.SIGINT})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old)


def interrupted(signum, frame):
    raise InterruptedError


def respond(**data):
    print(json.dumps(data), flush=True)


def serve(request, listener=None):
    """Fixed command set over one authenticated stdin/stdout connection."""
    with locked(request['apply']):
        sub = Publication(request['publisher'], request['node'], request['previous'],
                          request.get('mobile', False))
        respond(changes=len(sub.changed))
        if not request['apply']:
            return
        committed = False
        try:
            require(input() == 'publish', 'Cancelled')
            respond(backup=sub.publish())
            verified = set()
            for action in sys.stdin:
                action = action.strip()
                if action == 'commit':
                    require(verified == {'vless', 'hysteria2'}, 'Missing client verification')
                    if listener:
                        listener()
                    sub.verify()
                    committed = True
                    respond(ok=True)
                    return
                if action == 'abort':
                    break
                require(action in ('vless', 'hysteria2'), 'Unknown operation')
                sub.verify()
                probe(sub.pair, action)
                verified.add(action)
                respond(ok=True)
        finally:
            if not committed:
                with defer_interrupt():
                    sub.rollback()


def main():
    os.umask(0o077)
    try:
        require(os.geteuid() == 0, 'Root required')
        check_listener()
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, interrupted)
        serve(json.loads(input()), check_listener)
    except (profiles.ProfileError, PublisherError) as exc:
        respond(error=str(exc))
        return 1
    except Exception:
        respond(error='Publisher operation failed. Check the original URLs, certificate, node and backups.')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
