#!/bin/bash
# Virtual screen, VNC server bound to this container only, a websocket bridge
# for nginx, then the worker as the main process.
set -eu
umask 077
export HOME=/tmp/home
mkdir -p "$HOME"
rm -f /tmp/.X99-lock

Xvfb :99 -screen 0 1360x900x24 -nolisten tcp &
for _ in $(seq 50); do [ -S /tmp/.X11-unix/X99 ] && break; sleep 0.1; done
openbox &

python -m apply_app.cli vnc-password > "$HOME/vnc"
x11vnc -display :99 -localhost -rfbport 5900 -passwdfile "$HOME/vnc" -forever -shared -noxdamage -quiet -loop >/dev/null 2>&1 &
/usr/bin/python3 -m websockify 6080 127.0.0.1:5900 >/dev/null 2>&1 &

exec python -m apply_app.service browser
