"""Exercise real, isolated Screen sessions with fake IOCs; no SSH or hardware.

Author: Irakli Keshelashvili <i.keshelashvili@gsi.de>
"""

import contextlib
import io
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml
from scripts import node_screens
from screen_config import screens_for_node


class ScreenSelectionTests(unittest.TestCase):
    def test_inactive_host_is_blocked_even_with_an_explicit_group(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'config').mkdir()
            for name in ('list_of_screens.conf', 'screen_iocs.yaml'):
                shutil.copy(node_screens.ROOT / 'config' / name, root / 'config')
            (root / 'config/mbs_nodes.yaml').write_text(yaml.safe_dump({'nodes': [{
                'host_name': 'planned-pc', 'directory': 'FPF2_PLSCI', 'active': False,
            }]}))
            with patch.object(node_screens.socket, 'gethostname', return_value='planned-pc.example'):
                for group in (None, 'PLSCI'):
                    with self.subTest(group=group):
                        manager = node_screens.ScreenManager(root, group)
                        with patch.object(manager, 'screen') as screen, patch.object(manager, 'start_ioc') as start:
                            self.assertIn('inactive', manager.open()[0])
                            screen.assert_not_called()
                            start.assert_not_called()

    def test_timesorter_music_svg_does_not_enable_hv_screens(self):
        node = {'directory': 'TimeSorter', 'node_name': 'Time Sorter', 'pc_type': 'intel_music'}
        self.assertEqual(screens_for_node(
            ['com', 'ioc_nhv', 'ioc_phv', 'ioc_mbs', 'web', 'mbs'], node),
            ['com', 'ioc_mbs', 'web', 'mbs'])


