#!/usr/bin/env python3
"""Report this node's managed IOC services, optionally recovering missed boot starts."""

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import pwd
import socket
import subprocess
import sys
import uuid

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import node_screens


TIMESTAMPS = ('InactiveExitTimestampMonotonic', 'ActiveEnterTimestampMonotonic',
              'ActiveExitTimestampMonotonic', 'InactiveEnterTimestampMonotonic',
              'ExecMainStartTimestampMonotonic', 'ExecMainExitTimestampMonotonic')
PROPERTIES = ('Id', 'LoadState', 'UnitFileState', 'ActiveState', 'Result', *TIMESTAMPS)


def run(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=1.5)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f'{args[0]} failed ({result.returncode})')
    return result.stdout.strip()


def read_units(names):
    units = {node_screens.ioc_unit(name): name for name in names}
    output = run('systemctl', '--user', 'show', '-p', ','.join(PROPERTIES), *units)
    states = {}
    for block in output.split('\n\n'):
        values = dict(line.split('=', 1) for line in block.splitlines() if '=' in line)
        if values.get('Id') in units:
            states[units[values['Id']]] = values
    return states


def previous_boot(path):
    try:
        boot = uuid.UUID(path.read_text().strip())
        return str(boot) if boot.int else None
    except (FileNotFoundError, ValueError):
        return None


def read_linger(user):
    value = run('loginctl', 'show-user', user, '-p', 'Linger', '--value')
    return {'yes': True, 'no': False}.get(value)


def enabled(unit):
    return unit.get('LoadState') == 'loaded' and unit.get('UnitFileState') == 'enabled'


def recover_boot(manager, report, units, user):
    current = report['boot_id']
    if any(enabled(unit) and unit.get('ActiveState') for unit in units.values()):
        path = manager.linger_boot_file()
        previous = previous_boot(path)
        if report['linger'] and previous != current:
            node_screens.record_boot(path, current)
        elif report['linger'] is False and previous and previous != current:
            # Claim the attempt before running loginctl. A denial must not cause
            # repeated policy requests on every poll.
            node_screens.record_boot(path, current)
            try:
                run('loginctl', '--no-ask-password', 'enable-linger', user)
                report['linger'] = read_linger(user)
                report['detail'] = ('Restored lingering after reboot' if report['linger']
                                    else 'Could not confirm lingering after reboot')
            except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                report['detail'] = ' '.join(str(error).split())[:180]

    requests = []
    for name, unit in units.items():
        if (not unit.get('ActiveState') or unit.get('LoadState') != 'loaded'
                or not manager.ioc_marker(name).is_file()):
            continue
        previous = previous_boot(manager.ioc_marker(name).with_suffix('.boot'))
        if previous == current:
            continue
        if (previous and enabled(unit) and unit['ActiveState'] == 'inactive'
                and unit.get('Result') == 'success'
                and all(unit.get(key) == '0' for key in TIMESTAMPS)):
            if not report['linger']:
                continue  # Keep the option of a later start once lingering is confirmed.
            requests.append(name)
        # A first observation only establishes a baseline. Remember stopped and
        # failed services even if systemd later discards the unit's timestamps.
        manager.record_ioc_boot(name, current)
    if requests:
        # Do not replace a stop job queued while we were checking the unit.
        run('systemctl', '--user', '--job-mode=fail', '--no-block', 'start',
            *(node_screens.ioc_unit(name) for name in requests))
        report['started'] = requests
        report['services'].update(dict.fromkeys(requests, 'unknown'))
        for name, unit in read_units(requests).items():
            report['services'][name] = unit.get('ActiveState') or 'unknown'


def health(host=None, recover=False):
    actual = socket.gethostname().split('.')[0]
    report = dict(host=actual, boot_id='', linger=None, services={}, detail='', started=[])
    try:
        report['boot_id'] = node_screens.boot_id()
        if (recover and not host) or (host and host.lower() != actual.lower()):
            raise RuntimeError('Expected --host matching the local short hostname')
        manager = node_screens.ScreenManager()
        eligible = manager.ioc_names()
        if not eligible:
            raise RuntimeError('No eligible IOCs for this host')
        managed = [name for name in eligible if manager.ioc_marker(name).is_file()]
        report['services'] = {name: 'unknown' if name in managed else 'unmanaged' for name in eligible}
        user = pwd.getpwuid(os.getuid()).pw_name
        with node_screens.lifecycle_lock(timeout=1) if recover and managed else nullcontext():
            try:
                report['linger'] = read_linger(user)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                report['detail'] = 'Cannot read lingering status'
            if managed:
                units = read_units(managed)
                for name, unit in units.items():
                    if unit.get('LoadState') == 'loaded':
                        report['services'][name] = unit.get('ActiveState') or 'unknown'
                if recover:
                    recover_boot(manager, report, units, user)
    except (OSError, RuntimeError, subprocess.SubprocessError, yaml.YAMLError,
            ValueError, KeyError, TypeError, IndexError) as error:
        report['detail'] = ' '.join(str(error).split())[:180]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', help='Expected short hostname, required for recovery')
    parser.add_argument('--recover', action='store_true', help='Restore eligible services once after reboot')
    args = parser.parse_args(argv)
    print(json.dumps(health(args.host, args.recover), separators=(',', ':')))


if __name__ == '__main__':
    main()
