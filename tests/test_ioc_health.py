"""Exercise reboot recovery with a temporary home and simulated logind/systemd."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid

from scripts import ioc_health, node_screens


class IOCHealthTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, HOME=str(home)))
        stack.enter_context(patch.object(ioc_health.socket, 'gethostname', return_value='PC1.domain'))
        self.boot = str(uuid.uuid4())
        self.prior = str(uuid.uuid4())
        stack.enter_context(patch.object(node_screens, 'boot_id', return_value=self.boot))
        self.manager = node_screens.ScreenManager()
        self.manager.host_group = 'SCIFI'
        stack.enter_context(patch.object(node_screens, 'ScreenManager', return_value=self.manager))
        self.marker = self.manager.ioc_marker('ioc_mbs')
        self.marker.parent.mkdir(parents=True)
        self.marker.touch()
        self.record = self.marker.with_suffix('.boot')
        self.record.write_text(self.prior)
        self.linger_record = self.manager.linger_boot_file()
        self.linger = 'yes'
        self.unit = dict(LoadState='loaded', UnitFileState='enabled', ActiveState='inactive',
                         Result='success', **dict.fromkeys(ioc_health.TIMESTAMPS, '0'))
        self.units = {node_screens.ioc_unit('ioc_mbs'): self.unit}
        self.actions = []
        self.commands = stack.enter_context(patch.object(subprocess, 'run', side_effect=self.simulate))

    def simulate(self, args, **kwargs):
        self.assertLessEqual(kwargs['timeout'], 2)
        output = ''
        if args[:2] == ('loginctl', 'show-user'):
            output = self.linger
        elif args[:3] == ('loginctl', '--no-ask-password', 'enable-linger'):
            self.actions.append('linger')
            self.assertEqual(self.linger_record.read_text().strip(), self.boot)
            self.linger = 'yes'
        elif args[:3] == ('systemctl', '--user', 'show'):
            output = '\n\n'.join('\n'.join(f'{k}={v}' for k, v in dict(self.units[key], Id=key).items())
                                 for key in args[5:])
        else:
            self.assertEqual(args, ('systemctl', '--user', '--job-mode=fail', '--no-block',
                                    'start', node_screens.ioc_unit('ioc_mbs')))
            self.assertEqual(self.record.read_text().strip(), self.boot)
            self.actions.append('start')
            self.unit['ActiveState'] = 'activating'
        return subprocess.CompletedProcess(args, 0, stdout=output, stderr='')

    def recover(self):
        return ioc_health.health('pc1', True)

    def test_read_only_emits_one_json_line_and_changes_nothing(self):
        self.manager.host_group = 'MUSIC'
        with contextlib.redirect_stdout(io.StringIO()) as output:
            ioc_health.main([])
        self.assertEqual(len(output.getvalue().splitlines()), 1)
        self.assertEqual(json.loads(output.getvalue()), {
            'host': 'PC1', 'boot_id': self.boot, 'linger': True, 'detail': '', 'started': [],
            'services': {'ioc_mbs': 'inactive', 'ioc_nhv': 'unmanaged', 'ioc_phv': 'unmanaged'}})
        self.assertEqual(self.record.read_text(), self.prior)
        self.assertFalse(self.linger_record.exists())
        self.assertEqual(self.actions, [])

    def test_misdirected_ssh_and_unknown_or_inactive_nodes_cannot_recover(self):
        for host in (None, 'pc2'):
            self.assertIn('--host', ioc_health.health(host, True)['detail'])
        self.manager.active = False
        self.assertTrue(self.recover()['detail'])
        self.manager.active = True
        self.manager.host_group = None
        self.assertTrue(self.recover()['detail'])
        self.commands.assert_not_called()

    def test_only_one_attempt_per_reboot_even_if_systemd_forgets_the_unit(self):
        self.linger = 'no'
        self.linger_record.write_text(self.prior)
        report = self.recover()
        self.assertTrue(report['linger'])
        self.assertEqual(report['started'], ['ioc_mbs'])
        self.assertEqual(report['services'], {'ioc_mbs': 'activating'})
        self.unit['ActiveState'] = 'inactive'
        self.linger = 'no'
        self.assertEqual(self.recover()['started'], [])
        self.assertEqual(self.actions, ['linger', 'start'])

    def test_music_recovery_leaves_an_active_and_a_failed_unit_alone(self):
        self.manager.host_group = 'MUSIC'
        for name, state in [('ioc_phv', 'failed'), ('ioc_nhv', 'active')]:
            self.manager.ioc_marker(name).touch()
            self.manager.record_ioc_boot(name, self.prior)
            self.units[node_screens.ioc_unit(name)] = dict(self.unit, ActiveState=state)
        report = self.recover()
        self.assertEqual(report['services'], {'ioc_phv': 'failed', 'ioc_nhv': 'active',
                                              'ioc_mbs': 'activating'})
        self.assertEqual(report['started'], ['ioc_mbs'])
        self.assertEqual(self.actions, ['start'])

    def test_linger_read_failure_never_starts_an_ioc(self):
        with patch.object(ioc_health, 'read_linger', side_effect=subprocess.TimeoutExpired('loginctl', 1.5)):
            report = self.recover()
        self.assertIsNone(report['linger'])
        self.assertTrue(report['detail'])
        self.assertEqual(report['services'], {'ioc_mbs': 'inactive'})
        self.assertEqual(self.actions, [])
        self.assertEqual(self.recover()['started'], ['ioc_mbs'])

    def test_no_start_without_proof_of_a_new_boot_and_a_fresh_unit(self):
        for field in ioc_health.TIMESTAMPS:
            with self.subTest(field=field), patch.dict(self.unit, {field: '12345'}):
                self.record.write_text(self.prior)
                self.assertEqual(self.recover()['started'], [])
                self.assertEqual(self.record.read_text().strip(), self.boot)
        for settings in (dict(ActiveState='failed'), dict(ActiveState='active'),
                         dict(ActiveState='activating'), dict(UnitFileState='disabled'),
                         dict(LoadState='not-found'), dict(Result='start-limit-hit')):
            with self.subTest(settings=settings), patch.dict(self.unit, settings):
                self.record.write_text(self.prior)
                self.assertEqual(self.recover()['started'], [])
        self.record.unlink()
        self.recover()
        self.assertEqual(self.record.read_text().strip(), self.boot)
        self.record.write_text('broken')
        self.recover()
        self.assertEqual(self.actions, [])

    def test_missing_linger_enrollment_and_unmanaged_services_stay_untouched(self):
        self.linger = 'no'
        self.assertFalse(self.recover()['linger'])
        self.linger_record.write_text(self.prior)
        self.unit['UnitFileState'] = 'disabled'
        self.recover()
        self.marker.unlink()
        self.commands.reset_mock()
        self.assertEqual(self.recover()['services'], {'ioc_mbs': 'unmanaged'})
        self.assertEqual(self.commands.call_count, 1)
        self.assertEqual(self.actions, [])

    def test_linger_denial_is_reported_once_and_never_prompts(self):
        self.linger = 'no'
        self.linger_record.write_text(self.prior)

        def denied(args, **kwargs):
            if 'enable-linger' in args:
                self.assertIn('--no-ask-password', args)
                self.actions.append('denied')
                return subprocess.CompletedProcess(args, 1, stderr='Permission denied')
            return self.simulate(args, **kwargs)

        self.commands.side_effect = denied
        self.assertIn('Permission denied', self.recover()['detail'])
        self.recover()
        self.assertEqual(self.actions, ['denied'])


if __name__ == '__main__':
    unittest.main()
