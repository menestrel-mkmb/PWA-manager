#!/bin/bash
# Instala o PWA Manager como RUNTIME DE PRODUÇÃO (docs/runtime-production.md).
#
#   ./scripts/install-service.sh              # instalacao interativa (default)
#   ./scripts/install-service.sh --dev        # reaproveita o checkout + .venv
#   ./scripts/install-service.sh --yes        # nao-interativo (usa defaults)
#   ./scripts/install-service.sh --offline    # sem rede: usa ./wheelhouse
#   ./scripts/install-service.sh --uninstall  # remove servico + shim (mantem dados)
#
# O que a instalacao faz:
#   1. preflight (systemd --user, python, rede, git, runtime firefoxpwa)
#   2. prefixo de codigo      ~/.local/lib/pwa-manager      (fora do checkout)
#   3. porta                  prompt, com sugestao de porta+1 se ocupada
#   4. senha admin            prompt -> bcrypt -> ENV_FILE (0600)
#   5. DATA_DIR / ENV_FILE    prompt com defaults XDG
#   6. migracao               repo/data + repo/.env -> paths escolhidos
#   7. build                  venv + pip install .  (commit impresso)
#   8. DB fresco              pwm init (idempotente; sem ele o start aborta)
#   9. unit systemd --user    renderiza + enable --now
#  10. linger                 loginctl enable-linger (boot sem login)
#  11. shim                   ~/.local/bin/pwm no PATH
#  12. pos-validacao          smoke-test (+ apply com failed==[])
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_SRC="$REPO_DIR/systemd/pwa-manager.service"
UNIT_DST="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/pwa-manager.service"
SHIM_DST="$HOME/.local/bin/pwm"

PREFIX="$HOME/.local/lib/pwa-manager"
DATA_DIR_DEFAULT="$HOME/.local/share/pwa-manager"
ENV_FILE_DEFAULT="$HOME/.config/pwa-manager/.env"
PORT_DEFAULT=8765
PORT_SUGGEST_MAX=8790
MODE_INSTALL=1
FLAG_DEV=0
FLAG_OFFLINE=0
FLAG_KEEP_ORIGINAL=0
INTERACTIVE=1
OPT_DATA_DIR=""
OPT_ENV_FILE=""
OPT_PORT=""

ok()      { echo "  ✅ $1"; }
info()    { echo "  ℹ️  $1"; }
warn()    { echo "  ⚠️  $1"; }
fail()    { echo "  ❌ $1"; exit 1; }

usage() { sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

for arg in "$@"; do
  case "$arg" in
    --uninstall)      MODE_INSTALL=0 ;;
    --dev)            FLAG_DEV=1 ;;
    --offline)        FLAG_OFFLINE=1 ;;
    --keep-original)  FLAG_KEEP_ORIGINAL=1 ;;
    --yes|-y)         INTERACTIVE=0 ;;
    --data-dir=*)     OPT_DATA_DIR="${arg#*=}" ;;
    --env-file=*)     OPT_ENV_FILE="${arg#*=}" ;;
    --port=*)         OPT_PORT="${arg#*=}" ;;
    -h|--help)        usage 0 ;;
    *)                echo "argumento desconhecido: $arg"; usage 1 ;;
  esac
done

# ---------------------------------------------------------------- helpers ---

prompt() { # $1=rotulo $2=default -> responde em $REPLY
  local label="$1" def="$2"
  if [ "$INTERACTIVE" -eq 0 ] || [ ! -t 0 ]; then
    REPLY="$def"; echo "  $label: $def (auto)"; return
  fi
  local in=""
  read -r -p "$label [$def]: " in || true
  REPLY="${in:-$def}"
}

prompt_secret() { # $1=rotulo -> resposta em $REPLY (sem eco, com confirmacao)
  local label="$1" a="" b=""
  if [ "$INTERACTIVE" -eq 0 ] || [ ! -t 0 ]; then
    fail "senha necessaria: rode em terminal interativo (sem --yes)"
  fi
  while true; do
    read -r -s -p "$label: " a; echo
    read -r -s -p "Repita: " b; echo
    [ -z "$a" ] && { echo "  senha vazia"; continue; }
    [ "$a" = "$b" ] && break
    echo "  senhas nao conferem"
  done
  REPLY="$a"
}

