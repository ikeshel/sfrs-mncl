#!/usr/bin/env python3
# Author: Irakli Keshelashvili <i.keshelashvili@gsi.de>
"""Install and start supervised IOC user services on this active MBS node."""

import argparse
from contextlib import nullcontext
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import ioc_service, node_screens


def run(*args):
    return subprocess.run(args, stdout=subprocess.PIPE, text=True, timeout=30, check=True).stdout.strip()


def check_user_manager(allow_no_linger):
    # A degraded manager can still run units. Check that the bus responds.
    run('systemctl', '--user', 'show', '-p', 'Version', '--value')
    user = pwd.getpwuid(os.getuid()).pw_name
    linger = run('loginctl', 'show-user', user, '-p', 'Linger', '--value')
    if linger == 'yes':
        return True
    if not allow_no_linger:
        raise RuntimeError(f'Lingering is disabled. Run "loginctl enable-linger {user}" once on '
                           'this node or ask the administrator to persist it in the boot image. '
                           'Use --allow-no-linger for login-only supervision.')
    print('Warning: without lingering, enabled IOCs start on login. Crash recovery lasts only '
          'while the user manager runs and IOCs may stop after the last logout.', file=sys.stderr)
    return False


def check_conflicts(manager, name, sessions):
    """Permit a repeat install only if the existing IOC belongs to this service."""
    spec = manager.iocs[name]
    program = Path(spec['directory']).expanduser() / spec['command'][0]
    if not program.is_file() or not os.access(program, os.X_OK):
        raise RuntimeError(f'{name}: missing IOC launcher or executable permission at {program}')
    pids = ioc_service.ioc_pids(spec['executable'])
    if not pids and not sessions:
        return
    if len(pids) == len(sessions) == 1 and manager.ioc_marker(name).is_file():
        main_pid = int(run('systemctl', '--user', 'show', '-p', 'MainPID', '--value',
                           node_screens.ioc_unit(name)))
        snapshot = node_screens.processes()
        screen = snapshot.get(int(sessions[0].split('.')[0]))
        ioc = snapshot.get(next(iter(pids)))
        if (main_pid and screen and screen.parent == main_pid
                and node_screens.belongs_to(ioc, screen.pid, snapshot)):
            return
    raise RuntimeError(f'{name}: found Screen sessions {sessions} and {spec["executable"]} '
                       f'PIDs {sorted(pids)}. Inspect and close any unmanaged instances first.')


def install(manager, dry_run=False, allow_no_linger=False, mbs_only=False, project_ioc=None):
    selected = 'ioc_mbs' if mbs_only else project_ioc
    names = [name for name in manager.ioc_names() if selected is None or name == selected]
    if not names:
        raise RuntimeError(f'No eligible IOCs for {manager.host}. Check the active host and '
                           'group in config/mbs_nodes.yaml.')
    if project_ioc is not None:
        # Only install the checkout that systemd will actually run. Allow PHV/NHV symlinks.
        directory = Path(manager.iocs[project_ioc]['directory']).expanduser().resolve()
        if directory != Path.cwd():
            raise RuntimeError(f'{project_ioc} is configured for {directory}, not {Path.cwd()}. '
                               'Check config/screen_iocs.yaml.')
    units = [node_screens.ioc_unit(name) for name in names]
    print(f'Selected for {manager.host} ({manager.host_group}): {" ".join(units)}', flush=True)
    if manager.root != (Path.home() / 'sfrs-mncl').resolve():
        raise RuntimeError('The service template requires this checkout at ~/sfrs-mncl.')
    linger = check_user_manager(allow_no_linger)
    sessions = manager.sessions()
    for name in names:
        check_conflicts(manager, name, sessions.get(name, []))
    if dry_run:
        print('Checks passed. No changes made.')
        return

    template = manager.root / 'systemd/sfrs-ioc@.service'
    config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    target = config / 'systemd/user'
    target.mkdir(parents=True, exist_ok=True)
    # Share one template. Install updates atomically while other PCs may be booting.
    installed = target / template.name
    if not installed.is_file() or installed.read_bytes() != template.read_bytes():
        with tempfile.TemporaryDirectory(dir=target) as temp:
            staged = Path(temp) / template.name
            shutil.copyfile(template, staged)
            staged.replace(installed)
    run('systemctl', '--user', 'daemon-reload')
    current_boot = node_screens.boot_id()
    for name in names:
        marker = manager.ioc_marker(name)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
        manager.record_ioc_boot(name, current_boot)
    if linger:
        node_screens.record_boot(manager.linger_boot_file(), current_boot)
    else:
        manager.linger_boot_file().unlink(missing_ok=True)
    run('systemctl', '--user', 'enable', '--now', *units)
    for unit in units:
        run('systemctl', '--user', 'is-active', '--quiet', unit)
    print(f'Active on {manager.host}: {" ".join(units)}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        'Run as the IOC account from ~/sfrs-mncl. Existing managed IOCs stay running. '
        'Stop any manually started IOCs and close their Screen sessions before installing.'))
    parser.add_argument('--dry-run', action='store_true',
                        help='check this host and report selected units without changing anything')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--mbs-only', action='store_true',
                           help='install only the monitoring IOC and leave existing HV services alone')
    selection.add_argument('--project-ioc', metavar='NAME',
                           help='install only NAME from its configured IOC project directory')
    parser.add_argument('--allow-no-linger', action='store_true',
                        help='allow startup on login only, with no guarantee after logout')
    args = parser.parse_args(argv)
    try:
        with nullcontext() if args.dry_run else node_screens.lifecycle_lock():
            install(node_screens.ScreenManager(), **vars(args))
        return 0
    except (OSError, KeyError, ValueError, TypeError, IndexError, RuntimeError,
            subprocess.SubprocessError, yaml.YAMLError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
