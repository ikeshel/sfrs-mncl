"""Console selection and placement regressions with no desktop or SSH side effects.

Author: Irakli Keshelashvili <i.keshelashvili@gsi.de>
"""

import contextlib
import io
import subprocess
import unittest
from unittest.mock import patch

from scripts import konsole_manager as consoles


class ConsoleConfigurationTests(unittest.TestCase):
    def test_console_config_uses_final_scifi_host_assignments(self):
        nodes, screens = consoles.load_config()
        scifi_hosts = {node['directory']: host for host, node in nodes.items()
                       if node.get('sfrs_detectore') == 'SCIFI'}
        self.assertEqual(scifi_hosts, {
            'FPF2_SCIFI1': 'x86l-232',
            'FPF2_SCIFI2': 'x86l-233',
            'FPF3_SCIFI1': 'x86l-234',
            'FPF4_SCIFI1': 'x86l-235',
            'FPF4_SCIFI2': 'x86l-237',
            'FMF1_SCIFI1': 'x86l-245',
            'FMF1_SCIFI2': 'x86l-246',
            'FMF2_SCIFI1': 'x86l-247',
            'FMF2_SCIFI2': 'x86l-248',
            'FMF3_SCIFI1': 'x86l-249',
            'FMF3_SCIFI2': 'x86l-250',
            'FHF1_SCIFI1': 'x86l-251',
            'FHF1_SCIFI2': 'x86l-252',
            'FHF1_SCIFI3': 'x86l-253',
        })
        self.assertIn('ioc_mbs', screens)
        with contextlib.chdir('/tmp'):
            self.assertEqual(consoles.load_config(), (nodes, screens))

    def test_monitors_and_current_workarea_include_offsets(self):
        monitors = consoles.parse_monitors('''DP-1 connected primary 2560x1440+1920+0 (normal)
DP-2 connected 1920x1080+0+360 (normal)
HDMI-1 connected (normal)
HDMI-2 disconnected (normal)
''')
        self.assertEqual(monitors, [consoles.Rect(1920, 0, 2560, 1440), consoles.Rect(0, 360, 1920, 1080)])
        area = consoles.parse_workarea('''0 - DG: 4480x1440 VP: 0,0 WA: 0,0 4480x1440 One
1 * DG: 4480x1440 VP: 0,0 WA: 0,24 4480x1372 Two
''')
        self.assertEqual(area, consoles.Rect(0, 24, 4480, 1372))
        self.assertEqual(monitors[0].intersection(area), consoles.Rect(1920, 24, 2560, 1372))
        self.assertEqual(monitors[1].intersection(area), consoles.Rect(0, 360, 1920, 1036))

    def test_many_nodes_stay_inside_individual_monitors(self):
        nodes = {f'node-{i}': {'directory': f'FMF{i}_MUSIC' if i % 3 == 0 else f'FPF{i}_SCIFI1'}
                 for i in range(50)}
        screens = ['mbs', 'web', 'com', 'ioc_nhv', 'ioc_phv', 'ioc_mbs']
        monitors = [consoles.Rect(-1600, 20, 1600, 880), consoles.Rect(320, 100, 2560, 1300)]
        positions = consoles.console_positions(nodes, screens, monitors)
        for (host, screen), rect in positions.items():
            self.assertTrue(any(area.intersection(rect) == rect for area in monitors), (host, screen, rect))
            self.assertGreater(rect.w, 0)
            self.assertGreater(rect.h, 0)
        self.assertIn(('node-0', 'ioc_nhv'), positions)
        self.assertNotIn(('node-1', 'ioc_nhv'), positions)
        self.assertNotEqual(positions[('node-1', 'mbs')], positions[('node-1', 'ioc_mbs')])

    def test_window_matching_does_not_confuse_screen_suffixes(self):
        result = subprocess.CompletedProcess([], 0, '''0x001 1 machine ikeshel@x86l-207_mbs_backup — Konsole
0x002 1 machine ikeshel@x86l-207_mbs — Konsole
''', '')
        with patch.object(consoles, 'run', return_value=result):
            self.assertEqual(consoles.find_window('ikeshel@x86l-207_mbs'), '0x002')
            self.assertIsNone(consoles.find_window('ikeshel@x86l-207_com'))


