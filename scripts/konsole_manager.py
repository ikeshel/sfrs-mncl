#!/usr/bin/env python3
"""Open named node consoles and position them within the connected monitors."""

__author__ = 'Irakli Keshelashvili'
__copyright__ = 'Copyright 2026, The Super FRS Project'
__version__ = '0.0.1'
__maintainer__ = 'Irakli Keshelashvili'
__email__ = 'i.keshelashvili@gsi.de'
__status__ = 'Production'

import argparse
from dataclasses import dataclass
import logging
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'package'))
from node_groups import node_group
from screen_config import screens_for_node

USERNAME = 'ikeshel'
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    def intersection(self, other):
        x, y = max(self.x, other.x), max(self.y, other.y)
        right = min(self.x + self.w, other.x + other.w)
        bottom = min(self.y + self.h, other.y + other.h)
        return Rect(x, y, right - x, bottom - y) if right > x and bottom > y else None


def load_config(root=ROOT):
    root = Path(root)
    nodes = yaml.safe_load((root / 'config/mbs_nodes.yaml').read_text())['nodes']
    screens = yaml.safe_load((root / 'config/node_screens.yaml').read_text())['screens']
    # Use the same host list as the GUI, including every configured SCIFI node.
    return {node['host_name']: node for node in nodes}, list(screens)


