"""Read a single MBS PC's uptime PV without using the desktop CA search list."""

from datetime import datetime
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Optional


def _find_caget():
    command = shutil.which('caget')
    if command:
        return Path(command)
    candidates = []
    if os.environ.get('EPICS_BASE'):
        arch = os.environ.get('EPICS_HOST_ARCH') or 'linux-x86_64'
        candidates.append(Path(os.environ['EPICS_BASE']) / 'bin' / arch / 'caget')
    candidates.extend(sorted(Path.home().glob('EPICS/base-*/bin/linux-x86_64/caget'), reverse=True))
    return next((p for p in candidates if p.is_file() and os.access(p, os.X_OK)), None)


def probe_uptime(host: str, *, music=False) -> tuple[Optional[bool], str]:
    """Return True for valid uptime, False for a failed read, None for a missing tool."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*', host):
        return False, 'Invalid MBSPC hostname'
    caget = _find_caget()
    if caget is None:
        return None, 'EPICS caget was not found on this computer'
    pv = f"SFRS:{host.split('.')[0].upper()}:MBSPC:UPTIME"
    # Older MUSIC deployments have MBSPC on 5068 and NHV on 5064.
    # A single targeted PV search works on both sides of the port migration.
    addresses = f'{host}:5064 {host}:5068' if music else f'{host}:5064'
    env = dict(os.environ, EPICS_CA_AUTO_ADDR_LIST='NO', EPICS_CA_ADDR_LIST=addresses, LC_ALL='C')
    env.pop('EPICS_CA_NAME_SERVERS', None)
    # Desktop launchers may lack the shell paths for caRepeater and the EPICS libraries.
    if caget.parent.parent.name == 'bin':
        lib = caget.parents[2] / 'lib' / caget.parent.name
        for key, path in (('PATH', caget.parent), ('LD_LIBRARY_PATH', lib)):
            env[key] = os.pathsep.join(filter(None, (str(path), env.get(key))))
    try:
        result = subprocess.run([str(caget), '-a', '-w', '2', pv], env=env, timeout=5,
                                text=True, errors='replace', capture_output=True)
    except subprocess.TimeoutExpired:
        return False, 'MBSPC uptime read timed out'
    except OSError as error:
        return None, f'Cannot run caget: {error}'

    if result.returncode or '***' in result.stdout:
        message = result.stdout.partition('***')[2] or result.stderr
        reason = ' '.join(message.split())[:180] or f'caget exited with status {result.returncode}'
        return (None if result.returncode in (126, 127) else False), f'MBSPC uptime: {reason}'

    # Wide scalar output is PV, date, time, value and optionally status and severity.
    fields = result.stdout.split()
    if len(fields) not in (4, 6) or fields[0] != pv:
        return False, 'Unexpected caget response for MBSPC uptime'
    if len(fields) == 6 and fields[5] != 'NO_ALARM':
        return False, f'MBSPC uptime alarm: {fields[4]}/{fields[5]}'
    try:
        datetime.fromisoformat(f'{fields[1]} {fields[2]}')
        seconds = float(fields[3])
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError
    except ValueError:
        return False, 'Invalid MBSPC uptime or timestamp'
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    duration = f'{hours}h {minutes}m' if days or hours else f'{minutes}m {seconds}s'
    if days:
        duration = f'{days}d {duration}'
    return True, f'MBSPC uptime: {duration}'
