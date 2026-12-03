#!/bin/sh
# Open the current node distribution using the shared console launcher.
# Author: Irakli Keshelashvili <i.keshelashvili@gsi.de>
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec python3 "$script_dir/../scripts/konsole_manager.py" --nodes all --screens mbs,web --open