ask_yesno() { # $1=rotulo $2=s/n default -> 0=sim 1=nao
  local label="$1" def="$2" in=""
  [ "$INTERACTIVE" -eq 0 ] && { [ "$def" = "s" ]; return $?; }
  [ ! -t 0 ] && { [ "$def" = "s" ]; return $?; }
  read -r -p "$label [$def]: " in || true
  case "${in:-$def}" in s|S|y|Y|sim) return 0 ;; *) return 1 ;; esac
}

port_free() { # $1=porta -> 0 se livre
  python3 - "$1" <<'PY'
import socket, sys
s = socket.socket()
s.settimeout(0.4)
try:
    s.connect(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(0)   # nada escutando -> livre
finally:
    s.close()
sys.exit(1)       # conectou -> ocupada
PY
}

port_listener() { # $1=porta -> "pid/cmd" ou vazio
  ss -ltnp 2>/dev/null | awk -v p=":$1" '$4 ~ p"$" {print $0}' \
    | sed -n 's/.*users:((\"\([^\"]*\)\",pid=\([0-9]*\).*/pid \2 (\1)/p' | head -1
}

# ------------------------------------------------------------- uninstall ---

if [ "$MODE_INSTALL" -eq 0 ]; then
  systemctl --user disable --now pwa-manager.service 2>/dev/null || true
  rm -f "$UNIT_DST"
  systemctl --user daemon-reload
  rm -f "$SHIM_DST"
  ok "servico e shim removidos"
  info "dados preservados em: \$PWM_DATA_DIR / \$PWM_ENV_FILE (nao apagados)"
  exit 0
fi

# -------------------------------------------------------------- preflight ---

echo "🔍 PWA Manager — instalacao de producao"
command -v systemctl >/dev/null || fail "systemd indisponivel"
systemctl --user daemon-reload >/dev/null 2>&1 || fail "user systemd indisponivel (sem XDG_RUNTIME_DIR?)"

PYBIN="${PYTHON:-python3}"
command -v "$PYBIN" >/dev/null || fail "python3 indisponivel"
"$PYBIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' \
  || fail "python >= 3.11 obrigatorio"

COMMIT="(sem git)"
DIRTY=""
if git -C "$REPO_DIR" rev-parse --short HEAD >/dev/null 2>&1; then
  COMMIT="$(git -C "$REPO_DIR" rev-parse --short HEAD)"
  [ -n "$(git -C "$REPO_DIR" status --porcelain)" ] && DIRTY=" (checkout SUJO)"
fi
info "origem: $REPO_DIR @ $COMMIT$DIRTY"

if [ "$FLAG_OFFLINE" -eq 0 ] && [ "$FLAG_DEV" -eq 0 ]; then
  curl -sI -m 8 https://pypi.org/simple/ -o /dev/null \
    || fail "sem rede com pypi (use --offline com ./wheelhouse ou --dev)"
fi

# Runtime firefoxpwa: e dependencia DURA do servico (ExecStartPre deps-check
# aborta o start). Aqui so avisamos cedo, com a URL, para o usuario nao
# instalar tudo e so descobrir no fim. Ver docs/firefoxpwa-guard-and-fresh-start.md
FWPWA_URL="https://pwasforfirefox.filips.si/installation"
if ! command -v firefoxpwa >/dev/null; then
  warn "firefoxpwa (PWAsForFirefox) nao encontrado no PATH"
  info "o servico NAO vai subir sem ele: $FWPWA_URL"
  info "se preferir rodar sem, adicione na unit: Environment=PWM_SKIP_DEP_FIREFOXPWA=1"
  FWPWA_MISSING=1
else
  FWPWA_MISSING=0
fi

# -------------------------------------------------------- porta interativa ---

PORT="$OPT_PORT"
if [ -z "$PORT" ]; then
  if port_free "$PORT_DEFAULT"; then
    prompt "Porta (127.0.0.1)" "$PORT_DEFAULT"
    PORT="$REPLY"
  else
    LISTENER="$(port_listener "$PORT_DEFAULT")"
    echo "  🚧 Porta $PORT_DEFAULT ocupada${LISTENER:+ por $LISTENER}"
    SUG=""
    for ((p=8766; p<=PORT_SUGGEST_MAX; p++)); do
      if port_free "$p"; then SUG="$p"; break; fi
    done
    [ -z "$SUG" ] && fail "nenhuma porta livre em 8766..$PORT_SUGGEST_MAX"
    if echo "${LISTENER:-}" | grep -qi uvicorn; then
      UV_PID="$(echo "$LISTENER" | awk '{print $2}')"
      if ask_yesno "  E o uvicorn antigo do checkout (modo teste). Encerra-lo agora?" "s"; then
        kill "$UV_PID"; info "processo $UV_PID encerrado"; sleep 1
        port_free "$PORT_DEFAULT" && SUG="$PORT_DEFAULT"   # default voltou a ficar livre
      else
        info "mantendo o processo: use outra porta"
      fi
    fi
    prompt "Porta" "$SUG"
    PORT="$REPLY"
  fi
fi
port_free "$PORT" || fail "porta $PORT ocupada"
case "$PORT" in ''|*[!0-9]*) fail "porta invalida: $PORT" ;; esac

