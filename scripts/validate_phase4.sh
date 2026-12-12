#!/bin/bash
set -e

ok()   { echo "  ✅ $1"; }
fail() { echo "  ❌ $1"; exit 1; }
PORT=8765
BASE="http://127.0.0.1:${PORT}"

echo "🎨 Validando UI (Fase 4)..."

# 1. Arquivos obrigatórios
for f in ui/index.html ui/app.js ui/lib/crypto.js ui/lib/api.js \
         ui/stores/auth.js ui/stores/dashboard.js \
         ui/components/LoginView.js ui/components/Dashboard.js \
         ui/components/SecureLockBtn.js ui/components/RecoveryView.js; do
  [ -f "$f" ] || fail "missing: $f"
done
ok "arquivos presentes"

# 2. Sintaxe ES modules via vm.SourceTextModule (parse-only)
if command -v node >/dev/null; then
  node --no-warnings --experimental-vm-modules -e '
    const { SourceTextModule } = require("vm");
    const fs = require("fs");
    for (const f of process.argv.slice(1)) {
      new SourceTextModule(fs.readFileSync(f, "utf8"), { identifier: f });
      console.log("  parse OK:", f);
    }' $(find ui -name "*.js") > /dev/null && ok "sintaxe JS válida (ESM)" \
    || fail "erro de sintaxe em algum .js"
else
  echo "  ⚠️ node ausente: pulando syntax check"
fi

# 2b. Fechamento de dependências: todo bare specifier — nos nossos módulos
#     E dentro dos próprios alvos do importmap (ex.: pinia -> 'vue-demi') —
#     precisa de entrada no mapa. Sem isso: página em branco
#     ("Failed to resolve module specifier"). Tudo é local: sem rede.
MAP_ENTRIES=$(sed -n '/type="importmap"/,/<\/script>/p' ui/index.html \
              | grep -oE '"[^"]+": *"[^"]+"')

map_target() { # $1=spec -> target do importmap
  echo "${MAP_ENTRIES}" | grep -F "\"$1\":" | head -1 \
    | sed -E 's/.*": *"([^"]+)"/\1/'
}

# só aceita especificadores estilo npm: @scope/name ou name[.sub]
# (descarta ruído de template strings tipo 'Importar', ',', etc.)
valid_spec() {
  case "$1" in
    @*[a-zA-Z]*/[a-zA-Z]*|[a-zA-Z]*)
      echo "${BARE_LOCAL:+}" >/dev/null
      [[ "$1" =~ ^(@[A-Za-z0-9._-]+/)?[A-Za-z][A-Za-z0-9._-]*$ ]] && return 0 ;;
  esac
  return 1
}

BARE_LOCAL=$(grep -rhoE "(from|import)[[:space:]]*[\"'][^./][^\"']*[\"']" ui \
  --include="*.js" | grep -oE "[\"'][^./][^\"']*[\"']" | tr -d "\"'" | sort -u)

