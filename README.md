# <img src="ui/assets/mark.svg" width="32" height="32" alt="PWA Manager logo"> PWA Manager

> Read this document in Portuguese (Brazil): [README.pt-BR.md](README.pt-BR.md)

A modular manager for "PWAs for Firefox" that makes separating personas easy and can protect the user from cookie hijacking.

PWA Manager is neither a browser nor a PWA installer: it keeps a local database as the source of truth, reconciles the desired state with the `firefoxpwa` filesystem, and protects Profile data with **zero-knowledge** encryption — the **Master password** never leaves the browser; only the derived key (32 bytes) is sent to the local server.

- **Web interface**: `http://127.0.0.1:8765` (loopback only), dark and light themes (System, Dark, or Light), responsive (desktop, tablet, and mobile), available in `pt-BR` and `en-US`.
- **CLI**: `pwm` for automation, diagnostics, backup, recovery, and service operations.
- **Service**: `systemd --user` unit, no `sudo`, one service per Linux user.

---

## Features

### Personas

- Named groups of PWAs that can be enabled or disabled as a set.
- Catalog with cards for two derived views — `All` (every detected site) and `No persona` (pending/unassigned sites) — plus real Personas, internal Persona page, site editing, and CRUD.
- Portable backup: export/import Personas only or the **Complete** variant (with site → Profile links and `decrypted`/`locked`/`missing` state).
- Global catalog controls: **Encrypt on exit** (`lock_on_logout`) and **Normal** / **Installation** mode.
- UI export/import (merge by id) and CLI export/import (`--replace` is CLI-only).

### Current state and reconciliation

- The database is the source of truth for relationships and reconciliation state; the filesystem is derived.
- **Apply** (SSE `/api/actions/apply`) plans and applies the desired ↔ actual diff: encrypts inactive Profiles, decrypts active Profiles, hides/shows `.desktop`/`.deskcrypt` launchers, and updates the `firefoxpwa` catalog.
- Profiles in use become **Pending** items, with a panel to retry or safely close the PWA (SIGTERM → cooldown → SIGKILL).
- The **Current state** view shows convergence between database, configuration, and filesystem, with real-time progress.

### Scripts (`user.js`)

- Declarative preference sets applied to real PWA Profiles.
- Apply/remove across multiple selections, with a **template** row inherited by new Profiles.
- Per-profile status: `applied`, `divergent`, `missing`, `unavailable`.
- CRUD with typed preference editing (boolean, integer, string), JSON import/export (`pwm-scripts` v1), and conflict diagnostics (`pwm script doctor`).

### Add-ons

- Discovery of add-ons installed in Profiles and guided installation (Dialog mode) or policy-based installation (Silent mode, with explicit consent).
- Per-Profile configuration capture in a `pwm-addon-storage` v1 envelope, re-read verification, and automatic rollback on divergence.
- Raw per-Profile backup with `sha256`, state history, and restore.
- Envelope export/import and equivalent operations through `pwm addon`.

### Security and encryption

- **Administrator password** (bcrypt) for login and **Master password** for the key vault; they may be the same or different.
- Web onboarding on first access: passwords are created in the browser, with a strength meter, and no default password in the installer.
- **Zero-knowledge**: the Master password is derived locally in the browser (`PBKDF2-SHA256`, 600,000 iterations), and only the 32-byte key is sent to unlock the session.
- `HttpOnly` JWT cookie session with a default TTL of 15 minutes and a key kept only in RAM; proactive expiration in the UI.
- **Profiles** encrypted at rest with AES-256-GCM; the SQLite database is **SQLCipher** at rest; manager metadata is sealed at rest.
- **Vault** (`vault.json` + Sentinel `key-sentinel.aes`) validates the Master password key before any sensitive operation.
- **Encrypt on exit** and session-lock flow; graceful service shutdown also applies the emergency lock.
- Master and/or Administrator password change from the **Security** tab (wizard with mandatory backup, resumable stages, and reauthentication) or via CLI.
- **Recovery** flow for filesystem/configuration anomalies, with typed actions per anomaly.

### Backup, restore, and operations

- Database backup (`pwm db backup`) and metadata rebuild from a snapshot (`pwm db rebuild-from-snapshot`).
- Full vault export/import (`pwm vault export` / `pwm vault import`) as `tar.gz`, with manifest, counts, and `salt_fp` for verification.
- Persona and Script export/import; Add-on envelopes preserved in the bundle.
- Anomaly recovery through the UI or CLI (`pwm recovery --full-scan`, `pwm resolve`).
- KDE Plasma 6.8-specific fix (`pwm desktop doctor` / `pwm desktop fix-kde`) that prevents `FFPWA-*` windows from being grouped under the browser icon.

