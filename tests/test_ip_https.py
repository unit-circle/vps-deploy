"""Offline IP HTTPS tests. All files, service commands and ACME calls are isolated."""
from contextlib import ExitStack, redirect_stdout
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('ip_https', Path(__file__).parents[1]/'scripts/vps-ip-https.py')
ip_https = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ip_https)
manage = ip_https.manage
IP = '1.1.1.1'


class HTTPSFixtures(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.object(manage, 'ROOT', Path(folder).resolve()))
        self.output = stack.enter_context(redirect_stdout(io.StringIO()))
        self.commands = stack.enter_context(patch.object(manage, 'command',
            return_value='LISTEN 0 32 127.0.0.1:8080 0.0.0.0:*'))
        self.backend = stack.enter_context(patch.object(manage, 'subscription_test'))
        self.probe = stack.enter_context(patch.object(manage, 'https_test'))
        self.running = stack.enter_context(patch.object(manage, 'active', return_value=False))
        self.enabled = stack.enter_context(patch.object(manage, 'enabled', return_value=False))
        self.socket = stack.enter_context(patch.object(ip_https.socket, 'socket'))
        stack.enter_context(patch.object(ip_https.time, 'sleep'))
        stack.enter_context(patch.object(ip_https.os, 'fchown', create=True))
        if os.name != 'posix':
            stack.enter_context(patch.object(ip_https.os, 'fchmod', create=True))
        self.native = '/root/vps-nodes/local-nodes.json'
        self.settings = {'listen':'127.0.0.1', 'token':'fixture-token'}
        self.put(self.native, manage.encode({'proxies':[{'server':IP}]}))
        self.put(manage.SETTINGS, manage.encode(self.settings))
        self.put(ip_https.CADDY, b'fake binary')
        self.put(ip_https.LINK, b'')

    def put(self, name, data):
        path = manage.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_rejects_private_multicast_and_mixed_native_addresses(self):
        for values in ([], ['192.168.0.1'], ['224.1.1.1'], [IP,'8.8.8.8']):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.put(self.native, manage.encode({'proxies':[{'server':ip} for ip in values]}))
                ip_https.native_ip()

    def test_does_not_adopt_public_http_custom_domain_or_existing_files(self):
        with patch.object(ip_https, 'certificate') as obtain:
            for changes in ({'listen':'0.0.0.0'}, {'https_domain':'existing.example.org'}):
                self.put(manage.SETTINGS, manage.encode(dict(self.settings, **changes)))
                with self.assertRaises(ValueError):
                    ip_https.configure()
            self.put(manage.SETTINGS, manage.encode(self.settings))
            old = self.put(ip_https.TLS + '/Caddyfile', b'unrelated')
            with self.assertRaises(ValueError):
                ip_https.configure()
            self.assertEqual(old.read_bytes(), b'unrelated')
            obtain.assert_not_called()
        self.commands.assert_not_called()

    def test_rejects_wildcard_socket_even_when_settings_say_loopback(self):
        self.commands.return_value = 'LISTEN 0 32 0.0.0.0:8080 0.0.0.0:*'
        with patch.object(ip_https, 'certificate') as obtain:
            with self.assertRaisesRegex(ValueError, 'private subscription'):
                ip_https.configure()
        obtain.assert_not_called()

    def test_authenticated_download_checks_digest_before_first_write(self):
        with patch.object(ip_https, 'ACME_SHA256', hashlib.sha256(b'expected').hexdigest()), \
             patch.object(ip_https.urllib.request, 'urlopen') as fetch:
            response = fetch.return_value.__enter__.return_value
            response.url = ip_https.ACME_URL
            response.read.return_value = b'wrong'
            with self.assertRaisesRegex(ValueError, 'checksum'):
                ip_https.download_acme()
            response.read.return_value = b'expected'
            self.assertEqual(ip_https.download_acme(), b'expected')
            response.url = 'http://example.org/untrusted'
            with self.assertRaisesRegex(ValueError, 'checksum'):
                ip_https.download_acme()

    def test_acme_issue_and_skipped_renewal_validate_export_and_key(self):
        key = self.put(ip_https.ACME_HOME + '/privkey.pem', b'key')
        chain = self.put(ip_https.ACME_HOME + '/chain.pem', b'chain')
        with patch.object(ip_https, 'install_acme', return_value='acme.sh'), \
             patch.object(ip_https.subprocess, 'run') as run, \
             patch.object(ssl, 'SSLContext') as tls:
            for renew in (False, True):
                run.return_value.returncode = 2 if renew else 0
                self.assertEqual(ip_https.certificate(IP, renew), (b'chain', b'key'))
                args = run.call_args.args[0]
                self.assertIn('--renew' if renew else '--issue', args)
                if not renew:
                    self.assertIn('shortlived', args)
                    self.assertIn('--standalone', args)
                tls.return_value.load_cert_chain.assert_called_with(chain, key, password='')
                self.assertTrue(any('-verify_ip' in c.args[0] for c in self.commands.call_args_list))
                self.assertTrue(any('--install-cert' in c.args[0] for c in self.commands.call_args_list))
            run.return_value.returncode = 1
            with self.assertRaisesRegex(ValueError, 'TCP 80'):
                ip_https.certificate(IP, False)

    def test_link_only_committed_after_live_verification(self):
        def verify(ip):
            self.assertEqual(ip, IP)
            self.assertEqual(manage.path(ip_https.LINK).read_bytes(), b'')
            self.assertNotIn('https_domain', manage.load(manage.SETTINGS))

        self.probe.side_effect = verify
        with patch.object(ip_https, 'certificate', return_value=(b'chain', b'key')):
            ip_https.configure()
        self.backend.assert_called_once()
        self.probe.assert_called_once()
        self.assertEqual(manage.path(ip_https.LINK).read_text(), f'https://{IP}:8443/fixture-token/clash.yaml\n')
        self.assertEqual(manage.load(manage.SETTINGS)['https_domain'], IP)
        config = manage.path(ip_https.TLS + '/Caddyfile').read_text()
        self.assertIn('default_sni ' + IP, config)
        self.assertIn('127.0.0.1:8080', config)
        self.assertNotIn('fixture-token', config + self.output.getvalue())
        self.assertIn('--renew', manage.path(ip_https.UNITS + ip_https.RENEW).read_text())
        self.assertIn('OnCalendar=', manage.path(ip_https.UNITS + ip_https.TIMER).read_text())
        restarted = [c.args[0][-1] for c in self.commands.call_args_list if 'restart' in c.args[0]]
        self.assertEqual(restarted, [ip_https.FRONT])

    def test_invalid_initial_certificate_cannot_publish_a_link(self):
        with patch.object(ip_https, 'certificate', side_effect=ssl.SSLError('bad key')):
            with self.assertRaises(ssl.SSLError):
                ip_https.configure()
        self.assertEqual(manage.load(manage.SETTINGS), self.settings)
        self.assertEqual(manage.path(ip_https.LINK).read_bytes(), b'')
        self.assertFalse(manage.path(ip_https.TLS + '/Caddyfile').exists())

    def test_failed_renewal_restores_serving_certificate_and_link(self):
        ip_https.activate(IP, self.settings, b'old chain', b'old key')
        old_link = manage.path(ip_https.LINK).read_bytes()
        self.running.return_value = self.enabled.return_value = True
        self.probe.side_effect = OSError('service not ready')
        with patch.object(ip_https, 'certificate', return_value=(b'new chain', b'new key')):
            with self.assertRaisesRegex(ValueError, 'verification'):
                ip_https.configure(renew=True)
        self.assertEqual(manage.path(ip_https.TLS + '/chain.pem').read_bytes(), b'old chain')
        self.assertEqual(manage.path(ip_https.TLS + '/privkey.pem').read_bytes(), b'old key')
        self.assertEqual(manage.path(ip_https.LINK).read_bytes(), old_link)
        self.assertEqual(self.commands.call_args.args[0], ['systemctl', 'restart', ip_https.FRONT])

    def test_unchanged_renewal_does_not_restart(self):
        # The runner need not be root. Replay the desired ownership metadata
        # while checking the real data written into the isolated fixture tree.
        original = manage.atomic
        files = {}

        def remember(name, data, mode, owner):
            original(name, data, mode, owner)
            files[name] = (manage.path(name).read_bytes(), mode, owner)

        with patch.object(manage, 'atomic', side_effect=remember):
            ip_https.activate(IP, self.settings, b'stable', b'key')
        self.commands.reset_mock()
        self.running.return_value = self.enabled.return_value = True
        with patch.object(ip_https, 'snapshot', side_effect=files.get), \
             patch.object(ip_https, 'certificate', return_value=(b'stable', b'key')):
            ip_https.configure(renew=True)
        self.commands.assert_called_once_with(['ss', '-H', '-lnt', 'sport = :8080'])

    def test_first_activation_rollback_includes_partially_published_settings(self):
        original = manage.atomic

        def fail_link(name, data, mode, owner):
            if name == ip_https.LINK:
                raise OSError('disk full')
            original(name, data, mode, owner)

        with patch.object(manage, 'atomic', side_effect=fail_link), self.assertRaises(OSError):
            ip_https.activate(IP, self.settings, b'chain', b'key')
        self.assertEqual(manage.load(manage.SETTINGS), self.settings)
        self.assertEqual(manage.path(ip_https.LINK).read_bytes(), b'')
        for name in (ip_https.TLS + '/chain.pem', ip_https.TLS + '/privkey.pem',
                     ip_https.TLS + '/Caddyfile', ip_https.UNITS + ip_https.TIMER):
            self.assertFalse(manage.path(name).exists())


if __name__ == '__main__':
    unittest.main()
