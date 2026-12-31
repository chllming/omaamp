#!/bin/sh
# Every test file in a process of its own, eight at a time. Exits 1 and shows the output of those that fail.
# They get an empty home, so nothing depends on or touches your own settings and sign-in, and the windows they build go to
# a screen of their own (GTK's broadway), never to the desktop.
cd "$(dirname "$0")/.." || exit 1
node="$(node -p process.execPath 2>/dev/null)" && PATH="$(dirname "$node"):$PATH" # a version manager looks in the home
export HOME="$(mktemp -d)"
unset XDG_CONFIG_HOME XDG_STATE_HOME XDG_CACHE_HOME XDG_DATA_HOME
trap 'rm -rf "$HOME"' EXIT
if command -v gtk4-broadwayd >/dev/null; then
  export XDG_RUNTIME_DIR="$(mktemp -d)" GDK_BACKEND=broadway BROADWAY_DISPLAY=":$((100 + $$ % 900))"
  gtk4-broadwayd --unixsocket="$XDG_RUNTIME_DIR/web" "$BROADWAY_DISPLAY" >/dev/null 2>&1 &
  screen=$!
  trap 'kill $screen 2>/dev/null; rm -rf "$HOME" "$XDG_RUNTIME_DIR"' EXIT
  sleep 0.5
fi
ls tests/test_*.py | xargs -P 8 -I{} sh -c '
  out=$(PYTHONPATH=tests /usr/bin/python3 -W ignore -m unittest "{}" 2>&1) && echo "ok   {} $(echo "$out" | grep ^Ran)" ||
  { echo "FAIL {}"; echo "$out" | tail -60; exit 1; }'
