#!/bin/bash
set -e
echo "🧹 Limpando estado anterior..."
rm -rf data .env /tmp/pwm-*

echo "🏗️  Testando init..."
pwm init <<< $'testadmin\ntestadmin'

echo "🔐 Testando crypto..."
pwm crypto-test

echo "🔍 Testando recovery..."
pwm recovery --full-scan | jq '.integrity.db_ok' | grep true

echo "🧪 Rodando guardas unitários..."
pytest -q

echo "✅ Fase 1 VALIDADA!"
