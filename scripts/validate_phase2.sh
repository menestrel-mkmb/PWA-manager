#!/bin/bash
set -e

# GUARDA DESTRUTIVA (idem fase 1): apaga data/ e .env antes de validar.
if [ "${PWM_ALLOW_RESET:-0}" != "1" ]; then
  echo "⛔ Este script APAGA data/ e .env. Confirme com: PWM_ALLOW_RESET=1 $0"
  exit 1
fi

ok()   { echo "  ✅ $1"; }
fail() { echo "  ❌ $1"; exit 1; }

echo "🧪 Rodando testes unitários..."
pytest tests/ -x -q --tb=short

echo "🔀 Testando merge..."
pwm merge
jq -e '.personas | keys | . == sort' data/config.complete.json > /dev/null \
  && ok "chaves ordenadas" || fail "config não está ordenado"

echo "🔄 Testando sync (deve reportar drift)..."
export PWM_LIVE_CONFIG="$PWD/data/live-config.json"
echo '{"invalid": true}' > "$PWM_LIVE_CONFIG"
pwm sync 2>&1 | grep -q "config_drift" \
  && ok "drift detectado (read-only)" || fail "sync não detectou drift"

echo "🔒 Testando lock..."
mkdir -p data/profiles/p1 data/profiles/p2
echo 'pref("t", 1);' > data/profiles/p1/user.js
echo 'pref("t", 1);' > data/profiles/p2/user.js
pwm lock <<< "testpassword"
{ [ ! -d data/profiles/p1 ] && [ ! -d data/profiles/p2 ]; } \
  && ok "dirs removidos" || fail "dirs descriptografados sobreviveram ao lock"
{ [ -f data/profiles/p1.aes ] && [ -f data/profiles/p2.aes ]; } \
  && ok "arquivos .aes criados" || fail "archives ausentes"

rm -f "$PWM_LIVE_CONFIG"

echo "✅ Fase 2 VALIDADA!"
