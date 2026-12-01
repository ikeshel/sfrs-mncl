#!/bin/sh
# Stop the IOCs before closing the configured screens; keep the legacy filename.
# Author: Irakli Keshelashvili <i.keshelashvili@gsi.de>
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec python3 "$script_dir/../scripts/node_screens.py" stop "$@"
