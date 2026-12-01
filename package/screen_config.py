"""Select the same node screens for remote sessions, consoles, and checkboxes.

Author: Irakli Keshelashvili <i.keshelashvili@gsi.de>
"""

from collections.abc import Mapping

from node_groups import node_group

MUSIC_SCREENS = frozenset({'ioc_nhv', 'ioc_phv'})


def screens_for_group(screens, group):
    """Keep the configured order, with HV IOC screens restricted to MUSIC."""
    if group == 'MUSIC':
        return list(screens)
    return [screen for screen in screens if screen not in MUSIC_SCREENS]


def screens_for_node(screens, node):
    # GUI widgets and detached-node proxies expose attributes rather than a mapping.
    if not isinstance(node, Mapping):
        node = {'directory': node.directory, 'node_name': node.name}
    return screens_for_group(screens, node_group(node))
