#!/bin/bash
set -e

# GUARDA DESTRUTIVA: este script apaga data/ e .env reais.
# Exige confirmação explícita para não invalidar a senha/perfis do dev.
if [ "${PWM_ALLOW_RESET:-0}" != "1" ]; then
  echo "⛔ Este script APAGA data/ e .env (senha admin vira 'testadmin')."
  echo "   Para confirmar: PWM_ALLOW_RESET=1 $0"
  exit 1
fi

ok()   { echo "  ✅ $1"; }
fail() { echo "  ❌ $1"; exit 1; }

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
