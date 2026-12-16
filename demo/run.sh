#!/bin/bash
# Demo isolado para screenshots: recria .demo/ e sobe o manager na porta 8766.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DEMO_DIR="$REPO_DIR/.demo"
PORT="${PWM_DEMO_PORT:-8766}"

if [ -z "$REPO_DIR" ] || [ "$DEMO_DIR" != "$REPO_DIR/.demo" ]; then
    echo "demo: caminho inesperado para DEMO_DIR: $DEMO_DIR" >&2
    exit 1
fi

if [ -x "$REPO_DIR/.venv/bin/python" ]; then
    PYTHON="$REPO_DIR/.venv/bin/python"
else
    PYTHON="python3"
fi

if "$PYTHON" - "$PORT" <<'PY'
import socket
import sys

sock = socket.socket()
sock.settimeout(0.4)
try:
    sock.connect(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(0)
finally:
    sock.close()
sys.exit(1)
PY
then
    :
else
    echo "demo: porta $PORT ocupada — pare o serviço que a usa ou defina PWM_DEMO_PORT" >&2
    exit 1
fi

for var in $(env | sed -n 's/^\(PWM_[A-Za-z0-9_]*\)=.*/\1/p'); do
    unset "$var"
done
unset ADMIN_PASSWORD_HASH PBKDF2_ITERATIONS AES_KEY_SIZE SESSION_TTL_SECONDS

rm -rf "$DEMO_DIR"

export PWM_DATA_DIR="$DEMO_DIR/data"
export PWM_EXTERNAL_HOME="$DEMO_DIR/home"
export PWM_ENV_FILE="$DEMO_DIR/home/.config/pwa-manager/.env"
export PATH="$DEMO_DIR/bin:$PATH"
export PYTHONPATH="$REPO_DIR${PYTHONPATH:+:$PYTHONPATH}"

cd "$REPO_DIR"
"$PYTHON" "$REPO_DIR/demo/seed.py"

echo "demo: abra http://127.0.0.1:$PORT (senha pwa-demo-2026)"
exec "$PYTHON" -m uvicorn adapter.main:app \
    --host 127.0.0.1 --port "$PORT" --workers 1
