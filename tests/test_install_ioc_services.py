# Author: Irakli Keshelashvili <i.keshelashvili@gsi.de>
"""Simulate two user managers sharing one home. Never run real systemctl or SSH."""

import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml
from scripts import install_ioc_services as installer, node_screens


class UserServiceTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=''))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.config = home / '.config'
        self.root = home / 'sfrs-mncl'
        (self.root / 'config').mkdir(parents=True)
        (self.root / 'systemd').symlink_to(node_screens.ROOT / 'systemd')
        shutil.copy(node_screens.ROOT / 'config/list_of_screens.conf', self.root / 'config')
        specs = yaml.safe_load((node_screens.ROOT / 'config/screen_iocs.yaml').read_text())
        for spec in specs['iocs'].values():
            spec.update(directory='/bin', command=['true'])
        (self.root / 'config/screen_iocs.yaml').write_text(yaml.safe_dump(specs))
        nodes = [dict(host_name='pc1', directory='FPF4_SCIFI1'),
                 dict(host_name='pc2', directory='FMF1_MUSIC'),
                 dict(host_name='pc3', directory='FMF2_PLSCI', active=False)]
        (self.root / 'config/mbs_nodes.yaml').write_text(yaml.safe_dump({'nodes': nodes}))
        self.hostname = stack.enter_context(patch.object(node_screens.socket, 'gethostname',
                                                        return_value='PC1.domain'))
        self.run = stack.enter_context(patch.object(installer, 'run', return_value='yes'))
        self.pids = stack.enter_context(patch.object(installer.ioc_service, 'ioc_pids', return_value=set()))
        self.sessions = stack.enter_context(patch.object(node_screens.ScreenManager, 'sessions', return_value={}))
        self.manager = node_screens.ScreenManager(self.root)

    def test_only_selected_hosts_and_instances_are_enabled_in_shared_home(self):
        installer.install(self.manager)
        unit = 'sfrs-ioc@ioc_mbs.service'
        self.run.assert_any_call('systemctl', '--user', 'enable', '--now', unit)
        self.assertTrue((self.config / 'sfrs-mncl/iocs/PC1/ioc_mbs').is_file())
        self.assertEqual(self.manager.linger_boot_file().read_text().strip(), node_screens.boot_id())
        self.assertEqual(self.manager.ioc_marker('ioc_mbs').with_suffix('.boot').read_text().strip(),
                         node_screens.boot_id())
        template = (self.config / 'systemd/user/sfrs-ioc@.service').read_text()
        self.assertIn('ConditionPathExists=%h/.config/sfrs-mncl/iocs/%l/%i', template)
        self.assertIn('Restart=always', template)
        self.assertIn('RestartPreventExitStatus=78', template)

        self.hostname.return_value = 'pc2'
        music = node_screens.ScreenManager(self.root)
        self.assertEqual(music.managed_iocs(), [])
        installer.install(music, mbs_only=True)
        self.assertEqual(music.managed_iocs(), ['ioc_mbs'])
        installer.install(music)
        self.assertEqual(set(music.managed_iocs()), {'ioc_mbs', 'ioc_nhv', 'ioc_phv'})
        self.assertEqual(self.manager.managed_iocs(), ['ioc_mbs'])

    def test_project_install_is_scoped_to_one_eligible_ioc_and_checkout(self):
        self.hostname.return_value = 'PC2'
        music = node_screens.ScreenManager(self.root)
        for name in ('ioc_phv', 'ioc_nhv', 'ioc_mbs'):
            directory = self.root / name
            directory.mkdir()
            (directory / 'run.sh').symlink_to('/bin/true')
            music.iocs[name].update(directory=str(directory), command=['run.sh'])
        with patch.object(Path, 'cwd', return_value=self.root / 'ioc_phv'):
            installer.install(music, project_ioc='ioc_phv', dry_run=True)
            self.assertFalse(self.config.exists())
            with self.assertRaisesRegex(RuntimeError, 'configured for'):
                installer.install(music, project_ioc='ioc_nhv')
            with self.assertRaisesRegex(RuntimeError, 'No eligible'):
                installer.install(self.manager, project_ioc='ioc_phv')
            installer.install(music, project_ioc='ioc_phv')
        self.assertEqual(music.managed_iocs(), ['ioc_phv'])
        self.run.assert_any_call('systemctl', '--user', 'enable', '--now',
                                 'sfrs-ioc@ioc_phv.service')
        with patch.object(Path, 'cwd', return_value=self.root / 'ioc_nhv'):
            installer.install(music, project_ioc='ioc_nhv')
        self.assertEqual(set(music.managed_iocs()), {'ioc_phv', 'ioc_nhv'})
        self.run.assert_any_call('systemctl', '--user', 'enable', '--now',
                                 'sfrs-ioc@ioc_nhv.service')
        self.assertFalse(music.ioc_marker('ioc_mbs').exists())

    def test_group_override_cannot_authorize_new_services(self):
        for host in ('pc3', 'unknown'):
            self.hostname.return_value = host
            with self.assertRaisesRegex(RuntimeError, 'No eligible'):
                installer.install(node_screens.ScreenManager(self.root, 'MUSIC'))
        self.run.assert_not_called()
        self.assertFalse(self.config.exists())

    def test_linger_preflight_and_dry_run_never_write_files(self):
        self.run.return_value = 'no'
        with self.assertRaisesRegex(RuntimeError, 'enable-linger'):
            installer.install(self.manager)
        with contextlib.redirect_stderr(io.StringIO()) as warnings:
            installer.install(self.manager, allow_no_linger=True, dry_run=True)
        self.assertIn('logout', warnings.getvalue())
        self.assertFalse(self.config.exists())
        with contextlib.redirect_stderr(io.StringIO()):
            installer.install(self.manager, allow_no_linger=True)
        self.assertFalse(self.manager.linger_boot_file().exists())

    def test_unmanaged_instances_block_install_but_owned_ioc_allows_reinstall(self):
        self.pids.return_value = {123}
        with self.assertRaisesRegex(RuntimeError, '123'):
            installer.install(self.manager)
        self.assertFalse(self.config.exists())
        self.pids.return_value = set()
        installer.install(self.manager)
        self.sessions.return_value = {'ioc_mbs': ['80.ioc_mbs']}
        self.pids.return_value = {123}
        snapshot = {80: node_screens.Process(80, 77, '1', 'screen'),
                    123: node_screens.Process(123, 80, '2', 'mbspc')}
        with patch.object(node_screens, 'processes', return_value=snapshot):
            self.run.side_effect = lambda *args: '77' if 'MainPID' in args else 'yes'
            installer.install(self.manager, dry_run=True)
            self.run.side_effect = lambda *args: '78' if 'MainPID' in args else 'yes'
            with self.assertRaisesRegex(RuntimeError, '123'):
                installer.install(self.manager, dry_run=True)

    def test_screen_helpers_never_fall_back_to_a_second_launcher(self):
        installer.install(self.manager)
        manager = self.manager
        manager.screens = ['ioc_mbs']
        unit = 'sfrs-ioc@ioc_mbs.service'
        with patch.object(manager, 'screen') as screen, patch.object(manager, 'start_ioc') as launch, \
                patch.object(subprocess, 'run') as run:
            self.assertEqual(manager.open(console=True), [])
            run.assert_not_called()
            run.return_value = subprocess.CompletedProcess([], 1, stderr='No user bus')
            self.assertIn('No user bus', manager.open()[0])
            self.assertEqual(run.call_args.args[0], ['systemctl', '--user', 'start', unit])
            self.sessions.return_value = {'ioc_mbs': ['80.ioc_mbs']}
            self.assertIn('No user bus', manager.stop()[0])
            self.assertEqual(run.call_args.args[0], ['systemctl', '--user', 'stop', unit])
            launch.assert_not_called()
            screen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
