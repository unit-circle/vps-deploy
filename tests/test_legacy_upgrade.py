"""Legacy orchestration tests use throwaway identity data and no live service."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import base64
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('upgrade', ROOT / 'scripts/vps-legacy.py')
up = importlib.util.module_from_spec(spec)
spec.loader.exec_module(up)
IP = '192.0.2.21'
TARGET = up.legacy_runtime.VERSIONS
ORIGINAL = {'xray': '26.3.27', 'hysteria': '2.13.0'}
GIT = Path(shutil.which('git') or '/usr/bin/git').parent.parent


class EntryTests(unittest.TestCase):
    def test_bootstrap_to_isolated_help(self):
        # Exercise the actual stage list and dispatcher without root or GitHub.
        bash = str(GIT / 'bin/bash.exe') if os.name == 'nt' else 'bash'
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            for file in ['bootstrap.sh', 'deploy-vps.sh']:
                script = (ROOT / file).read_text(encoding='utf-8').replace('$EUID', '0')
                (tmp / file).write_bytes(script.replace('/root/vps-deploy-', './bundle-').encode())
            shutil.copytree(ROOT / 'scripts', tmp / 'scripts')
            wrapper = r'''
set -eu
mkdir tools
printf '%s\n' '#!/usr/bin/env bash' 'exec "$TEST_PYTHON" "$@"' > tools/python3
chmod +x tools/python3
export PATH="$PWD/tools:$PATH"
curl() {
    if [[ "$*" == *api.github.com* ]]; then
        printf '{"sha":"%040d"}\n' 1
        return
    fi
    local url="${@: -3:1}"
    [[ "$url" == https://raw.githubusercontent.com/unit-circle/vps-deploy/0000000000000000000000000000000000000001/* ]]
    cp "${url#*/0000000000000000000000000000000000000001/}" "${!#}"
}
export -f curl
bash bootstrap.sh legacy-upgrade --help
'''
            p = subprocess.run([bash, '-c', wrapper], cwd=tmp, capture_output=True,
                               env={**os.environ, 'TEST_PYTHON': Path(sys.executable).as_posix()},
                               text=True, encoding='utf8', errors='replace', timeout=20)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn('--publisher', p.stdout)
            staged, = list(tmp.glob('bundle-*/scripts'))
            self.assertEqual({p.name for p in staged.iterdir()}, {
                'vps-legacy.py', 'legacy_host.py', 'legacy_runtime.py', *up.HELPERS,
                'seoul_server.py', 'seoul_mobile.py', 'seoul_renew.py'})

    def test_only_public_ips_and_valid_ports(self):
        for opts in (['--publisher', '-oProxyCommand=abc'], ['--publisher', '127.0.0.1'],
                     ['--ip', '::1'], ['--previous-ip', '10.0.0.1'], ['--publisher-port', '0']):
            with self.subTest(opts=opts), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                up.arguments(opts)
        with patch.object(up, 'output', return_value=b'[]'), self.assertRaises(up.Stop):
            up.address(None)

    def test_derive_key_via_openssl_stdin(self):
        openssl = str(GIT / 'mingw64/bin/openssl.exe') if os.name == 'nt' else 'openssl'
        key = subprocess.check_output([openssl, 'genpkey', '-algorithm', 'X25519', '-outform', 'DER'])
        public = subprocess.run([openssl, 'pkey', '-inform', 'DER', '-pubout', '-outform', 'DER'],
                                input=key, capture_output=True, check=True).stdout
        encode = lambda b: base64.urlsafe_b64encode(b[-32:]).decode().rstrip('=')
        original = up.output
        with patch.object(up, 'output', side_effect=lambda _, *a, **kw: original(openssl, *a, **kw)):
            self.assertEqual(up.public_key(encode(key)), encode(public))
            with self.assertRaises(up.Stop):
                up.public_key('YQ')

    def test_no_plaintext_key_or_password_in_split_request(self):
        stream = {'security': 'reality', 'realitySettings': {'privateKey': 'fake-private',
                  'serverNames': ['example.org'], 'shortIds': ['', '00ab']}}
        inbound = {'port': 443, 'protocol': 'vless', 'streamSettings': stream,
                   'settings': {'clients': [{'id': 'test-user', 'flow': 'xtls-rprx-vision'}]}}
        hy = {'listen': ':443', 'auth': {'type': 'password', 'password': 'example-only'}}
        with patch.object(up, 'public_key', return_value='derived'):
            node = up.identity(IP, {'inbounds': [inbound]}, hy)
            with self.assertRaises(ValueError):
                up.identity(IP, {'inbounds': [inbound, inbound]}, hy)
        self.assertNotIn('fake-private', str(node))
        self.assertNotIn('example-only', str(node))
        self.assertEqual(node['password_sha256'], hashlib.sha256(b'example-only').hexdigest())
        args = up.arguments(['--publisher-port', '2222'])
        args.publisher = '198.51.100.12'
        obj = up.Publisher(node, args)
        self.assertEqual(obj.cmd[0], 'ssh')
        self.assertIn('StrictHostKeyChecking=yes', obj.cmd)
        self.assertIn('ForwardAgent=no', obj.cmd)
        self.assertIn('2222', obj.cmd)
        self.assertNotIn('test-user', str(obj.cmd))

    def test_isolated_helper_protocol_and_auto_cleanup(self):
        code = up.LAUNCH.replace("dir='/root'", 'dir=None').replace('os.geteuid()', '0')
        sources = {'legacy_profiles.py': 'VALUE = 42', 'mobile.py': '',
                   'legacy_publisher.py': 'import json, os, legacy_profiles\n'
                   'def main():\n    print(json.dumps([os.path.dirname(__file__),'
                   'legacy_profiles.VALUE, json.loads(input())["apply"]]))\n    return 0\n'}
        payload = json.dumps(sources) + '\n{"apply":false}\n'
        result = subprocess.run([sys.executable, '-I', '-B', '-c', code], text=True, input=payload,
                                capture_output=True, timeout=10, check=True)
        folder, value, apply = json.loads(result.stdout)
        self.assertEqual(value, 42)
        self.assertFalse(apply)
        self.assertFalse(Path(folder).exists())


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        self.events = []
        self.args = up.arguments(['--apply'])
        self.args.publisher = '198.51.100.15'
        self.out = enter(redirect_stdout(io.StringIO()))
        self.err = enter(redirect_stderr(io.StringIO()))
        enter(patch.object(up, 'address', return_value=IP))
        enter(patch.object(up, 'read_node', return_value={'ip': IP}))
        enter(patch.object(up, 'output', return_value=b''))
        self.snapshot = enter(patch.object(up, 'snapshot', return_value=Path('private')))
        self.versions = enter(patch.object(up.legacy_runtime, 'inspect', side_effect=[ORIGINAL, TARGET]))
        enter(patch.object(up.legacy_host, 'plan', return_value=[]))
        self.pub = enter(patch.object(up, 'Publisher')).return_value
        self.pub.committed = False
        self.pub.open.return_value = 2
        self.run = enter(patch.object(up.legacy_runtime, 'Runtime')).return_value
        self.run.plan = TARGET
        self.tune = enter(patch.object(up.legacy_host, 'Tuning')).return_value
        for obj, method in [(self.pub, 'publish'), (self.pub, 'test'), (self.pub, 'close'),
                            (self.pub, 'commit'), (self.run, 'prepare'), (self.tune, 'apply'),
                            (self.run, 'apply'), (self.run, 'rollback'), (self.tune, 'rollback')]:
            getattr(obj, method).side_effect = lambda *args, m=method: self.events.append((m, *args))
        self.run.commit.side_effect = lambda confirm: confirm()

    def test_order_and_client_verification(self):
        up.upgrade(self.args)
        self.assertEqual(self.events, [('prepare',), ('apply',), ('publish',), ('apply', 'xray'),
                         ('test', 'vless'), ('apply', 'hysteria'), ('test', 'hysteria2'),
                         ('commit',), ('close',)])
        self.versions.assert_called_with(allow_trial=True)

    def test_preview_never_mutates_or_creates_backups(self):
        self.args.apply = False
        up.upgrade(self.args)
        self.assertEqual(self.events, [('close',)])
        self.snapshot.assert_not_called()
        self.run.prepare.assert_not_called()

    def test_noop_still_probes_without_restart(self):
        self.pub.open.return_value = 0
        self.versions.side_effect = [TARGET]
        up.upgrade(self.args)
        self.assertEqual(self.events, [('publish',), ('test', 'vless'), ('test', 'hysteria2'),
                                       ('commit',), ('close',)])
        self.snapshot.assert_not_called()

    def test_preflight_failure_never_starts_upgrade(self):
        self.pub.open.side_effect = up.Stop('mismatch')
        with self.assertRaises(up.Stop):
            up.upgrade(self.args)
        self.assertEqual(self.events, [('close',)])
        self.snapshot.assert_not_called()

    def test_disconnect_or_failed_probe_stops_next_upgrade(self):
        self.pub.test.side_effect = BrokenPipeError
        with self.assertRaises(BrokenPipeError):
            up.upgrade(self.args)
        self.run.apply.assert_called_once_with('xray')
        self.run.rollback.assert_called_once()
        self.tune.rollback.assert_called_once()
        self.pub.commit.assert_not_called()
        self.assertEqual(self.events[-1], ('close',))

    def test_failed_confirmation_rolls_back_both_steps(self):
        self.pub.commit.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            up.upgrade(self.args)
        self.run.rollback.assert_called_once()
        self.tune.rollback.assert_called_once()

    def test_failed_download_prevents_publication(self):
        self.run.prepare.side_effect = RuntimeError
        with self.assertRaises(RuntimeError):
            up.upgrade(self.args)
        self.pub.publish.assert_not_called()
        self.tune.apply.assert_not_called()
        self.assertEqual(self.events[-1], ('close',))

    def test_rollback_attempts_both_even_if_first_fails(self):
        self.run.apply.side_effect = RuntimeError
        self.run.rollback.side_effect = OSError
        with self.assertRaisesRegex(up.Stop, 'Manual recovery'):
            up.upgrade(self.args)
        self.tune.rollback.assert_called_once()
        self.assertEqual(self.events[-1], ('close',))


if __name__ == '__main__':
    unittest.main()
