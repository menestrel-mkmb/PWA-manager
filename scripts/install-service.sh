#!/bin/bash
# Installs the PWA Manager as a PRODUCTION runtime (docs/runtime-production.md).
#
#   ./scripts/install-service.sh                    # install (no prompts)
#   ./scripts/install-service.sh --custom-install   # interactive install
#   ./scripts/install-service.sh --dev              # reuses checkout + .venv
#   ./scripts/install-service.sh --smoke-test       # full post-validation (smoke + apply)
#   ./scripts/install-service.sh --offline          # no network: uses ./wheelhouse
#   ./scripts/install-service.sh --migrate-checkout # COPY repo/data + repo/.env into XDG (fresh only)
#   ./scripts/install-service.sh --uninstall        # removes service + shim + autostart (keeps data)
#
# What the install does:
#   1. preflight   (systemd --user, python, network, git, firefoxpwa runtime)
#   2. code prefix ~/.local/lib/pwa-manager         (outside the checkout)
#   3. port        default 8765 (auto-suggest if busy;
#                  --custom-install asks)
#   4. admin pwd   never asked — web onboarding creates it (first-run)
#   5. DATA_DIR / ENV_FILE  XDG defaults (--custom-install asks)
#   6. checkout    prod IGNORES repo/data + repo/.env (warn);
#                  --migrate-checkout copies them into the chosen paths
#                  (copy only, never moves; fresh DATA_DIR only)
#   7. build       venv + pip install .
#   8. fresh DB    pwm init (idempotent; without it the start aborts)
#   9. unit        systemd --user render + disable/enable/restart
#  10. shim        ~/.local/bin/pwm on PATH
#  11. autostart   ~/.config/autostart/pwa-manager.desktop (login)
#  12. validation  minimal curl (--smoke-test: smoke + apply e2e)
#
# Warnings, errors and the final summary are also written to the user journal:
#   journalctl --user -t pwa-install
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_SRC="$REPO_DIR/systemd/pwa-manager.service"
UNIT_DST="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/pwa-manager.service"
SHIM_DST="$HOME/.local/bin/pwm"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
AUTOSTART_DST="$AUTOSTART_DIR/pwa-manager.desktop"

PREFIX="$HOME/.local/lib/pwa-manager"
DATA_DIR_DEFAULT="$HOME/.local/share/pwa-manager"
ENV_FILE_DEFAULT="$HOME/.config/pwa-manager/.env"
PORT_DEFAULT=8765
PORT_SUGGEST_MAX=8790
MODE_INSTALL=1
FLAG_DEV=0
FLAG_OFFLINE=0
FLAG_MIGRATE=0
FLAG_CUSTOM=0
FLAG_SMOKE=0
OPT_DATA_DIR=""
OPT_ENV_FILE=""
OPT_PORT=""

ok()      { echo "  [ok]    $1"; }
info()    { echo "  [info]  $1"; }
warn()    { echo "  [warn]  $1"; jlog "WARN: $1"; }
fail()    { echo "  [error] $1"; jlog "ERROR: $1"; exit 1; }

# Logs to the user journal (-t pwa-install), never aborts if unavailable.
jlog() {
  printf '%s\n' "$*" | systemd-cat --user -t pwa-install 2>/dev/null \
    || logger -t pwa-install "$*" 2>/dev/null \
    || true
}

join_by() { # $1=sep, rest=items
  local sep="$1" out="" e
  shift
  for e in "$@"; do out+="${out:+$sep}$e"; done
  printf '%s' "$out"
}

usage() { sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

for arg in "$@"; do
  case "$arg" in
    --uninstall)      MODE_INSTALL=0 ;;
    --dev)            FLAG_DEV=1 ;;
    --offline)        FLAG_OFFLINE=1 ;;
    --migrate-checkout) FLAG_MIGRATE=1 ;;
    --keep-original)  ;; # deprecated no-op: migration is always a copy now
    --custom-install) FLAG_CUSTOM=1 ;;
    --smoke-test)     FLAG_SMOKE=1 ;;
    --yes|-y)         ;; # no-op: the default already asks nothing
    --data-dir=*)     OPT_DATA_DIR="${arg#*=}" ;;
    --env-file=*)     OPT_ENV_FILE="${arg#*=}" ;;
    --port=*)         OPT_PORT="${arg#*=}" ;;
    -h|--help)        usage 0 ;;
    *)                echo "unknown argument: $arg"; usage 1 ;;
  esac