@unittest.skipUnless(shutil.which('screen'), 'GNU Screen is required')
class ScreenLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mncl screens ')
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        (self.root / 'config').mkdir()
        sockets = self.root / 'sockets'
        sockets.mkdir(mode=0o700)
        self.env = patch.dict(os.environ, {'HOME': str(self.root), 'SCREENDIR': str(sockets),
                                           'SHELL': '/bin/bash'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.output = contextlib.redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__, None, None, None)
        shutil.copy(node_screens.ROOT / 'config/list_of_screens.conf', self.root / 'config')
        self.specs = yaml.safe_load((node_screens.ROOT / 'config/screen_iocs.yaml').read_text())
        for name, spec in self.specs['iocs'].items():
            binary = self.root / f'fake_{name}_{self.root.name.split()[-1]}'
            shutil.copy('/bin/sleep', binary)
            spec.update(directory=str(self.root), executable=binary.name,
                        command=[str(binary), '120'])
        self.write_specs()
        (self.root / 'config/mbs_nodes.yaml').write_text(yaml.safe_dump({'nodes': [{
            'host_name': socket.gethostname().split('.')[0], 'directory': 'FMF1_MUSIC',
        }]}))
        self.manager = node_screens.ScreenManager(self.root, 'MUSIC')
        self.addCleanup(self.cleanup_screens)

    def write_specs(self):
        (self.root / 'config/screen_iocs.yaml').write_text(yaml.safe_dump(self.specs))

    def cleanup_screens(self):
        self.manager.stop()
        for sessions in self.manager.sessions().values():
            for session in sessions:
                self.manager.screen('-S', session, '-X', 'quit', check=False)

    def running_iocs(self):
        names = {spec['executable'] for spec in self.specs['iocs'].values()}
        return {p.pid: p for p in node_screens.processes().values() if p.executable in names}

    def test_music_upgrades_empty_screens_and_reuses_iocs(self):
        self.manager.screen('-dmS', 'ioc_mbs')
        self.assertEqual(self.manager.open(), [])
        self.assertEqual(set(self.manager.sessions()), set(self.manager.screens))
        first = self.running_iocs()
        self.assertEqual(len(first), 3)
        self.assertEqual(self.manager.open(), [])
        self.assertEqual(self.running_iocs(), first)
        self.assertEqual(self.manager.stop(), [])
        self.assertEqual(self.manager.sessions(), {})
        self.assertEqual(self.running_iocs(), {})
        self.assertEqual(self.manager.stop(), [])

    def test_scifi_only_starts_mbspc_and_preserves_similarly_named_screen(self):
        self.manager.group = 'SCIFI'
        self.manager.screen('-dmS', 'ioc_mbs_backup')
        self.assertEqual(self.manager.open(), [])
        self.assertEqual(set(self.manager.sessions()), {'com', 'mbs', 'web', 'ioc_mbs', 'ioc_mbs_backup'})
        iocs = self.running_iocs()
        self.assertEqual(len(iocs), 1)
        process = next(iter(iocs.values()))
        self.assertEqual(process.executable, self.specs['iocs']['ioc_mbs']['executable'])
        environment = Path(f'/proc/{process.pid}/environ').read_bytes().split(b'\0')
        self.assertIn(b'EPICS_CAS_SERVER_PORT=5064', environment)
        self.assertEqual(self.manager.stop(), [])
        self.assertEqual(set(self.manager.sessions()), {'ioc_mbs_backup'})

    def test_external_ioc_is_neither_duplicated_nor_killed(self):
        self.manager.group = 'PLSCI'
        outside = subprocess.Popen(self.specs['iocs']['ioc_mbs']['command'])
        self.addCleanup(outside.wait)
        self.addCleanup(outside.terminate)
        errors = self.manager.open()
        self.assertEqual(len(errors), 1)
        self.assertIn('already runs outside', errors[0])
        self.assertEqual(set(self.running_iocs()), {outside.pid})
        self.assertEqual(set(self.manager.sessions()), {'com', 'mbs', 'web', 'ioc_mbs'})
        self.assertEqual(self.manager.stop(), [])
        self.assertIsNone(outside.poll())

    def test_missing_ioc_reports_failure_but_opens_other_screens(self):
        self.manager.group = 'TIMESORTER'
        self.manager.iocs['ioc_mbs']['directory'] = str(self.root / 'missing')
        self.manager.iocs['ioc_mbs']['command'] = ['./missing']
        errors = self.manager.open()
        self.assertEqual(len(errors), 1)
        self.assertIn('missing IOC directory or executable', errors[0])
        self.assertEqual(set(self.manager.sessions()), {'com', 'mbs', 'web', 'ioc_mbs'})
        self.assertEqual(self.running_iocs(), {})

    def test_kill_cleans_legacy_hv_screens_on_non_music_node(self):
        self.manager.group = 'SCIFI'
        self.manager.screen('-dmS', 'ioc_nhv')
        self.manager.screen('-dmS', 'ioc_phv')
        self.assertEqual(self.manager.open(), [])
        self.assertEqual(len(self.running_iocs()), 1)
        self.assertIn('ioc_nhv', self.manager.sessions())
        self.manager.active = False  # Disabling startup must still allow explicit cleanup.
        self.assertEqual(self.manager.stop(), [])
        self.assertEqual(self.manager.sessions(), {})

    def test_graceful_exit_and_restart_after_ioc_exits(self):
        self.manager.group = 'TIMESORTER'
        spec = self.manager.iocs['ioc_mbs']
        binary = Path(spec['directory']) / spec['executable']
        shutil.copy('/bin/bash', binary)
        marker = self.root / 'exited'
        spec['command'] = [str(binary), '-c',
                           'while IFS= read -r line; do if [ "$line" = exit ]; then '
                           'touch exited; exit 0; fi; done']
        self.assertEqual(self.manager.open(), [])
        first = self.running_iocs()
        process = next(iter(first.values()))
        self.assertEqual(Path(f'/proc/{process.pid}/cmdline').read_bytes().split(b'\0')[:-1],
                         [arg.encode() for arg in spec['command']])
        session = self.manager.sessions()['ioc_mbs'][0]
        self.manager.screen('-S', session, '-p', node_screens.IOC_WINDOW, '-X', 'stuff', 'exit\r')
        self.manager.wait_for_exit(list(first.values()), 2)
        self.assertTrue(marker.exists(), '\n'.join(path.read_text() for path in (self.root / 'logs').glob('*.log')))
        self.assertEqual(self.running_iocs(), {})
        self.assertEqual(self.manager.open(), [])
        self.assertEqual(len(self.running_iocs()), 1)
        self.assertNotEqual(self.running_iocs(), first)
        marker.unlink()
        self.assertEqual(self.manager.stop(), [])
        self.assertTrue(marker.exists(), '\n'.join(path.read_text() for path in (self.root / 'logs').glob('*.log')))

    def test_group_detected_by_short_hostname(self):
        self.assertEqual(node_screens.ScreenManager(self.root).group, 'MUSIC')


if __name__ == '__main__':
    unittest.main()
