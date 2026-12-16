"""Exercise the IOC supervisor CLI with a private Screen and a fake IOC."""

import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('screen'), 'GNU Screen is required')
class IOCServiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name)
        project = home / 'sfrs-mncl'
        scripts = project / 'scripts'
        scripts.mkdir(parents=True)
        for name in ('ioc_service.py', 'node_screens.py'):
            shutil.copy(ROOT / 'scripts' / name, scripts)
        (project / 'package').symlink_to(ROOT / 'package', target_is_directory=True)
        self.project = project
        self.cli = [sys.executable, 'scripts/ioc_service.py']

        # A unique executable name keeps the real /proc checks local to this test.
        self.ioc = home / 'fake ioc'
        self.ioc.mkdir()
        self.binary = self.ioc / f'ioc_{home.name}'
        shutil.copy('/bin/bash', self.binary)
        (self.ioc / 'st.cmd').write_text('''
echo "$$ $EPICS_CAS_SERVER_PORT" >> started
while IFS= read -r line; do
    case "$line" in
        exit) echo "$$" >> exited; exit 0 ;;
        crash) exit 42 ;;
    esac
done
''')
        config = project / 'config'
        config.mkdir()
        shutil.copy(ROOT / 'config/list_of_screens.conf', config)
        node = {'host_name': socket.gethostname(), 'directory': 'FPF2_SCIFI1'}
        (config / 'mbs_nodes.yaml').write_text(yaml.safe_dump({'nodes': [node]}))
        spec = {'directory': '~/fake ioc', 'executable': self.binary.name,
                'command': [f'./{self.binary.name}', 'st.cmd'],
                'environment': {'EPICS_CAS_SERVER_PORT': '5064'}}
        (config / 'screen_iocs.yaml').write_text(yaml.safe_dump({'iocs': {'ioc_mbs': spec}}))

        self.sockets = home / 'sockets'
        self.sockets.mkdir(mode=0o700)
        runtime = home / 'runtime'
        runtime.mkdir(mode=0o700)
        self.env = dict(PATH=os.environ['PATH'], HOME=str(home), SCREENDIR=str(self.sockets),
                        XDG_RUNTIME_DIR=str(runtime), SHELL='/bin/bash')
        self.notify = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(self.notify.close)
        self.notify.bind(str(runtime / 'notify'))
        self.notify.settimeout(8)
        self.addCleanup(self.close_screens)

    def close_screens(self):
        for session in self.sockets.glob('*.ioc_mbs'):
            subprocess.run(['screen', '-S', session.name, '-X', 'quit'], env=self.env, timeout=5)

    def screen(self, *args):
        return subprocess.run(['screen', *args], cwd=self.project, env=self.env, check=True,
                              timeout=5, stdout=subprocess.PIPE, text=True).stdout

    def invoke(self, action, expected=0):
        result = subprocess.run([*self.cli, action, 'ioc_mbs'], cwd=self.project, env=self.env,
                                timeout=8, capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)

    def start(self):
        env = dict(self.env, NOTIFY_SOCKET=self.notify.getsockname())
        runner = subprocess.Popen([*self.cli, 'run', 'ioc_mbs'], cwd=self.project, env=env)
        self.addCleanup(runner.wait, timeout=5)
        self.addCleanup(runner.terminate)
        self.assertIn(b'READY=1', self.notify.recv(4096).splitlines())
        self.assertIsNone(runner.poll())
        self.assertEqual(len(list(self.sockets.glob('*.ioc_mbs'))), 1)
        return runner

    def test_ready_duplicate_refusal_and_graceful_stop(self):
        runner = self.start()
        self.invoke('run', expected=os.EX_CONFIG)
        self.assertIsNone(runner.poll())
        self.invoke('stop')
        self.assertEqual(runner.wait(timeout=5), 0)
        self.assertFalse(list(self.sockets.glob('*.ioc_mbs')))
        pid = (self.ioc / 'exited').read_text().strip()
        self.assertEqual((self.ioc / 'started').read_text(), f'{pid} 5064\n')
        self.invoke('stop')

    def test_unmanaged_ioc_is_neither_duplicated_nor_stopped(self):
        with subprocess.Popen([self.binary, '-c', 'read line'], stdin=subprocess.PIPE) as outside:
            self.invoke('run', expected=os.EX_CONFIG)
            self.invoke('stop')
            self.assertIsNone(outside.poll())
            self.assertFalse((self.ioc / 'started').exists())

    def test_existing_unmanaged_screen_is_preserved(self):
        self.screen('-dmS', 'ioc_mbs', '/bin/sleep', '60')
        sessions = list(self.sockets.glob('*.ioc_mbs'))
        self.assertEqual(len(sessions), 1)
        self.invoke('run', expected=os.EX_CONFIG)
        self.invoke('stop')
        self.assertEqual(list(self.sockets.glob('*.ioc_mbs')), sessions)
        self.assertFalse((self.ioc / 'started').exists())

    def test_ioc_failure_releases_session_for_relaunch(self):
        runner = self.start()
        # A second window keeps Screen alive even when the IOC has crashed.
        self.screen('-S', 'ioc_mbs', '-X', 'screen', '-t', 'extra', '/bin/sleep', '30')
        self.assertIn('extra', self.screen('-S', 'ioc_mbs', '-Q', 'windows'))
        self.screen('-S', 'ioc_mbs', '-p', 'mncl-ioc', '-X', 'stuff', 'crash\r')
        self.assertEqual(runner.wait(timeout=5), 1)
        self.assertFalse(list(self.sockets.glob('*.ioc_mbs')))
        replacement = self.start()
        self.invoke('stop')
        self.assertEqual(replacement.wait(timeout=5), 0)
        self.assertEqual(len((self.ioc / 'started').read_text().splitlines()), 2)


if __name__ == '__main__':
    unittest.main()