---

## Screenshots

The images below were generated from the fictional data in the `demo/` sandbox (no personal data).

### Login (en-US)

![PWA Manager login screen](docs/screenshots/02-login-en-us.png)

### Dashboard (en-US)

![PWA Manager dashboard in en-US](docs/screenshots/03-dashboard-en-us.png)

### Family Persona

![Internal page of the Family Persona](docs/screenshots/04-persona-family-en-us.png)

### Current state

![Current state view with convergence and pending items](docs/screenshots/05-current-state-en-us.png)

### Scripts

![Scripts catalog](docs/screenshots/06-scripts-catalog-en-us.png)

![Script detail](docs/screenshots/07-script-detail-en-us.png)

### Add-ons

![Add-ons catalog](docs/screenshots/08-addons-catalog-en-us.png)

![uBlock Origin Add-on detail](docs/screenshots/09-addon-detail-en-us.png)

### Security

![Security tab and password change](docs/screenshots/10-security-en-us.png)

### Light theme — dashboard (pt-BR)

![PWA Manager dashboard in the light theme (pt-BR)](docs/screenshots/11-dashboard-light-pt-br.png)

---

## Installation

### Requirements

- Linux with **systemd `--user`** (the service runs per user, without `sudo`).
- **Python ≥ 3.11**.
- **`firefoxpwa`** runtime installed and on `PATH` ([PWAsForFirefox](https://pwasforfirefox.filips.si/installation)). The service refuses to start without it; for deliberate development use, set `PWM_SKIP_DEP_FIREFOXPWA=1` in the unit.
- Git and internet access to PyPI (or a `wheelhouse/` directory for offline installation).

### Production (recommended)

```bash
git clone https://github.com/menestrel-mkmb/PWA-manager.git
cd PWA-manager
./scripts/install-service.sh
```

The installer:

- creates the virtualenv at `~/.local/lib/pwa-manager/venv` and installs the package (including `adapter/` and `ui/`);
- initializes the structure in `~/.local/share/pwa-manager` (data) and `~/.config/pwa-manager/.env` (Administrator password hash, `0600`);
- renders and enables the `systemd --user` unit at `~/.config/systemd/user/pwa-manager.service`;
- creates the `~/.local/bin/pwm` shim and login autostart entry at `~/.config/autostart/pwa-manager.desktop`;
- validates the UI healthcheck on default port `8765`.

Useful options:

```bash
./scripts/install-service.sh --custom-install   # interactive prompts for port and paths
./scripts/install-service.sh --smoke-test       # full post-install validation
./scripts/install-service.sh --dev              # reuses checkout + .venv
./scripts/install-service.sh --offline          # uses wheels from ./wheelhouse
./scripts/install-service.sh --migrate-checkout # copies repo/data + repo/.env to XDG (fresh install)
./scripts/install-service.sh --uninstall        # removes service, shim, and autostart (keeps data)
```

The installer **does not ask for passwords**. Once the service is up, open:

```text
http://127.0.0.1:8765
```

On first access, web onboarding creates the Administrator password and the Master password (an option to use the same password for both is pre-checked). If port `8765` is busy, the installer suggests the next free port — use the URL shown in the final summary.

Upgrade: run `./scripts/install-service.sh` again from the updated checkout. The previous installation (DB, service, metadata, `.env`) is detected and preserved. The checkout `data/` directory and `.env` file are not consumed by production unless `--migrate-checkout` is used on a fresh installation.

### Development

```bash
git clone https://github.com/menestrel-mkmb/PWA-manager.git
cd PWA-manager
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
PWM_PORT=8770 PWM_DATA_DIR="$PWD/data" PWM_ENV_FILE="$PWD/.env" ./scripts/dev.sh
```

The UI is same-origin; open `http://127.0.0.1:8770`. By default, `scripts/dev.sh` uses production paths (`~/.local/share/pwa-manager` and `~/.config/pwa-manager/.env`) — the `PWM_DATA_DIR`/`PWM_ENV_FILE` overrides above isolate development.

### Isolated demo (fictional data)

```bash
./demo/run.sh                    # English (en-US) data — default
./demo/run.sh --lang=pt-BR       # Portuguese (Brazil) data
# open http://127.0.0.1:8766 — password: pwa-demo-2026
```

The demo recreates `.demo/` from scratch on every run (7 Personas, the derived `All` and `No persona` views, 29 sites, 29 fictional Profiles, 2 Scripts, and the fake `uBlock Origin` Add-on), with a `firefoxpwa` stub on `PATH`. It neither reads nor writes real data and aborts if port `8766` is busy. English data is the default; `--lang=pt-BR` selects Portuguese.

---

## Basic commands

With the service installed, the `pwm` shim points to the same data as the service. Use `pwm --lang pt-BR --help` for localized help.

### Service and logs

```bash
systemctl --user status pwa-manager.service
systemctl --user start pwa-manager.service
systemctl --user stop pwa-manager.service
systemctl --user restart pwa-manager.service
journalctl --user -u pwa-manager.service -f
pwm service enable                  # daemon-reload + enable in default.target + start
```

Additional rotating logs: `~/.local/share/pwa-manager/pwm.log` (3 × 1 MB).

### Diagnostics and convergence

```bash
pwm deps-check                      # validates firefoxpwa and host stores
pwm sync                            # anomaly report (read-only)
pwm merge                           # generates config from DB
pwm recovery --full-scan --strict   # recovery manifest
pwm resolve --type <type> --id <id> --action <action>
pwm pending                         # lists lock pending items
pwm retry                           # retries pending items
pwm lock --force                    # encrypts all Profiles (forces in-use Profiles)
pwm kill <app_id> --force           # terminates a PWA and retries pending items
```

### Personas, Scripts, and Add-ons

```bash
pwm persona export personas.json --with-profiles
pwm persona import personas.json --replace

pwm script list
pwm script apply <script_id> --targets <profile_id> [...] --template
pwm script remove <script_id> --targets <profile_id> [...]
pwm script export -o scripts.json
pwm script import scripts.json --replace
pwm script doctor

pwm addon status
pwm addon export <addon_id> [--profile <profile_id>]
pwm addon import <file> --profile <profile_id>
pwm addon verify <addon_id> --profile <profile_id>
pwm addon rollback <addon_id> --profile <profile_id>
```

### Vault, database, and backup

```bash
pwm vault export backup-pwm.tar.gz
pwm vault import backup-pwm.tar.gz
pwm vault change-master-password

pwm db verify-integrity
pwm db backup
pwm db rebuild-from-snapshot ~/.local/share/pwa-manager/config.last_valid.json
```

### Desktop and catalog

```bash
pwm catalog status
pwm catalog restore
pwm desktop toggle <app_id> --hide
pwm desktop doctor --json
pwm desktop fix-kde --dry-run
pwm desktop fix-kde --restore
```

Exit codes: `0` success; `1` domain failure; `2` usage error (Click/Typer). Full contracts in [`docs/reference/cli.md`](docs/reference/cli.md).

---

## Technical details

### Architecture

Three decoupled layers:

```text
┌────────────────────────────────────────────────┐
│  ui/            Vue 3 + Pinia (SPA, no build)  │
│  Fetch same-origin /api · SSE over fetch        │
└──────────────┬─────────────────────────────────┘
               │ HTTP (127.0.0.1, HttpOnly cookie)
┌──────────────▼─────────────────────────────────┐
│  adapter/       FastAPI (uvicorn, workers=1)   │
│  In-memory session · JWT cookie · SSE          │
└──────────────┬─────────────────────────────────┘
               │ direct import
┌──────────────▼─────────────────────────────────┐
│  pwm/           Core (Python ≥ 3.11)            │
│  SQLite DB · cryptography · firefoxpwa profiles│
└────────────────────────────────────────────────┘
```

- **`pwm/`**: all domain logic, with no HTTP dependency. Responsible for the database (`db.py`), cryptography (`crypto.py`, `vault.py`), Profile session/lock (`session.py`), convergence (`effective.py`), Scripts (`scripts.py`, `userjs.py`), Add-ons (`addons.py`), catalog and launchers (`firefoxpwa.py`, `desktop.py`, `catalog.py`, `profiles_io.py`), recovery (`recovery.py`), and sealed metadata (`meta.py`).
- **`adapter/`**: thin FastAPI layer — routes, authentication/session, SSE, and post-unlock warm-up. No domain logic of its own.
- **`ui/`**: Vue 3 + Pinia, ESM vendored in `ui/vendor/` (no build step and no CDN), Bootstrap CSS + Bootstrap Icons. Consumes only `/api`; never accesses disk or runs commands.

### Stack

- **Backend**: Python ≥ 3.11, FastAPI, Uvicorn (`--workers 1` required), Pydantic v2, Typer, Rich, PyJWT, bcrypt, `cryptography` (AES-256-GCM, PBKDF2), `sqlcipher3-wheels`.
- **Frontend**: Vue 3.4 + Pinia 2, Bootstrap 5.3 (CSS) and Bootstrap Icons, JSON catalog i18n (`ui/locales/pt-br.json`, `ui/locales/en-us.json`).
- **Persistence**: SQLite/SQLCipher (WAL) + JSON/`.aes` files and envelopes on the filesystem.
- **Service**: `systemd --user` with hardening (`ProtectSystem=strict`, `ProtectHome=read-only`, restricted `ReadWritePaths`, `MemoryDenyWriteExecute`, `MemoryMax=512M`, `CPUQuota=80%`, `PrivateTmp`).

### Data model: database is truth, filesystem is derived

| Storage | Role | Content |
|---|---|---|
| `data/persona_manager.db` | Source of truth — SQLCipher at rest | `personas`, `sites`, `persona_sites`, `runtime_state`, `desktop_files`, `scripts` |
| `data/config.complete.json` / `config.last_valid.json` | Snapshot derived from the database (sealed at rest) | Config generated by `merge.generate_config()` and last valid snapshot |
| `data/profiles/` and `data/real-profiles/` | Profile payloads | Plaintext directories when unlocked; `.aes` files when encrypted (never coexist at rest) |
| `data/vault.json` | Derivation parameters | Only `salt` + iterations; the Master password is never written to disk |
| `data/key-sentinel.aes` | **Sentinel** | Test ciphertext that validates the vault key |
| `~/.config/pwa-manager/config.json` | Live `firefoxpwa` config | Written by `publish_config()`; watched every 3 s |
| `~/.local/share/firefoxpwa/` | `firefoxpwa` runtime | `config.json`, `profiles/<ulid>/`, templates, and policies |
| `~/.local/share/applications/FFPWA-*.desktop` | Launchers | Renamed to `.deskcrypt` when hidden |

The database stores `runtime_state` keys such as `reconcile_pending`, `apply_progress`, `last_apply`, `pending_lock`, `lock_on_logout`, `install_mode`, `session_status`, and `vault` (password/DB switch stages). Full details in [`docs/reference/data-model.md`](docs/reference/data-model.md).

### Reconciliation and lifecycle

1. Every Persona, site, `install-mode`, or sync mutation returns quickly and marks `reconcile_pending`.
2. The UI triggers `POST /api/actions/apply` (SSE): `converge_state()` plans the desired-vs-actual diff and applies it until steady state — encrypts inactive Profiles, decrypts active ones, adjusts launcher visibility and the `firefoxpwa` catalog.
3. In-use Profiles do not block the UI: they become **Pending** items (`pending_lock`), with retry or PWA termination.
4. Session lock (`POST /api/actions/lock`) encrypts all managed Profiles (when `lock_on_logout` is enabled), hides launchers, seals metadata, clears the key from RAM, and invalidates the cookie. The same emergency lock runs on graceful process shutdown (25 s deadline).
5. Write locking is serialized per process/thread via `pwm/oplock.py` (`flock` on `data/.op.lock`) around every Profile mutation.

### Security stack

```text
bcrypt (Administrator password)
  → JWT HS256 in HttpOnly cookie (default TTL 15 min)
  → session key in process RAM

PBKDF2-SHA256 600,000 iterations (Master password, derived in the browser)
  → AES-256-GCM (Profiles and .aes files)

db_key = HKDF(vault_key, info="pwm-db") → SQLCipher (database at rest)
meta_key = HKDF(vault_key, info="pwm-meta") → PWM2 seal for metadata
```

- The Master password is written to disk only inside `.aes` during the password change flow; in all other flows it exists only in RAM.
- The **Sentinel** proves the key before unpacking any `.aes`; the `assert_key_matches_archives` guard prevents encryption operations with the wrong key.
- **FS-mode** boot: with an encrypted database at rest and no key, the service starts and defers database reads until unlock; DB-dependent routes respond `403 Unlock required`.
- The `.env` file (`~/.config/pwa-manager/.env`) stores `ADMIN_PASSWORD_HASH` and settings (`pbkdf2_iterations`, `aes_key_size`, `session_ttl_seconds`) with `extra="forbid"` validation. Process variables and `PWM_*` paths live in the systemd unit, not in `.env`.
- `--workers 1` is required: the session and watcher live in the process.

### Runtime and environment variables

The `systemd --user` unit runs, in order:

```text
ExecStartPre: pwm deps-check
ExecStartPre: pwm recovery --full-scan --strict
ExecStartPre: pwm db verify-integrity
ExecStart:    uvicorn adapter.main:app --host 127.0.0.1 --port $PWM_PORT --workers 1
```

Main variables (full reference in [`docs/reference/runtime.md`](docs/reference/runtime.md)):

| Variable | Effect / default |
|---|---|
| `PWM_PORT` | HTTP port on `127.0.0.1` (default `8765`; systemd unit only) |
| `PWM_DATA_DIR` | Data root (`~/.local/share/pwa-manager` in production; `<repo>/data` in dev) |
| `PWM_ENV_FILE` | `.env` file (`~/.config/pwa-manager/.env` in production) |
| `PWM_PROFILES_DIR`, `PWM_BACKUP_DIR`, `PWM_DB_PATH`, `PWM_VAULT_PATH`, `PWM_SENTINEL_PATH`, `PWM_REAL_ARCHIVE_DIR` | Fine-grained path overrides under `DATA_DIR` |
| `PWM_LOG_LEVEL` | Log level (default `INFO`) |
| `PWM_HOST_STORES=1` | Authorizes writes to external host stores (set in the unit) |
| `PWM_EXTERNAL_HOME` | Sandbox: relocates the root of host stores (used by the demo) |
| `PWM_REAL_PROFILES_DIR`, `PWM_FIREFOX_CONFIG`, `PWM_APPS_DIR`, `PWM_LIVE_CONFIG`, `PWM_TEMPLATE_DIR` | Fine-grained host-store overrides |
| `PWM_INIT_MASTER_PASSWORD` | Non-interactive escape hatch for `pwm init`/CLI gate (never logged) |
| `PWM_SKIP_DEP_FIREFOXPWA=1` | Deliberate `deps-check` bypass (env only) |

Ports and paths live in the unit (`Environment=`); `PWM_PORT` in `.env` breaks boot because of `extra="forbid"`. On installations with an encrypted home (ecryptfs), the installer writes `~/.config/autostart/pwa-manager.desktop` to run `pwm service enable` after graphical login.

### API and UI

- Same-origin HTTP base at `/api`; the UI never talks to another instance.
- Errors use the envelope `{"detail": {"code", "message", "params"}}`; `message` is localized via `Accept-Language` (`pt-BR` / `en-US`).
- SSE over `POST` using `fetch` for `POST /api/actions/apply`, `/api/actions/lock`, and `/api/vault/password-switch`, with 0.5 s heartbeats.
- `GET /api/status` exposes `reconcile_pending`, `pending`, `firefoxpwa_ok`, progress, and last apply; external clients poll every 2.5 s.
- The UI uses a responsive shell: desktop ≥ 1024 px with navbar, tabs, and contextual sidebar; compact < 1024 px with app bar, bottom taskbar, and **Actions** sheet. The language switcher (Automatic, PT, or EN) appears on auth screens and in the header/sheet.
- The UI is served by the `adapter` itself (same-origin), with locally vendored assets so it works offline without executing third-party code on the password screen.

Full route surface, schemas, and errors in [`docs/reference/api.md`](docs/reference/api.md) and UI contracts in [`docs/reference/ui.md`](docs/reference/ui.md).

### Repository layout

```text
pwm/            Python domain core (database, crypto, session, scripts, add-ons, recovery)
adapter/        FastAPI API, HTTP session, SSE, warm-up
ui/             Vue 3 + Pinia SPA, components, stores, locales, and vendor
demo/           isolated sandbox for screenshots (pwm-personas v1 fixture)
scripts/        install-service.sh, dev.sh, smoke-test.sh, validators
systemd/        systemd --user unit template
tests/          pytest suite (unit, API, static UI, integration)
docs/reference/ canonical technical documentation (architecture, API, CLI, data, operations)
docs/plans/     historical implementation plans
```

### Tests and quality

```bash
pytest
ruff check .
mypy pwm adapter
node --check ui/app.js
```

Canonical technical documentation: [`docs/reference/README.md`](docs/reference/README.md).

---

## Documentation

- [Architecture](docs/reference/architecture.md)
- [Data model](docs/reference/data-model.md)
- [State machines](docs/reference/state-machines.md)
- [Workflows](docs/reference/workflows.md)
- [HTTP API](docs/reference/api.md)
- [`pwm` CLI](docs/reference/cli.md)
- [Runtime and operation](docs/reference/runtime.md)
- [UI](docs/reference/ui.md)
- [Operations and troubleshooting runbook](docs/reference/operations.md)
- [Glossary of canonical terms](GLOSSARY.md)

## Important notices

- **The Master password is not recoverable**: it is not stored on disk. Keep it in a safe place and maintain backups of `DATA_DIR` and `.env`; without the Master password, `.aes` files (including Profiles) cannot be recovered.
- PWA Manager writes to `firefoxpwa` stores (catalog, Profiles, launchers, and live config). Back up before upgrades or lock/restore operations.
- The UI is restricted to `127.0.0.1`; do not expose the port publicly.
