"""No root, live systemd, external network or real certificates needed."""
import argparse
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

spec = importlib.util.spec_from_file_location('stability', Path(__file__).parents[1] / 'scripts/vps-stability.py')
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


class StabilityTests(unittest.TestCase):
    def test_resolver_keeps_order_and_other_options(self):
        text = ('search example.org\nnameserver 192.0.2.1\nnameserver 2001:db8::1\n'
                'options timeout:5 rotate attempts:3 ndots:2\n')
        result = s.resolver(text)
        self.assertTrue(result.startswith(text.split('options')[0].encode()))
        self.assertIn(b'rotate', result)
        self.assertIn(b'ndots:2', result)
        self.assertEqual(result.count(b'timeout:'), 1)
        self.assertEqual(result.count(b'attempts:'), 1)
        self.assertTrue(result.endswith(b'options timeout:1 attempts:2\n'))
        self.assertEqual(result, s.resolver(result.decode()))
        with self.assertRaises(ValueError):
            s.resolver('# nameserver 192.0.2.1\n')

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            existing = Path(d) / 'override.conf'
            existing.write_bytes(b'custom')
            self.assertFalse(s.check_new(existing, b'custom'))
            with self.assertRaises(ValueError):
                s.check_new(existing, b'other')
            self.assertEqual(existing.read_bytes(), b'custom')

    def test_certificate_mismatch_never_restarts(self):
        def openssl(*args):
            return 'public A' if '-pubkey' in args else 'public B'
        with patch.object(s, 'properties', return_value={'User':'vps-hy', 'ActiveState':'active'}), \
                patch.object(s, 'run', side_effect=openssl) as run:
            with self.assertRaisesRegex(ValueError, 'differ'):
                s.check_cert('192.0.2.2')
            self.assertFalse(any('restart' in x.args for x in run.call_args_list))

    def test_certificate_ok(self):
        with patch.object(s, 'properties', return_value={'User':'root', 'ActiveState':'active'}), \
                patch.object(s, 'run', return_value='matching public key') as run:
            s.check_cert('192.0.2.2')
            self.assertIn('-verify_ip', run.call_args_list[2].args)
            self.assertNotIn('restart', str(run.call_args_list))

    def test_health_timing_and_failure(self):
        self.assertEqual(s.host_name('www.example.org'), 'www.example.org')
        for bad in ('x/sample', 'site%u', 'a b', 'a\nExecStart=wrong'):
            with self.assertRaises(argparse.ArgumentTypeError):
                s.host_name(bad)
        with patch.object(s.subprocess, 'run', return_value=Mock(
                returncode=0, stdout='204 0.010 0.020 0.030 0.050')):
            self.assertEqual(s.probe('https://example.org/')['ms'], [10,20,30,50])
        with patch.object(s.subprocess, 'run', return_value=Mock(
                returncode=28, stdout='000 0 0 0 4')):
            self.assertFalse(s.probe('https://example.org/')['ok'])

    @unittest.skipUnless(os.name == 'posix', 'POSIX modes')
    def test_failed_restart_removes_only_new_dropin(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            conf = root / 'resolv.conf'
            conf.write_text('nameserver 192.0.2.1\n')
            target = root / 'private' / 'resolv.conf'
            drop = root / 'xray.service.d' / '95-vps-dns.conf'
            def command(*args):
                if args[0] == 'systemd-run':
                    return target.read_text().strip()
                if args[:2] == ('systemctl','restart') and drop.exists():
                    raise ValueError('restart failure')
                return ''
            with patch.multiple(s, DNS=conf, PRIVATE=target, SYSTEM=root), \
                    patch.object(s, 'properties', return_value={'MainPID':'123'}), \
                    patch.object(s, 'listening', return_value=True), \
                    patch.object(s, 'Path', side_effect=lambda name: conf if str(name).startswith('/proc/') else Path(name)), \
                    patch.object(s, 'run', side_effect=command) as run:
                s.dns('xray', False)
                self.assertFalse(target.exists())
                with self.assertRaisesRegex(ValueError, 'restart failure'):
                    s.dns('xray', True)
                self.assertFalse(drop.exists())
                self.assertEqual(conf.read_text(), 'nameserver 192.0.2.1\n')
                self.assertEqual([x.args for x in run.call_args_list if 'restart' in x.args],
                                 [('systemctl','restart','xray')]*2)


if __name__ == '__main__':
    unittest.main()
