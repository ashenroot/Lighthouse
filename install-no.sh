#!/usr/bin/env bash
# Norway: runs install-region.sh with the region filled in. Usage: sudo bash install-no.sh [--dir DIR] [--port PORT] [--base DIR] HOSTNAME
set -euo pipefail
exec bash "$(dirname "$(readlink -f "$0")")/install-region.sh" no "$@"
