#!/usr/bin/env bash
# Great Britain: runs install-region.sh with the region filled in. Usage: sudo bash install-uk.sh [--dir DIR] [--port PORT] [--base DIR] HOSTNAME
set -euo pipefail
exec bash "$(dirname "$(readlink -f "$0")")/install-region.sh" uk "$@"
