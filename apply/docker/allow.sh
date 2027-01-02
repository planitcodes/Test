#!/bin/sh
# Turns APPLY_ALLOWED_NETWORKS into nginx rules. "any" removes the restriction.
set -eu
out=/tmp/allow.conf
: > "$out"
[ "${APPLY_ALLOWED_NETWORKS:-}" = any ] && exit 0
for n in $(echo "${APPLY_ALLOWED_NETWORKS:-127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,fc00::/7,fe80::/10,::1}" | tr ',' ' '); do
  echo "allow $n;" >> "$out"
done
echo "deny all;" >> "$out"
