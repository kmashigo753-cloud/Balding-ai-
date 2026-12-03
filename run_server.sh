#!/usr/bin/env bash
# Keep the Balding AI app answering on $PORT.
#
# The workspace's static fallback sometimes grabs the port first (it serves the
# templates folder, so / works but /login 404s). Previously the app job exited on
# the bind error, retried three times and gave up — the preview stayed broken
# until someone noticed. This loop never gives up: it waits for the port, binds
# when it is free, and brings the app back if it dies.
set -u
cd "$(dirname "$0")"
PORT="${PORT:-3000}"
export PORT

while true; do
  if curl -fsS -o /dev/null "http://127.0.0.1:${PORT}/login"; then
    sleep 5
    continue
  fi
  .venv/bin/python app.py
  echo "[run_server] app exited ($?), retrying in 5s" >&2
  sleep 5
done
