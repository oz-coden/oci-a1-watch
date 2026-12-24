#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
export PATH="$HOME/bin:$HOME/.local/bin:/usr/local/bin:$PATH"
exec /usr/bin/flock -n .watch.lock /usr/bin/python3 ./a1_watch.py "$@"
