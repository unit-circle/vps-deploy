"""Optional host tuning for an installed systemd VPS. Caller holds the migration lock."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path('/')
BUFFERS = ('net.core.rmem_max', 'net.core.wmem_max')
CONTROL = 'net.ipv4.tcp_congestion_control'
HY2 = 'hysteria-server.service'
RESTART = f'/etc/systemd/system/{HY2}.d/85-vps-restart.conf'
LOGS = '/etc/rsyslog.d/35-vps-node-logs.conf'


class HostError(ValueError):
    """Non-sensitive diagnostic for the upgrade operator."""


def path(name):
    return ROOT / name.lstrip('/')


def target(name):
    p = path(name)
    if any(q.is_symlink() for q in (p, *p.parents)):
        raise HostError(f'Refusing symlink in {name}')
    return p


def run(*args):
    result = subprocess.run(args, text=True, errors='replace', capture_output=True, timeout=30)
    if result.returncode:
        raise HostError(f'{args[0]} {args[1]} failed ({result.returncode})')
    return result.stdout.strip()


def active(unit):
    return subprocess.run(['systemctl', 'is-active', '--quiet', unit],
                          capture_output=True, timeout=10).returncode == 0


def persisted():
    """Respect sysctl.d basename masking and lexical precedence, including Ubuntu's symlink."""
    sources = {}
    for directory in ('etc', 'run', 'usr/local/lib', 'usr/lib', 'lib'):
        for p in path(directory + '/sysctl.d').glob('*.conf'):
            sources.setdefault(p.name, p)
    main = path('/etc/sysctl.conf')
    if main.is_file() and not any(p.resolve() == main.resolve() for p in sources.values()):
        sources.setdefault('99-sysctl.conf', main)
    values = {}
    for name, source in sorted(sources.items()):
        if not source.is_file():
            continue
        for line in source.read_text(errors='replace').splitlines():
            key, sep, value = line.partition('=')
            key = key.strip().lstrip('-').replace('/', '.')
            if sep and key in (*BUFFERS, CONTROL):
                values[key] = (name, re.split('[#;]', value)[0].strip())
    return values


def network(files):
    saved = persisted()
    runtime = {}
    keys = list(BUFFERS)
    try:
        available = run('sysctl', '-n', 'net.ipv4.tcp_available_congestion_control').split()
    except ValueError:
        available = []
    if 'bbr' in available:
        keys.append(CONTROL)
    for key in keys:
        current = run('sysctl', '-n', key)
        source, prior = saved.get(key, ('', ''))
        desired = 'bbr' if key == CONTROL else str(max(16 << 20, int(current), int(prior or 0)))
        adequate = prior == 'bbr' if key == CONTROL else int(prior or 0) >= 16 << 20
        if not adequate:
            name = '99-zz-vps-legacy-' + key.split('.')[-1] + '.conf'
            dest = '/etc/sysctl.d/' + name
            if target(dest).exists() or source >= name:
                raise HostError(f'Cannot safely persist {key}. Review the existing sysctl configuration.')
            files[dest] = f'{key}={desired}\n'
        if current != desired:
            runtime[key] = (current, desired)
    return runtime


def local_rules():
    """Require standard local file rules. Skip custom configs, forwarding and nested includes."""
    main = path('/etc/rsyslog.conf')
    if not main.is_file():
        return False
    pid = run('systemctl', 'show', 'rsyslog', '-p', 'MainPID', '--value')
    cmd = path(f'/proc/{pid}/cmdline')
    if not pid.isdecimal() or not cmd.is_file() or b'\0-f' in cmd.read_bytes():
        return False
    configs = [main, *path('/etc/rsyslog.d').glob('*.conf')]
    if any(not p.is_file() or p.is_symlink() for p in configs):
        return False
    lines = [line.strip() for p in configs for line in p.read_text(errors='replace').splitlines()
             if line.strip() and not line.lstrip().startswith('#')]
    includes = [line for line in lines if re.search(r'include(config)?\b', line, re.I)]
    if len(includes) != 1 or not re.fullmatch(
            r'\$IncludeConfig\s+/etc/rsyslog\.d/\*\.conf|'
            r'include\(file="/etc/rsyslog\.d/\*\.conf"(?:\s+mode="optional")?\)', includes[0], re.I):
        return False
    rules = '\n'.join(lines)
    return ('/var/log/syslog' in rules and
            not re.search(r'[@|]|action\s*\(|\bom(?!file\b|usrmsg\b)\w+|xray|hysteria', rules, re.I))


