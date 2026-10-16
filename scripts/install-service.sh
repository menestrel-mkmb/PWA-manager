#!/bin/bash
# Instala o PWA Manager como RUNTIME DE PRODUÇÃO (docs/runtime-production.md).
#
#   ./scripts/install-service.sh                    # instalacao (sem prompts)
#   ./scripts/install-service.sh --custom-install   # instalacao interativa
#   ./scripts/install-service.sh --dev              # reaproveita o checkout + .venv
#   ./scripts/install-service.sh --smoke-test       # pos-validacao completa (smoke + apply)
#   ./scripts/install-service.sh --offline          # sem rede: usa ./wheelhouse
#   ./scripts/install-service.sh --uninstall        # remove servico + shim (mantem dados)
#
# O que a instalacao faz:
#   1. preflight (systemd --user, python, rede, git, runtime firefoxpwa)
#   2. prefixo de codigo      ~/.local/lib/pwa-manager      (fora do checkout)
#   3. porta                  default 8765 (sugestao automatica se ocupada;
#                             --custom-install pergunta)
#   4. senha admin            prompt -> bcrypt -> ENV_FILE (0600)  [sempre pede]
#   5. DATA_DIR / ENV_FILE    defaults XDG (--custom-install pergunta)
#   6. migracao               repo/data + repo/.env -> paths escolhidos
#   7. build                  venv + pip install .
#   8. DB fresco              pwm init (idempotente; sem ele o start aborta)
#   9. unit systemd --user    renderiza + enable --now
#  10. shim                   ~/.local/bin/pwm no PATH
#  11. pos-validacao          curl minimo (--smoke-test: smoke + apply e2e)
#
# Avisos, erros e o resumo final tambem vao para o journal do usuario:
#   journalctl --user -t pwa-install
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
FLAG_CUSTOM=0
FLAG_SMOKE=0
OPT_DATA_DIR=""
OPT_ENV_FILE=""
OPT_PORT=""

ok()      { echo "  ok    $1"; }
info()    { echo "  info  $1"; }
warn()    { echo "  aviso $1"; jlog "AVISO: $1"; }
fail()    { echo "  erro  $1"; jlog "ERRO: $1"; exit 1; }

# Loga no journal do usuario (-t pwa-install), sem abortar se indisponivel.
jlog() {
  printf '%s\n' "$*" | systemd-cat --user -t pwa-install 2>/dev/null \
    || logger -t pwa-install "$*" 2>/dev/null \
    || true
}

join_by() { # $1=sep, resto=elementos
  local sep="$1" out="" e
  shift
  for e in "$@"; do out+="${out:+$sep}$e"; done
  printf '%s' "$out"
}

usage() { sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

for arg in "$@"; do
  case "$arg" in
    --uninstall)      MODE_INSTALL=0 ;;
    --dev)            FLAG_DEV=1 ;;
    --offline)        FLAG_OFFLINE=1 ;;
    --keep-original)  FLAG_KEEP_ORIGINAL=1 ;;
    --custom-install) FLAG_CUSTOM=1 ;;
    --smoke-test)     FLAG_SMOKE=1 ;;
    --yes|-y)         ;; # no-op: o padrao ja nao pergunta
    --data-dir=*)     OPT_DATA_DIR="${arg#*=}" ;;
    --env-file=*)     OPT_ENV_FILE="${arg#*=}" ;;
    --port=*)         OPT_PORT="${arg#*=}" ;;
    -h|--help)        usage 0 ;;
    *)                echo "argumento desconhecido: $arg"; usage 1 ;;
  esac
done

# ---------------------------------------------------------------- helpers ---

# Prompt so existe em --custom-install com TTY; fora disso o default e
# EXECUTADO, sem perguntar e sem imprimir "(auto)".
prompt() { # $1=rotulo $2=default -> responde em $REPLY
  local label="$1" def="$2"
  if [ "$FLAG_CUSTOM" -eq 0 ] || [ ! -t 0 ]; then
    REPLY="$def"; return
  fi
  local in=""
  read -r -p "$label [$def]: " in || true
  REPLY="${in:-$def}"
}

