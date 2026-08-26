#!/bin/bash
set -e
echo "🧪 Rodando testes unitários..."
pytest tests/ -x -q --tb=short

echo "🔀 Testando merge..."
pwm merge
jq -e '.personas | keys | . == sort' data/config.complete.json > /dev/null && echo "  ✅ chaves ordenadas"

echo "🔄 Testando sync (deve reportar drift)..."
export PWM_LIVE_CONFIG="$PWD/data/live-config.json"
echo '{"invalid": true}' > "$PWM_LIVE_CONFIG"
pwm sync 2>&1 | grep -q "config_drift" && echo "  ✅ drift detectado (read-only)"

echo "🔒 Testando lock..."
mkdir -p data/profiles/p1 data/profiles/p2
echo 'pref("t", 1);' > data/profiles/p1/user.js
echo 'pref("t", 1);' > data/profiles/p2/user.js
pwm lock <<< "testpassword"
test ! -d data/profiles/p1 && test ! -d data/profiles/p2 && echo "  ✅ dirs removidos"
test -f data/profiles/p1.aes && test -f data/profiles/p2.aes && echo "  ✅ arquivos .aes criados"

rm -f "$PWM_LIVE_CONFIG"

echo "✅ Fase 2 VALIDADA!"
