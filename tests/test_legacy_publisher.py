"""Publisher transactions and native probes with private fixtures and no network."""
from contextlib import ExitStack, nullcontext, redirect_stdout
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

with patch.object(sys, 'path', [str(Path(__file__).parents[1] / 'scripts'), *sys.path]):
    import legacy_publisher as pub


IP = '192.0.2.14'
PAIR = {
    'vless': {'server': IP, 'port': 443, 'uuid': 'fixture-id', 'flow': 'xtls-rprx-vision',
              'servername': 'example.org', 'client-fingerprint': 'chrome',
              'reality-opts': {'public-key': 'fixture-key', 'short-id': 'abcd'}},
    'hysteria2': {'server': IP, 'port': 443, 'password': 'fixture-value'},
}
BEFORE = {'profile': b'first original', 'uris': b'second original'}
AFTER = {'profile': b'first updated', 'uris': b'second updated'}


class FileBoundaryTests(unittest.TestCase):
    def test_inspect_rejects_unsafe_files_and_acls(self):
        path = Mock()
        good = dict(st_mode=stat.S_IFREG | 0o640, st_size=10, st_nlink=1, st_uid=0)
        with patch.object(os, 'listxattr', create=True, return_value=[]) as attrs:
            path.lstat.return_value = Mock(**good)
            self.assertEqual(pub.inspect(path).st_size, 10)
            attrs.return_value = ['system.posix_acl_access']
            with self.assertRaises(ValueError):
                pub.inspect(path)
            attrs.return_value = []
            for change in ({'st_mode': stat.S_IFLNK | 0o600}, {'st_mode': stat.S_IFREG | 0o644},
                           {'st_size': pub.LIMIT + 1}, {'st_nlink': 2}, {'st_uid': 1000}):
                path.lstat.return_value = Mock(**{**good, **change})
                with self.subTest(change=change), self.assertRaises(ValueError):
                    pub.inspect(path)

    def test_download_checks_public_ip_over_loopback_and_rejects_redirects(self):
        with patch.object(pub.http.client, 'HTTPConnection') as http, \
             patch.object(pub.ssl, 'create_default_context') as tls, \
             patch.object(pub.socket, 'create_connection') as connect:
            conn = http.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read.return_value = b'body'
            self.assertEqual(pub.download(IP, 'name #'), b'body')
            tls.return_value.wrap_socket.assert_called_once_with(
                connect.return_value.__enter__.return_value, server_hostname=IP)
            connect.assert_called_once_with(('127.0.0.1', 8443), timeout=5)
            self.assertEqual(conn.request.call_args.args, ('GET', '/name%20%23'))
            self.assertEqual(conn.request.call_args.kwargs['headers']['Host'], IP + ':8443')
            response.status = 302
            with self.assertRaises(ValueError):
                pub.download(IP, 'name')
            self.assertEqual(conn.close.call_count, 2)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        base = Path(enter(tempfile.TemporaryDirectory())).resolve()
        self.root = base / 'subscription'
        self.root.mkdir(mode=0o700)
        enter(patch.object(pub, 'ROOT', self.root))
        enter(patch.object(pub, 'BACKUPS', base / 'backups'))
        if os.name == 'nt':
            # NTFS stat does not express POSIX directory permissions.
            original = Path.stat

            def private(path, *args, **kwargs):
                meta = original(path, *args, **kwargs)
                if path == self.root:
                    return os.stat_result((stat.S_IFDIR | 0o700, *meta[1:]))
                return meta

            enter(patch.object(Path, 'stat', private))
            enter(patch.object(os, 'fchmod', create=True))
            enter(patch.object(os, 'fchown', create=True))
        if os.name != 'posix' or os.geteuid() != 0:
            # Keep real inode/timestamp comparisons and POSIX fchown/fchmod on unprivileged CI.
            enter(patch.object(pub, 'inspect', side_effect=lambda path: path.lstat()))
        for name, data in BEFORE.items():
            p = self.root / name
            p.write_bytes(data)
            p.chmod(0o640 if name == 'profile' else 0o600)
        (self.root / 'empty').touch()
        self.download = enter(patch.object(pub, 'download', side_effect=self.read))
        self.plan = enter(patch.object(pub.profiles, 'plan', return_value=AFTER))
        enter(patch.object(pub.profiles, 'resolve', return_value=PAIR))
        enter(patch.object(pub, 'locked', side_effect=lambda apply: nullcontext()))
        self.probe = enter(patch.object(pub, 'probe'))

    def read(self, address, name):
        self.assertEqual(address, IP)
        if not name:
            return b''
        return (self.root / name).read_bytes()

    def files(self):
        self.assertEqual((self.root / 'empty').read_bytes(), b'')
        self.assertEqual(list(self.root.parent.glob('.legacy-*')), [])
        return {name: self.read(IP, name) for name in BEFORE}

    def serve(self, commands, apply=True):
        out = io.StringIO()
        with patch.object(sys, 'stdin', io.StringIO(commands)), redirect_stdout(out):
            pub.serve(dict(apply=apply, publisher=IP, node={}, previous=None))
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_preview_and_noop_leave_no_backup(self):
        self.assertEqual(self.serve('', False), [{'changes': 2}])
        self.assertEqual(self.files(), BEFORE)
        self.plan.return_value = BEFORE
        sub = pub.Publication(IP, {}, None)
        self.assertIsNone(sub.publish())
        self.assertFalse(pub.BACKUPS.exists())
        self.probe.assert_not_called()

    def test_backups_metadata_and_explicit_rollback(self):
        def metadata():
            result = {}
            for name in BEFORE:
                meta = (self.root / name).stat()
                result[name] = (stat.S_IMODE(meta.st_mode), meta.st_uid, meta.st_gid)
            return result

        original = metadata()
        sub = pub.Publication(IP, {}, None)
        backup = pub.BACKUPS / sub.publish()
        self.assertEqual(self.files(), AFTER)
        self.assertEqual(metadata(), original)
        self.assertEqual({p.name: p.read_bytes() for p in backup.iterdir()}, BEFORE)
        if os.name == 'posix':
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o700)
            for p in backup.iterdir():
                self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        sub.rollback()
        sub.rollback()
        self.assertEqual(self.files(), BEFORE)
        self.assertEqual(metadata(), original)

    def test_reject_unexpected_pair_or_https_mismatch(self):
        self.download.side_effect = None
        self.download.return_value = b'stale response'
        with self.assertRaisesRegex(ValueError, 'body differs'):
            pub.Publication(IP, {}, None)
        self.download.side_effect = self.read
        extra = self.root / 'unexpected'
        extra.write_bytes(b'extra')
        extra.chmod(0o600)
        with self.assertRaisesRegex(ValueError, 'More than two'):
            pub.Publication(IP, {}, None)
        self.assertFalse(pub.BACKUPS.exists())

    def test_replace_rejects_concurrent_edit_during_staging(self):
        dest = self.root / 'profile'
        with patch.object(os, 'fsync', side_effect=lambda fd: dest.write_bytes(b'operator edit')):
            with self.assertRaisesRegex(ValueError, 'Concurrent'):
                pub.replace(dest, BEFORE['profile'], AFTER['profile'])
        self.assertEqual(self.files()['profile'], b'operator edit')

    def test_partial_publish_failure_restores_first_file(self):
        original = os.replace

        def fail_second(src, dst):
            self.assertEqual(Path(src).parent, self.root.parent)
            if Path(dst).name == 'uris':
                self.assertEqual(self.read(IP, 'profile'), AFTER['profile'])
                raise OSError('second write failed')
            original(src, dst)

        with patch.object(os, 'replace', side_effect=fail_second):
            with self.assertRaisesRegex(OSError, 'second write failed'):
                self.serve('publish\n')
        self.assertEqual(self.files(), BEFORE)

    def test_rollback_keeps_later_edits_and_restores_other_files(self):
        sub = pub.Publication(IP, {}, None)
        sub.publish()
        (self.root / 'uris').write_bytes(b'external change')
        with self.assertRaisesRegex(ValueError, 'rollback incomplete'):
            sub.rollback()
        self.assertEqual(self.files(), dict(BEFORE, uris=b'external change'))

    def test_eof_abort_and_incomplete_commit_roll_back(self):
        for commands in ('publish\n', 'publish\nvless\nabort\n', 'publish\nvless\nhysteria2\n'):
            with self.subTest(commands=commands):
                self.serve(commands)
                self.assertEqual(self.files(), BEFORE)
        with self.assertRaisesRegex(ValueError, 'Missing client verification'):
            self.serve('publish\nvless\nvless\ncommit\n')
        self.assertEqual(self.files(), BEFORE)

    def test_probe_or_final_https_failure_rolls_back(self):
        commands = 'publish\nvless\nhysteria2\ncommit\n'
        self.probe.side_effect = ValueError('client failure')
        with self.assertRaisesRegex(ValueError, 'client failure'):
            self.serve(commands)
        self.assertEqual(self.files(), BEFORE)

        def stale_after_probe(pair, kind):
            if kind == 'hysteria2':
                self.download.side_effect = lambda address, name: BEFORE[name]

        self.probe.side_effect = stale_after_probe
        with self.assertRaisesRegex(ValueError, 'body differs'):
            self.serve(commands)
        self.assertEqual(self.files(), BEFORE)

    def test_commit_requires_both_probes_and_keeps_new_pair(self):
        replies = self.serve('publish\nhysteria2\nvless\ncommit\n')
        self.assertEqual(replies[0], {'changes': 2})
        self.assertTrue((pub.BACKUPS / replies[1]['backup']).is_dir())
        self.assertEqual(replies[2:], [{'ok': True}] * 3)
        self.assertEqual(self.files(), AFTER)
        self.assertEqual(self.probe.call_args_list, [call(PAIR, 'hysteria2'), call(PAIR, 'vless')])

    def test_publish_real_dual_profile_then_upgrade_again(self):
        # Use the real parser, request protocol and filesystem. Simulate the listener and network.
        with patch.object(sys, 'path', [str(Path(__file__).parent), *sys.path]):
            import test_legacy_profiles as fixture
        node = fixture.NODE.copy()
        node['password_sha256'] = hashlib.sha256(node.pop('password').encode()).hexdigest()
        old = fixture.PREVIOUS
        sample = fixture.inputs(v=fixture.V.replace(fixture.IP, old), h=fixture.H.replace(fixture.IP, old))
        relay = b'https://other.example.org:8443/#unchanged\r\n'
        raw = relay + base64.b64decode(sample[fixture.URI])
        original = {'profile': sample[fixture.YAML], 'uris': base64.b64encode(raw)}
        for name, data in original.items():
            (self.root / name).write_bytes(data)
        request = dict(apply=True, publisher=IP, node=node, previous=old, mobile=True)
        folder = None
        for changes in (3, 0):
            out = io.StringIO()
            with patch.object(pub, 'profiles', fixture.profiles), redirect_stdout(out), \
                 patch.object(sys, 'stdin', io.StringIO('publish\nvless\nhysteria2\ncommit\n')):
                pub.serve(request)
            replies = [json.loads(line) for line in out.getvalue().splitlines()]
            self.assertEqual(replies[0], {'changes': changes})
            self.assertEqual(replies[-1], {'ok': True})
            self.assertNotIn(node['uuid'], out.getvalue())
            after = self.files()
            expected = fixture.FLOW.replace(fixture.OLD_UUID, node['uuid'], 1).replace(
                '{public-key:', '{support-x25519mlkem768: true, public-key:')
            self.assertEqual(after['profile'], expected.encode())
            expected_uris = relay + base64.b64decode(fixture.inputs(
                v=fixture.V.replace(fixture.OLD_UUID, node['uuid']))[fixture.URI])
            self.assertEqual(base64.b64decode(after['uris']), expected_uris)
            directory, = [p for p in self.root.iterdir() if p.is_dir()]
            if folder is not None:
                self.assertEqual(folder, directory)
            folder = directory
            self.assertNotIn(folder.name, out.getvalue())
            phone = folder / 'clash-meta.yaml'
            self.assertTrue(phone.is_file())
            self.assertEqual(fixture.yaml.safe_load(phone.read_bytes()),
                             dict(fixture.yaml.safe_load(expected), **{'allow-lan':False}))
            self.assertEqual({p.name for p in self.root.iterdir()}, {'profile', 'uris', 'empty', folder.name})
        backup, = list(pub.BACKUPS.glob('legacy-sub-*'))
        self.assertEqual({p.name: p.read_bytes() for p in backup.iterdir()}, original)

    def test_first_mobile_publish_is_compensated_on_failed_probe(self):
        with patch.object(sys, 'path', [str(Path(__file__).parent), *sys.path]):
            import test_legacy_profiles as fixture
        sample = fixture.inputs()
        (self.root/'profile').write_bytes(sample[fixture.YAML])
        (self.root/'uris').write_bytes(sample[fixture.URI])
        before = self.files()
        self.probe.side_effect = RuntimeError('failed probe')
        request = dict(apply=True, publisher=IP, node=fixture.NODE, previous=None, mobile=True)
        with patch.object(pub, 'profiles', fixture.profiles), redirect_stdout(io.StringIO()), \
             patch.object(sys, 'stdin', io.StringIO('publish\nvless\n')), self.assertRaises(RuntimeError):
            pub.serve(request)
        self.assertEqual(self.files(), before)
        self.assertEqual({p.name for p in self.root.iterdir()}, {'profile','uris','empty'})
        self.assertFalse((pub.BACKUPS/'legacy-mobile/mobile.json').exists())

    def test_refuse_public_directory_listing(self):
        self.download.side_effect = lambda address, name: self.read(address,name) if name else b'href="profile"'
        with self.assertRaisesRegex(pub.PublisherError, 'directory listing'):
            pub.Publication(IP, {}, None, True)
        self.assertFalse(pub.BACKUPS.exists())


class NativeProbeTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        sock = enter(patch.object(pub.socket, 'socket')).return_value.__enter__.return_value
        sock.getsockname.return_value = ('127.0.0.1', 12345)
        self.connect = enter(patch.object(pub.socket, 'create_connection'))
        self.start = enter(patch.object(subprocess, 'Popen'))
        self.proc = self.start.return_value
        self.proc.poll.return_value = None
        self.curl = enter(patch.object(subprocess, 'check_output'))
        enter(patch.object(pub.time, 'sleep'))
        self.pipe = enter(patch.object(Path, 'symlink_to'))

    def test_native_protocols_use_local_proxy_and_private_stdin(self):
        for kind in PAIR:
            with self.subTest(kind=kind):
                self.curl.reset_mock()
                self.curl.side_effect = [b'204', f'fl=fixture\nip={IP}\n'.encode()]
                pub.probe(PAIR, kind)
                command = self.start.call_args.args[0]
                config = json.loads(self.proc.stdin.write.call_args.args[0])
                if kind == 'vless':
                    self.assertIn('stdin:', command)
                    self.assertEqual(config['inbounds'][0]['listen'], '127.0.0.1')
                    self.assertEqual([o['protocol'] for o in config['outbounds']], ['vless'])
                else:
                    self.pipe.assert_called_once_with('/proc/self/fd/0')
                    self.assertEqual(config['http']['listen'], '127.0.0.1:12345')
                    self.assertEqual(config['tls']['sni'], IP)
                self.assertNotIn('fixture-', str(command))
                self.assertEqual(self.curl.call_count, 2)
                for invocation in self.curl.call_args_list:
                    curl = invocation.args[0]
                    self.assertEqual(curl[curl.index('--noproxy') + 1], '')
                    self.assertEqual(curl[curl.index('--proxy') + 1], 'http://127.0.0.1:12345')
                self.proc.terminate.assert_called()
                self.proc.wait.assert_called()

    def test_bad_status_and_similar_exit_address_fail(self):
        for responses in ([b'200'], [b'204', f'ip={IP}0\n'.encode()]):
            self.curl.side_effect = responses
            with self.assertRaises(ValueError):
                pub.probe(PAIR, 'vless')
        self.assertEqual(self.proc.terminate.call_count, 2)

    def test_early_exit_or_startup_timeout_never_calls_curl(self):
        self.proc.poll.return_value = 1
        with self.assertRaisesRegex(ValueError, 'exited'):
            pub.probe(PAIR, 'vless')
        self.proc.poll.return_value = None
        self.connect.side_effect = ConnectionRefusedError()
        self.proc.wait.side_effect = [subprocess.TimeoutExpired('client', 3), 0]
        with self.assertRaisesRegex(ValueError, 'timed out'):
            pub.probe(PAIR, 'hysteria2')
        self.proc.kill.assert_called_once()
        self.curl.assert_not_called()

    def test_reject_untrusted_hy2_before_start(self):
        for option in ({'skip-cert-verify': True}, {'obfs': 'unsupported'}):
            pair = {'hysteria2': {**PAIR['hysteria2'], **option}}
            with self.assertRaisesRegex(ValueError, 'trusted'):
                pub.probe(pair, 'hysteria2')
        self.start.assert_not_called()

    def test_string_yaml_values_are_normalized_for_native_clients(self):
        pair = {'vless': dict(PAIR['vless'], port='443'),
                'hysteria2': {**PAIR['hysteria2'], 'skip-cert-verify': 'false'}}
        outbound = pub.client(pair, 'vless', 12345)['outbounds'][0]
        self.assertEqual(outbound['settings']['vnext'][0]['port'], 443)
        reality = outbound['streamSettings']['realitySettings']
        self.assertEqual(reality['shortId'], 'abcd')
        self.assertEqual(reality['publicKey'], 'fixture-key')
        self.assertEqual(pub.client(pair, 'hysteria2', 12345)['tls'], {'sni': IP})


if __name__ == '__main__':
    unittest.main()
