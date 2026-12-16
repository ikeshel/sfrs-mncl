#!/usr/bin/env python3
"""Create node screens and manage their foreground IOCs on the remote Linux PC.

Author: Irakli Keshelashvili <i.keshelashvili@gsi.de>
"""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'package'))
from node_groups import NODE_GROUPS, node_group
from screen_config import screens_for_group

IOC_WINDOW = 'mncl-ioc'


def ioc_unit(name):
    return f'sfrs-ioc@{name}.service'


def boot_id():
    return str(uuid.UUID(Path('/proc/sys/kernel/random/boot_id').read_text().strip()))


def record_boot(path, current_boot):
    """Keep the previous boot across network boots, even with multiple readers."""
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as tmp:
        tmp.write(current_boot + '\n')
    Path(tmp.name).replace(path)


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    started: str
    executable: str


def processes(pids=None):
    """Read only this user's processes, including PID birth times for safe signals."""
    result = {}
    paths = (Path('/proc').glob('[0-9]*') if pids is None
             else (Path('/proc') / str(pid) for pid in pids))
    for path in paths:
        try:
            if path.stat().st_uid != os.getuid():
                continue
            fields = (path / 'stat').read_text().rsplit(')', 1)[1].split()
            executable = os.readlink(path / 'exe').removesuffix(' (deleted)')
            pid = int(path.name)
            result[pid] = Process(pid, int(fields[1]), fields[19], Path(executable).name)
        except (OSError, ValueError, IndexError):
            continue  # Processes can exit while /proc is being read.
    return result


def belongs_to(process, ancestor, snapshot):
    seen = set()
    while process and process.pid not in seen:
        if process.parent == ancestor:
            return True
        seen.add(process.pid)
        process = snapshot.get(process.parent)
    return False


def still_running(process, snapshot):
    current = snapshot.get(process.pid)
    return current is not None and (current.started, current.executable) == (
        process.started, process.executable)


@contextmanager
def lifecycle_lock(timeout=15):
    # Serialize startup from several consoles/managers for the same login account.
    # A network home may be shared by all of the readout PCs.
    directory = Path.home() / '.cache/sfrs-mncl' / socket.gethostname().split('.')[0]
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'screens.lock').open('w') as lock:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RuntimeError('Another screen operation is still running; retry shortly.')
                time.sleep(0.1)
        yield