class ConsoleCommandTests(unittest.TestCase):
    def setUp(self):
        self.nodes = {
            'x86l-260': {'directory': 'FMF1_MUSIC'},
            'x86l-207': {'directory': 'FPF2_SCIFI1'},
            'x86l-208': {'directory': 'FPF2_PLSCI', 'active': False},
        }
        self.screens = ['mbs', 'web', 'com', 'ioc_mbs', 'ioc_nhv', 'ioc_phv']
        self.patches = contextlib.ExitStack()
        self.addCleanup(self.patches.close)
        self.patches.enter_context(patch.object(consoles, 'load_config', return_value=(self.nodes, self.screens)))
        self.geometry = self.patches.enter_context(patch.object(consoles, 'get_monitor_workareas',
                                                               return_value=[consoles.Rect(0, 0, 1920, 1040)]))
        self.find = self.patches.enter_context(patch.object(consoles, 'find_window', return_value=None))
        self.real_open = consoles.open_konsol
        self.open = self.patches.enter_context(patch.object(consoles, 'open_konsol'))
        self.wait = self.patches.enter_context(patch.object(consoles, 'wait_for_window', return_value='0x123'))
        self.move = self.patches.enter_context(patch.object(consoles, 'move_window'))
        self.run = self.patches.enter_context(patch.object(consoles, 'run'))

    def test_scifi_opens_only_applicable_consoles(self):
        result = consoles.main(['--nodes', 'x86l-207', '--screens', ','.join(self.screens), '--open'])
        self.assertEqual(result, 0)
        self.assertEqual([call.args[2] for call in self.open.call_args_list], ['mbs', 'web', 'com', 'ioc_mbs'])
        self.assertTrue(all(call.args[3] == 'SCIFI' for call in self.open.call_args_list))
        self.assertEqual(len({call.args[1] for call in self.move.call_args_list}), 4)

    def test_music_opens_all_ioc_consoles(self):
        result = consoles.main(['--nodes', 'x86l-260', '--screens', 'ioc_mbs,ioc_nhv,ioc_phv', '--open'])
        self.assertEqual(result, 0)
        self.assertEqual([call.args[2] for call in self.open.call_args_list], ['ioc_mbs', 'ioc_nhv', 'ioc_phv'])

    def test_all_uses_current_yaml_nodes_and_each_nodes_applicable_screens(self):
        self.assertEqual(consoles.main(['--nodes', 'all', '--screens', 'all', '--open']), 0)
        opened = {(call.args[1], call.args[2]) for call in self.open.call_args_list}
        expected = {('ikeshel@x86l-260', screen) for screen in self.screens}
        expected.update(('ikeshel@x86l-207', screen) for screen in ['mbs', 'web', 'com', 'ioc_mbs'])
        self.assertEqual(opened, expected)

    def test_explicit_inactive_open_fails_before_desktop_queries(self):
        error = io.StringIO()
        with contextlib.redirect_stderr(error), self.assertRaises(SystemExit) as result:
            consoles.main(['--nodes', 'x86l-208', '--screens', 'mbs', '--open'])
        self.assertEqual(result.exception.code, 2)
        self.assertIn('Nodes are inactive', error.getvalue())
        self.geometry.assert_not_called()
        self.find.assert_not_called()
        self.open.assert_not_called()

    def test_inactive_toggle_only_closes_existing_windows(self):
        self.assertEqual(consoles.main(['--nodes', 'x86l-208', '--screens', 'mbs', '--toggle']), 1)
        self.open.assert_not_called()
        self.find.return_value = '0x456'
        self.assertEqual(consoles.main(['--nodes', 'x86l-208', '--screens', 'mbs', '--toggle']), 0)
        self.run.assert_called_once_with(['wmctrl', '-i', '-c', '0x456'])

    def test_close_cleans_old_hv_console_without_geometry_query(self):
        self.find.return_value = '0x456'
        self.assertEqual(consoles.main(['--nodes', 'x86l-207', '--screens', 'ioc_nhv', '--close']), 0)
        self.geometry.assert_not_called()
        self.open.assert_not_called()
        self.run.assert_called_once_with(['wmctrl', '-i', '-c', '0x456'])

    def test_existing_console_is_recovered_without_duplicate_process(self):
        self.find.return_value = '0x456'
        self.assertEqual(consoles.main(['--nodes', 'x86l-207', '--screens', 'mbs', '--open']), 0)
        self.open.assert_not_called()
        self.wait.assert_not_called()
        self.move.assert_called_once()
        self.run.assert_called_once_with(['wmctrl', '-i', '-R', '0x456'])

    def test_geometry_failure_does_not_prevent_console_start(self):
        self.geometry.side_effect = RuntimeError('No monitor geometry')
        self.assertEqual(consoles.main(['--nodes', 'x86l-207', '--screens', 'mbs', '--open']), 0)
        self.open.assert_called_once()
        self.move.assert_not_called()

    def test_unknown_node_fails_visibly_before_desktop_queries(self):
        error = io.StringIO()
        with contextlib.redirect_stderr(error), self.assertRaises(SystemExit) as result:
            consoles.main(['--nodes', 'x86l-missing', '--screens', 'mbs', '--open'])
        self.assertEqual(result.exception.code, 2)
        self.assertIn('Nodes not configured in mbs_nodes.yaml: x86l-missing', error.getvalue())
        self.geometry.assert_not_called()
        self.open.assert_not_called()

    def test_open_command_passes_group_to_remote_preparation(self):
        # Call the real launcher while replacing Popen, so no SSH is launched.
        with patch('subprocess.Popen') as popen:
            self.real_open('ikeshel@x86l-207_ioc_mbs', 'ikeshel@x86l-207', 'ioc_mbs', 'SCIFI')
            command = popen.call_args.args[0]
            self.assertEqual(command[0], 'konsole')
            self.assertIn('check_screens.csh --group SCIFI --console', command[-1])
            self.assertIn('screen -dr ioc_mbs', command[-1])


if __name__ == '__main__':
    unittest.main()