prompt_secret() { # $1=rotulo -> resposta em $REPLY (sem eco, com confirmacao)
  local label="$1" a="" b=""
  if [ ! -t 0 ]; then
    fail "senha necessaria: rode em terminal interativo"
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
  [ "$FLAG_CUSTOM" -eq 0 ] && { [ "$def" = "s" ]; return $?; }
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

echo "PWA Manager — instalacao de producao"

REQS_OK=()
command -v systemctl >/dev/null || fail "systemd indisponivel: instale o systemd"
systemctl --user daemon-reload >/dev/null 2>&1 \
  || fail "user systemd indisponivel (sem XDG_RUNTIME_DIR?)"
REQS_OK+=("systemd --user")

PYBIN="${PYTHON:-python3}"
command -v "$PYBIN" >/dev/null || fail "python3 indisponivel"
"$PYBIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' \
  || fail "python >= 3.11 obrigatorio"
REQS_OK+=("python $("$PYBIN" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')")

COMMIT="(sem git)"
DIRTY=""
if command -v git >/dev/null && git -C "$REPO_DIR" rev-parse --short HEAD >/dev/null 2>&1; then
  COMMIT="$(git -C "$REPO_DIR" rev-parse --short HEAD)"
  [ -n "$(git -C "$REPO_DIR" status --porcelain)" ] && DIRTY=" (checkout SUJO)"
  REQS_OK+=("git")
fi

if [ "$FLAG_OFFLINE" -eq 0 ] && [ "$FLAG_DEV" -eq 0 ]; then
  curl -sI -m 8 https://pypi.org/simple/ -o /dev/null \
    || fail "sem rede com pypi (use --offline com ./wheelhouse ou --dev)"
  REQS_OK+=("rede pypi")
fi

# Runtime firefoxpwa: e dependencia DURA do servico (ExecStartPre deps-check
# aborta o start). Soft no preflight: instala o restante e avisa cedo com a
# URL, para o usuario nao descobrir so no fim.
# Ver docs/firefoxpwa-guard-and-fresh-start.md
FWPWA_URL="https://pwasforfirefox.filips.si/installation"
if command -v firefoxpwa >/dev/null; then
  FWPWA_MISSING=0
  REQS_OK+=("firefoxpwa")
else
  FWPWA_MISSING=1
  warn "firefoxpwa (PWAsForFirefox) nao encontrado no PATH"
  info "o servico NAO vai subir sem ele: $FWPWA_URL"
  info "se preferir rodar sem, adicione na unit: Environment=PWM_SKIP_DEP_FIREFOXPWA=1"
fi

if [ ${#REQS_OK[@]} -gt 0 ]; then
  info "Requerimentos encontrados: $(join_by ", " "${REQS_OK[@]}")"
fi

# ------------------------------------------------------------- porta ---

PORT="$OPT_PORT"
if [ -z "$PORT" ]; then
  if port_free "$PORT_DEFAULT"; then
    prompt "Porta (127.0.0.1)" "$PORT_DEFAULT"
    PORT="$REPLY"
  else
    LISTENER="$(port_listener "$PORT_DEFAULT")"
    warn "porta $PORT_DEFAULT ocupada${LISTENER:+ por $LISTENER}"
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
info "porta: $PORT"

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
info "DATA_DIR: $DATA_DIR"
info "ENV_FILE: $ENV_FILE"

# Todas as chamadas de CLI a partir daqui usam a MESMA base do servico.
export PWM_DATA_DIR="$DATA_DIR"
export PWM_ENV_FILE="$ENV_FILE"
# Guarda de stores do host (ES-D7): o installer opera no host de verdade,
# então autoriza os 4 stores — mesma Environment= que vai para a unit.
export PWM_HOST_STORES="${PWM_HOST_STORES:-1}"

mkdir -p "$DATA_DIR" "$(dirname "$ENV_FILE")"
chmod 700 "$DATA_DIR" "$(dirname "$ENV_FILE")"

# Instalacao anterior? Detectado ANTES da migracao: DB ja existe no
# DATA_DIR ou ENV_FILE ja tem hash de admin. Em upgrade a migracao roda
# silenciosa e o resultado vira UMA unica linha pos-init.
UPGRADE=0
if [ -f "$DATA_DIR/persona_manager.db" ] \
   || { [ -f "$ENV_FILE" ] && grep -q '^ADMIN_PASSWORD_HASH=..*' "$ENV_FILE" 2>/dev/null; }; then
  UPGRADE=1
fi

# ------------------------------------------------------------- migracao ---

REPO_DATA="$REPO_DIR/data"
if [ -d "$REPO_DATA" ] && [ ! -L "$REPO_DATA" ]; then
  if [ -f "$DATA_DIR/persona_manager.db" ]; then
    [ "$UPGRADE" -eq 0 ] && warn "$DATA_DIR ja tem um DB; migracao de $REPO_DATA pulada"
  else
    [ "$UPGRADE" -eq 0 ] && info "migrando $REPO_DATA -> $DATA_DIR"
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
  [ "$UPGRADE" -eq 0 ] && info "migrando $REPO_DIR/.env -> $ENV_FILE"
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
  [ "$UPGRADE" -eq 0 ] && info "ENV_FILE ja tem hash de admin (mantido)"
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
if [ "$UPGRADE" -eq 1 ]; then
  ok "Instalacao de atualizacao, contemplando configuracao anterior: DB, configuracao, metadados, arquivo env carregados com sucesso."
else
  ok "estrutura inicializada (DB + dirs)"
fi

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

if [ "$FLAG_SMOKE" -eq 1 ]; then
  echo
  echo "Pos-validacao"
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
    print("  erro  apply sem evento complete"); sys.exit(1)
data = json.loads([l[5:].strip() for l in blocks[0].splitlines() if l.startswith("data:")][0])
if data.get("failed"):
    print("  erro  apply com falhas: %s" % data["failed"]); sys.exit(1)
print("  ok    apply sem falhas (ReadWritePaths completo)")'
  else
    info "PWM_TEST_PASSWORD ausente: apply end-to-end pulado"
  fi
else
  # Checagem minima inline: a UI servida responde na porta.
  CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/" || true)"
  case "$CODE" in
    200|401) ok "API/UI responde (HTTP $CODE)" ;;
    *)       fail "API/UI nao respondeu na porta $PORT (HTTP ${CODE:-sem resposta})" ;;
  esac
fi

# --------------------------------------------------------------- resumo ---

SUMMARY_STATUS=()
[ "$UPGRADE" -eq 1 ] && SUMMARY_STATUS+=("modo      : atualizacao (configuracao anterior carregada)")
[ "$UPGRADE" -eq 0 ] && SUMMARY_STATUS+=("modo      : instalacao fresca")
[ "$FWPWA_MISSING" -eq 1 ] && SUMMARY_STATUS+=("pendencia : firefoxpwa ausente ($FWPWA_URL)")

SUMMARY="$(cat <<EOF
Instalacao concluida
  servico : systemctl --user {start|stop|restart|status} pwa-manager
  logs    : journalctl --user -u pwa-manager -f
  CLI     : $SHIM_DST (pwm ...)
  dados   : $DATA_DIR
  segredo : $ENV_FILE
  porta   : $PORT
$(printf '%s\n' "${SUMMARY_STATUS[@]}")
  commit  : $COMMIT$DIRTY
EOF
)"
echo
echo "$SUMMARY"
jlog "$SUMMARY"
