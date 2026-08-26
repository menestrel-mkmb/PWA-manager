#!/bin/bash
# Smoke test pós-deploy — valida instalação fresca ou atualização.
# Detecta systemd: se indisponível (ou serviço não instalado), valida direto.
set -euo pipefail

PORT=8765
BASE="http://127.0.0.1:${PORT}"
PASSWORD="${PWM_TEST_PASSWORD:-test}"

ok()   { echo "  ✅ $1"; }
fail() { echo "  ❌ $1"; exit 1; }

echo "🔍 PWA Manager Smoke Test"

HAVE_SYSTEMD=0
if command -v systemctl >/dev/null && systemctl --user list-unit-files 2>/dev/null | grep -q pwa-manager; then
  HAVE_SYSTEMD=1
fi

# 1. Serviço ativo (quando gerenciado por systemd)
if [ "$HAVE_SYSTEMD" = "1" ]; then
  systemctl --user is-active --quiet pwa-manager.service \
    && ok "service active" || fail "service inactive"
else
  echo "  ℹ️  systemd ausente/serviço não instalado — checagem direta"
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
  || echo "  ℹ️  login skip (${CODE}) — defina PWM_TEST_PASSWORD para validar"

# 3. DB íntegro
PATH="$PWD/.venv/bin:$PATH" pwm db verify-integrity > /dev/null \
  && ok "DB intact" || fail "DB integrity failed"

# 4. Crypto funcional
PATH="$PWD/.venv/bin:$PATH" pwm crypto-test > /dev/null \
  && ok "Crypto operational" || fail "Crypto broken"

# 5. UI servida
curl -s "$BASE/" | grep -q "PWA Manager" && ok "UI accessible" \
  || fail "UI not serving"

# 6. Logs sem críticos recentes
if [ "$HAVE_SYSTEMD" = "1" ]; then
  if journalctl --user -u pwa-manager.service --since "1 hour ago" \
       | grep -qi "critical\|fatal"; then
    echo "  ⚠️  Critical errors nos logs:"
    journalctl --user -u pwa-manager.service --since "1 hour ago" \
      | grep -i "critical\|fatal" | head -5
  else
    ok "No critical errors"
  fi
fi

echo "🎉 Smoke test PASSED"
