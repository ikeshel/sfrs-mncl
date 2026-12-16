#!/usr/bin/env python3

__author__     = "Irakli Keshelashvili"
__copyright__  = "Copyright 2026, The Super FRS Project"
__version__    = "0.0.1"
__maintainer__ = "Irakli Keshelashvili"
__email__      = "i.keshelashvili@gsi.de"
__status__     = "Production"

##
from collections import Counter
import signal
import sys, os
from loguru import logger

## 
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QLabel,
    QMainWindow,
    QMessageBox,
    QWidget,
    QVBoxLayout,
)
from PyQt6.QtCore import Qt, QTime, QTimer
from PyQt6.QtGui import QAction

##
sys.path.append('package')

# from gui_env import ensure_gui_environment
# ensure_gui_environment()
# os.environ["QT_LOGGING_RULES"] = "qt.webenginecontext=false" # supressing the webengine GUI info

from mncl_logger        import MnclLogger
from win_pos_manager    import WindowPositionManager
from menu_bar           import MenuBarManager
from yaml_manager       import YamlManager
from detector_map       import DetectorMapWidget, STATUS_BORDER_WIDTH, STATUS_COLORS, STATUS_LABELS
from ioc_monitor        import IocMonitor
from node_process       import NodeProcessController
from node_groups        import DETECTOR_GROUPS, node_group
from node_aliases       import node_config_lookup

