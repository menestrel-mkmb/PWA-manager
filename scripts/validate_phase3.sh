#!/bin/bash
set -e

PASSWORD="${PWM_TEST_PASSWORD:-test}"   # senha admin real do .env local
PORT=8765
BASE="http://127.0.0.1:${PORT}"

# NOTA: 'cmd && ok || fail' é deliberado — 'set -e' NÃO aborta quando só
# o lado esquerdo de um && falha; o fail explícito garante o abort.
ok()   { echo "  ✅ $1"; }
fail() { echo "  ❌ $1"; exit 1; }

echo "🚀 Iniciando servidor..."
if curl -s -o /dev/null --max-time 1 "${BASE}/"; then
  echo "  ℹ️  reaproveitando servidor já rodando em ${BASE}"
else
  PATH="$PWD/.venv/bin:$PATH" uvicorn adapter.main:app --host 127.0.0.1 --port "${PORT}" &
  SERVER_PID=$!
  trap 'kill $SERVER_PID 2>/dev/null || true' EXIT
  sleep 2
fi

echo "🔐 Login..."
COOKIE=$(curl -s -c - -X POST "${BASE}/api/auth/login" \
  -H "Content-Type: application/json" \
  -d "{\"password\":\"${PASSWORD}\"}" | grep pwm_session | awk '{print $NF}' | tr -d '\r')
[ -n "${COOKIE}" ] && ok "JWT recebido (httponly)" || fail "login sem cookie"

echo "🔓 Unlock (chave derivada simulada)..."
KEY_B64=$(python3 -c "import base64; print(base64.b64encode(bytes(range(32))).decode())")
CODE=$(curl -s -o /dev/null -w "%{http_code}" -b "pwm_session=${COOKIE}" \
  -X POST "${BASE}/api/auth/unlock" -H "Content-Type: application/json" \
  -d "{\"aes_key_b64\":\"${KEY_B64}\"}")
[ "${CODE}" = "204" ] && ok "204 No Content" || fail "unlock veio ${CODE}, esperado 204"

echo "👤 Endpoint protegido..."
BODY=$(curl -s -b "pwm_session=${COOKIE}" "${BASE}/api/personas")
echo "${BODY}" | grep -q "\[" && ok "lista de personas acessível" \
  || fail "personas inacessível: ${BODY}"

echo "📡 SSE lock (perfis reais para gerar progress)..."
mkdir -p data/profiles/e2e1 data/profiles/e2e2
echo 'pref("e", 1);' > data/profiles/e2e1/user.js
echo 'pref("e", 1);' > data/profiles/e2e2/user.js
SSE_LOG=$(mktemp)
curl -s -N --max-time 10 -b "pwm_session=${COOKIE}" \
  -X POST "${BASE}/api/actions/lock" > "${SSE_LOG}" || true
grep -q "event: complete" "${SSE_LOG}" && grep -q "event: wiped" "${SSE_LOG}" \
  && ok "eventos complete + wiped" || fail "stream SSE incompleto"
grep -q '"encrypted"' "${SSE_LOG}" && ok "payload com perfis criptografados" \
  || fail "sem payload encrypted"
[ ! -d data/profiles/e2e1 ] && ok "diretórios removidos pelo lock" \
  || fail "perfil e2e1 ainda presente"
rm -f "${SSE_LOG}" data/profiles/e2e1.aes data/profiles/e2e2.aes

echo "🔒 Acesso pós-lock revogado..."
CODE=$(curl -s -o /dev/null -w "%{http_code}" -b "pwm_session=${COOKIE}" \
  "${BASE}/api/personas")
# 401 = cliente honrou invalidação do cookie; 403 = cookie antigo mas chave wiped.
# Ambos provam a revogação (browser real => 401, ver teste de integração).
{ [ "${CODE}" = "401" ] || [ "${CODE}" = "403" ]; } \
  && ok "acesso negado (${CODE})" || fail "sessão ainda válida após lock (${CODE})"

echo "🛑 Parando servidor..."
if [ -n "${SERVER_PID:-}" ]; then
  kill ${SERVER_PID} 2>/dev/null || true
  wait ${SERVER_PID} 2>/dev/null || true
  trap - EXIT
fi

echo "✅ Fase 3 VALIDADA!"
