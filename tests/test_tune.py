"""Exercise the resource profile against a fake root, with all system commands mocked."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location('tune', Path(__file__).parents[1] / 'scripts/vps-tune.py')
tune = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tune)


class TuneTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.enter_context(patch.object(tune, 'ROOT', root))
        stack.enter_context(redirect_stdout(io.StringIO()))
        self.process = stack.enter_context(patch.object(
            tune.subprocess, 'run', return_value=Mock(returncode=1, stdout='none\n')))
        self.disk = stack.enter_context(patch.object(
            tune.shutil, 'disk_usage', return_value=Mock(free=1600*tune.MIB)))
        self.active = stack.enter_context(patch.object(tune, 'active', return_value=True))
        self.run = stack.enter_context(patch.object(tune, 'run', side_effect=self.command))
        self.write('/proc/meminfo', 'MemTotal: 469312 kB\n')
        self.write('/proc/swaps', 'Filename Type Size Used Priority\n')
        self.write('/etc/fstab', '# swap disabled\n/dev/vda1 / ext4 defaults 0 0\n')
        tune.path(tune.SYSTEM).mkdir(parents=True)
        self.fs = 'ext4'
        self.settings = ''
        self.environment = ''
        self.failing = ()

    @staticmethod
    def write(name, value):
        p = tune.path(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(value)

    def command(self, *args):
        if args == self.failing:
            self.failing = ()
            raise ValueError('simulated failure')
        if args[0] == 'findmnt':
            return self.fs
        if args[0] == 'systemd-analyze':
            return self.settings
        if args[:2] == ('systemctl', 'show'):
            return self.environment
        return ''

    def test_preview_handles_memory_and_container_boundaries(self):
        self.write('/proc/meminfo', 'MemTotal: 1048577 kB\n')
        self.assertEqual(tune.plan(), {})
        self.process.assert_not_called()
        self.write('/proc/meminfo', 'MemTotal: 1048576 kB\n')
        self.process.return_value = Mock(returncode=0, stdout='lxc\n')
        self.assertEqual(tune.plan(), {})
        self.process.return_value = Mock(returncode=1, stdout='none\n')
        files = tune.plan()
        self.assertEqual(tune.SWAP_SIZE, 512 * tune.MIB)
        self.assertIn('What=/vpsdeploy.swapfile', files[tune.SWAP_CONFIG])
        self.assertIn('SystemMaxUse=96M', files[tune.JOURNAL])
        self.assertIn('RuntimeMaxUse=24M', files[tune.JOURNAL])
        self.assertIn(tune.RSYSLOG, files)
        for unit, limit in tune.LIMITS.items():
            drop = f'{tune.SYSTEM}/{unit}.service.d/85-vps-memory.conf'
            self.assertIn(f'GOMEMLIMIT={limit}MiB', files[drop])
        self.assertFalse(any(tune.path(name).exists() for name in files))

    def test_swap_skips_existing_and_unsupported_storage(self):
        self.disk.return_value.free = 1536*tune.MIB - 1
        self.assertNotIn(tune.SWAP_CONFIG, tune.plan())
        self.disk.return_value.free += 1
        self.assertIn(tune.SWAP_CONFIG, tune.plan())
        self.fs = 'btrfs'
        self.assertNotIn(tune.SWAP_CONFIG, tune.plan())
        self.fs = 'xfs'
        self.write('/etc/fstab', 'UUID=example none swap sw 0 0\n')
        self.assertNotIn(tune.SWAP_CONFIG, tune.plan())
        self.write('/etc/fstab', '')
        self.write('/proc/swaps', 'Filename Type Size Used Priority\n/dev/zram0 partition 4096 0 100\n')
        self.assertNotIn(tune.SWAP_CONFIG, tune.plan())
        self.write('/proc/swaps', 'Filename\n')
        self.write(tune.SWAP_FILE, 'user file')
        self.assertNotIn(tune.SWAP_CONFIG, tune.plan())
        self.assertEqual(tune.path(tune.SWAP_FILE).read_text(), 'user file')

    def test_respects_custom_limits_and_disabled_journal(self):
        self.settings = '[Journal]\nStorage=none\nSystemMaxUse=40M\n'
        self.environment = 'GOMEMLIMIT=32MiB'
        self.write(tune.SYSTEM + '/xray.service', '[Service]\n')
        files = tune.plan()
        self.assertNotIn(tune.RSYSLOG, files)
        self.assertNotIn('SystemMaxUse=', files[tune.JOURNAL])
        self.assertFalse(any('/xray.service.d/' in p for p in files))

    def test_apply_is_idempotent_and_keeps_fstab(self):
        original = tune.path('/etc/fstab').read_bytes()
        with patch.object(tune, 'SWAP_SIZE', tune.MIB):
            tune.apply(tune.plan())
        swap = tune.path(tune.SWAP_FILE)
        self.assertEqual(swap.stat().st_size, tune.MIB)
        if os.name == 'posix':
            self.assertEqual(swap.stat().st_mode & 0o777, 0o600)
        self.assertEqual(tune.path('/etc/fstab').read_bytes(), original)
        self.run.assert_any_call('systemctl', 'enable', '--now', tune.SWAP_UNIT)
        self.assertEqual(tune.plan(), {})
        self.run.reset_mock()
        tune.apply({})
        self.run.assert_not_called()

    def test_failures_remove_only_new_files(self):
        self.write(tune.JOURNAL, '[Journal]\nSystemMaxUse=23M\n')
        for failure in [('mkswap', tune.SWAP_FILE), ('systemctl', 'restart', 'xray'),
                        ('systemctl', 'enable', '--now', tune.SWAP_UNIT)]:
            with self.subTest(failure=failure), patch.object(tune, 'SWAP_SIZE', tune.MIB):
                files = tune.plan()
                self.failing = failure
                with self.assertRaisesRegex(ValueError, 'simulated failure'):
                    tune.apply(files)
                self.assertFalse(tune.path(tune.SWAP_FILE).exists())
                self.assertFalse(any(tune.path(name).exists() for name in files))
                self.assertIn('23M', tune.path(tune.JOURNAL).read_text())

    def test_concurrent_creation_does_not_overwrite_user_file(self):
        files = tune.plan()
        self.write(tune.SWAP_FILE, 'reserved')
        with self.assertRaises(FileExistsError):
            tune.apply(files)
        self.assertEqual(tune.path(tune.SWAP_FILE).read_text(), 'reserved')
        self.assertFalse(any(tune.path(name).exists() for name in files))

    def test_active_swap_survives_failed_rollback(self):
        self.failing = ('systemctl', 'enable', '--now', tune.SWAP_UNIT)
        with patch.object(tune, 'SWAP_SIZE', tune.MIB):
            files = tune.plan()
            self.write('/proc/swaps', f'Filename\n{tune.SWAP_FILE} file 1024 0 -2\n')
            with redirect_stderr(io.StringIO()), self.assertRaisesRegex(ValueError, 'simulated failure'):
                tune.apply(files)
        self.assertTrue(tune.path(tune.SWAP_FILE).is_file())
        self.assertTrue(tune.path(tune.SWAP_CONFIG).is_file())
        self.assertFalse(tune.path(tune.JOURNAL).exists())

    @unittest.skipUnless(os.name == 'posix', 'POSIX symlink fixture')
    def test_no_symlink_target_or_parent_is_written(self):
        tune.path(tune.SWAP_FILE).symlink_to(tune.path('/etc/fstab'))
        with self.assertRaisesRegex(ValueError, 'symlink'):
            tune.plan()
        tune.path(tune.SWAP_FILE).unlink()
        tune.path(tune.SYSTEM + '/xray.service.d').symlink_to(tune.path('/etc'))
        with self.assertRaisesRegex(ValueError, 'symlink'):
            tune.plan()


if __name__ == '__main__':
    unittest.main()
