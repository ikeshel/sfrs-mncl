"""Desktop polling without real SSH connections, services, or EPICS traffic."""

import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package'))
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import ioc_monitor


class NodeCheckTests(unittest.TestCase):
    def setUp(self):
        self.recovery = threading.Event()
        self.report = dict(host='PC1', services={'ioc_mbs': 'active'}, linger=True, started=[])
        self.ssh = patch.object(ioc_monitor.subprocess, 'run')
        self.pv = patch.object(ioc_monitor, 'probe_uptime', return_value=(True, 'MBSPC uptime: 1h'))
        self.run = self.ssh.start()
        self.probe = self.pv.start()
        self.addCleanup(self.ssh.stop)
        self.addCleanup(self.pv.stop)

    def check(self, code=0, error='', body=None):
        output = 'Welcome\n' + json.dumps(self.report) if body is None else body
        self.run.return_value = subprocess.CompletedProcess([], code, output, error)
        return ioc_monitor.check_node('pc1.domain', self.recovery)

    def test_only_recovery_mode_requests_a_start_check_on_expected_host(self):
        state, detail = self.check()
        self.assertEqual(state, 'healthy')
        self.assertIn('Lingering: yes', detail)
        command = self.run.call_args.args[0]
        self.assertEqual(command[-2], 'ikeshel@pc1.domain')
        self.assertIn('--host pc1', command[-1])
        self.assertNotIn('--recover', command[-1])
        self.assertIn('BatchMode=yes', command)
        self.probe.assert_called_once_with('pc1.domain', music=False)
        self.recovery.set()
        self.report.update(started=['ioc_mbs'], services={'ioc_mbs': 'activating'})
        state, detail = self.check()
        self.assertIn('--recover', self.run.call_args.args[0][-1])
        self.assertEqual(state, 'unavailable')
        self.assertIn('Requested start', detail)

    def test_states_combine_reachability_service_state_and_pv_read(self):
        self.report['services'].update(ioc_nhv='unmanaged', ioc_phv='active')
        self.assertEqual(self.check()[0], 'healthy')
        self.report['services']['ioc_phv'] = 'failed'
        self.assertEqual(self.check()[0], 'unavailable')
        self.assertEqual(self.check(255, 'Permission denied')[0], 'healthy')
        self.probe.return_value = (False, 'MBSPC timeout')
        self.assertEqual(self.check()[0], 'unavailable')
        self.assertEqual(self.check(255, 'Permission denied')[0], 'unavailable')
        self.assertEqual(self.check(255, 'No route to host')[0], 'offline')
        self.run.side_effect = subprocess.TimeoutExpired('ssh', 12)
        self.assertEqual(self.check()[0], 'offline')

    def test_bad_config_and_mismatched_response(self):
        ioc_monitor.check_node('invalid; hostname', self.recovery)
        self.run.assert_not_called()
        self.probe.assert_not_called()
        self.report['host'] = 'other-pc'
        self.assertIn('mismatched', self.check()[1])
        self.assertIn('Invalid', self.check(body='')[1])


class MonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_background_poll_skips_inactive_duplicates_and_overlapping_requests(self):
        monitor = ioc_monitor.IocMonitor([dict(host_name='pc1'), dict(host_name='PC1'),
                                         dict(host_name='planned', active=False)])
        self.addCleanup(monitor.stop)
        updates = []
        busy = []
        monitor.status_changed.connect(lambda *args: updates.append(args))
        monitor.busy_changed.connect(busy.append)
        worker_ids = []

        def fake_probe(host, recovery, music):
            worker_ids.append(threading.get_ident())
            return 'healthy', 'OK'

        with patch.object(ioc_monitor, 'check_node', side_effect=fake_probe) as probe:
            monitor.start()
            monitor.refresh()
            deadline = time.monotonic() + 2
            while not updates and time.monotonic() < deadline:
                QTest.qWait(20)
            probe.assert_called_once_with('pc1', monitor.recovery, False)
            self.assertNotIn(threading.get_ident(), worker_ids)
            self.assertEqual(updates, [('pc1', 'healthy', 'OK')])
            self.assertEqual(busy, [True, False])
            self.assertTrue(monitor.timer.isActive())
            monitor.stop()
            monitor.refresh()
            self.assertFalse(monitor.timer.isActive())
            self.assertEqual(probe.call_count, 1)


if __name__ == '__main__':
    unittest.main()
