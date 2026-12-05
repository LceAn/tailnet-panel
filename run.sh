#!/usr/bin/env sh
# Convenience launcher for a source checkout (no install needed).
set -e
cd "$(dirname "$0")"
exec python3 -m tailnet_panel "$@"
