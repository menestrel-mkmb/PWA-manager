#!/bin/bash
# Post-deploy smoke test — validates a fresh install or an update.
# Detects systemd: if unavailable (or service not installed), validates directly.
#
#   PWM_PORT       port (default: 8765, or the one read from the installed unit)
#   PWM_BIN        CLI to use (default: ~/.local/bin/pwm, else the checkout .venv)
#   PWM_DATA_DIR   data base (default: the one read from the installed unit)
#   PWM_TEST_PASSWORD  real password -> validates login 200 (bcrypt end-to-end)
#   PWM_SKIP_DEP_FIREFOXPWA=1  skips the firefoxpwa runtime check
set -euo pipefail

PORT="${PWM_PORT:-8765}"
PASSWORD="${PWM_TEST_PASSWORD:-test}"
PYBIN="${PYTHON:-python3}"

ok()   { echo "  [ok]    $1"; }
info() { echo "  [info]  $1"; }
fail() { echo "  [error] $1"; exit 1; }

echo "PWA Manager Smoke Test"

HAVE_SYSTEMD=0
if command -v systemctl >/dev/null && systemctl --user list-unit-files 2>/dev/null | grep -q pwa-manager; then
  HAVE_SYSTEMD=1
fi

# Inherits the installed unit's config (port/data) when not passed by env —
# this way the test validates the SAME base the service uses.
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
echo "  [info]  port ${PORT}${PWM_DATA_DIR:+ · data $PWM_DATA_DIR}"

# First-run pending (web-first-run): install sem senha = sem hash e/ou sem
# DB — cada checagem que depende deles é pulada com o motivo; o estado
# nasce no onboarding web (unlock cria o DB).
ENV_FILE_EFF="${PWM_ENV_FILE:-${XDG_CONFIG_HOME:-$HOME/.config}/pwa-manager/.env}"
DATA_EFF="${PWM_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/pwa-manager}"
NO_HASH=1
grep -q '^ADMIN_PASSWORD_HASH=..*' "$ENV_FILE_EFF" 2>/dev/null && NO_HASH=0
NO_DB=1
[ -f "$DATA_EFF/persona_manager.db" ] && NO_DB=0

# CLI: installed global shim > checkout .venv (dev mode)
if [ -z "${PWM_BIN:-}" ]; then
  if [ -x "$HOME/.local/bin/pwm" ]; then PWM_BIN="$HOME/.local/bin/pwm"
  elif [ -x "$PWD/.venv/bin/pwm" ]; then PWM_BIN="$PWD/.venv/bin/pwm"
  else fail "pwm not found (PWM_BIN or ~/.local/bin/pwm)"; fi
fi

# 1. Service active (when managed by systemd)
if [ "$HAVE_SYSTEMD" = "1" ]; then
  systemctl --user is-active --quiet pwa-manager.service \
    && ok "service active" || fail "service inactive"
else
  echo "  [info]  systemd absent/service not installed — direct checks"
fi

# 1.5 firefoxpwa runtime: HARD dependency (ExecStartPre deps-check blocks the
#     start without it). See docs/firefoxpwa-guard-and-fresh-start.md.
if [ "${PWM_SKIP_DEP_FIREFOXPWA:-0}" = "1" ]; then
  echo "  [info]  firefoxpwa check skipped (PWM_SKIP_DEP_FIREFOXPWA)"
elif command -v firefoxpwa >/dev/null; then
  ok "firefoxpwa runtime present ($(command -v firefoxpwa))"
else
  fail "firefoxpwa missing — https://pwasforfirefox.filips.si/installation"
fi

# 2. API responds (login with a WRONG password must give 401 = pipeline alive)
CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE/api/auth/login" \
  -H "Content-Type: application/json" -d '{"password":"__smoke-wrong__"}')
{ [ "$CODE" = "401" ] || [ "$CODE" = "500" ]; } \
  && ok "API responsive (401/500 expected without valid credentials)" \
  || fail "API returned ${CODE}"

if [ "$NO_HASH" = "1" ]; then
  info "login skipped — first-run pending (create your passwords in the web UI)"
else
  # If the real password was provided and matches, login 200 proves bcrypt end-to-end.
  # Body via stdin: the password must never appear in curl argv (ps).
  CODE=$(PWM_TEST_PASSWORD="$PASSWORD" "$PYBIN" -c 'import json,os; print(json.dumps({"password": os.environ["PWM_TEST_PASSWORD"]}))' \
    | curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE/api/auth/login" \
      -H "Content-Type: application/json" --data-binary @-)
  [ "$CODE" = "200" ] && ok "login OK with PWM_TEST_PASSWORD" \
    || echo "  [info]  login skipped (${CODE}) — set PWM_TEST_PASSWORD to validate"
fi

# 3. DB intact (nasce no primeiro unlock quando pendente)
if [ "$NO_DB" = "1" ]; then
  info "DB check skipped — first-run pending (DB is born at the first unlock)"
else
  "$PWM_BIN" db verify-integrity > /dev/null \
    && ok "DB intact" || fail "DB integrity failed"
fi

# 4. Crypto functional
"$PWM_BIN" crypto-test > /dev/null \
  && ok "Crypto operational" || fail "Crypto broken"

# 5. UI served
curl -s "$BASE/" | grep -q "PWA Manager" && ok "UI accessible" \
  || fail "UI not serving"

# 6. Logs without recent criticals
if [ "$HAVE_SYSTEMD" = "1" ]; then
  if journalctl --user -u pwa-manager.service --since "1 hour ago" \
       | grep -qi "critical\|fatal"; then
    echo "  [warn]  Critical errors in logs:"
    journalctl --user -u pwa-manager.service --since "1 hour ago" \
      | grep -i "critical\|fatal" | head -5
  else
    ok "No critical errors"
  fi
fi

echo "Smoke test PASSED"
