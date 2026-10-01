#!/bin/bash
# Backend de DESENVOLVIMENTO (checkout + .venv) contra os MESMOS dados do
# serviço de produção — sem precisar de symlink no repo
# (docs/runtime-production.md, F3.6).
#
#   ./scripts/dev.sh                 # porta 8765 (falha se o serviço estiver ativo)
#   PWM_PORT=8770 ./scripts/dev.sh   # porta alternativa (UI é same-origin)
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"

export PWM_DATA_DIR="${PWM_DATA_DIR:-$HOME/.local/share/pwa-manager}"
export PWM_ENV_FILE="${PWM_ENV_FILE:-$HOME/.config/pwa-manager/.env}"
# Guarda de stores do host (docs/external-stores-isolation.md): sem isto o
# dev server contra dados reais não consegue escrever catálogo/menu/profiles.
export PWM_HOST_STORES="${PWM_HOST_STORES:-1}"
PORT="${PWM_PORT:-8765}"

echo "🧪 dev: dados em $PWM_DATA_DIR · porta $PORT"
if ! python3 - "$PORT" <<'PY'
import socket, sys
s = socket.socket(); s.settimeout(0.4)
try:
    s.connect(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(0)
finally:
    s.close()
sys.exit(1)
PY
then
  echo "  ⚠️  porta $PORT ocupada — o serviço de produção está rodando?" >&2
  echo "     use PWM_PORT=<outra> ./scripts/dev.sh" >&2
  exit 1
fi

cd "$REPO_DIR"
exec .venv/bin/uvicorn adapter.main:app --host 127.0.0.1 --port "$PORT" --workers 1
