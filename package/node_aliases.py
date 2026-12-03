"""Resolve detector aliases to one canonical node configuration per physical PC."""

__author__ = 'Irakli Keshelashvili'
__email__ = 'i.keshelashvili@gsi.de'


def node_config_lookup(node_configs):
    lookup = {}
    for node in node_configs:
        aliases = node.get('aliases', [])
        if not isinstance(aliases, (list, tuple)):
            raise ValueError(f"Aliases for {node['directory']} must be a list of detector names")
        for name in (node['directory'], *aliases):
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"Invalid detector name for {node['directory']}: {name!r}")
            key = name.strip().upper()
            if key in lookup and lookup[key] is not node:
                raise ValueError(f'Detector name {name} is assigned to more than one node')
            lookup[key] = node
    return lookup
