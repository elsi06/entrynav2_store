#!/bin/sh
# Lease changes and menu actions share the same network lock.
exec "$(dirname "$0")/access.sh" "$@"