# ------------------------------------------------- paths (defaults XDG) ---

# --dev mantém o layout do checkout (repo/data + repo/.env) — nada migra.
if [ "$FLAG_DEV" -eq 1 ]; then
  DATA_DIR_DEFAULT="$REPO_DIR/data"
  ENV_FILE_DEFAULT="$REPO_DIR/.env"
fi

prompt "DATA_DIR (DB, vault, .aes, logs)" "${OPT_DATA_DIR:-$DATA_DIR_DEFAULT}"
DATA_DIR="$REPLY"
prompt "ENV_FILE (ADMIN_PASSWORD_HASH, 0600)" "${OPT_ENV_FILE:-$ENV_FILE_DEFAULT}"
ENV_FILE="$REPLY"

# Todas as chamadas de CLI a partir daqui usam a MESMA base do servico.
export PWM_DATA_DIR="$DATA_DIR"
export PWM_ENV_FILE="$ENV_FILE"
# Guarda de stores do host (ES-D7): o installer opera no host de verdade,
# então autoriza os 4 stores — mesma Environment= que vai para a unit.
export PWM_HOST_STORES="${PWM_HOST_STORES:-1}"

mkdir -p "$DATA_DIR" "$(dirname "$ENV_FILE")"
chmod 700 "$DATA_DIR" "$(dirname "$ENV_FILE")"

# ------------------------------------------------------------- migracao ---

REPO_DATA="$REPO_DIR/data"
if [ -d "$REPO_DATA" ] && [ ! -L "$REPO_DATA" ]; then
  if [ -f "$DATA_DIR/persona_manager.db" ]; then
    warn "$DATA_DIR ja tem um DB; migracao de $REPO_DATA pulada"
  else
    info "migrando $REPO_DATA -> $DATA_DIR"
    if [ "$FLAG_KEEP_ORIGINAL" -eq 1 ]; then
      cp -a "$REPO_DATA/." "$DATA_DIR/"
    else
      # move conteudo, preserva o dir (o dev pode querer um symlink ali)
      find "$REPO_DATA" -mindepth 1 -maxdepth 1 -exec mv -t "$DATA_DIR/" {} +
    fi
    if [ "$FLAG_KEEP_ORIGINAL" -eq 0 ] && [ -z "$(ls -A "$REPO_DATA" 2>/dev/null)" ]; then
      if ask_yesno "  Apontar $REPO_DATA -> $DATA_DIR (symlink, dev enxerga a mesma base)?" "n"; then
        rmdir "$REPO_DATA" 2>/dev/null || true
        [ -e "$REPO_DATA" ] || ln -s "$DATA_DIR" "$REPO_DATA"
        ok "symlink criado"
      fi
    fi
  fi
fi

if [ -f "$REPO_DIR/.env" ] && [ ! -f "$ENV_FILE" ]; then
  info "migrando $REPO_DIR/.env -> $ENV_FILE"
  if [ "$FLAG_KEEP_ORIGINAL" -eq 1 ]; then cp -a "$REPO_DIR/.env" "$ENV_FILE"
  else mv "$REPO_DIR/.env" "$ENV_FILE"; fi
  chmod 600 "$ENV_FILE"
fi

# ----------------------------------------------------------------- build ---

# bcrypt vem das dependencias do venv (python3 do sistema nao o tem),
# por isso o build ANTES do prompt de senha.
VENV_BIN="$PREFIX/venv/bin"
if [ "$FLAG_DEV" -eq 1 ]; then VENV_BIN="$REPO_DIR/.venv/bin"; fi

if [ "$FLAG_DEV" -eq 1 ]; then
  [ -x "$REPO_DIR/.venv/bin/pwm" ] || fail "--dev exige .venv do checkout (pip install -e '.[dev]')"
  info "modo --dev: usando $VENV_BIN"
