"""Poll the configured MBS PCs without blocking the detector overview."""

from concurrent.futures import ThreadPoolExecutor
import json
import re
import subprocess
from threading import Event

from loguru import logger
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from epics_health import probe_uptime
from node_groups import node_group


def _remote_status(host, recover):
    """Distinguish a missing helper or SSH credentials from an unreachable PC."""
    short = host.split('.')[0].lower()
    command = f'python3 ~/sfrs-mncl/scripts/ioc_health.py --host {short}'
    if recover:
        command += ' --recover'
    try:
        result = subprocess.run(
            ['ssh', '-n', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
             '-o', 'ConnectTimeout=3', '-o', 'ConnectionAttempts=1',
             f'ikeshel@{host}', command],
            capture_output=True, text=True, errors='replace', timeout=12)
    except subprocess.TimeoutExpired:
        return None, 'SSH probe timed out', False
    except OSError as error:
        return None, f'Cannot run ssh: {error}', True
    if result.returncode:
        reason = ' '.join(result.stderr.split())[:180] or f'SSH exited with {result.returncode}'
        # A refusal, login failure or remote Python error is evidence of a live PC.
        answered = result.returncode != 255 or any(word in reason.lower() for word in
                   ('permission denied', 'host key', 'connection refused', 'authentication failed'))
        return None, reason, answered

    try:
        # Some node login scripts print a banner before the JSON line.
        report = json.loads(result.stdout.strip().splitlines()[-1])
        if (not isinstance(report, dict) or str(report.get('host')).lower() != short
                or not isinstance(report.get('services'), dict)):
            raise ValueError
    except (ValueError, IndexError):
        return None, 'Invalid or mismatched node report', True
    return report, '', True


def check_node(host, recovery, music=False):
    """EPICS confirms the monitoring IOC. SSH reports service state and boot recovery."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*', host):
        return 'unavailable', 'Invalid MBS PC hostname'
    report, error, answered = _remote_status(host, recovery.is_set())
    healthy, uptime = probe_uptime(host, music=music)
    notes = [' '.join(uptime.split())[:200]]
    if error:
        notes.append(error)
    if report:
        services = report['services']
        notes.extend(f"{name}: {value}" for name, value in services.items())
        if any(value not in ('active', 'unmanaged') for value in services.values()):
            healthy = False
        linger = report.get('linger')
        notes.append('Lingering: ' + {True: 'yes', False: 'no'}.get(linger, 'unknown'))
        if report.get('detail'):
            notes.append(report['detail'])
        if report.get('started'):
            started = ', '.join(report['started'])
            notes.append(f'Requested start after reboot: {started}')
            logger.info(f'{host}: requested IOC recovery after reboot for {started}')
    state = 'healthy' if healthy else ('unavailable' if answered else 'offline')
    return state, '\n'.join(notes)


class IocMonitor(QObject):
    status_changed = pyqtSignal(str, str, str)
    busy_changed = pyqtSignal(bool)

    def __init__(self, configs, parent=None):
        super().__init__(parent)
        self.hosts = {c['host_name'].lower(): node_group(c) for c in configs if c.get('active', True)}
        self.recovery = Event()
        self.pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix='ioc')
        self.pending = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.results = QTimer(self)
        self.results.setInterval(150)
        self.results.timeout.connect(self._collect)
        self.running = False

    def start(self):
        self.running = True
        self.refresh()

    def set_recovery(self, enabled):
        if enabled:
            self.recovery.set()
        else:
            self.recovery.clear()

    def refresh(self):
        if not self.running or self.pending or not self.hosts:
            return
        self.timer.stop()
        self.busy_changed.emit(True)
        self.pending = {self.pool.submit(check_node, host, self.recovery, group == 'MUSIC'): host
                        for host, group in self.hosts.items()}
        self.results.start()

    def _collect(self):
        for future, host in list(self.pending.items()):
            if not future.done():
                continue
            del self.pending[future]
            try:
                state, detail = future.result()
            except Exception as error:
                logger.warning(f'{host}: IOC check failed: {error}')
                state, detail = 'unavailable', f'Check failed: {error}'
            self.status_changed.emit(host, state, detail)
        if not self.pending:
            self.results.stop()
            self.busy_changed.emit(False)
            self.timer.start(30_000)

    def stop(self):
        self.running = False
        self.recovery.clear()
        self.timer.stop()
        self.results.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.pending.clear()
