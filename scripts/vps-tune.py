#!/usr/bin/env python3
"""Preview or apply the low-memory profile for a dedicated systemd VPS."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path('/')
MIB = 1024 * 1024
SWAP_SIZE = 512 * MIB
SWAP_FILE = '/vpsdeploy.swapfile'
SYSTEM = '/etc/systemd/system'
SWAP_UNIT = 'vpsdeploy.swapfile.swap'
SWAP_CONFIG = f'{SYSTEM}/{SWAP_UNIT}'
JOURNAL = '/etc/systemd/journald.conf.d/85-vps-limits.conf'
RSYSLOG = '/etc/rsyslog.d/35-vps-node-logs.conf'
LIMITS = {'xray': 90, 'hysteria-server': 90, 'vps-sub-https': 56}
JOURNAL_LIMITS = {
    'SystemMaxUse': '96M', 'RuntimeMaxUse': '24M', 'SystemMaxFileSize': '12M',
    'SystemKeepFree': '512M', 'MaxRetentionSec': '14day',
}


def path(name):
    return ROOT / name.lstrip('/')


def run(*args):
    result = subprocess.run(args, timeout=60, capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f'{args[0]} {args[1]} failed ({result.returncode})')
    return result.stdout.strip()


def active(unit):
    return subprocess.run(['systemctl', 'is-active', '--quiet', unit],
                          capture_output=True, timeout=10).returncode == 0


def regular(name):
    target = path(name)
    for item in (target, *target.parents):
        if item == ROOT:
            break
        if item.is_symlink():
            raise ValueError(f'Refusing symlink in {name}')
    return target


def swap_skip_reason():
    if path('/proc/swaps').read_text().splitlines()[1:]:
        return 'swap already active'
    for line in path('/etc/fstab').read_text().splitlines():
        fields = line.split('#', 1)[0].split()
        if len(fields) >= 3 and fields[2] == 'swap':
            return 'existing swap entry in fstab'
    if regular(SWAP_FILE).exists() or regular(SWAP_CONFIG).exists():
        return 'reserved swap path already exists'
    if run('systemctl', 'list-unit-files', '--type=swap', '--no-legend', '--no-pager'):
        return 'existing swap unit'
    if run('findmnt', '-n', '-o', 'FSTYPE', '--target', '/') not in ('ext4', 'xfs'):
        return 'requires ext4 or XFS on /'
    if shutil.disk_usage(ROOT).free < SWAP_SIZE + 1024 * MIB:
        return 'would leave less than 1 GiB free'
    return None


def plan():
    meminfo = path('/proc/meminfo').read_text()
    total = re.search(r'(?m)^MemTotal:\s+(\d+)\s+kB$', meminfo)
    if not total or int(total[1]) <= 0:
        raise ValueError('Cannot determine physical memory')
    if int(total[1]) > 1024 * 1024:
        print('Over 1 GiB of RAM. Skipping low-memory profile.')
        return {}
    virt = subprocess.run(['systemd-detect-virt', '--container'], capture_output=True,
                          text=True, timeout=10)
    if virt.returncode != 1 or virt.stdout.strip() != 'none':
        print('Container or unknown virtualization. Skipping host tuning.')
        return {}

    files = {}
    for unit, limit in LIMITS.items():
        name = f'{SYSTEM}/{unit}.service.d/85-vps-memory.conf'
        if regular(name).exists():
            continue
        if path(f'{SYSTEM}/{unit}.service').exists():
            environment = run('systemctl', 'show', unit, '-p', 'Environment', '--value')
            if 'GOMEMLIMIT=' in environment:
                continue
        files[name] = f'[Service]\nEnvironment=GOMEMLIMIT={limit}MiB\n'
    config = run('systemd-analyze', 'cat-config', 'systemd/journald.conf')
    settings = dict(re.findall(r'(?m)^[ \t]*(\w+)[ \t]*=[ \t]*(.*)$', config))
    limits = [f'{key}={value}\n' for key, value in JOURNAL_LIMITS.items() if key not in settings]
    if limits and not regular(JOURNAL).exists():
        files[JOURNAL] = '[Journal]\n' + ''.join(limits)
    # Only suppress local duplicates when journald is retaining these records.
    if (not regular(RSYSLOG).exists() and active('rsyslog') and active('systemd-journald')
            and settings.get('Storage', 'auto').strip() in ('auto', 'persistent', 'volatile')):
        files[RSYSLOG] = (
            '# Local node records are already kept by the capped system journal.\n'
            'if ($inputname == "imuxsock" or $inputname == "imjournal") and '
            '($programname == "xray" or $programname == "hysteria") then stop\n'
        )
    reason = swap_skip_reason()
    if reason:
        print('Skipping swap:', reason)
    else:
        files[SWAP_CONFIG] = (
            '[Unit]\nDescription=VPS Deploy 512 MiB swap\n\n'
            f'[Swap]\nWhat={SWAP_FILE}\n\n[Install]\nWantedBy=swap.target\n'
        )
    return files


def publish(name, content=None):
    """Only expose complete new files. Never replace an existing path."""
    target = regular(name)
    target.parent.mkdir(mode=0o755, exist_ok=True)
    fd, staging = tempfile.mkstemp(prefix='.vps-tune-', dir=target.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            if name == SWAP_FILE:
                # Write every page to avoid holes or unwritten extents on XFS.
                block = bytes(MIB)
                for _ in range(SWAP_SIZE // MIB):
                    stream.write(block)
            else:
                stream.write(content.encode())
                os.chmod(staging, 0o644)
            stream.flush()
            os.fsync(stream.fileno())
        metadata = os.stat(staging)
        os.link(staging, target)
        return metadata
    finally:
        os.unlink(staging)


def apply(files):
    if not files:
        return
    created = {}
    restarted = []
    activating_swap = False
    try:
        for name, content in files.items():
            created[name] = publish(name, content)
        if RSYSLOG in files:
            run('rsyslogd', '-N1')
        if SWAP_CONFIG in files:
            created[SWAP_FILE] = publish(SWAP_FILE)
            run('mkswap', SWAP_FILE)
        run('systemctl', 'daemon-reload')
        units = {JOURNAL: 'systemd-journald', RSYSLOG: 'rsyslog'}
        units.update({f'{SYSTEM}/{unit}.service.d/85-vps-memory.conf': unit for unit in LIMITS})
        for name, unit in units.items():
            if name in files and active(unit):
                restarted.append(unit)
                run('systemctl', 'restart', unit)
                if not active(unit):
                    raise ValueError(f'{unit} did not restart')
        if SWAP_FILE in created:
            activating_swap = True
            run('systemctl', 'enable', '--now', SWAP_UNIT)
            if not active(SWAP_UNIT):
                raise ValueError('Swap activation failed')
    except BaseException:
        if activating_swap:
            subprocess.run(['systemctl', 'disable', '--now', SWAP_UNIT],
                           capture_output=True, timeout=60)
            if any(row.split()[0] == SWAP_FILE for row in path('/proc/swaps').read_text().splitlines()[1:]):
                print('Swap still active. Retaining swap file and unit for inspection.', file=sys.stderr)
                del created[SWAP_FILE], created[SWAP_CONFIG]
        for name in reversed(created):
            dest = regular(name)
            if not dest.exists() or not os.path.samestat(dest.stat(), created[name]):
                continue
            if name == SWAP_FILE or dest.read_bytes() == files[name].encode():
                dest.unlink()
        run('systemctl', 'daemon-reload')
        for unit in restarted:
            run('systemctl', 'restart', unit)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if os.geteuid() != 0 or not path('/run/systemd/system').is_dir():
        raise ValueError('Run as root on a systemd host')
    import fcntl
    with path('/run/lock/vps-tune.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        files = plan()
        for name in files:
            print('Create', name)
        if SWAP_CONFIG in files:
            print('Allocate 512 MiB at', SWAP_FILE)
        if args.apply:
            apply(files)
        elif files:
            print('Preview only. Use --apply to create these files and restart affected active services.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
