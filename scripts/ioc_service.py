#!/usr/bin/env python3
"""Supervise one EPICS IOC and its interactive GNU Screen console for systemd."""

import argparse
import fcntl
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import node_screens


def ioc_pids(executable):
    """Include visible IOCs under other accounts, whose /proc/PID/exe may be private."""
    snapshot = node_screens.processes()
    pids = {p.pid for p in snapshot.values() if p.executable == executable}
    for path in Path('/proc').glob('[0-9]*'):
        pid = int(path.name)
        if pid in snapshot:
            continue
        try:
            stat = (path / 'stat').read_text(errors='replace')
            command, _, state = stat.partition('(')[2].rpartition(')')
            if command == executable and state.split()[0] not in ('X', 'Z'):
                pids.add(pid)
        except (OSError, IndexError):
            continue
    return pids


def preflight(manager, name):
    if name not in manager.ioc_names():
        raise ValueError(f'{name} is not configured for an active node on {manager.host}')
    spec = manager.iocs[name]
    directory = Path(spec['directory']).expanduser().absolute()
    program = directory / spec['command'][0]
    if not program.is_file() or not os.access(program, os.X_OK):
        raise ValueError(f'Missing IOC directory or executable: {program}')
    if manager.sessions().get(name):
        raise ValueError(f'Screen {name} already exists. Inspect it before starting the service.')
    pids = ioc_pids(spec['executable'])
    if pids:
        raise ValueError(f"{spec['executable']} already running with PID(s) {sorted(pids)}")
    return spec, directory, [str(program), *spec['command'][1:]]


def notify_ready():
    address = os.environ.get('NOTIFY_SOCKET')
    if address:
        if address.startswith('@'):
            address = '\0' + address[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.sendto(b'READY=1', address)


def supervise(manager, name, lock, spec, directory, command):
    logs = manager.root / 'logs'
    logs.mkdir(exist_ok=True)
    log_path = logs / f'{manager.host}_{name}.log'
    env = os.environ.copy()
    env.update({k: str(v) for k, v in spec.get('environment', {}).items()})
    env.pop('NOTIFY_SOCKET', None)
    # -Dm keeps Screen in the foreground. Give the IOC its own window without
    # the usual extra login shell or any windows from the user's .screenrc.
    screen = subprocess.Popen(
        ['screen', '-DmS', name, '-t', node_screens.IOC_WINDOW, '-c', '/dev/null',
         '-L', '-Logfile', str(log_path), *command], cwd=directory, env=env)
    session = f'{screen.pid}.{name}'
    try:
        deadline = time.monotonic() + 5
        ioc = None
        while screen.poll() is None:
            if ioc is None:
                snapshot = node_screens.processes()
                ioc = next((p for p in snapshot.values() if p.executable == spec['executable']
                            and node_screens.belongs_to(p, screen.pid, snapshot)), None)
                if ioc:
                    manager.screen('-S', session, '-X', 'logfile', 'flush', '1')
                    print(f'{name} running with PID {ioc.pid}. Console log: {log_path}', flush=True)
                    notify_ready()
                elif time.monotonic() >= deadline:
                    raise RuntimeError(f'IOC did not start. Inspect {log_path}')
            elif not node_screens.still_running(ioc, node_screens.processes([ioc.pid])):
                break  # An operator may have opened another window in the session.

            if os.fstat(lock.fileno()).st_size:
                if ioc:
                    manager.screen('-S', session, '-p', node_screens.IOC_WINDOW,
                                   '-X', 'stuff', 'exit\r', check=False)
                    manager.wait_for_exit([ioc], 3)
                    if node_screens.still_running(ioc, node_screens.processes([ioc.pid])):
                        raise RuntimeError('IOC did not respond to the exit command')
                return 0
            time.sleep(0.5 if ioc else 0.1)
        # Screen can exit successfully even if the IOC crashed.
        raise RuntimeError(f'IOC or Screen exited unexpectedly. Inspect {log_path}')
    finally:
        if screen.poll() is None:
            screen.terminate()
            try:
                screen.wait(timeout=2)
            except subprocess.TimeoutExpired:
                screen.kill()
                screen.wait()


def manage(action, name, lock):
    # Keep the per-node runtime lock for the IOC's entire lifetime. ExecStop
    # requests exit through this file so only the owning supervisor ever sends
    # console input, even when a foreign session uses exactly the same name.
    deadline = time.monotonic() + 10
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if action == 'run':
                raise ValueError(f'{name} is already supervised')
            if time.monotonic() >= deadline:
                raise RuntimeError(f'Timed out waiting for {name} to stop')
            if not os.fstat(lock.fileno()).st_size:
                lock.write(b'stop')
            time.sleep(0.1)
    if action == 'stop':
        return 0
    lock.truncate(0)
    manager = node_screens.ScreenManager()
    # Even a failed launch counts as an attempt this boot. A later manual
    # stop must stay stopped after systemd unloads the unit from memory.
    if manager.ioc_marker(name).is_file():
        manager.record_ioc_boot(name, node_screens.boot_id())
    return supervise(manager, name, lock, *preflight(manager, name))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['run', 'stop'])
    parser.add_argument('name')
    args = parser.parse_args(argv)
    try:
        if not re.fullmatch(r'ioc_[A-Za-z0-9_-]+', args.name):
            raise ValueError(f'Invalid IOC name: {args.name}')
        directory = Path(os.environ['XDG_RUNTIME_DIR'])
        with (directory / f'sfrs-mncl-{args.name}.lock').open('a+b', buffering=0) as lock:
            return manage(args.action, args.name, lock)
    except (ValueError, KeyError, TypeError, IndexError, FileNotFoundError, yaml.YAMLError) as error:
        print(f'{args.name}: {error}', file=sys.stderr)
        return os.EX_CONFIG  # RestartPreventExitStatus for configuration errors and conflicts.
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f'{args.name}: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
