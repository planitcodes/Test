#!/bin/sh
# Runs once per start, as root: give the folders to the APPLY user, then
# migrate the database as that user.
set -eu
: "${APPLY_UID:=1000}" "${APPLY_GID:=1000}"
for d in /data /secrets; do
  # Also repairs single files, such as a backup restored with sudo.
  find "$d" -xdev \( ! -user "$APPLY_UID" -o ! -group "$APPLY_GID" \) -exec chown -h "$APPLY_UID:$APPLY_GID" {} +
done
chmod 700 /data /secrets
exec setpriv --reuid "$APPLY_UID" --regid "$APPLY_GID" --clear-groups python -m apply_app.cli migrate