#==============================================================================
#==============================================================================
# MBS Node Manager Main Window
#
class SuperFrsManager(   QMainWindow, 
                        MnclLogger,
                        WindowPositionManager, 
                        MenuBarManager):

    #==========================================================================
    def __init__(self):

        super(SuperFrsManager, self).__init__()

        # yaml manager for mbs nodes configuration
        try:
            self.node_yaml = YamlManager("config/mbs_nodes.yaml") # yaml manager for mbs nodes configuration
        except FileNotFoundError as e:
            logger.error(f"Error loading YAML file: {e}")
            QMessageBox.critical(self, "Error", f"Configuration file not found: {e}")
            sys.exit(1)
        logger.debug(f"Loaded MBS nodes configuration from YAML: {self.node_yaml.get_dict()}")
        self.node_configs = {node['directory'].upper(): node
                             for node in self.node_yaml.get_dict()['nodes']}
        self.node_lookup = node_config_lookup(self.node_configs.values())
        self.node_controller = NodeProcessController(self.node_configs.values())
        self.list_node_hosts = [node["host_name"] for node in self.node_configs.values()
                                if node.get('active', True)]

        # yaml manager for mbs screens configuration
        try:
            self.screen_yaml = YamlManager("config/node_screens.yaml") # yaml manager for mbs screens configuration
        except FileNotFoundError as e:
            logger.error(f"Error loading YAML file: {e}")
            QMessageBox.critical(self, "Error", f"Configuration file not found: {e}")
            sys.exit(1)
        logger.debug(f"Loaded node screens configuration from YAML: {self.screen_yaml.get_dict()}")
        self.list_screens = list(self.screen_yaml.get_dict()['screens'].keys())

        ## intialize the parent classes
        MnclLogger.__init__(self)
        self.setup_logger()
    
        WindowPositionManager.__init__(self)

        MenuBarManager.__init__(self)
        self.setup_mbs_menu()
        self.node_menu.setTitle('Opened nodes')
        self.timesorter_action = self.menubar.addAction('Time sorter')
        sorter_directory = next((directory for directory, config in self.node_configs.items()
                                 if node_group(config) == 'TIMESORTER' and config.get('active', True)), None)
        self.timesorter_action.setEnabled(sorter_directory is not None)
        if sorter_directory is not None:
            self.timesorter_action.setToolTip('Open the TimeSorter main window')
            self.timesorter_action.triggered.connect(
                lambda checked=False: self.open_node(sorter_directory)
            )
        self.setup_detector_menus()
        self.node_menu_timer = QTimer(self)
        self.node_menu_timer.setInterval(1000)
        self.node_menu_timer.timeout.connect(self.refresh_node_menus)
        self.node_menu_timer.start()
        self.refresh_node_menus()

        
        # node widget
        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)

        self.layout = QVBoxLayout()
        self.central_widget.setLayout(self.layout)

        self.toolbar = self.addToolBar("Toolbar")
        self.toolbar.setMovable(False)
        self.toolbar.setFloatable(False)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)

        # add toolbar buttons
        self.btn_show_dashboards = QAction("Show Dashboards", self)
        self.btn_show_dashboards.triggered.connect(self.show_all_dashboards)
        self.toolbar.addAction(self.btn_show_dashboards)

        self.sfrs_svg = DetectorMapWidget('images/SuperFRS.svg', self.node_configs.values(), self)
        self.sfrs_svg.node_clicked.connect(self.toggle_node)
        self.layout.addWidget(self.sfrs_svg)
        self.setup_ioc_monitor(sorter_directory)

        ## -------------------------------------------------------------------------------------------
        ## read window position
        if self.read_window_data():
            logger.debug(f"Window position: x={self.xx}, y={self.yy}, "
                         f"width={self.ww}, height={self.hh}")
            self.move(self.xx, self.yy)
            self.resize(self.ww, self.hh)
            # self.setFixedSize(self.ww, self.hh)

        else:
            screen = QApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                self.resize(self.sizeHint().boundedTo(area.size()))
                self.move(area.left(), area.top())
        
        self.setWindowTitle("Super FRS Detector Manager")
        self.show()
        self.raise_()

    @property
    def nodes(self):
        return self.node_controller.nodes

    def setup_ioc_monitor(self, sorter_directory):
        self.ioc_monitor = IocMonitor(self.node_configs.values(), self)
        self.toolbar.addSeparator()
        self.refresh_iocs = self.toolbar.addAction('Check IOCs')
        self.refresh_iocs.triggered.connect(self.ioc_monitor.refresh)
        self.auto_recover = QCheckBox('Recover after reboot')
        self.auto_recover.setToolTip(
            'Restore previously enabled lingering and missing managed IOCs after a new boot.\n'
            'Clear to skip recovery requests for this session.')
        self.auto_recover.toggled.connect(self.ioc_monitor.set_recovery)
        self.auto_recover.setChecked(True)
        self.toolbar.addWidget(self.auto_recover)
        self.toolbar.addSeparator()
        self.last_check = QLabel('Checking IOCs…')
        self.toolbar.addWidget(self.last_check)

        self.ioc_legend = QLabel()
        self.statusBar().addWidget(self.ioc_legend)
        self.sorter_status = QLabel('Time sorter' if sorter_directory else '')
        self.statusBar().addPermanentWidget(self.sorter_status)
        self.sorter_host = self.node_configs[sorter_directory]['host_name'].lower() if sorter_directory else None
        self.host_states = {}
        for config in self.node_configs.values():
            state = 'checking' if config.get('active', True) else 'inactive'
            self.update_ioc_status(config['host_name'].lower(), state, '')
        self.ioc_monitor.status_changed.connect(self.update_ioc_status)
        self.ioc_monitor.busy_changed.connect(self.set_ioc_check_busy)
        self.ioc_monitor.start()

    def set_ioc_check_busy(self, busy):
        self.refresh_iocs.setEnabled(not busy)
        self.last_check.setText('Checking IOCs…' if busy else 'Checked ' + QTime.currentTime().toString('HH:mm:ss'))

    def update_ioc_status(self, host, state, detail):
        self.host_states[host] = state
        self.sfrs_svg.set_node_status(host, state, detail)

        # Count each physical host once, even when it has several detector regions.
        counts = Counter(self.host_states.values())
        self.ioc_legend.setText('&nbsp;&nbsp;&nbsp;'.join(
            f'<span style="color:{STATUS_COLORS[key]}"><b>▢</b></span> {label} {counts[key]}'
            for key, label in STATUS_LABELS.items() if key != 'checking' or counts[key]))
        if host == self.sorter_host:
            self.sorter_status.setStyleSheet(
                f'border: {STATUS_BORDER_WIDTH}px solid {STATUS_COLORS[state]}; padding: 1px 5px')
            self.sorter_status.setToolTip(f'{host} — {STATUS_LABELS[state]}\n{detail}')

    def setup_detector_menus(self):
        self.detector_menus = {}
        self.detector_nodes = {}
        self.node_actions = {}
        for group in DETECTOR_GROUPS:
            directories = [directory for directory, config in self.node_configs.items()
                           if node_group(config) == group]
            self.detector_nodes[group] = directories
            menu = self.menubar.addMenu(group)
            self.detector_menus[group] = menu
            open_all = menu.addAction('Open all nodes')
            open_all.setEnabled(any(self.node_configs[directory].get('active', True)
                                    for directory in directories))
            open_all.triggered.connect(
                lambda checked=False, group=group: self.set_detector_windows_open(group, True)
            )
            menu.addAction('Close all nodes').triggered.connect(
                lambda checked=False, group=group: self.set_detector_windows_open(group, False)
            )
            menu.addSeparator()
            for directory in directories:
                config = self.node_configs[directory]
                active = config.get('active', True)
                action = menu.addAction(config['node_name'] + ('' if active else ' (inactive)'))
                action.setCheckable(True)
                action.setEnabled(active)
                if active:
                    action.setToolTip(f"Open or close {config['node_name']} manager ({config['host_name']})")
                else:
                    action.setToolTip(f"{config['node_name']} ({config['host_name']}) is inactive in config/mbs_nodes.yaml")
                action.triggered.connect(
                    lambda checked, directory=directory: self.set_node_window_open(directory, checked)
                )
                self.node_actions[directory] = action
            menu.setEnabled(bool(directories))
            menu.aboutToShow.connect(self.refresh_node_menus)

    def refresh_node_menus(self):
        opened = self.node_controller.open_directories
        for directory, action in self.node_actions.items():
            # Programmatic checks do not trigger the open/close QAction signal.
            action.setChecked(self.node_configs[directory].get('active', True) and directory in opened)

    def set_node_window_open(self, directory, opened):
        if opened:
            self.open_node(directory)
        else:
            self.node_controller.close_node(self.node_configs[directory])
            self.refresh_node_menus()

    def set_detector_windows_open(self, group, opened):
        for directory in self.detector_nodes[group]:
            if opened and not self.node_configs[directory].get('active', True):
                continue
            self.set_node_window_open(directory, opened)

    def toggle_node(self, element_id):
        config = self.node_lookup.get(element_id.upper())
        if config is None:
            return self.open_node(element_id)
        directory = config['directory'].upper()
        self.set_node_window_open(directory, directory not in self.node_controller.open_directories)

    def open_node(self, element_id):
        config = self.node_lookup.get(element_id.upper())
        if config is None:
            QMessageBox.information(
                self, 'Node not configured',
                f'{element_id} has no node entry in config/mbs_nodes.yaml.\n'
                'Add its directory and host_name to enable this detector.'
            )
            return
        if not config.get('active', True):
            QMessageBox.information(
                self, 'Node inactive',
                f"{config['node_name']} ({config['host_name']}) is inactive in config/mbs_nodes.yaml.\n"
                'This planned node cannot be opened until it is activated.'
            )
            return
        try:
            node = self.node_controller.open_node(config)
            self.refresh_node_menus()
            return node
        except RuntimeError as error:
            logger.error(str(error))
            QMessageBox.critical(self, 'Cannot open node manager', str(error))
            self.refresh_node_menus()

    #==========================================================================
    def open_external_browsers(self):

        for node in self.nodes:
            node_host = node.node_host
            logger.info(f"Opening {node_host} dashboard...")
            node.open_external_browser()
            
    #==========================================================================
    def show_all_dashboards(self):

        for node in self.nodes:
            logger.info(f"Showing {node.name} dashboard...")
            node.show_hide_dashboard()
       
    #==========================================================================
    def closeEvent(self, event):
        '''Must stay with Main widget'''
        logger.debug("closeEvent")
        self.node_menu_timer.stop()
        self.ioc_monitor.stop()
        self.stop_konsole_monitor()
        self.save_window_data() # save window position and size on close

        # accept the close event to allow the window to close
        event.accept() # let the window close

#******************************************************************************
# M A I N
#******************************************************************************
if __name__ == "__main__":

    # Check if running in graphical mode
    if not os.environ.get('DISPLAY'):
        sys.stderr.write("No X11 display detected. Exiting.\n")
        sys.exit(1)

    app = QApplication(sys.argv)
    # app.setStyle('Windows')

    import signal
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # restore default Ctrl+C behavior
    
    import scripts.CheckForAnotherInstance as check
    if check.CheckForAnotherInstance(sys.argv[0]) != None:
        sys.exit( 0 )

    window = SuperFrsManager()

    sys.exit(app.exec())
