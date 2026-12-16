#!/usr/bin/env python3

__author__     = "Irakli Keshelashvili"
__copyright__  = "Copyright 2026, The Super FRS Project"
__version__    = "0.0.1"
__maintainer__ = "Irakli Keshelashvili"
__email__      = "i.keshelashvili@gsi.de"
__status__     = "Production"

##
import sys
import signal
import shlex
import subprocess
from enum import Enum
from pathlib import Path
from loguru import logger

## 
from PyQt6.QtCore import Qt
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtGui import QFont

##
sys.path.append('package')
from mbs_browser import MBSBrowser
from ssh_commander import SSHCommander
from node_groups import node_group
from node_svg import svg_for_host, svg_for_subsystem_id
from node_svg_widget import NodeSvgWidget
from node_status import NodeStatusProbe

#==============================================================================
#==============================================================================
# Status Enum for MBS Node
class NodeStatus(Enum):
    UNKNOWN = "UNKNOWN"
    ALIVE = "ALIVE"
    DEAD = "DEAD"

#==============================================================================
#==============================================================================
# MBS Node Widget
class MBSNode(QtWidgets.QWidget, 
              SSHCommander):

    list_of_nodes = [] # class variable to keep track of all node instances
    
    #=========================================================================
    def __init__(self, node_dict: dict):

        super().__init__(hostname=node_dict['host_name']) # initialize SSHCommander with node_host

        self.name               = node_dict['node_name']
        self.node_host          = node_dict['host_name']
        self.directory          = node_dict['directory']
        self.sfrs_chamber       = node_dict.get('sfrs_chamber', '')
        self.active             = node_dict.get('active', True) # get active status from config, default to True if not specified
        self.pc_type            = node_dict.get('pc_type', 'intel_x86') # get PC type from config, default to 'intel_x86' if not specified
        self.status             = NodeStatus.UNKNOWN # initialize status to UNKNOWN, will be updated later based on checks
        self.menu               = None
        self.WR_SUBSYSTEM_ID = None
        self._browser_window = None
        self._bright = False
        self._is_timesorter = node_group(node_dict) == 'TIMESORTER'
        self.probe = NodeStatusProbe(f'{self.username}@{self.node_host}',
                                     None if self._is_timesorter else self.directory, self)
        self.probe.reachable.connect(self.set_connection_status)
        self.probe.subsystem_id.connect(self.set_subsystem_id)

        self.setObjectName(f"node_{self.directory}")
        self.setStyleSheet("background-color: white; border: 1px solid black;")

        self.init_ui()
        self.node_svg.set_power_led_color('gray')
        self.node_svg.setToolTip(f'{self.node_host}: checking SSH…' if self.active else 'Inactive node')
        self.setEnabled(self.active)

        MBSNode.list_of_nodes.append(self)        # add instance to the class variable list
        self.node_id = len(MBSNode.list_of_nodes) # assign a unique ID based on the current number of nodes in the list


    #=========================================================================
    def init_ui(self):
        svg_path = Path("images") / f"{self.pc_type}.svg"
        self.node_svg = node_svg = NodeSvgWidget(self)
        self._host_svg = svg_for_host(svg_path.read_bytes(), self.node_host)
        node_svg.load_node_svg(svg_for_subsystem_id(self._host_svg, None if self._is_timesorter else '—'))
        # Read the SVG's intrinsic dimensions instead of deriving them from a window.
        self.svg_size = node_svg.renderer().defaultSize()
        if self.svg_size.isEmpty():
            self.svg_size = node_svg.sizeHint()
        # Fit the illustration inside the node area without stretching it.
        node_svg.renderer().setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        # node_svg.setMinimumSize(1500, 240)
        # node_svg.setGeometry(QtCore.QRect(0, 0, 200, 200))
        
        svg_layout = QtWidgets.QVBoxLayout()
        svg_layout.setContentsMargins(0, 0, 0, 0)
        svg_layout.addWidget(node_svg)
        self.setLayout(svg_layout)
        
        # Create label-link for node name and set it up
        self.lbl_node_name = QtWidgets.QLabel(self)
        self.lbl_node_name.setObjectName(f"lbl_{self.directory}")
        self.lbl_node_name.setText(self.sfrs_chamber or self.directory)
        self.lbl_node_name.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lbl_node_name.setToolTip(f"Click to open {self.directory} Dashboard ({self.node_host})")
        self.lbl_node_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_node_name.setFont(QFont("Courier", 10, QFont.Weight.Bold))
        # Shared PCs display several chamber names, so size the link to its text.
        self.lbl_node_name.setGeometry(QtCore.QRect(100, 5, max(110, self.lbl_node_name.sizeHint().width() + 12), 30))
        self.lbl_node_name.mousePressEvent = lambda event: self.show_hide_dashboard()      

        self._position_node_labels()

    def showEvent(self, event):
        super().showEvent(event)
        if self.active:
            self.probe.start()

    def set_connection_status(self, alive: bool):
        status = NodeStatus.ALIVE if alive else NodeStatus.DEAD
        if status != self.status:
            self._bright = False
            self.status = status
            if not alive and self.WR_SUBSYSTEM_ID is not None:
                self.set_subsystem_id(None)
        colors = ('lightgreen', 'green') if alive else ('pink', 'red')
        self.node_svg.set_power_led_color(colors[0 if self._bright else 1])
        self._bright = not self._bright
        state = 'reachable' if alive else 'unreachable'
        self.node_svg.setToolTip(f'{self.node_host}: SSH {state}')

    def sizeHint(self):
        # The layout uses this natural size when no saved window geometry exists.
        if hasattr(self, "svg_size"):
            return QtCore.QSize(self.svg_size)
        return super().sizeHint()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'lbl_node_name'):
            self._position_node_labels()

    def _position_node_labels(self):
        # Keep the chamber label centered while resizing; the WR ID is in the SVG.
        x = max(0, (self.width() - self.lbl_node_name.width()) // 2)
        self.lbl_node_name.move(x, 5)

    #=========================================================================
    def set_subsystem_id(self, subsystem_id):
        if subsystem_id == self.WR_SUBSYSTEM_ID:
            return
        self.WR_SUBSYSTEM_ID = subsystem_id
        color = self.node_svg.power_led_color
        self.node_svg.load_node_svg(svg_for_subsystem_id(self._host_svg, subsystem_id or '—'))
        self.node_svg.set_power_led_color(color)

    #==========================================================================
    def konsole_manager(self, screen_name: str, command: str)-> tuple[int, str, str]:

        logger.info(f"Konsole manager called with screen_name: {screen_name} and command: {command}")
        command = f"./scripts/konsole_manager.py --nodes {self.node_host} --screens {screen_name} --{command}"
        return subprocess.run(command.split(), capture_output=False, text=False)

    #==========================================================================
    @property
    def browser_window(self):
        if self._browser_window is None:
            self._browser_window = MBSBrowser(url=f"http://{self.node_host}:8899/MBS/localhost/ControlGUI/")
        return self._browser_window

    #==========================================================================
    def show_hide_dashboard(self):

        if self.browser_window.isVisible():
            logger.debug(f"{self.directory} dashboard is already open. Bringing it to front...")
            self.browser_window.close() # close the existing window before opening a new one
        else:
            self.browser_window.move(200+self.node_id*20, self.node_id*20) # move the window to a specific position on the screen
            self.browser_window.resize(1800, 1300) # resize the window to a specific size
            self.browser_window.show()
            self.browser_window.raise_()
            self.browser_window.activateWindow()

    #==========================================================================
    def open_external_browser(self):

        url = f"http://{self.node_host}:8899/MBS/localhost/ControlGUI/"
        QtGui.QDesktopServices.openUrl(QtCore.QUrl(url))
        # os.system(f"xdg-open {url}") # alternative method to open URL in default browser
        logger.success(f"Opening {self.name} dashboard in external browser: {url}")

    #==========================================================================
    def check_ping(self, timeout: int = 1) -> bool:

        return subprocess.call(
            ["ping", "-c", "1", "-W", str(timeout), self.node_host],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        ) == 0


    #==========================================================================
    def restart_webmbs(self, question: str = "verbose"):
        logger.debug(f"Restarting WebMBS on {self.name} node...")

        if question != "force":
            if QtWidgets.QMessageBox.question(
                self,
                "Restart WebMBS",
                f"Are you sure you want to restart WebMBS on {self.name} node?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            ) == QtWidgets.QMessageBox.StandardButton.No:
                logger.info(f"Restart cancelled for {self.name} node.")
                return

        self.stop_webmbs(question="force") # stop WebMBS without confirmation
        self.start_webmbs(question="force") # start WebMBS without confirmation        

    #==========================================================================
    def stop_webmbs(self, question: str = "verbose"):
        logger.debug(f"Stopping WebMBS on {self.name} node...")

        if question != "force":
            logger.debug(f"Force stopping WebMBS on {self.name} node without confirmation...")
            if QtWidgets.QMessageBox.question(
                self,
                "Stop WebMBS",
                f"Are you sure you want to stop WebMBS on {self.name} node?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            ) == QtWidgets.QMessageBox.StandardButton.No:
                logger.info(f"Stop cancelled for {self.name} node.")
                return
            
        screen_name = "web"
        list_of_commands = [
            '\x03', # Ctrl+C to interrupt the running process
            '\x03', # Ctrl+C to interrupt the running process
            'clear'
            ]
        for cmd in list_of_commands:
            try:
                _, _, stderr = self.run_screen_command(screen_name, cmd)
                if stderr:
                    logger.error(f"{stderr}")
            except Exception as e:
                logger.error(f"Test failed for command '{cmd}': {e}")

    #==========================================================================
    def start_webmbs(self, question: str = "verbose"):
        logger.debug(f"Starting WebMBS on {self.name} node...")

        if question != "force":
            if QtWidgets.QMessageBox.question(
                self,
                "Start WebMBS",
                f"Are you sure you want to start WebMBS on {self.name} node?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            ) == QtWidgets.QMessageBox.StandardButton.No:
                logger.info(f"Start cancelled for {self.name} node.")
                return

        screen_name = "web"
        list_of_commands = [
            'webmbs 8899'
            ]
        for cmd in list_of_commands:
                try:
                    _, _, stderr = self.run_screen_command(screen_name, cmd)
                    if stderr:
                        logger.error(f"{stderr}")
                except Exception as e:
                    logger.error(f"Test failed for command '{cmd}': {e}")

    #==========================================================================
    def restart_mbs(self, question: str = "verbose"):
        logger.debug(f"Restarting {self.name} node...")

        if question != "force":
            logger.debug(f"Force restarting {self.name} node without confirmation...")
            if QtWidgets.QMessageBox.question(
                self,
                "Restart Node",
                f"Are you sure you want to restart the MBS on {self.name} node?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            ) == QtWidgets.QMessageBox.StandardButton.No:
                logger.info(f"Restart cancelled for {self.name} node.")
                return

        self.stop_mbs(question="force") # stop MBS without confirmation
        self.start_mbs(question="force") # start MBS without confirmation

    #==========================================================================
    def stop_mbs(self, question: str = "verbose"):
        logger.debug(f"Stopping {self.name} node...")

        if question != "force":
            logger.debug(f"Force stopping {self.name} node without confirmation...")
            if QtWidgets.QMessageBox.question(
                self,
                "Stop Node",
                f"Are you sure you want to stop the MBS on {self.name} node?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            ) == QtWidgets.QMessageBox.StandardButton.No:
                logger.info(f"Stop cancelled for {self.name} node.")
                return

        screen_name = "mbs"
        list_of_commands = [
            'quit',
            '\x03', # Ctrl+C to interrupt the running process
            'resl',
            'clear'
            ]
        for cmd in list_of_commands:
            try:
                _, _, stderr = self.run_screen_command(screen_name, cmd)
                if stderr:
                    logger.error(f"{stderr}")
            except Exception as e:
                logger.error(f"Test failed for command '{cmd}': {e}")
    
    #==========================================================================
    def start_mbs(self, question: str = "verbose"):
        logger.debug(f"Starting {self.name} node...")

        if question != "force":
            if QtWidgets.QMessageBox.question(
                self,
                "Start Node",
                f"Are you sure you want to start the {self.name} node?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            ) == QtWidgets.QMessageBox.StandardButton.No:
                logger.info(f"Start cancelled for {self.name} node.")
                return

        screen_name = "mbs"
        list_of_commands = [
            f'cd ~/{self.directory}', 
            'mbs -dabc', 
            '@startup',
                '\n'
                ]                    
        for cmd in list_of_commands:
            try:
                _, _, stderr = self.run_screen_command(screen_name, cmd)
                if stderr:
                    logger.error(f"{stderr}")
            except Exception as e:
                logger.error(f"Test failed for command '{cmd}': {e}")


    #===========================================================================
    def _manage_screens(self, script):
        group = node_group({'directory': self.directory, 'node_name': self.name})
        arguments = ['--group', group] if group else []
        remote_command = f'~/sfrs-mncl/bin/{script} {shlex.join(arguments)}'
        try:
            result = subprocess.run(
                ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=3',
                 f'{self.username}@{self.node_host}', remote_command],
                capture_output=True, text=True, timeout=40,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            logger.error(f'Screen operation failed on {self.name}: {error}')
            return False
        if result.stdout:
            logger.info(f'{self.name}:\n{result.stdout.strip()}')
        if result.returncode:
            logger.error(f'Screen operation failed on {self.name}: {result.stderr.strip()}')
            return False
        if result.stderr:
            logger.warning(f'{self.name}: {result.stderr.strip()}')
        logger.success(f'Screen operation completed on {self.name}.')
        return True

    def check_screens(self):
        # The remote helper creates all screens and starts each applicable IOC once.
        return self._manage_screens('check_screens.csh')

    #==========================================================================
    def kill_screens(self):
        if QtWidgets.QMessageBox.question(
            self,
            "Kill Screens",
            f"Stop the IOCs and kill all configured screens on {self.name}?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        ) == QtWidgets.QMessageBox.StandardButton.Yes:
            return self._manage_screens('kill_screens.csh')
        return False

    #==========================================================================    
    def closeEvent(self, a0):
        logger.debug(f"Closing node {self.name} window...")
        self.probe.stop()
        if self._browser_window is not None:
            self._browser_window.close()
            self._browser_window.deleteLater()
        MBSNode.list_of_nodes.remove(self) # remove instance from the class variable list
        return super().closeEvent(a0)


#==============================================================================
#==============================================================================
if __name__ == "__main__":

    app = QtWidgets.QApplication(sys.argv)

    signal.signal(signal.SIGINT, signal.SIG_DFL)  # restore default Ctrl+C behavior
    
    node1 = MBSNode({
        'node_name': 'TimeSorter',
        'host_name': 'x86l-259',
        'directory': 'MBS_Node1'
    })
    node1.show()
    sys.exit(app.exec())