class ScreenManager:
    def __init__(self, root=ROOT, group=None):
        self.root = Path(root)
        self.screens = []
        for line in (self.root / 'config/list_of_screens.conf').read_text().splitlines():
            fields = shlex.split(line, comments=True)
            if fields:
                name = fields[0]
                if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
                    raise ValueError(f'Invalid screen name: {name}')
                if name not in self.screens:
                    self.screens.append(name)
        self.iocs = yaml.safe_load((self.root / 'config/screen_iocs.yaml').read_text())['iocs']
        self.host = socket.gethostname().split('.')[0]
        nodes = yaml.safe_load((self.root / 'config/mbs_nodes.yaml').read_text())['nodes']
        node = next((node for node in nodes
                     if node['host_name'].split('.')[0].lower() == self.host.lower()), None)
        self.active = node.get('active', True) if node else True
        self.host_group = node_group(node) if node else None
        self.group = group if group is not None else self.host_group

    def ioc_names(self):
        """Only the physical node's assignment can authorize a user service."""
        if not self.active or self.host_group is None:
            return []
        return [name for name in screens_for_group(self.screens, self.host_group)
                if name in self.iocs and self.host_group in self.iocs[name].get('groups', NODE_GROUPS)]

    def ioc_marker(self, name):
        # Match the template's ConditionPathExists, including hostname case.
        return Path.home() / '.config/sfrs-mncl/iocs' / self.host / name

    def managed_iocs(self):
        return [name for name in self.iocs if self.ioc_marker(name).is_file()]

    def record_ioc_boot(self, name, current_boot):
        record_boot(self.ioc_marker(name).with_suffix('.boot'), current_boot)

    def linger_boot_file(self):
        return self.ioc_marker('linger.boot')

    @staticmethod
    def service_action(action, names):
        if not names:
            return []
        units = [ioc_unit(name) for name in names]
        try:
            result = subprocess.run(['systemctl', '--user', action, *units],
                                    text=True, capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as error:
            return [f'Cannot {action} IOC services: {error}']
        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip()
            return [f"Cannot {action} {' '.join(units)}: {detail}"]
        return []

    def screen(self, *args, check=True):
        result = subprocess.run(['screen', *args], capture_output=True, text=True, timeout=5,
                                env={**os.environ, 'LC_ALL': 'C'})
        if check and result.returncode:
            raise RuntimeError(f"screen {' '.join(args)}: {result.stderr.strip() or result.stdout.strip()}")
        return result.stdout

    def sessions(self):
        # Match complete names: ioc_mbs must never select ioc_mbs_backup.
        output = self.screen('-ls', check=False)
        result = {}
        for session, name in re.findall(r'^\s*(\d+\.([^\s]+))\s+.*\((?:Attached|Detached)\)', output, re.M):
            result.setdefault(name, []).append(session)
        return result

    def ioc_window_exists(self, session):
        windows = self.screen('-S', session, '-Q', 'windows', check=False)
        return IOC_WINDOW in windows.split()

    def start_ioc(self, name, spec, session):
        snapshot = processes()
        running = [p for p in snapshot.values() if p.executable == spec['executable']]
        session_pid = int(session.split('.')[0])
        if running:
            if all(belongs_to(p, session_pid, snapshot) for p in running):
                print(f'{name}: IOC already running')
                return
            raise RuntimeError(f"{name}: {spec['executable']} already runs outside this screen; "
                               'stop or migrate that instance before starting another.')
        if self.ioc_window_exists(session):
            raise RuntimeError(f'{name}: existing {IOC_WINDOW} window has no running IOC; inspect its console.')

        directory = Path(spec['directory']).expanduser()
        command = spec['command']
        program = directory / command[0]
        if not directory.is_dir() or not os.access(program, os.X_OK):
            raise RuntimeError(f'{name}: missing IOC directory or executable: {program}')
        environment = [f'{key}={value}' for key, value in spec.get('environment', {}).items()]
        launch = f'cd {shlex.quote(str(directory))} && exec {shlex.join(["env", *environment, *command])}'
        # Screen expands $VAR even in -X arguments; leave shell expansion to bash.
        launch = launch.replace('\\', '\\\\').replace('$', '\\$')
        logs = self.root / 'logs'
        logs.mkdir(exist_ok=True)
        log_path = logs / f'{self.host}_{name}.log'
        # A separate foreground window also upgrades existing, empty IOC screens.
        self.screen('-S', session, '-X', 'logfile', str(log_path))
        self.screen('-S', session, '-X', 'logfile', 'flush', '1')
        self.screen('-S', session, '-X', 'screen', '-L', '-t', IOC_WINDOW, 'bash', '-lc', launch)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            snapshot = processes()
            if any(p.executable == spec['executable'] and belongs_to(p, session_pid, snapshot)
                   for p in snapshot.values()):
                print(f'{name}: IOC started (console log: {log_path})')
                return
            time.sleep(0.1)
        raise RuntimeError(f'{name}: IOC did not stay running; inspect {log_path}')

    def open(self, console=False):
        if not self.active:
            return ['This node is inactive in config/mbs_nodes.yaml; no screens or IOCs started.']
        managed = self.managed_iocs()
        # A console attachment must not undo an intentional systemctl stop.
        starts = [name for name in self.ioc_names() if name in managed]
        errors = [] if console else self.service_action('start', starts)
        for name in screens_for_group(self.screens, self.group):
            if name in managed:
                # Never create a competing Screen, even when systemd is unavailable.
                continue
            try:
                sessions = self.sessions().get(name, [])
                if len(sessions) > 1:
                    raise RuntimeError(f'{name}: multiple sessions exist; resolve them before starting an IOC.')
                if not sessions:
                    self.screen('-dmS', name)
                    sessions = self.sessions().get(name, [])
                    if not sessions:
                        raise RuntimeError(f'{name}: screen did not start')
                    print(f'{name}: screen created')
                spec = self.iocs.get(name)
                if spec and ('groups' not in spec or self.group in spec['groups']):
                    self.start_ioc(name, spec, sessions[0])
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                errors.append(str(error))
        return errors

    def stop(self):
        managed = self.managed_iocs()
        # Also cover a stop requested while the unit is still inactive.
        for name in managed:
            self.record_ioc_boot(name, boot_id())
        errors = self.service_action('stop', managed)
        sessions = self.sessions()
        targets = [session for name in self.screens if name not in managed
                   for session in sessions.get(name, [])]
        snapshot = processes()
        executables = {spec['executable'] for name, spec in self.iocs.items() if name not in managed}
        iocs = [p for p in snapshot.values() if p.executable in executables and
                any(belongs_to(p, int(session.split('.')[0]), snapshot) for session in targets)]
        for session in targets:
            if self.ioc_window_exists(session):
                self.screen('-S', session, '-p', IOC_WINDOW, '-X', 'stuff', 'exit\r', check=False)
        self.wait_for_exit(iocs, 2)
        # Terminate only IOC processes captured inside the selected screens.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            current = processes()
            for process in iocs:
                if still_running(process, current):
                    try:
                        os.kill(process.pid, sig)
                    except ProcessLookupError:
                        pass
            self.wait_for_exit(iocs, 1)
        for session in targets:
            self.screen('-S', session, '-X', 'quit', check=False)
            print(f'{session}: screen closed')
        remaining = self.sessions()
        for name in self.screens:
            if remaining.get(name):
                errors.append(f'{name}: screen is still running')
        current = processes()
        for process in iocs:
            if still_running(process, current):
                errors.append(f'IOC process {process.pid} is still running')
        return errors

    @staticmethod
    def wait_for_exit(iocs, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            current = processes()
            if not any(still_running(p, current) for p in iocs):
                return
            time.sleep(0.1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['open', 'stop'])
    parser.add_argument('--group', choices=NODE_GROUPS,
                        help='Node group; otherwise determined from hostname and mbs_nodes.yaml.')
    parser.add_argument('--console', action='store_true',
                        help='Prepare a console without starting stopped systemd services.')
    args = parser.parse_args(argv)
    try:
        with lifecycle_lock():
            manager = ScreenManager(group=args.group)
            errors = manager.open(console=args.console) if args.action == 'open' else manager.stop()
        for error in errors:
            print(error, file=sys.stderr)
        return int(bool(errors))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
