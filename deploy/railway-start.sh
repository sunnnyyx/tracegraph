#!/bin/sh
set -eu

if ! mountpoint -q /data; then
    echo "Attach the persistent Railway volume at /data before starting TraceGraph." >&2
    exit 1
fi

# Railway mounts new volumes as root. Only the startup wrapper needs that UID.
install -d -m 0700 -o tracegraph -g tracegraph /data/workspaces
export TRACEGRAPH_DATA=/data/workspaces
export TRACEGRAPH_READ_ONLY=0
exec setpriv --reuid=tracegraph --regid=tracegraph --init-groups --no-new-privs \
    python -m app api --host 0.0.0.0 --port "${PORT:-8000}" --with-worker