for spec in ${BARE_LOCAL}; do
  valid_spec "${spec}" || continue
  target="$(map_target "${spec}")"
  [ -n "${target}" ] || fail "'${spec}' sem entrada no importmap"
  case "${target}" in
    ./*) path="ui/${target#./}" ;;
    /*)  path="ui${target}" ;;
    *)   fail "'${spec}' aponta para alvo não-local: ${target}" ;;
  esac
  [ -f "${path}" ] || fail "importmap '${spec}' → arquivo ausente: ${path}"
  ok "importmap resolve '${spec}' → ${path#ui/}"
done

# 2c. Imports relativos dos arquivos locais (vendor incluso) existem no disco.
while IFS= read -r f; do
  dir="$(dirname "$f")"
  while IFS= read -r rel; do
    [ -z "${rel}" ] && continue
    [ -f "${dir}/${rel}" ] || fail "import relativo ausente: ${f} -> ${rel}"
  done < <(grep -oE "from[[:space:]]*['\"]\./[^'\"]+['\"]" "$f" 2>/dev/null \
           | sed -E "s/^from[[:space:]]*['\"]//; s/['\"]$//")
done < <(find ui -name "*.js")
ok "imports relativos resolvem no disco (sem rede)"

# 3. Server: reusa instância viva ou sobe uma
if curl -s -o /dev/null --max-time 1 "${BASE}/"; then
  echo "  ℹ️  reaproveitando servidor já rodando em ${BASE}"
  OWN_SERVER=0
else
  PATH="$PWD/.venv/bin:$PATH" uvicorn adapter.main:app --host 127.0.0.1 --port "${PORT}" &
  SERVER_PID=$!
  trap 'kill $SERVER_PID 2>/dev/null || true' EXIT
  OWN_SERVER=1
  sleep 2
fi

STATUS=$(curl -s -o /dev/null -w "%{http_code}" "${BASE}/")
[ "${STATUS}" = "200" ] && ok "index.html servido na raiz" || fail "raiz veio ${STATUS}"

# 4. Marcadores essenciais no HTML e nos módulos
curl -s "${BASE}/" | grep -q "vendor/vue.esm-browser.prod.js" && ok "importmap aponta p/ Vue ESM local" \
  || fail "index sem Vue ESM local no importmap"
curl -s "${BASE}/lib/api.js" | grep -q "streamSSE" && ok "SSE-over-fetch presente" \
  || fail "api.js sem streamSSE"
curl -s "${BASE}/stores/auth.js" | grep -q "crypto-params" \
  && ok "params cripto vêm do backend" || fail "hardcode de params no auth store"

# 5. Fluxo API ponta a ponta que a UI consome (login→unlock→recovery manifest)
COOKIE=$(curl -s -c - -X POST "${BASE}/api/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"password":"'"${PWM_TEST_PASSWORD:-test}"'"}' \
  | grep pwm_session | awk '{print $NF}' | tr -d '\r')
[ -n "${COOKIE}" ] && ok "login OK" || fail "login falhou"

# Chave REAL: o sentinel (pwm/vault) recusa chave dummy com 401 — mesma
# deriva da UI (ui/lib/crypto.js): PBKDF2-SHA256 256 bits sobre salt/iter
# estáveis de /api/config/crypto-params.
KEY_B64=$(curl -s -b "pwm_session=${COOKIE}" "${BASE}/api/config/crypto-params" \
  | PWM_TEST_PASSWORD="${PWM_TEST_PASSWORD:-test}" python3 -c '
import base64, hashlib, json, os, sys
p = json.load(sys.stdin)
dk = hashlib.pbkdf2_hmac("sha256", os.environ["PWM_TEST_PASSWORD"].encode(),
                         base64.b64decode(p["salt_b64"]),
                         int(p["iterations"]), dklen=32)
print(base64.b64encode(dk).decode())')
CODE=$(curl -s -o /dev/null -w "%{http_code}" -b "pwm_session=${COOKIE}" \
  -X POST "${BASE}/api/auth/unlock" -H "Content-Type: application/json" \
  -d "{\"aes_key_b64\":\"${KEY_B64}\",\"confirmed\":true}")
[ "${CODE}" = "204" ] && ok "unlock OK" || fail "unlock veio ${CODE}"

MANIFEST=$(curl -s -b "pwm_session=${COOKIE}" "${BASE}/api/recovery/manifest")
echo "${MANIFEST}" | grep -q '"requires_auth"' && ok "manifest de recovery disponível" \
  || fail "manifest inválido: ${MANIFEST}"

PARAMS=$(curl -s -b "pwm_session=${COOKIE}" "${BASE}/api/config/crypto-params")
echo "${PARAMS}" | grep -q '"salt_b64"' && ok "crypto-params com salt estável" \
  || fail "crypto-params inválido: ${PARAMS}"

if [ "${OWN_SERVER}" = "1" ]; then
  kill ${SERVER_PID}
  wait ${SERVER_PID} 2>/dev/null || true
  trap - EXIT
fi

echo "✅ Fase 4 VALIDADA! (abra http://127.0.0.1:${PORT}/ para o fluxo visual)"