def run(command):
    result = subprocess.run(command, capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise RuntimeError(f"{command[0]}: {result.stderr.strip() or result.stdout.strip()}")
    return result


def parse_monitors(output):
    monitors = []
    for match in re.finditer(r'^\S+ connected (?:primary )?(\d+)x(\d+)([+-]\d+)([+-]\d+)', output, re.M):
        width, height, x, y = map(int, match.groups())
        rect = Rect(x, y, width, height)
        if rect not in monitors:
            monitors.append(rect)
    return monitors


def parse_workarea(output):
    for line in output.splitlines():
        if not re.match(r'^\d+\s+\*\s+', line):
            continue
        match = re.search(r'\bWA:\s*(-?\d+),(-?\d+)\s+(\d+)x(\d+)', line)
        if match:
            return Rect(*map(int, match.groups()))
    return None


def get_monitor_workareas():
    try:
        monitors = parse_monitors(run(['xrandr', '--query']).stdout)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        monitors = []
    if not monitors:
        output = run(['xdpyinfo']).stdout
        match = re.search(r'dimensions:\s+(\d+)x(\d+)', output)
        if not match:
            raise RuntimeError('Cannot determine desktop geometry')
        monitors = [Rect(0, 0, *map(int, match.groups()))]
    try:
        workarea = parse_workarea(run(['wmctrl', '-d']).stdout)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        workarea = None
    if workarea is not None:
        clipped = [rect.intersection(workarea) for rect in monitors]
        monitors = [rect for rect in clipped if rect is not None]
    if not monitors:
        raise RuntimeError('No monitor intersects the current desktop work area')
    return monitors


def console_positions(nodes, screens, monitors):
    """Use bounded columns on real monitors; reuse slots when many nodes are open."""
    positions = {}
    for index, (host, node) in enumerate(nodes.items()):
        area = monitors[index % len(monitors)]
        columns = max(1, area.w // 600)
        local_index = index // len(monitors)
        column = local_index % columns
        width = area.w // columns
        applicable = screens_for_node(screens, node)
        if not applicable:
            continue
        row_height = area.h // len(applicable)
        # Leave space for window borders/title bars and a small overlap offset.
        offset = min((local_index // columns) * 24, max(0, width // 4))
        for row, screen in enumerate(applicable):
            x = area.x + column * width + 8 + offset
            y = area.y + row * row_height + 8
            w = max(1, width - 24 - offset)
            h = max(1, row_height - 48)
            x = min(max(area.x, x), area.x + area.w - w)
            y = min(max(area.y, y), area.y + area.h - h)
            positions[(host, screen)] = Rect(x, y, w, h)
    return positions


def find_window(title):
    pattern = re.compile(rf'(?<![\w@.-]){re.escape(title)}(?=$|[\s–—])')
    for line in run(['wmctrl', '-l']).stdout.splitlines():
        fields = line.split(None, 3)
        if len(fields) == 4 and pattern.search(fields[3]):
            return fields[0]
    return None


def open_konsol(title, login, screen, group=None):
    arguments = f' --group {shlex.quote(group)}' if group else ''
    remote = (f'~/sfrs-mncl/bin/check_screens.csh{arguments} --console; '
              f'screen -dr {shlex.quote(screen)}')
    command = (f'ssh -X -t {shlex.quote(login)} {shlex.quote(remote)}; '
               "bash -lc 'echo Session ended; exec bash'")
    return subprocess.Popen(['konsole', '-p', f'tabtitle={title}', '--hold',
                             '-e', 'bash', '-lc', command])


def wait_for_window(title):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        window = find_window(title)
        if window is not None:
            return window
        time.sleep(0.1)
    raise RuntimeError(f'Konsole window did not appear: {title}')


def move_window(window, rect):
    run(['wmctrl', '-i', '-r', window, '-b', 'remove,maximized_vert,maximized_horz'])
    run(['wmctrl', '-i', '-r', window, '-e', f'0,{rect.x},{rect.y},{rect.w},{rect.h}'])


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--nodes', required=True, help='Comma-separated hostnames from mbs_nodes.yaml, or all')
    parser.add_argument('--screens', required=True, help='Comma-separated screen names, or all')
    actions = parser.add_mutually_exclusive_group(required=True)
    for name, short in [('open', '-o'), ('check', '-c'), ('close', '-x'), ('toggle', '-t')]:
        actions.add_argument(f'--{name}', short, action='store_true')
    args = parser.parse_args(argv)
    try:
        nodes, screens = load_config()
    except (OSError, KeyError, TypeError, yaml.YAMLError) as error:
        logger.error('Cannot load console configuration: %s', error)
        return 1
    selected_nodes = list(dict.fromkeys(value.strip() for value in args.nodes.split(',') if value.strip()))
    selected_screens = list(dict.fromkeys(value.strip() for value in args.screens.split(',') if value.strip()))
    if args.nodes.strip().lower() == 'all':
        selected_nodes = [host for host, node in nodes.items()
                          if node.get('active', True) or args.close or args.check]
    if args.screens.strip().lower() == 'all':
        selected_screens = list(screens)
    if not selected_nodes or not selected_screens:
        parser.error('Select at least one node and one screen')
    unknown_nodes = set(selected_nodes) - nodes.keys()
    unknown_screens = set(selected_screens) - set(screens)
    if unknown_nodes:
        parser.error(f"Nodes not configured in mbs_nodes.yaml: {', '.join(sorted(unknown_nodes))}")
    if unknown_screens:
        parser.error(f"Unknown screens: {', '.join(sorted(unknown_screens))}")
    inactive = [host for host in selected_nodes if not nodes[host].get('active', True)]
    if args.open and inactive:
        parser.error(f"Nodes are inactive in mbs_nodes.yaml: {', '.join(inactive)}")

    positions = {}
    if args.open or args.toggle:
        try:
            active_nodes = {host: node for host, node in nodes.items() if node.get('active', True)}
            positions = console_positions(active_nodes, screens, get_monitor_workareas())
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            logger.warning('Automatic console positioning unavailable: %s', error)
    failed = False
    for host in selected_nodes:
        node = nodes[host]
        applicable = screens_for_node(screens, node)
        for screen in selected_screens:
            title = f'{USERNAME}@{host}_{screen}'
            try:
                window = find_window(title)
                if args.check:
                    logger.info('%s: %s', title, 'open' if window else 'closed')
                elif args.close or (args.toggle and window):
                    if window:
                        run(['wmctrl', '-i', '-c', window])
                elif not node.get('active', True):
                    raise RuntimeError('Node is inactive in mbs_nodes.yaml; no console opened')
                elif screen not in applicable:
                    logger.info('Skipping %s: this IOC screen is only used on MUSIC nodes', title)
                else:
                    if window is None:
                        open_konsol(title, f'{USERNAME}@{host}', screen, node_group(node))
                        window = wait_for_window(title)
                    rect = positions.get((host, screen))
                    if rect:
                        move_window(window, rect)
                    # Recover an existing console on another virtual desktop too.
                    run(['wmctrl', '-i', '-R', window])
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                logger.error('%s: %s', title, error)
                failed = True
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
