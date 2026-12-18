"""No real host commands or paths are used by these migration tests."""
from contextlib import ExitStack
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('host', Path(__file__).parents[1] / 'scripts/legacy_host.py')
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class LegacyHostTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.enter_context(patch.object(host, 'ROOT', root))
        stack.enter_context(patch.object(host.subprocess, 'run', side_effect=AssertionError('unexpected process')))
        self.run = stack.enter_context(patch.object(host, 'run', side_effect=self.command))
        self.active = stack.enter_context(patch.object(host, 'active', return_value=True))
        self.tuning = host.Tuning(root)
        self.sysctl = {host.BUFFERS[0]: '212992', host.BUFFERS[1]: '33554432', host.CONTROL: 'cubic',
                       'net.ipv4.tcp_available_congestion_control': 'cubic reno bbr'}
        self.initial = self.sysctl.copy()
        self.journal = '[Journal]\nStorage=auto'
        self.policy = 'no'
        self.failing = ()
        self.write('/etc/rsyslog.conf', '$IncludeConfig /etc/rsyslog.d/*.conf\n')
        self.write('/etc/rsyslog.d/50-default.conf', '*.*;auth,authpriv.none -/var/log/syslog\n')
        self.write('/proc/12/cmdline', 'rsyslogd\0-n\0')
        self.write('/var/log/syslog', 'time host xray[25]: first\ntime host hysteria[31]: second\n')

    @staticmethod
    def write(name, data):
        p = host.path(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode())

    def command(self, *args):
        if args == self.failing:
            self.failing = ()
            raise ValueError('simulated failure')
        if args[:2] == ('sysctl', '-n'):
            return self.sysctl[args[2]]
        if args[:2] == ('sysctl', '-w'):
            key, value = args[2].split('=')
            self.sysctl[key] = value
        elif args[0] == 'journalctl':
            unit = args[3]
            program, pid, msg = ('xray', '25', 'first') if unit == 'xray.service' else ('hysteria', '31', 'second')
            return json.dumps(dict(SYSLOG_IDENTIFIER=program, _PID=pid, MESSAGE=msg, _SYSTEMD_UNIT=unit))
        elif args[0] == 'systemd-analyze':
            return self.journal
        elif args[:2] == ('systemctl', 'show'):
            if args[2] == 'rsyslog':
                return '12'
            return f'LoadState=loaded\nRestart={self.policy}\nRestartUSec=3s'
        elif args == ('systemctl', 'daemon-reload'):
            self.policy = 'on-failure' if host.path(host.RESTART).exists() else 'no'
        elif args not in (('rsyslogd', '-N1'), ('systemctl', 'restart', 'rsyslog')):
            raise AssertionError(args)
        return ''

    def test_preview_apply_repeat_and_external_rollback(self):
        plan = host.plan()
        self.assertTrue(any(host.RESTART in item for item in plan))
        self.assertEqual(self.sysctl, self.initial)
        self.assertFalse(host.path(host.LOGS).exists())
        self.assertFalse(host.path('legacy-host.json').exists())
        self.tuning.apply()
        self.assertEqual(self.sysctl[host.BUFFERS[0]], '16777216')
        self.assertEqual(self.sysctl[host.BUFFERS[1]], '33554432')
        self.assertEqual(self.sysctl[host.CONTROL], 'bbr')
        self.assertEqual(self.policy, 'on-failure')
        self.assertIn('RestartSec=3s', host.path(host.RESTART).read_text())
        rules = host.path(host.LOGS).read_text()
        for item in ('xray', 'hysteria', 'imuxsock', 'imjournal'):
            self.assertIn(f'"{item}"', rules)
        self.run.assert_any_call('rsyslogd', '-N1')
        self.run.assert_any_call('systemctl', 'restart', 'rsyslog')
        self.assertEqual(host.plan(), [])
        self.run.reset_mock()
        self.tuning.apply()
        self.assertFalse(any(call.args[1] in ('-w', 'restart', 'daemon-reload') for call in self.run.call_args_list))
        self.tuning.rollback()
        self.assertEqual(self.sysctl, self.initial)
        self.assertEqual(self.policy, 'no')
        self.assertFalse(host.path(host.LOGS).exists())
        self.assertEqual(plan, host.plan())
        self.tuning.rollback()

    def test_existing_sysctl_files_and_higher_limits(self):
        self.write('/etc/sysctl.conf', 'net.core.default_qdisc = fq\nnet.ipv4.tcp_congestion_control=bbr\n')
        self.write('/usr/lib/sysctl.d/30-legacy.conf', 'net.core.rmem_max=1024\n')
        text = 'net/core/rmem_max = 67108864\n-net.core.wmem_max = 33554432 # keep\n'
        self.write('/etc/sysctl.d/30-legacy.conf', text)
        self.tuning.apply()
        self.assertEqual(self.sysctl[host.BUFFERS[0]], '67108864')
        self.assertEqual(self.sysctl[host.CONTROL], 'bbr')
        self.assertEqual([p.name for p in host.path('etc/sysctl.d').iterdir()], ['30-legacy.conf'])
        self.assertEqual(host.path('/etc/sysctl.d/30-legacy.conf').read_text(), text)
        self.assertIn('default_qdisc = fq', host.path('/etc/sysctl.conf').read_text())

    def test_preserve_custom_restart_and_unavailable_bbr(self):
        self.policy = 'always'
        self.sysctl['net.ipv4.tcp_available_congestion_control'] = 'reno cubic'
        self.tuning.apply()
        self.assertFalse(host.path(host.RESTART).exists())
        self.assertEqual(self.sysctl[host.CONTROL], 'cubic')
        self.assertFalse(any('congestion_control' in p.name for p in host.path('etc/sysctl.d').iterdir()))

    def test_preserve_sufficient_saved_limit_and_higher_live_value(self):
        self.write('/etc/sysctl.d/90-old.conf', 'net.core.wmem_max=16777216\n')
        self.failing = ('sysctl', '-n', 'net.ipv4.tcp_available_congestion_control')
        self.tuning.apply()
        self.assertEqual(self.sysctl[host.CONTROL], 'cubic')
        self.assertEqual(self.sysctl[host.BUFFERS[1]], '33554432')
        self.assertFalse(list(host.path('/etc/sysctl.d').glob('*wmem_max.conf')))

    def test_filter_only_confirmed_duplicate_records(self):
        self.write('/var/log/syslog', 'time host xray[26]: first\ntime host hysteria[31]: second\n')
        self.assertEqual(host.duplicate_programs(), ['hysteria'])
        self.write('/var/log/syslog', 'time host xray[25]: other\n')
        self.assertFalse(host.duplicate_programs())

    def test_byte_array_journal_entries_still_require_an_exact_match(self):
        def records(*args):
            if args[0] != 'journalctl':
                return self.command(*args)
            return '\n'.join(json.dumps(dict(SYSLOG_IDENTIFIER='hysteria', _PID='31',
                MESSAGE=message, _SYSTEMD_UNIT=args[3])) for message in self.messages)

        self.run.side_effect = records
        self.messages = [[-1], [255], ['bad'], list(b'other')]
        self.assertFalse(host.duplicate_programs())
        self.messages.append(list(b'second'))
        self.assertEqual(host.duplicate_programs(), ['hysteria'])

    def test_skip_inactive_journal_or_custom_routing(self):
        self.journal = 'Storage=none'
        self.assertFalse(host.duplicate_programs())
        self.journal = ''
        self.active.return_value = False
        self.assertFalse(host.duplicate_programs())
        self.active.return_value = True
        for rule in ('*.* @@logs.example', 'action(type="omfwd")', '$IncludeConfig /opt/logs/*',
                     'include(file="/etc/other.conf")', 'module(load="omrelp")', 'if $programname == "xray" then stop'):
            self.write('/etc/rsyslog.d/60-forward.conf', rule)
            self.assertFalse(host.duplicate_programs(), rule)
        self.write('/etc/rsyslog.d/60-forward.conf', '# no forwarding')
        self.write('/proc/12/cmdline', 'rsyslogd\0-f\0/opt/custom\0')
        self.assertFalse(host.duplicate_programs())

    def test_rollback_on_failure_at_each_stage(self):
        for args in [('rsyslogd', '-N1'), ('sysctl', '-w', host.CONTROL + '=bbr'),
                     ('systemctl', 'daemon-reload'), ('systemctl', 'restart', 'rsyslog')]:
            with self.subTest(args=args):
                self.failing = args
                with self.assertRaisesRegex(ValueError, 'simulated failure'):
                    self.tuning.apply()
                self.assertEqual(self.sysctl, self.initial)
                self.assertFalse(host.path(host.LOGS).exists())
                self.assertFalse(host.path(host.RESTART).exists())
                self.assertFalse(list(host.path('/etc/sysctl.d').glob('*.conf')))
                self.assertEqual(self.policy, 'no')
                host.path('legacy-host.json').unlink()

    def test_does_not_erase_user_changes_after_apply(self):
        self.tuning.apply()
        self.write(host.LOGS, '# edited locally')
        self.sysctl[host.BUFFERS[0]] = '33554432'
        with self.assertRaisesRegex(ValueError, 'rollback incomplete'):
            self.tuning.rollback()
        self.assertEqual(host.path(host.LOGS).read_text(), '# edited locally')
        self.assertEqual(self.sysctl[host.BUFFERS[0]], '33554432')
        self.assertEqual(self.sysctl[host.CONTROL], 'cubic')

    def test_reserved_paths_never_overwrite_user_files(self):
        self.write(host.RESTART, '# user')
        self.write(host.LOGS, '# local')
        self.tuning.apply()
        self.tuning.rollback()
        self.assertEqual(host.path(host.RESTART).read_text(), '# user')
        self.assertEqual(host.path(host.LOGS).read_text(), '# local')

    @unittest.skipUnless(os.name == 'posix', 'POSIX symlink fixture')
    def test_symlink_parent_rejected(self):
        host.path('/etc/sysctl.d').symlink_to(host.path('/etc/rsyslog.d'))
        with self.assertRaisesRegex(ValueError, 'symlink'):
            self.tuning.apply()
        self.assertEqual(self.sysctl, self.initial)


if __name__ == '__main__':
    unittest.main()