else
  if [ ! -x "$VENV_BIN/pwm" ]; then
    info "criando venv em $PREFIX/venv"
    mkdir -p "$PREFIX"
    "$PYBIN" -m venv "$PREFIX/venv"
  fi
  if [ "$FLAG_OFFLINE" -eq 1 ]; then
    ls "$REPO_DIR"/wheelhouse/*.whl >/dev/null 2>&1 \
      || fail "--offline: coloque wheels em $REPO_DIR/wheelhouse"
    "$VENV_BIN/pip" install --no-index --find-links "$REPO_DIR/wheelhouse" pwa-manager
  else
    "$VENV_BIN/pip" install --quiet "$REPO_DIR"
  fi
  ok "pwa-manager instalado (commit $COMMIT)"
fi

if [ -f "$DATA_DIR/persona_manager.db" ]; then
  "$VENV_BIN/pwm" db verify-integrity >/dev/null 2>&1 \
    || warn "verify-integrity reportou problema (veja logs apos o start)"
fi

# ------------------------------------------------- senha admin (bcrypt) ---

if [ -f "$ENV_FILE" ] && grep -q '^ADMIN_PASSWORD_HASH=..*' "$ENV_FILE" 2>/dev/null; then
  info "ENV_FILE ja tem hash de admin (mantido)"
else
  prompt_secret "Senha de admin (web UI)"
  PWD_HASH="$(printf '%s' "$REPLY" | "$VENV_BIN/python" -c '
import bcrypt, sys
print(bcrypt.hashpw(sys.stdin.buffer.read(), bcrypt.gensalt()).decode())')"
  if [ -f "$ENV_FILE" ]; then
    grep -v '^ADMIN_PASSWORD_HASH=' "$ENV_FILE" > "$ENV_FILE.tmp" || true
    mv "$ENV_FILE.tmp" "$ENV_FILE"
  fi
  printf 'ADMIN_PASSWORD_HASH=%s\n' "$PWD_HASH" >> "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  ok "hash gravado em $ENV_FILE (0600)"
fi

# ------------------------------------------------ inicializacao (fresca) ---
#
# Sem DB, o ExecStartPre `pwm recovery --strict` aborta (pwm/recovery.py:41
# db_ok=DB_PATH.exists() + :130 SystemExit) e o installer morria em
# "servico nao subiu". Rode ANTES do start e DEPOIS da migracao (acima),
# que o initialize_db() e idempotente e preserva um repo/data migrado.
# O hash de admin ja existe acima -> nao interativo.
"$VENV_BIN/pwm" init || fail "pwm init falhou"
ok "estrutura inicializada (DB + dirs)"

# ------------------------------------------------------------ unit + start ---

[ -f "$UNIT_SRC" ] || fail "unit fonte nao encontrada: $UNIT_SRC"
mkdir -p "$(dirname "$UNIT_DST")"
sed -e "s|@@REPO_DIR@@|$REPO_DIR|g" \
    -e "s|@@VENV_BIN@@|$VENV_BIN|g" \
    -e "s|@@PORT@@|$PORT|g" \
    -e "s|@@DATA_DIR@@|$DATA_DIR|g" \
    -e "s|@@ENV_FILE@@|$ENV_FILE|g" \
    "$UNIT_SRC" > "$UNIT_DST"
ok "unit renderizada: $UNIT_DST (porta $PORT)"

systemctl --user daemon-reload
systemctl --user enable --now pwa-manager.service
sleep 2
if systemctl --user is-active --quiet pwa-manager.service; then
  ok "servico ATIVO (http://127.0.0.1:$PORT)"
else
  journalctl --user -u pwa-manager.service -n 30 --no-pager
  if [ "$FWPWA_MISSING" -eq 1 ]; then
    fail "servico nao subiu: runtime firefoxpwa ausente -> $FWPWA_URL"
  fi
  fail "servico nao subiu"
fi

# ---------------------------------------------------------------- linger ---

if loginctl enable-linger "$USER" 2>/dev/null; then
  ok "linger ativo (sobe no boot sem login)"
else
  warn "linger recusado pelo polkit — rode: loginctl enable-linger $USER"
  info "sem linger o servico nasce no seu login (comportamento normal)"
fi

# ------------------------------------------------------------ shim no PATH ---

mkdir -p "$(dirname "$SHIM_DST")"
cat > "$SHIM_DST" <<SHIM
#!/bin/sh
# Gerado por scripts/install-service.sh — CLI global do PWA Manager.
# Leva a CLI para os MESMOS dados do servico (PWM_DATA_DIR/PWM_ENV_FILE)
# e autoriza os stores externos do host (ES-D8).
export PWM_DATA_DIR="\${PWM_DATA_DIR:-$DATA_DIR}"
export PWM_ENV_FILE="\${PWM_ENV_FILE:-$ENV_FILE}"
export PWM_HOST_STORES="\${PWM_HOST_STORES:-1}"
exec "$VENV_BIN/pwm" "\$@"
SHIM
chmod 755 "$SHIM_DST"
ok "CLI global: $SHIM_DST"

# ------------------------------------------------------- pos-validacao ---

echo
echo "🧪 Pos-validacao"
PATH="$(dirname "$SHIM_DST"):${PATH:-}" PWM_PORT="$PORT" PWM_BIN="$SHIM_DST" \
  "$REPO_DIR/scripts/smoke-test.sh" || fail "smoke test falhou"

if [ -n "${PWM_TEST_PASSWORD:-}" ]; then
  BASE="http://127.0.0.1:$PORT"
  JAR="$(mktemp)"; trap 'rm -f "$JAR"' EXIT
  BODY="$(printf '%s' "$PWM_TEST_PASSWORD" | "$PYBIN" -c 'import json,sys; print(json.dumps({"password": sys.stdin.read().strip()}))')"
  CODE="$(curl -s -o /dev/null -w '%{http_code}' -c "$JAR" -X POST "$BASE/api/auth/login" \
          -H 'Content-Type: application/json' -d "$BODY")"
  [ "$CODE" = "200" ] || fail "login invalido (200 esperado, veio $CODE)"
  ok "login"
  # /api/actions/apply depende de get_aes_key => a sessão precisa de unlock.
  # Mesma deriva da UI (ui/lib/crypto.js): PBKDF2-SHA256, 256 bits, salt/iter
  # estáveis de /api/config/crypto-params.
  KEY_B64="$(curl -s -b "$JAR" "$BASE/api/config/crypto-params" \
    | PWM_TEST_PASSWORD="$PWM_TEST_PASSWORD" "$PYBIN" -c '
import base64, hashlib, json, os, sys
p = json.load(sys.stdin)
dk = hashlib.pbkdf2_hmac("sha256", os.environ["PWM_TEST_PASSWORD"].encode(),
                         base64.b64decode(p["salt_b64"]),
                         int(p["iterations"]), dklen=32)
print(base64.b64encode(dk).decode())')"
  UCODE="$(curl -s -o /dev/null -w '%{http_code}' -b "$JAR" -X POST "$BASE/api/auth/unlock" \
          -H 'Content-Type: application/json' \
          -d "{\"aes_key_b64\":\"$KEY_B64\",\"confirmed\":true}")"
  [ "$UCODE" = "204" ] || fail "unlock veio ${UCODE} (apply exige chave na sessao)"
  ok "unlock"
  # Prova do ReadWritePaths: apply descriptografa/criptografa + mexe no menu.
  curl -sN -b "$JAR" -X POST "$BASE/api/actions/apply" | "$PYBIN" -c '
import json, sys
raw = sys.stdin.read()
blocks = [b for b in raw.split("\n\n") if "event: complete" in b]
if not blocks:
    print("  ❌ apply sem evento complete"); sys.exit(1)
data = json.loads([l[5:].strip() for l in blocks[0].splitlines() if l.startswith("data:")][0])
if data.get("failed"):
    print("  ❌ apply com falhas: %s" % data["failed"]); sys.exit(1)
print("  ✅ apply sem falhas (ReadWritePaths completo)")'
else
  info "PWM_TEST_PASSWORD ausente: apply end-to-end pulado"
fi

if loginctl show-user "$USER" -p Linger 2>/dev/null | grep -q "Linger=yes"; then
  ok "Linger=yes"
fi

echo
echo "🎉 Instalacao concluida"
echo "   servico : systemctl --user {start|stop|restart|status} pwa-manager"
echo "   logs    : journalctl --user -u pwa-manager -f"
echo "   CLI     : $SHIM_DST (pwm ...)"
echo "   dados   : $DATA_DIR"
echo "   segredo : $ENV_FILE"
echo "   porta   : $PORT"