def duplicate_programs():
    """Compare a bounded local syslog sample with recent journal records. Never print log data."""
    log = path('/var/log/syslog')
    if not log.is_file() or log.is_symlink() or not active('rsyslog') or not active('systemd-journald'):
        return []
    if not local_rules():
        return []
    config = run('systemd-analyze', 'cat-config', 'systemd/journald.conf')
    storage = re.findall(r'(?m)^[ \t]*Storage[ \t]*=[ \t]*(.*)$', config)
    if storage and storage[-1].strip() not in ('auto', 'persistent', 'volatile'):
        return []
    with log.open('rb') as f:
        f.seek(max(0, os.fstat(f.fileno()).st_size - 262144))
        text = f.read(262144).decode(errors='replace')
    sample = set(re.findall(r'(?m)\s(xray|hysteria)\[(\d+)\]: (.+)$', text))
    duplicates = []
    for unit, program in (('xray.service', 'xray'), (HY2, 'hysteria')):
        records = run('journalctl', '--no-pager', '-u', unit, '-n', '100', '--since=-24h',
                      '-o', 'json', '--output-fields=SYSLOG_IDENTIFIER,_PID,MESSAGE,_SYSTEMD_UNIT')
        for line in records.splitlines():
            if not line.startswith('{'):
                continue
            entry = json.loads(line)
            msg = entry.get('MESSAGE')
            if isinstance(msg, list):
                # journald may render a non-printable message as a JSON byte array.
                if not all(type(n) is int and 0 <= n <= 255 for n in msg):
                    continue
                try:
                    msg = bytes(msg).decode('utf-8')
                except UnicodeDecodeError:
                    continue
            if (entry.get('_SYSTEMD_UNIT') == unit and entry.get('SYSLOG_IDENTIFIER') == program
                    and isinstance(msg, str) and (program, entry.get('_PID'), msg) in sample):
                duplicates.append(program)
                break
    return duplicates


def changes():
    files = {}
    runtime = network(files)
    if not target(RESTART).exists():
        info = run('systemctl', 'show', HY2, '-p', 'LoadState', '-p', 'Restart').splitlines()
        if 'LoadState=loaded' in info and 'Restart=no' in info:
            files[RESTART] = '[Service]\nRestart=on-failure\nRestartSec=3s\n'
    if not target(LOGS).exists():
        programs = duplicate_programs()
        if programs:
            match = ' or '.join(f'$programname == "{p}"' for p in programs)
            files[LOGS] = ('if ($inputname == "imuxsock" or $inputname == "imjournal") and '
                           f'({match}) then stop\n')
    return files, runtime


def plan() -> list[str]:
    files, runtime = changes()
    return ([f'Create {name}' for name in files] +
            [f'{key} {old} -> {new}' for key, (old, new) in runtime.items()])


class Tuning:
    def __init__(self, backup: Path):
        self.backup = backup
        self.created = {}
        self.written = {}
        self.reload = False
        self.restart_logs = False

    def publish(self, name, content):
        p = target(name)
        p.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(content.encode())
                f.flush()
                os.fsync(fd)
            os.chmod(tmp, 0o644)
            meta = os.stat(tmp)
            os.link(tmp, p)
            self.created[name] = (meta, content.encode())
        finally:
            os.unlink(tmp)

    def apply(self):
        files, runtime = changes()
        if not files and not runtime:
            return
        with (self.backup / 'legacy-host.json').open('x', encoding='utf-8') as f:
            json.dump({'create': files, 'runtime': runtime}, f, indent=2)
        try:
            for name, content in files.items():
                self.publish(name, content)
            if LOGS in files:
                run('rsyslogd', '-N1')
            for key, (old, new) in runtime.items():
                if run('sysctl', '-n', key) != old:
                    raise HostError(f'{key} changed during migration')
                self.written[key] = (old, new)
                run('sysctl', '-w', key + '=' + new)
                if run('sysctl', '-n', key) != new:
                    raise HostError(f'Could not apply {key}')
            if RESTART in files:
                self.reload = True
                run('systemctl', 'daemon-reload')
                info = run('systemctl', 'show', HY2, '-p', 'Restart', '-p', 'RestartUSec').splitlines()
                if 'Restart=on-failure' not in info or 'RestartUSec=3s' not in info:
                    raise HostError('Hysteria restart policy conflicts with another override')
            if LOGS in files:
                self.restart_logs = True
                run('systemctl', 'restart', 'rsyslog')
                if not active('rsyslog'):
                    raise HostError('rsyslog did not restart')
        except BaseException:
            self.rollback()
            raise

    def rollback(self):
        errors = []
        for key, (old, new) in list(self.written.items()):
            try:
                current = run('sysctl', '-n', key)
                if current == new:
                    run('sysctl', '-w', key + '=' + old)
                    if run('sysctl', '-n', key) != old:
                        raise HostError('Could not restore the previous value')
                elif current != old:
                    raise HostError('Changed externally')
                del self.written[key]
            except (ValueError, OSError, subprocess.SubprocessError):
                errors.append(key)
        for name, (meta, data) in list(self.created.items()):
            try:
                p = target(name)
                if p.exists():
                    if not os.path.samestat(meta, p.stat()) or p.read_bytes() != data:
                        raise HostError('Changed externally')
                    p.unlink()
                del self.created[name]
            except (ValueError, OSError):
                errors.append(name)
        for flag, args in (('reload', ('daemon-reload',)), ('restart_logs', ('restart', 'rsyslog'))):
            if getattr(self, flag):
                try:
                    run('systemctl', *args)
                    setattr(self, flag, False)
                except (ValueError, OSError, subprocess.SubprocessError):
                    errors.append(args[-1])
        if errors:
            raise HostError('Host tuning rollback incomplete. Review ' + ', '.join(errors))
