"""Upgrade only the two recognized legacy executables, with a detached rollback timer."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

VERSIONS = {'xray': '26.11.9', 'hysteria': '2.14.1'}
SERVICES = {'xray': 'xray.service', 'hysteria': 'hysteria-server.service'}
BIN = Path('/usr/local/bin')
TIMER = 'vps-legacy-runtime-rollback'
ASSETS = {
    'x86_64': {
        'xray': ('64', 'b651f7e1d9966ee2c1b1ee1bf8b52c72771824d3065dce96bbc8bcc19ed95f82'),
        'hysteria': ('amd64', '365d2ad2c8c3c5318930ed85f9ed2c204154af4159da327d44253f66fc200115'),
    },
    'aarch64': {
        'xray': ('arm64-v8a', '64ed6858982a7f5eb85d88b811089063bd4f17561f4c8f44e0f1dc8e6f6430be'),
        'hysteria': ('arm64', '01dc94b66fbe0b59e8ccfcc9884bf86436f705aa85d5ad91b41e4392edc2ac18'),
    },
}


class LegacyRuntimeError(ValueError):
    """Non-sensitive diagnostic for the upgrade operator."""


def run(*args, timeout=10):
    result = subprocess.run(args, capture_output=True, timeout=timeout, check=False)
    if result.returncode:
        raise LegacyRuntimeError('Runtime command failed: ' + str(args[0]))
    return result.stdout.decode('utf-8', errors='replace').strip()


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def version(name, path):
    output = run(str(path), 'version')
    prefix = r'^Xray\s+' if name == 'xray' else r'^Version:\s*v?'
    match = re.search(prefix + r'([0-9]+\.[0-9]+\.[0-9]+)(?=\s|$)', output, re.MULTILINE)
    if not match:
        raise LegacyRuntimeError('Unknown version format for ' + name)
    return match.group(1)


def executable(name):
    if name not in SERVICES:
        raise LegacyRuntimeError('Unknown legacy service')
    path = BIN / name
    meta = path.lstat()
    if (path.resolve(strict=True) != path or not stat.S_ISREG(meta.st_mode)
            or meta.st_uid != 0 or meta.st_mode & 0o6022 or not meta.st_mode & 0o100
            or 'security.capability' in os.listxattr(path, follow_symlinks=False)):
        raise LegacyRuntimeError('Unsupported path, mode, owner or file capabilities for ' + name)
    return path


def private_directory(path):
    meta = path.stat()
    if (path.resolve(strict=True) != path or not stat.S_ISDIR(meta.st_mode)
            or meta.st_uid != 0 or meta.st_mode & 0o077):
        raise LegacyRuntimeError('A private root-owned runtime backup directory is required')


def running_pid(name):
    # A different process listening on 443 does not prove the restarted service works.
    output = run('systemctl', 'show', SERVICES[name], '-p', 'ActiveState', '-p', 'MainPID',
                 '-p', 'ExecStart')
    fields = dict(line.split('=', 1) for line in output.splitlines() if '=' in line)
    pid = fields.get('MainPID', '')
    path = BIN / name
    if fields.get('ActiveState') != 'active' or not re.fullmatch('[1-9][0-9]*', pid):
        return None
    if re.findall(r'\bpath=([^ ;}]+)', fields.get('ExecStart', '')) != [str(path)]:
        raise LegacyRuntimeError('Unexpected systemd executable for ' + name)
    proc = Path('/proc') / pid / 'exe'
    if not proc.exists() or os.readlink(proc) != str(path) or not proc.samefile(path):
        return None
    flag = '-lntp' if name == 'xray' else '-lnup'
    listeners = run('ss', '-H', flag, 'sport = :443')
    return pid if re.search(r'\bpid=' + pid + r',', listeners) else None


def inspect(*, allow_trial=False):
    # The SSH process may already have exited while its recovery unit is still
    # pending. Even a no-change run must not accept that trial as a final upgrade.
    if not allow_trial and run('systemctl', 'list-units', '--no-legend', '--no-pager', '--plain',
                               TIMER + '.timer', TIMER + '.service'):
        raise LegacyRuntimeError('Prior runtime rollback pending. Check the recovery timer and service')
    if platform.machine() not in ASSETS:
        raise LegacyRuntimeError('Legacy runtime upgrade supports x86_64 and aarch64')
    versions = {}
    for name, target in VERSIONS.items():
        path = executable(name)
        if not running_pid(name):
            raise LegacyRuntimeError('Expected the active ' + name + ' executable listening on port 443')
        current = version(name, path)
        if tuple(map(int, current.split('.'))) > tuple(map(int, target.split('.'))):
            raise LegacyRuntimeError('Refusing to downgrade ' + name)
        versions[name] = current
    return versions


def download(name, destination):
    arch, checksum = ASSETS[platform.machine()][name]
    if name == 'xray':
        url = f'https://github.com/XTLS/Xray-core/releases/download/v{VERSIONS[name]}/Xray-linux-{arch}.zip'
    else:
        url = f'https://github.com/HyNetworks/hysteria/releases/download/app/v{VERSIONS[name]}/hysteria-linux-{arch}'
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        asset = Path(folder) / 'release'
        run('curl', '-q', '--proto', '=https', '--proto-redir', '=https', '--tlsv1.2',
            '-fsSL', '--retry', '2', '--connect-timeout', '15', '--max-time', '120',
            '--max-filesize', str(128 * 1024 * 1024), '-o', str(asset), url, timeout=380)
        if digest(asset) != checksum:
            raise LegacyRuntimeError('Official asset SHA256 mismatch for ' + name)
        if name == 'xray':
            with zipfile.ZipFile(asset) as archive:
                member = archive.getinfo('xray')
                if member.file_size > 128 * 1024 * 1024:
                    raise LegacyRuntimeError('Oversized Xray executable')
                with archive.open(member) as src, destination.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
        else:
            asset.replace(destination)
    destination.chmod(0o700)
    if version(name, destination) != VERSIONS[name]:
        raise LegacyRuntimeError('Staged version mismatch for ' + name)


def replace(path, source, checksum):
    meta = path.stat()
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.legacy-')
    staged = Path(temporary)
    try:
        with os.fdopen(fd, 'wb') as dst, source.open('rb') as src:
            shutil.copyfileobj(src, dst)
            os.fchown(dst.fileno(), meta.st_uid, meta.st_gid)
            os.fchmod(dst.fileno(), stat.S_IMODE(meta.st_mode))
            dst.flush()
            os.fsync(dst.fileno())
        if digest(staged) != checksum:
            raise LegacyRuntimeError('Staged binary changed before replacement')
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def restart(name):
    run('systemctl', 'restart', SERVICES[name], timeout=65)
    previous = None
    for _ in range(20):
        try:
            pid = running_pid(name)
        except FileNotFoundError:  # process exited between the systemd and /proc reads
            pid = None
        if pid and pid == previous:
            return
        previous = pid
        time.sleep(0.5)
    raise LegacyRuntimeError('Service did not stay active on port 443: ' + name)


@contextmanager
def locked(folder):
    import fcntl
    with (folder / 'guard.lock').open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def save(folder, state):
    temporary = folder / 'state.tmp'
    with temporary.open('w', encoding='utf-8') as out:
        json.dump(state, out)
        out.flush()
        os.fsync(out.fileno())
    temporary.replace(folder / 'state.json')


def load(folder):
    return json.loads((folder / 'state.json').read_text(encoding='utf-8'))


def restore(folder, state):
    if state['status'] != 'armed':
        return
    failures = []
    for name in reversed(state['touched'].copy()):
        try:
            path = executable(name)
            current = digest(path)
            plan = state['plan'][name]
            if current == plan['new']:
                replace(path, folder / (name + '.old'), plan['old'])
                restart(name)
            elif current != plan['old']:
                raise LegacyRuntimeError('Binary changed outside this operation')
            elif not running_pid(name):
                restart(name)
            state['touched'].remove(name)
            save(folder, state)
        except (OSError, ValueError, subprocess.SubprocessError):
            failures.append(name)
    if failures:
        raise LegacyRuntimeError('Runtime rollback incomplete, inspect the private backup for ' + ', '.join(failures))
    state['status'] = 'rolled-back'
    save(folder, state)


class Runtime:
    def __init__(self, backup: Path):
        self.folder = backup / 'runtime'
        self.plan = {}
        self.prepared = False
        self.armed = False

    def prepare(self):
        versions = inspect()
        if versions == VERSIONS:
            self.prepared = True
            return
        private_directory(self.folder.parent)
        self.folder.mkdir(mode=0o700)
        for name, target in VERSIONS.items():
            if versions[name] == target:
                continue
            old = self.folder / (name + '.old')
            new = self.folder / (name + '.new')
            shutil.copyfile(executable(name), old)
            old.chmod(0o600)
            download(name, new)
            self.plan[name] = {'old': digest(old), 'new': digest(new)}
        self.prepared = True

    def _arm(self):
        # The bootstrap checkout may disappear with the SSH session.
        helper = self.folder / 'legacy_runtime.py'
        shutil.copyfile(__file__, helper)
        save(self.folder, {'status': 'armed', 'plan': self.plan, 'touched': [],
                           'deadline': time.monotonic() + 600})
        run('systemd-run', '--quiet', '--collect', '--unit=' + TIMER, '--on-active=10min',
            '--timer-property=AccuracySec=1s', '--property=Type=oneshot',
            '--property=TimeoutStartSec=4min', '/usr/bin/python3', '-I', str(helper), '--rollback')
        self.armed = True
        run('systemctl', 'is-active', '--quiet', TIMER + '.timer')

    def _cancel(self):
        # The durable state is disarmed before stopping the timer. A queued service
        # will take the lock, observe the final state and exit without changing files.
        self.armed = False
        self.prepared = False
        try:
            run('systemctl', 'stop', TIMER + '.timer')
        except (OSError, ValueError, subprocess.SubprocessError):
            print('Rollback already disarmed on disk; check the transient timer.', file=sys.stderr)

    def _pending(self):
        state = load(self.folder)
        if state['status'] != 'armed' or time.monotonic() >= state['deadline']:
            raise LegacyRuntimeError('Runtime recovery deadline has passed')
        return state

    def apply(self, name):
        if not self.prepared or name not in SERVICES:
            raise LegacyRuntimeError('Prepare recognized legacy binaries before applying')
        if name not in self.plan:
            return False
        try:
            with locked(self.folder):
                if not self.armed:
                    self._arm()
                state = self._pending()
                if name in state['touched']:
                    return False
                path = executable(name)
                if digest(path) != self.plan[name]['old'] or not running_pid(name):
                    raise LegacyRuntimeError('Legacy runtime changed since preflight: ' + name)
                # Persist intent before rename, so even SIGKILL leaves enough information.
                state['touched'].append(name)
                save(self.folder, state)
                replace(path, self.folder / (name + '.new'), self.plan[name]['new'])
                restart(name)
            return True
        except BaseException:
            self.rollback()
            raise

    def commit(self, confirm=None):
        if not self.armed:
            if confirm is not None:
                confirm()
            return
        with locked(self.folder):
            state = self._pending()
            if set(state['touched']) != set(self.plan):
                raise LegacyRuntimeError('Cannot commit a partial runtime upgrade')
            # Keep the timer out of the final publisher handshake. An exception
            # leaves the on-disk state armed for either immediate or timed undo.
            if confirm is not None:
                confirm()
            state['status'] = 'committed'
            save(self.folder, state)
            self._cancel()

    def rollback(self):
        if not self.armed:
            return
        with locked(self.folder):
            state = load(self.folder)
            if state['status'] != 'armed':
                self.armed = self.prepared = False
                return
            restore(self.folder, state)
            self._cancel()


if __name__ == '__main__':
    if sys.argv[1:] != ['--rollback'] or os.geteuid() != 0:
        raise SystemExit('For use by the legacy upgrade timer only')
    directory = Path(__file__).resolve().parent
    private_directory(directory)
    with locked(directory):
        restore(directory, load(directory))
