#!/usr/bin/env bash
# Set one key in deploy/secrets/prod.env without the value touching the clipboard, the screen or
# the shell history: it is typed or pasted at a hidden prompt.
#   deploy/secrets/set-value.sh GHCR_TOKEN
set -euo pipefail
key=${1:?usage: set-value.sh KEY}
env_file="$(dirname "$0")/prod.env"
[[ -f "$env_file" ]] || { echo "no $env_file" >&2; exit 2; }
grep -q "^${key}=" "$env_file" || { echo "$key is not in $env_file" >&2; exit 2; }
read -rsp "Paste the value for $key, then press Enter: " value; echo
value=${value//[$'\r\n']/}
[[ -n "$value" ]] || { echo "Empty: nothing changed." >&2; exit 1; }
KEY="$key" VALUE="$value" python3 - "$env_file" <<'PY'
import os, sys
path, key, value = sys.argv[1], os.environ["KEY"], os.environ["VALUE"]
lines = open(path).read().splitlines()
lines = [f"{key}={value}" if line.startswith(key + "=") else line for line in lines]
fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    f.write("\n".join(lines) + "\n")
os.replace(path + ".new", path)
PY
echo "$key saved (${#value} characters)."
