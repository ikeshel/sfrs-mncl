"""Verify the read-only MBSPC query with no EPICS installation or network."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package'))
from epics_health import probe_uptime


class UptimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(os.environ, HOME=temp.name, PATH=temp.name, EPICS_CA_AUTO_ADDR_LIST='YES',
                         EPICS_CA_ADDR_LIST='other', EPICS_CA_NAME_SERVERS='gateway', clear=True)
        env.start()
        self.addCleanup(env.stop)
        runner = patch('epics_health.subprocess.run')
        self.run = runner.start()
        self.addCleanup(runner.stop)
        self.caget = self.home / 'caget'
        self.caget.touch(mode=0o700)
        self.pv = 'SFRS:X86L-235:MBSPC:UPTIME'
        self.sample = f'{self.pv}       2026-12-16 12:34:56.123456 4.32e+03  \n'
        self.run.return_value = subprocess.CompletedProcess([], 0, self.sample, '')

    def test_scoped_query_and_valid_uptime(self):
        host = 'x86l-235.example'
        self.assertEqual(probe_uptime(host), (True, 'MBSPC uptime: 1h 12m'))
        args, kwargs = self.run.call_args
        self.assertEqual(args[0], [str(self.caget), '-a', '-w', '2', self.pv])
        self.assertEqual(kwargs['env']['EPICS_CA_ADDR_LIST'], host + ':5064')
        self.assertEqual(kwargs['env']['EPICS_CA_AUTO_ADDR_LIST'], 'NO')
        self.assertNotIn('EPICS_CA_NAME_SERVERS', kwargs['env'])
        self.assertEqual(os.environ['EPICS_CA_ADDR_LIST'], 'other')
        self.assertEqual(os.environ['EPICS_CA_NAME_SERVERS'], 'gateway')

    def test_music_searches_both_mbspc_ports_in_one_request(self):
        pv = 'SFRS:X86L-260:MBSPC:UPTIME'
        self.run.return_value.stdout = self.sample.replace(self.pv, pv)
        self.assertTrue(probe_uptime('x86l-260', music=True)[0])
        self.run.assert_called_once()
        args, kwargs = self.run.call_args
        self.assertEqual(args[0][-1], pv)
        self.assertEqual(kwargs['env']['EPICS_CA_ADDR_LIST'], 'x86l-260:5064 x86l-260:5068')

    def test_desktop_launcher_fallbacks(self):
        self.caget.unlink()
        self.assertIsNone(probe_uptime('x86l-235')[0])
        self.run.assert_not_called()
        for base, arch in [(self.home / 'EPICS/base-7.0.10', 'linux-x86_64'),
                           (self.home / 'local', 'custom-arch')]:
            if arch == 'custom-arch':
                os.environ.update(EPICS_BASE=str(base), EPICS_HOST_ARCH=arch)
            command = base / 'bin' / arch / 'caget'
            command.parent.mkdir(parents=True)
            command.touch(mode=0o700)
            self.assertTrue(probe_uptime('x86l-235')[0])
            args, kwargs = self.run.call_args
            self.assertEqual(args[0][0], str(command))
            self.assertEqual(kwargs['env']['LD_LIBRARY_PATH'], str(base / 'lib' / arch))

    def test_bad_samples_and_alarm(self):
        result = self.run.return_value
        for value in ('nan', 'inf', '-1', '123 READ INVALID', 'bad', '1 2'):
            with self.subTest(value=value):
                result.stdout = self.sample.replace('4.32e+03', value)
                state, detail = probe_uptime('x86l-235')
                self.assertIs(state, False)
                if 'INVALID' in value:
                    self.assertIn('READ/INVALID', detail)
        for output in ('', self.sample.replace('12:34:56', 'abc'), self.sample.replace('235', '236'),
                       f'{self.pv} *** Not connected (PV not found)'):
            result.stdout = output
            self.assertIs(probe_uptime('x86l-235')[0], False)

    def test_execution_errors(self):
        self.assertIs(probe_uptime('x86l-235 other')[0], False)
        self.run.assert_not_called()
        self.run.return_value = subprocess.CompletedProcess([], 1, '', 'read failed')
        self.assertEqual(probe_uptime('x86l-235'), (False, 'MBSPC uptime: read failed'))
        self.run.side_effect = subprocess.TimeoutExpired('caget', 5)
        self.assertIs(probe_uptime('x86l-235')[0], False)
        self.run.side_effect = FileNotFoundError()
        self.assertIsNone(probe_uptime('x86l-235')[0])


if __name__ == '__main__':
    unittest.main()
