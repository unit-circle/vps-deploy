"""Exercise runtime upgrades without contacting a VPS, package source or systemd."""
from contextlib import ExitStack, nullcontext
import hashlib
import importlib.util
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, call, patch
import zipfile

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('legacy_runtime', ROOT / 'scripts/legacy_runtime.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class PreflightTests(unittest.TestCase):
    def test_pins_match_fresh_install(self):
        source = (ROOT / 'deploy-vps.sh').read_text(encoding='utf-8')
        for architecture, files in runtime.ASSETS.items():
            group = source.split(architecture + ')', 1)[1].split(';;', 1)[0]
            for name, (arch, checksum) in files.items():
                self.assertIn('v' + runtime.VERSIONS[name] + '/', source)
                self.assertIn('arch=' + arch + '\n', group)
                self.assertIn('sha=' + checksum, group)

    def test_exact_versions_and_no_downgrades(self):
        with patch.object(runtime.platform, 'machine', return_value='x86_64'), \
             patch.object(runtime, 'executable'), patch.object(runtime, 'running_pid', return_value='21'), \
             patch.object(runtime, 'run') as run:
            run.side_effect = ['', 'Xray 26.3.27 (Xray, Penetrates Everything.)',
                               'Hysteria 2\nVersion:\tv2.13.0\nBuildDate: fixture']
            self.assertEqual(runtime.inspect(), {'xray':'26.3.27', 'hysteria':'2.13.0'})
            for output in ('Xray 27.1.1', 'Xray 26.11.9-beta', 'Unknown build'):
                run.side_effect = ['', output]
                with self.subTest(output=output), self.assertRaises(ValueError):
                    runtime.inspect()

    def test_reentry_during_prior_timer_or_rollback_is_blocked_before_inspection(self):
        for suffix in ('.timer', '.service'):
            with self.subTest(suffix=suffix), patch.object(runtime, 'executable') as executable, \
                 patch.object(runtime, 'run', return_value=runtime.TIMER + suffix + ' loaded active') as run:
                with self.assertRaisesRegex(ValueError, 'rollback pending'):
                    runtime.inspect()
                self.assertIn(runtime.TIMER + suffix, run.call_args.args)
                executable.assert_not_called()

    def test_final_inspection_bypasses_only_the_trial_guard(self):
        with patch.object(runtime.platform, 'machine', return_value='x86_64'), \
             patch.object(runtime, 'run') as run, patch.object(runtime, 'executable'), \
             patch.object(runtime, 'running_pid', return_value='21') as pid, \
             patch.object(runtime, 'version', side_effect=lambda k, _: runtime.VERSIONS[k]):
            self.assertEqual(runtime.inspect(allow_trial=True), runtime.VERSIONS)
            self.assertEqual(pid.call_count, 2)
            run.assert_not_called()

    def test_file_capabilities_and_unsafe_paths_fail_closed(self):
        path = runtime.BIN / 'xray'
        meta = Mock(st_uid=0, st_mode=stat.S_IFREG | 0o755)
        with patch.object(Path, 'lstat', return_value=meta), \
             patch.object(Path, 'resolve', return_value=path) as resolved, \
             patch.object(os, 'listxattr', return_value=[], create=True) as attrs:
            self.assertEqual(runtime.executable('xray'), path)
            attrs.return_value = ['security.capability']
            with self.assertRaises(ValueError):
                runtime.executable('xray')
            attrs.return_value = []
            resolved.return_value = path.with_name('custom')
            with self.assertRaises(ValueError):
                runtime.executable('xray')

    def test_checks_live_execstart_and_actual_listener_pid(self):
        path = runtime.BIN / 'xray'
        show = f'ActiveState=active\nMainPID=52\nExecStart={{ path={path} ; argv[]=omitted }}'
        with patch.object(runtime, 'run') as run, patch.object(Path, 'exists', return_value=True), \
             patch.object(os, 'readlink', return_value=str(path)), patch.object(Path, 'samefile', return_value=True):
            run.side_effect = [show, 'LISTEN *:443 users:(("other",pid=521,fd=9))']
            self.assertIsNone(runtime.running_pid('xray'))
            run.side_effect = [show, 'LISTEN *:443 users:(("xray",pid=52,fd=9))']
            self.assertEqual(runtime.running_pid('xray'), '52')
            run.side_effect = [show.replace(str(path), '/opt/custom')]
            with self.assertRaisesRegex(ValueError, 'systemd'):
                runtime.running_pid('xray')

    def test_verified_zip_member_and_rejected_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            archive = folder / 'fixture.zip'
            with zipfile.ZipFile(archive, 'w') as out:
                out.writestr('xray', b'fixture')
                out.writestr('../ignored', b'unwanted')
            data = archive.read_bytes()
            assets = {'test': {'xray': ('64', hashlib.sha256(data).hexdigest())}}

            def download(*args, **kwargs):
                Path(args[args.index('-o')+1]).write_bytes(data)

            with patch.object(runtime, 'ASSETS', assets), patch.object(runtime.platform, 'machine', return_value='test'), \
                 patch.object(runtime, 'run', side_effect=download), \
                 patch.object(runtime, 'version', return_value=runtime.VERSIONS['xray']):
                runtime.download('xray', folder / 'good')
                self.assertEqual((folder / 'good').read_bytes(), b'fixture')
                self.assertFalse((folder / 'ignored').exists())
                data = b'corrupt'
                with self.assertRaisesRegex(ValueError, 'SHA256'):
                    runtime.download('xray', folder / 'bad')
                self.assertFalse((folder / 'bad').exists())


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        for name in runtime.SERVICES:
            (self.root / name).write_bytes(b'original')
        self.upgrade = runtime.Runtime(self.root)
        self.active = stack.enter_context(patch.object(runtime, 'running_pid', return_value='123'))
        self.inspect = stack.enter_context(patch.object(runtime, 'inspect',
            return_value={'xray':'26.3.27', 'hysteria':'2.13.0'}))
        self.run = stack.enter_context(patch.object(runtime, 'run'))
        stack.enter_context(patch.object(runtime, 'private_directory'))
        stack.enter_context(patch.object(runtime, 'executable', side_effect=lambda name: self.root / name))
        stack.enter_context(patch.object(runtime.time, 'sleep'))
        stack.enter_context(patch.object(os, 'fchown', create=True))
        if os.name != 'posix':
            stack.enter_context(patch.object(os, 'fchmod', create=True))
            stack.enter_context(patch.object(runtime, 'locked', side_effect=lambda _: nullcontext()))
        self.download = stack.enter_context(patch.object(runtime, 'download',
            side_effect=lambda name, path: path.write_bytes(b'upgrade')))

    def restarts(self):
        return [entry.args[2] for entry in self.run.call_args_list if entry.args[:2] == ('systemctl', 'restart')]

    def timer(self):
        with runtime.locked(self.upgrade.folder):
            runtime.restore(self.upgrade.folder, runtime.load(self.upgrade.folder))

    def test_already_current_skips_download_restart_and_timer(self):
        self.inspect.return_value = runtime.VERSIONS
        self.upgrade.prepare()
        for name in runtime.SERVICES:
            self.assertFalse(self.upgrade.apply(name))
        confirm = Mock()
        self.upgrade.commit(confirm)
        confirm.assert_called_once_with()
        self.upgrade.rollback()
        self.download.assert_not_called()
        self.run.assert_not_called()

    def test_failure_to_stage_second_binary_leaves_first_untouched(self):
        def fail_second(name, path):
            if name == 'hysteria':
                raise ValueError('failed download')
            path.write_bytes(b'upgrade')

        self.download.side_effect = fail_second
        with self.assertRaisesRegex(ValueError, 'failed download'):
            self.upgrade.prepare()
        self.upgrade.rollback()
        self.run.assert_not_called()
        self.assertEqual((self.root / 'xray').read_bytes(), b'original')

    def test_timer_must_be_active_before_rename(self):
        self.upgrade.prepare()
        self.run.side_effect = [None, ValueError('inactive'), None]
        with self.assertRaisesRegex(ValueError, 'inactive'):
            self.upgrade.apply('xray')
        self.assertEqual((self.root / 'xray').read_bytes(), b'original')
        self.assertFalse(self.restarts())

    def test_commit_makes_already_queued_timer_a_noop(self):
        self.upgrade.prepare()
        self.assertTrue(self.upgrade.apply('xray'))
        self.assertFalse(self.upgrade.apply('xray'))
        self.assertTrue(self.upgrade.apply('hysteria'))
        def confirm():
            self.assertEqual(runtime.load(self.upgrade.folder)['status'], 'armed')

        callback = Mock(side_effect=confirm)
        self.upgrade.commit(callback)
        callback.assert_called_once_with()
        self.assertIn('--on-active=10min', self.run.call_args_list[0].args)
        self.assertEqual(self.run.call_args, call('systemctl', 'stop', runtime.TIMER + '.timer'))
        self.timer()
        self.assertEqual(self.restarts(), ['xray.service', 'hysteria-server.service'])
        for name in runtime.SERVICES:
            self.assertEqual((self.root / name).read_bytes(), b'upgrade')

    def test_partial_upgrade_does_not_attempt_confirmation(self):
        self.upgrade.prepare()
        self.upgrade.apply('xray')
        confirm = Mock()
        with self.assertRaisesRegex(ValueError, 'partial'):
            self.upgrade.commit(confirm)
        confirm.assert_not_called()
        self.upgrade.rollback()
        self.assertEqual((self.root / 'xray').read_bytes(), b'original')

    def test_confirmation_disconnect_leaves_both_binaries_recoverable(self):
        self.upgrade.prepare()
        for name in runtime.SERVICES:
            self.upgrade.apply(name)
        with self.assertRaises(ConnectionError):
            self.upgrade.commit(Mock(side_effect=ConnectionError()))
        self.assertTrue(self.upgrade.armed)
        self.assertEqual(runtime.load(self.upgrade.folder)['status'], 'armed')
        self.timer()
        self.upgrade.rollback()
        self.assertEqual(self.restarts(), ['xray.service', 'hysteria-server.service',
                                          'hysteria-server.service', 'xray.service'])
        for name in runtime.SERVICES:
            self.assertEqual((self.root / name).read_bytes(), b'original')

    def test_lost_session_reverts_only_the_switched_service(self):
        self.upgrade.prepare()
        self.upgrade.apply('xray')
        self.timer()
        with self.assertRaisesRegex(ValueError, 'deadline'):
            self.upgrade.apply('hysteria')
        self.upgrade.rollback()
        self.assertEqual(self.restarts(), ['xray.service', 'xray.service'])
        self.assertEqual((self.root / 'xray').read_bytes(), b'original')

    def test_service_failure_rolls_back_both_in_reverse_order(self):
        self.upgrade.prepare()
        self.upgrade.apply('xray')
        self.run.side_effect = [ValueError('startup failed'), None, None, None]
        with self.assertRaisesRegex(ValueError, 'startup failed'):
            self.upgrade.apply('hysteria')
        self.upgrade.rollback()
        self.assertEqual(self.restarts(), ['xray.service', 'hysteria-server.service',
                                          'hysteria-server.service', 'xray.service'])
        for name in runtime.SERVICES:
            self.assertEqual((self.root / name).read_bytes(), b'original')

    def test_changed_staged_file_is_not_applied(self):
        self.upgrade.prepare()
        (self.upgrade.folder / 'xray.new').write_bytes(b'damaged')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.upgrade.apply('xray')
        self.assertEqual((self.root / 'xray').read_bytes(), b'original')
        self.assertFalse(self.restarts())

    def test_rollback_avoids_overwriting_an_external_change(self):
        self.upgrade.prepare()
        self.upgrade.apply('hysteria')
        (self.root / 'hysteria').write_bytes(b'other')
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            self.upgrade.rollback()
        self.assertTrue(self.upgrade.armed)
        self.assertEqual((self.root / 'hysteria').read_bytes(), b'other')
        self.assertEqual(self.restarts(), ['hysteria-server.service'])

    def test_current_component_skipped_and_elapsed_deadline_refuses_commit(self):
        self.inspect.return_value['xray'] = runtime.VERSIONS['xray']
        self.upgrade.prepare()
        self.assertFalse(self.upgrade.apply('xray'))
        self.upgrade.apply('hysteria')
        self.download.assert_called_once()
        state = runtime.load(self.upgrade.folder)
        confirm = Mock()
        with patch.object(runtime.time, 'monotonic', return_value=state['deadline'] + 1):
            with self.assertRaisesRegex(ValueError, 'deadline'):
                self.upgrade.commit(confirm)
        confirm.assert_not_called()
        self.upgrade.rollback()
        self.assertEqual(self.restarts(), ['hysteria-server.service', 'hysteria-server.service'])
