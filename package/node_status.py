"""Nonblocking SSH heartbeat and White Rabbit configuration for one node."""

import re
import shlex
import time

from PyQt6.QtCore import QObject, QProcess, QTimer, pyqtSignal


class NodeStatusProbe(QObject):
    ssh_program = 'ssh'
    reachable = pyqtSignal(bool)
    subsystem_id = pyqtSignal(str)

    def __init__(self, login, directory, parent=None):
        super().__init__(parent)
        self.login = login
        self.directory = directory  # TimeSorter has no WR label.
        self.running = False
        self._reading_config = False
        self._next_config = 0
        self.process = QProcess(self)
        self.process.setProgram(self.ssh_program)
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._poll)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.process.kill)

    def start(self):
        if not self.running:
            self.running = True
            self.timer.start(0)

    def stop(self):
        self.running = False
        self.timer.stop()
        self.timeout.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            # Reap the local child before Qt deletes its owner on window close.
            self.process.waitForFinished(100)

    def _poll(self):
        if not self.running:
            return
        command = 'echo alive'
        if self._reading_config:
            command = f'cat ~/{shlex.quote(self.directory)}/murx.usf'
        self.process.setArguments(['-n', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=1',
                                   self.login, command])
        self.timeout.start(5000 if self._reading_config else 2000)
        self.process.start()

    def _error(self, error):
        # Crashes and timeouts also emit finished. A missing ssh does not.
        if error == QProcess.ProcessError.FailedToStart:
            self._finished(-1, QProcess.ExitStatus.CrashExit)

    def _finished(self, code, exit_status):
        self.timeout.stop()
        if not self.running:
            return
        output = bytes(self.process.readAllStandardOutput()).decode(errors='replace').strip()
        success = code == 0 and exit_status == QProcess.ExitStatus.NormalExit
        if self._reading_config:
            # A missing file does not mean SSH is down. Retry during slow boots.
            self._reading_config = False
            match = re.search(r'\bWR_SUBSYSTEM_ID\s*=\s*([^,\s]+)', output)
            if success and match:
                self._next_config = float('inf')
                self.subsystem_id.emit(match.group(1))
            else:
                self._next_config = time.monotonic() + 30
        else:
            if not success:
                self._next_config = 0
            elif self.directory and time.monotonic() >= self._next_config:
                self._reading_config = True
            self.reachable.emit(success)
        if self.running:
            self.timer.start(0 if self._reading_config else 1000)
