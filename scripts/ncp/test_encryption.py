#!/usr/bin/env python3
"""No disk/cloud mutations. Exercise the fail-closed volume and key relay paths."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]


def module(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


volume = module('db_volume', 'deploy/ncp/db-volume.py')
relay = module('unlock_relay', 'deploy/ncp/unlock-relay.py')
KEY = b'a' * 64


class VolumeTest(unittest.TestCase):
    def test_strict_stdin_key(self):
        self.assertEqual(volume.key_from_stdin(io.BytesIO(KEY + b'\n')), KEY)
        for value in [b'', b'a' * 63, b'x' * 64, KEY + b'x', KEY + b'\nX']:
            with self.assertRaises(ValueError): volume.key_from_stdin(io.BytesIO(value))

    def test_swap_blocks_key_use(self):
        with patch.object(volume, 'output', return_value='/swapfile file 1G'):
            with self.assertRaises(ValueError): volume.require_no_swap()

    def test_missing_mount_blocks_mysql(self):
        with patch.object(volume, 'mounted_source', return_value=''), patch.object(volume, 'verify_mapper') as verify:
            with self.assertRaises(ValueError): volume.check({})
            verify.assert_not_called()

    def test_wrong_mount_blocks_mysql(self):
        with patch.object(volume, 'mounted_source', return_value='/dev/plain'), patch.object(volume, 'verify_mapper', return_value='/dev/encrypted'):
            with self.assertRaises(ValueError): volume.check({})

    def test_mapper_must_match_recorded_luks_uuid(self):
        with patch.object(volume, 'output', side_effect=['device: /dev/vdb', 'different-uuid']):
            with self.assertRaises(ValueError): volume.verify_mapper({'luks_uuid': 'expected-uuid'})

    def test_initialize_refuses_unconfirmed_device(self):
        with patch.object(volume, 'run') as run:
            with self.assertRaises(ValueError): volume.initialize('/dev/vda', '/dev/vda', KEY)
            with self.assertRaises(ValueError): volume.initialize('/dev/disk/by-id/a', '/dev/disk/by-id/b', KEY)
            run.assert_not_called()

    def test_initialize_refuses_existing_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            mount = root / 'mount'
            mount.mkdir()
            (mount / 'valuable-data').write_text('preserve')
            with patch.object(volume, 'CONFIG', root / 'config'), patch.object(volume, 'MOUNT', str(mount)), patch.object(volume, 'mounted_source', return_value=''), patch.object(volume, 'run') as run:
                with self.assertRaises(ValueError): volume.initialize('/dev/disk/by-id/test', '/dev/disk/by-id/test', KEY)
                run.assert_not_called()
                self.assertEqual((mount / 'valuable-data').read_text(), 'preserve')

    def test_signature_or_partition_blocks_format(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            disk = {'type': 'disk', 'size': 21474836480, 'mountpoints': [None]}
            for info, signatures in [(disk, [{'type': 'ext4'}]), ({**disk, 'children': [{'type': 'part'}]}, [])]:
                values = [json.dumps({'blockdevices': [info]}), json.dumps({'signatures': signatures})]
                with patch.object(volume, 'CONFIG', root / 'config'), patch.object(volume, 'MOUNT', str(root / 'mount')), patch.object(volume, 'mounted_source', return_value=''), patch.object(volume, 'output', side_effect=values), patch.object(volume, 'run') as run:
                    with self.assertRaises(ValueError): volume.initialize('/dev/disk/by-id/test', '/dev/disk/by-id/test', KEY)
                    run.assert_not_called()

    def test_unlock_never_formats_or_accepts_plaintext_filesystem(self):
        config = {'luks_uuid': 'expected', 'mapper': volume.MAPPER, 'mount': volume.MOUNT}
        with patch.object(volume.Path, 'exists', return_value=True), patch.object(volume, 'verify_mapper', return_value='/dev/mapper/test'), patch.object(volume, 'mounted_source', return_value=''), patch.object(volume, 'output', return_value='xfs'), patch.object(volume, 'run') as run:
            with self.assertRaises(ValueError): volume.unlock(config, KEY)
            run.assert_not_called()


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.config = {'db_host': '10.60.2.10', 'parameter': '/afternote/ncp/mysql/luks-key'}
        self.ssm = Mock()
        self.ssm.get_parameter.return_value = {'Parameter': {'Value': KEY.decode()}}

    def test_key_goes_only_to_stdin_and_host_is_pinned(self):
        runner = Mock()
        relay.relay(self.ssm, self.config, runner)
        args, options = runner.call_args
        self.assertNotIn(KEY.decode(), str(args))
        self.assertEqual(options['input'], KEY + b'\n')
        self.assertIn('StrictHostKeyChecking=yes', args[0])
        self.assertEqual(args[0][-1], 'cryptunlock@10.60.2.10')
        self.assertEqual(options['stderr'], subprocess.DEVNULL)
        self.ssm.get_parameter.assert_called_once_with(Name=self.config['parameter'], WithDecryption=True)

    def test_bad_key_never_connects(self):
        self.ssm.get_parameter.return_value = {'Parameter': {'Value': 'bad-key'}}
        runner = Mock()
        with self.assertRaises(ValueError): relay.relay(self.ssm, self.config, runner)
        runner.assert_not_called()

    def test_wrong_target_never_reads_key(self):
        for config in [{**self.config, 'db_host': '203.0.113.1'}, {**self.config, 'parameter': '/other'}]:
            with self.assertRaises(ValueError): relay.relay(self.ssm, config, Mock())
        self.ssm.get_parameter.assert_not_called()

    def test_transport_failure_is_not_treated_as_success(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            relay.relay(self.ssm, self.config, Mock(side_effect=subprocess.TimeoutExpired('ssh', 240)))

    def test_cold_boot_ssh_refusal_retries_inside_one_command(self):
        tick = [0]
        def sleep(seconds): tick[0] += seconds
        runner = Mock(side_effect=[subprocess.CalledProcessError(255, 'ssh'), None])
        relay.relay(self.ssm, self.config, runner, clock=lambda: tick[0], sleep=sleep)
        self.assertEqual(runner.call_count, 2)
        self.ssm.get_parameter.assert_called_once()
        for call in runner.call_args_list:
            self.assertIn('StrictHostKeyChecking=yes', call.args[0])
            self.assertNotIn(KEY.decode(), str(call.args))
            self.assertEqual(call.kwargs['input'], KEY + b'\n')
        self.assertLess(runner.call_args.kwargs['timeout'], runner.call_args_list[0].kwargs['timeout'])

    def test_persistent_ssh_failure_has_a_bounded_wait(self):
        tick = [0]
        def sleep(seconds): tick[0] += seconds
        runner = Mock(side_effect=subprocess.CalledProcessError(255, 'ssh'))
        with self.assertRaises(subprocess.CalledProcessError):
            relay.relay(self.ssm, self.config, runner, clock=lambda: tick[0], sleep=sleep)
        self.assertLessEqual(tick[0], 180)

    def test_remote_unlock_error_does_not_retry_or_weaken_checks(self):
        runner = Mock(side_effect=subprocess.CalledProcessError(1, 'ssh'))
        with self.assertRaises(subprocess.CalledProcessError):
            relay.relay(self.ssm, self.config, runner)
        self.assertEqual(runner.call_count, 1)


if __name__ == '__main__':
    unittest.main()
