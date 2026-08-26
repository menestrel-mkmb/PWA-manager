#!/bin/bash
# Instala o serviço de USUÁRIO do PWA Manager com paths reais desta máquina.
# Uso: ./scripts/install-service.sh [--uninstall]
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_BIN="$REPO_DIR/.venv/bin"
UNIT_SRC="$REPO_DIR/systemd/pwa-manager.service"
UNIT_DST="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/pwa-manager.service"

ok()   { echo "  ✅ $1"; }
fail() { echo "  ❌ $1"; exit 1; }

if [ "${1:-}" = "--uninstall" ]; then
  systemctl --user disable --now pwa-manager.service 2>/dev/null || true
  rm -f "$UNIT_DST"
  systemctl --user daemon-reload
  ok "serviço removido"
  exit 0
fi

[ -x "$VENV_BIN/pwm" ] || fail "venv não encontrado em $VENV_BIN (rode pip install -e .)"
command -v systemctl >/dev/null || fail "systemd indisponível neste ambiente"

mkdir -p "$(dirname "$UNIT_DST")"
sed -e "s|@@REPO_DIR@@|$REPO_DIR|g" -e "s|@@VENV_BIN@@|$VENV_BIN|g" \
    "$UNIT_SRC" > "$UNIT_DST"
ok "unit renderizado: $UNIT_DST"

systemctl --user daemon-reload
systemctl --user enable --now pwa-manager.service
sleep 2
systemctl --user is-active --quiet pwa-manager.service \
  && ok "serviço ATIVO (http://127.0.0.1:8765)" \
  || { journalctl --user -u pwa-manager.service -n 20 --no-pager; fail "serviço não subiu"; }

echo "Para logs: journalctl --user -u pwa-manager.service -f"
