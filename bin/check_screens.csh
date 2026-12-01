#!/bin/sh
# Open every configured screen and start the node's IOCs; keep the legacy filename.
# Author: Irakli Keshelashvili <i.keshelashvili@gsi.de>
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec python3 "$script_dir/../scripts/node_screens.py" open "$@"
