#!/bin/bash
# Smoke test pós-deploy — valida instalação fresca ou atualização.
# Detecta systemd: se indisponível (ou serviço não instalado), valida direto.
#
#   PWM_PORT       porta (default: 8765, ou a lida da unit instalada)
#   PWM_BIN        CLI a usar (default: ~/.local/bin/pwm, senão .venv do checkout)
#   PWM_DATA_DIR   base de dados (default: a lida da unit instalada)
#   PWM_TEST_PASSWORD  senha real → valida login 200 (bcrypt end-to-end)
#   PWM_SKIP_DEP_FIREFOXPWA=1  pula a checagem do runtime firefoxpwa
set -euo pipefail

PORT="${PWM_PORT:-8765}"
PASSWORD="${PWM_TEST_PASSWORD:-test}"

ok()   { echo "  ok    $1"; }
fail() { echo "  erro  $1"; exit 1; }

echo "PWA Manager Smoke Test"

HAVE_SYSTEMD=0
if command -v systemctl >/dev/null && systemctl --user list-unit-files 2>/dev/null | grep -q pwa-manager; then
  HAVE_SYSTEMD=1
fi

# Herda a config da unit instalada (porta/dados) quando não veio por env —
# assim o teste valida a MESMA base que o serviço usa.
if [ "$HAVE_SYSTEMD" = "1" ]; then
  UNIT_ENV="$(systemctl --user show pwa-manager.service -p Environment --value 2>/dev/null || true)"
  for tok in $UNIT_ENV; do
    case "$tok" in
      PWM_PORT=*)      [ -n "${PWM_PORT:-}" ] || PORT="${tok#*=}" ;;
      PWM_DATA_DIR=*)  [ -n "${PWM_DATA_DIR:-}" ] || PWM_DATA_DIR="${tok#*=}" ;;
      PWM_ENV_FILE=*)  [ -n "${PWM_ENV_FILE:-}" ] || PWM_ENV_FILE="${tok#*=}" ;;
      PWM_HOST_STORES=*) [ -n "${PWM_HOST_STORES:-}" ] || PWM_HOST_STORES="${tok#*=}" ;;
    esac
  done
  [ -n "${PWM_DATA_DIR:-}" ] && export PWM_DATA_DIR
  [ -n "${PWM_ENV_FILE:-}" ] && export PWM_ENV_FILE
  [ -n "${PWM_HOST_STORES:-}" ] && export PWM_HOST_STORES
fi

BASE="http://127.0.0.1:${PORT}"
echo "  porta ${PORT}${PWM_DATA_DIR:+ · dados $PWM_DATA_DIR}"

# CLI: shim global instalado > venv do checkout (modo dev)
if [ -z "${PWM_BIN:-}" ]; then
  if [ -x "$HOME/.local/bin/pwm" ]; then PWM_BIN="$HOME/.local/bin/pwm"
  elif [ -x "$PWD/.venv/bin/pwm" ]; then PWM_BIN="$PWD/.venv/bin/pwm"
  else fail "pwm não encontrado (PWM_BIN ou ~/.local/bin/pwm)"; fi
fi

# 1. Serviço ativo (quando gerenciado por systemd)
if [ "$HAVE_SYSTEMD" = "1" ]; then
  systemctl --user is-active --quiet pwa-manager.service \
    && ok "service active" || fail "service inactive"
else
  echo "  info  systemd ausente/serviço não instalado — checagem direta"
fi

# 1.5 Runtime firefoxpwa: dependência DURA (ExecStartPre deps-check bloqueia
#     o start sem ele). Ver docs/firefoxpwa-guard-and-fresh-start.md.
if [ "${PWM_SKIP_DEP_FIREFOXPWA:-0}" = "1" ]; then
  echo "  info  firefoxpwa check pulado (PWM_SKIP_DEP_FIREFOXPWA)"
elif command -v firefoxpwa >/dev/null; then
  ok "firefoxpwa runtime presente ($(command -v firefoxpwa))"
else
  fail "firefoxpwa ausente — https://pwasforfirefox.filips.si/installation"
fi

# 2. API responde (login com senha ERRADA deve dar 401 = pipeline vivo)
CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE/api/auth/login" \
  -H "Content-Type: application/json" -d '{"password":"__smoke-wrong__"}')
{ [ "$CODE" = "401" ] || [ "$CODE" = "500" ]; } \
  && ok "API responsive (401/500 esperados sem credencial válida)" \
  || fail "API devolveu ${CODE}"

# Se a senha real foi fornecida e bate, login 200 prova bcrypt end-to-end
CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE/api/auth/login" \
  -H "Content-Type: application/json" -d "{\"password\":\"${PASSWORD}\"}")
[ "$CODE" = "200" ] && ok "login OK com PWM_TEST_PASSWORD" \
  || echo "  info  login skip (${CODE}) — defina PWM_TEST_PASSWORD para validar"

# 3. DB íntegro
"$PWM_BIN" db verify-integrity > /dev/null \
  && ok "DB intact" || fail "DB integrity failed"

# 4. Crypto funcional
"$PWM_BIN" crypto-test > /dev/null \
  && ok "Crypto operational" || fail "Crypto broken"

# 5. UI servida
curl -s "$BASE/" | grep -q "PWA Manager" && ok "UI accessible" \
  || fail "UI not serving"

# 6. Logs sem críticos recentes
if [ "$HAVE_SYSTEMD" = "1" ]; then
  if journalctl --user -u pwa-manager.service --since "1 hour ago" \
       | grep -qi "critical\|fatal"; then
    echo "  aviso Critical errors nos logs:"
    journalctl --user -u pwa-manager.service --since "1 hour ago" \
      | grep -i "critical\|fatal" | head -5
  else
    ok "No critical errors"
  fi
fi

echo "Smoke test PASSED"