done

# ---------------------------------------------------------------- helpers ---

# Prompts exist only under --custom-install with a TTY; otherwise the
# default is EXECUTED — no asking, no "(auto)" line.
prompt() { # $1=label $2=default -> answer in $REPLY
  local label="$1" def="$2"
  if [ "$FLAG_CUSTOM" -eq 0 ] || [ ! -t 0 ]; then
    REPLY="$def"; return
  fi
  local in=""
  read -r -p "$label [$def]: " in || true
    REPLY="${in:-$def}"
}

ask_yesno() { # $1=label $2=y/n default -> 0=yes 1=no
  local label="$1" def="$2" in=""
  [ "$FLAG_CUSTOM" -eq 0 ] && { [ "$def" = "s" ]; return $?; }
  [ ! -t 0 ] && { [ "$def" = "s" ]; return $?; }
  read -r -p "$label [$def]: " in || true
  case "${in:-$def}" in s|S|y|Y|sim) return 0 ;; *) return 1 ;; esac
}

port_free() { # $1=port -> 0 if free
  python3 - "$1" <<'PY'
import socket, sys
s = socket.socket()
s.settimeout(0.4)
try:
    s.connect(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(0)   # nothing listening -> free
finally:
    s.close()
sys.exit(1)       # connected -> busy
PY
}

port_listener() { # $1=port -> "pid/cmd" or empty
  ss -ltnp 2>/dev/null | awk -v p=":$1" '$4 ~ p"$" {print $0}' \
    | sed -n 's/.*users:((\"\([^\"]*\)\",pid=\([0-9]*\).*/pid \2 (\1)/p' | head -1
}

# ------------------------------------------------------------- uninstall ---

if [ "$MODE_INSTALL" -eq 0 ]; then
  systemctl --user disable --now pwa-manager.service 2>/dev/null || true
  rm -f "$UNIT_DST"
  systemctl --user daemon-reload
  rm -f "$SHIM_DST" "$AUTOSTART_DST"
  ok "service, shim and autostart removed"
  info "data preserved in: \$PWM_DATA_DIR / \$PWM_ENV_FILE (not deleted)"
  exit 0
fi

# -------------------------------------------------------------- preflight ---

PYBIN="${PYTHON:-python3}"
VERSION="$("$PYBIN" -c '
import tomllib, sys
with open(sys.argv[1], "rb") as f:
    print(tomllib.load(f)["project"]["version"])
' "$REPO_DIR/pyproject.toml" 2>/dev/null || echo "0.0.0")"

COMMIT=""
if command -v git >/dev/null && git -C "$REPO_DIR" rev-parse --short HEAD >/dev/null 2>&1; then
  COMMIT="$(git -C "$REPO_DIR" rev-parse --short HEAD)"
fi
if [ -n "$COMMIT" ]; then
  echo "PWA Manager — install v$VERSION ($COMMIT)"
else
  echo "PWA Manager — install v$VERSION"
fi

REQS_OK=()
command -v systemctl >/dev/null || fail "systemd unavailable: install systemd"
systemctl --user daemon-reload >/dev/null 2>&1 \
  || fail "user systemd unavailable (no XDG_RUNTIME_DIR?)"
REQS_OK+=("systemd --user")

command -v "$PYBIN" >/dev/null || fail "python3 unavailable"
"$PYBIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' \
  || fail "python >= 3.11 required"
REQS_OK+=("python $("$PYBIN" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')")

if command -v git >/dev/null && [ -n "$COMMIT" ]; then
  REQS_OK+=("git")
fi

if [ "$FLAG_OFFLINE" -eq 0 ] && [ "$FLAG_DEV" -eq 0 ]; then
  curl -sI -m 8 https://pypi.org/simple/ -o /dev/null \
    || fail "no pypi network (use --offline with ./wheelhouse or --dev)"
  REQS_OK+=("pypi network")
fi

# firefoxpwa runtime: HARD dependency of the service (ExecStartPre deps-check
# aborts the start). Soft in preflight: install the rest and warn early with
# the URL so the user doesn't only find out at the end.
# See docs/firefoxpwa-guard-and-fresh-start.md
FWPWA_URL="https://pwasforfirefox.filips.si/installation"
if command -v firefoxpwa >/dev/null; then
  FWPWA_MISSING=0
  REQS_OK+=("firefoxpwa")
else
  FWPWA_MISSING=1
  warn "firefoxpwa (PWAsForFirefox) not found in PATH"
  info "the service will NOT start without it: $FWPWA_URL"
  info "to run without it, add to the unit: Environment=PWM_SKIP_DEP_FIREFOXPWA=1"
fi

if [ ${#REQS_OK[@]} -gt 0 ]; then
  info "Requirements found: $(join_by ", " "${REQS_OK[@]}")"
fi

# ------------------------------------------------------------------- port ---

PORT="$OPT_PORT"
if [ -z "$PORT" ]; then
  if port_free "$PORT_DEFAULT"; then
    prompt "Port (127.0.0.1)" "$PORT_DEFAULT"
    PORT="$REPLY"
  else
    LISTENER="$(port_listener "$PORT_DEFAULT")"
    SUG=""
    for ((p=8766; p<=PORT_SUGGEST_MAX; p++)); do
      if port_free "$p"; then SUG="$p"; break; fi
    done
    [ -z "$SUG" ] && fail "no free port in 8766..$PORT_SUGGEST_MAX"
    if echo "${LISTENER:-}" | grep -qi uvicorn; then
      UV_PID="$(echo "$LISTENER" | awk '{print $2}')"
      if ask_yesno "  Old uvicorn process from the checkout (test mode). Stop it now?" "s"; then
        kill "$UV_PID"; sleep 1
        warn "uvicorn old process on port $PORT_DEFAULT $UV_PID stopped"
        port_free "$PORT_DEFAULT" && SUG="$PORT_DEFAULT"   # default became free again
      else
        info "keeping the process: using port $SUG"
      fi
    else
      warn "port $PORT_DEFAULT busy${LISTENER:+ ($LISTENER)}; using $SUG"
    fi
    prompt "Port" "$SUG"
    PORT="$REPLY"
  fi
fi
port_free "$PORT" || fail "port $PORT busy"
case "$PORT" in ''|*[!0-9]*) fail "invalid port: $PORT" ;; esac

# ------------------------------------------------- paths (XDG defaults) ---

# --dev keeps the checkout layout (repo/data + repo/.env) — nothing migrates.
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

# Every CLI call from here on uses the SAME base as the service.
export PWM_DATA_DIR="$DATA_DIR"
export PWM_ENV_FILE="$ENV_FILE"
# Host stores guard (ES-D7): the installer operates on the real host, so it
# authorizes all 4 stores — same Environment= that goes into the unit.
export PWM_HOST_STORES="${PWM_HOST_STORES:-1}"

mkdir -p "$DATA_DIR" "$(dirname "$ENV_FILE")"
chmod 700 "$DATA_DIR" "$(dirname "$ENV_FILE")"

# Previous installation? Detected BEFORE the checkout block below: DB already
# in DATA_DIR or ENV_FILE already has an admin hash. Based on XDG state only —
# the checkout never influences UPGRADE.
UPGRADE=0
if [ -f "$DATA_DIR/persona_manager.db" ] \
   || { [ -f "$ENV_FILE" ] && grep -q '^ADMIN_PASSWORD_HASH=..*' "$ENV_FILE" 2>/dev/null; }; then
  UPGRADE=1
fi

# ------------------------------------------------------------- migration ---
#
# Prod NEVER consumes checkout data: repo/data + repo/.env are ignored (with
# a warning) unless --migrate-checkout. Even with the flag it is always a
# COPY (never mv) into a fresh DATA_DIR/ENV_FILE only. --dev skips this
# block entirely: the checkout layout IS the layout.

REPO_DATA="$REPO_DIR/data"
if [ "$FLAG_DEV" -eq 0 ]; then
  if [ "$FLAG_MIGRATE" -eq 1 ]; then
    if [ -f "$DATA_DIR/persona_manager.db" ]; then
      warn "--migrate-checkout skipped: $DATA_DIR already has a DB"
    else
      if [ -d "$REPO_DATA" ] && [ ! -L "$REPO_DATA" ] && [ -n "$(ls -A "$REPO_DATA" 2>/dev/null)" ]; then
        info "copying $REPO_DATA -> $DATA_DIR"
        cp -a "$REPO_DATA/." "$DATA_DIR/"
      fi
      if [ -f "$REPO_DIR/.env" ] && [ ! -f "$ENV_FILE" ]; then
        info "copying $REPO_DIR/.env -> $ENV_FILE"
        cp -a "$REPO_DIR/.env" "$ENV_FILE"
        chmod 600 "$ENV_FILE"
      fi
    fi
  else
    if [ -d "$REPO_DATA" ] && [ ! -L "$REPO_DATA" ] && [ -n "$(ls -A "$REPO_DATA" 2>/dev/null)" ]; then
      warn "checkout data/ found — ignored; production uses DATA_DIR (run with --migrate-checkout to copy)"
    fi
    if [ -f "$REPO_DIR/.env" ]; then
      warn "checkout .env found — ignored; production uses ENV_FILE (run with --migrate-checkout to copy)"
    fi
  fi
fi

# ----------------------------------------------------------------- build ---

# bcrypt comes from the venv dependencies (system python3 doesn't have it),
# hence the build BEFORE `pwm init` (structure-only — no password prompts).
VENV_BIN="$PREFIX/venv/bin"
if [ "$FLAG_DEV" -eq 1 ]; then VENV_BIN="$REPO_DIR/.venv/bin"; fi

if [ "$FLAG_DEV" -eq 1 ]; then
  [ -x "$REPO_DIR/.venv/bin/pwm" ] || fail "--dev requires the checkout .venv (pip install -e '.[dev]')"
  info "mode --dev: using $VENV_BIN"
else
  if [ ! -x "$VENV_BIN/pwm" ]; then
    info "creating venv in $PREFIX/venv"
    mkdir -p "$PREFIX"
    "$PYBIN" -m venv "$PREFIX/venv"
  fi
  if [ "$FLAG_OFFLINE" -eq 1 ]; then
    ls "$REPO_DIR"/wheelhouse/*.whl >/dev/null 2>&1 \
      || fail "--offline: put wheels in $REPO_DIR/wheelhouse"
    "$VENV_BIN/pip" install --no-index --find-links "$REPO_DIR/wheelhouse" pwa-manager
  else
    "$VENV_BIN/pip" install --quiet "$REPO_DIR"
  fi
fi

if [ -f "$DATA_DIR/persona_manager.db" ]; then
  "$VENV_BIN/pwm" db verify-integrity >/dev/null 2>&1 \
    || warn "verify-integrity reported a problem (see logs after start)"
fi

# --------------------------------------------- admin hash (web first-run) ---
#
# web-first-run: the installer NEVER asks a password. The admin hash is
# written by the web onboarding (POST /api/setup/initialize) on first
# access; on an existing install the hash from .env/backup simply stays.

if [ -f "$ENV_FILE" ] && grep -q '^ADMIN_PASSWORD_HASH=..*' "$ENV_FILE" 2>/dev/null; then
  [ "$UPGRADE" -eq 0 ] && info "ENV_FILE already has an admin hash (kept)"
else
  info "no admin hash yet — created in the web onboarding (first-run)"
fi
[ -f "$ENV_FILE" ] && chmod 600 "$ENV_FILE"

# ------------------------------------------------ initialization (fresh) ---
#
# Structure-only: guards de restore do init rodam, mas SEM senha nenhuma
# (zero prompts — fresh nasce virgem; update preserva o que já existe).
# O estado virgem passa a subir mesmo sem DB (recovery: db_ok=None) — o
# DB nasce no primeiro unlock via web. AFTER the checkout block (above).
PWM_INIT_STRUCTURE_ONLY=1 "$VENV_BIN/pwm" init \
  || fail "install aborted: see the cause and solution above"
if [ "$UPGRADE" -eq 1 ]; then
  ok "Old installation detected, updating. Previous config: DB, service, metadata, env successfully loaded."
else
  ok "structure initialized (service + dirs, no secrets)"
fi

# ------------------------------------------------------------ unit + start ---

[ -f "$UNIT_SRC" ] || fail "unit source not found: $UNIT_SRC"
mkdir -p "$(dirname "$UNIT_DST")"
sed -e "s|@@REPO_DIR@@|$REPO_DIR|g" \
    -e "s|@@VENV_BIN@@|$VENV_BIN|g" \
    -e "s|@@PORT@@|$PORT|g" \
    -e "s|@@DATA_DIR@@|$DATA_DIR|g" \
    -e "s|@@ENV_FILE@@|$ENV_FILE|g" \
    "$UNIT_SRC" > "$UNIT_DST"

systemctl --user daemon-reload
# `enable` não remove symlinks de um [Install] anterior; `disable` limpa o
# graphical-session.target.wants de instalações antigas antes de reabilitar.
systemctl --user disable pwa-manager.service 2>/dev/null || true
systemctl --user enable pwa-manager.service
# restart (não start): em upgrade a unit já está ativa e um start simples
# deixaria o processo antigo rodando o código velho.
systemctl --user restart pwa-manager.service
sleep 2
if systemctl --user is-active --quiet pwa-manager.service; then
  :
else
  journalctl --user -u pwa-manager.service -n 30 --no-pager
  if [ "$FWPWA_MISSING" -eq 1 ]; then
    fail "service did not start: firefoxpwa runtime missing -> $FWPWA_URL"
  fi
  fail "service did not start"
fi

# ------------------------------------------------------------ shim on PATH ---

mkdir -p "$(dirname "$SHIM_DST")"
cat > "$SHIM_DST" <<SHIM
#!/bin/sh
# Generated by scripts/install-service.sh — global CLI of PWA Manager.
# Points the CLI at the SAME data as the service (PWM_DATA_DIR/PWM_ENV_FILE)
# and authorizes the host's external stores (ES-D8).
export PWM_DATA_DIR="\${PWM_DATA_DIR:-$DATA_DIR}"
export PWM_ENV_FILE="\${PWM_ENV_FILE:-$ENV_FILE}"
export PWM_HOST_STORES="\${PWM_HOST_STORES:-1}"
exec "$VENV_BIN/pwm" "\$@"
SHIM
chmod 755 "$SHIM_DST"

# --------------------------------------------------------- login autostart ---
#
# Home criptografado (ecryptfs): o systemd --user pode iniciar antes do mount e
# não enxerga ~/.config/systemd/user. O autostart XDG roda depois do login
# (home montado) e faz daemon-reload + start via CLI (docs/plans/enable-on-boot.md).
mkdir -p "$AUTOSTART_DIR"
cat > "$AUTOSTART_DST" <<EOF
[Desktop Entry]
Type=Application
Name=PWA Manager
Comment=Ensure systemd service --user during login
Exec=$VENV_BIN/pwm service enable
Terminal=false
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOF
chmod 644 "$AUTOSTART_DST"
ok "autostart installed: $AUTOSTART_DST"

# ------------------------------------------------------- post-validation ---

if [ "$FLAG_SMOKE" -eq 1 ]; then
  echo
  echo "Post-validation"
  PATH="$(dirname "$SHIM_DST"):${PATH:-}" PWM_PORT="$PORT" PWM_BIN="$SHIM_DST" \
    "$REPO_DIR/scripts/smoke-test.sh" || fail "smoke test failed"

  if [ -z "${PWM_TEST_PASSWORD:-}" ]; then
    info "PWM_TEST_PASSWORD absent: apply end-to-end skipped"
  elif ! grep -q '^ADMIN_PASSWORD_HASH=..*' "$ENV_FILE" 2>/dev/null; then
    info "first-run pending (no admin hash yet): login/apply end-to-end skipped"
  else
    BASE="http://127.0.0.1:$PORT"
    JAR="$(mktemp)"; trap 'rm -f "$JAR"' EXIT
    BODY="$(printf '%s' "$PWM_TEST_PASSWORD" | "$PYBIN" -c 'import json,sys; print(json.dumps({"password": sys.stdin.read().strip()}))')"
    CODE="$(printf '%s' "$BODY" | curl -s -o /dev/null -w '%{http_code}' -c "$JAR" -X POST "$BASE/api/auth/login" \
            -H 'Content-Type: application/json' --data-binary @-)"
    [ "$CODE" = "200" ] || fail "login invalid (200 expected, got $CODE)"
    ok "login"
    # /api/actions/apply depends on get_aes_key => the session must unlock.
    # Same derivation as the UI (ui/lib/crypto.js): PBKDF2-SHA256, 256 bits,
    # stable salt/iterations from /api/config/crypto-params.
    KEY_B64="$(curl -s -b "$JAR" "$BASE/api/config/crypto-params" \
      | PWM_TEST_PASSWORD="$PWM_TEST_PASSWORD" "$PYBIN" -c '
import base64, hashlib, json, os, sys
p = json.load(sys.stdin)
dk = hashlib.pbkdf2_hmac("sha256", os.environ["PWM_TEST_PASSWORD"].encode(),
                         base64.b64decode(p["salt_b64"]),
                         int(p["iterations"]), dklen=32)
print(base64.b64encode(dk).decode())')"
    UCODE="$(KEY_B64="$KEY_B64" "$PYBIN" -c 'import json,os; print(json.dumps({"aes_key_b64": os.environ["KEY_B64"], "confirmed": True}))' \
            | curl -s -o /dev/null -w '%{http_code}' -b "$JAR" -X POST "$BASE/api/auth/unlock" \
              -H 'Content-Type: application/json' --data-binary @-)"
    [ "$UCODE" = "204" ] || fail "unlock returned ${UCODE} (apply requires the key in the session)"
    ok "unlock"
    # Proves ReadWritePaths: apply decrypts/encrypts + touches the menu.
    curl -sN -b "$JAR" -X POST "$BASE/api/actions/apply" | "$PYBIN" -c '
import json, sys
raw = sys.stdin.read()
blocks = [b for b in raw.split("\n\n") if "event: complete" in b]
if not blocks:
    print("  [error] apply without complete event"); sys.exit(1)
data = json.loads([l[5:].strip() for l in blocks[0].splitlines() if l.startswith("data:")][0])
if data.get("failed"):
    print("  [error] apply with failures: %s" % data["failed"]); sys.exit(1)
print("  [ok]    apply without failures (ReadWritePaths complete)")'
  fi
else
  # Minimal inline validation: the served UI answers on the port.
  CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/" || true)"
  case "$CODE" in
    200)
      ok "healthcheck: $UNIT_DST (status 200)"
      ok "Web interface at http://127.0.0.1:$PORT"
      ;;
    *)
      fail "healthcheck failed: $UNIT_DST (HTTP ${CODE:-no response})"
      ;;
  esac
fi

# --------------------------------------------------------------- summary ---

MODE_LABEL="fresh"
[ "$UPGRADE" -eq 1 ] && MODE_LABEL="update"

# Fresh sem senha = onboarding web pendente (web-first-run).
FIRST_RUN_PENDING=0
if [ "$UPGRADE" -eq 0 ] && ! grep -q '^ADMIN_PASSWORD_HASH=..*' "$ENV_FILE" 2>/dev/null; then
  FIRST_RUN_PENDING=1
  info "first-run: open http://127.0.0.1:$PORT to create your passwords"
fi

SUMMARY="$(cat <<EOF

  Summary
  mode    : $MODE_LABEL
  service : systemctl --user {start|stop|restart|status} pwa-manager
  logs    : journalctl --user -u pwa-manager -f
  CLI     : $SHIM_DST (pwm ...)
  data    : $DATA_DIR
  secret  : $ENV_FILE
  port    : $PORT
EOF
)"
if [ "$FIRST_RUN_PENDING" -eq 1 ]; then
  SUMMARY="$SUMMARY"$'\n'"  first-run: http://127.0.0.1:$PORT (create your passwords)"
fi
if [ "$FWPWA_MISSING" -eq 1 ]; then
  SUMMARY="$SUMMARY"$'\n'"  pending : firefoxpwa missing ($FWPWA_URL)"
fi
echo
echo "$SUMMARY"
jlog "$SUMMARY"
