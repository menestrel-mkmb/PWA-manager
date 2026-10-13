# Fresh start — máquina nova / usuário novo

> Origem: pedido do usuário (2026-09-29), item **(b)** de
> `docs/firefoxpwa-guard-and-fresh-start.md`.
> Distribuição-**agnóstica**: nada de `apt`/`pacman` — só requisitos genéricos
> e o link oficial do runtime. Para o plano completo (guards, modal de sessão),
> ver `docs/firefoxpwa-guard-and-fresh-start.md`.

---

## 0. Pré-requisitos

| Requisito | Como verificar | Por quê |
| :--- | :--- | :--- |
| Linux com **systemd de usuário** | `systemctl --user status` · `loginctl` | a unit é `systemd --user` + linger |
| **Python ≥ 3.11** | `python3 --version` | `pyproject.toml: requires-python` |
| **git** (opcional) | `git --version` | só imprime o commit no installer |
| **curl** | `command -v curl` | preflight de rede (PyPI) + smoke test |
| Rede até o **PyPI** | `curl -sI https://pypi.org/simple/` | `pip install .` (ou use `--offline`) |
| `jq` (opcional) | `command -v jq` | só `scripts/validate_phase{1,2}.sh` |
| `desktop-file-utils` (opcional) | `command -v update-desktop-database` | reload do menu; best-effort, não fatal |

---

## 1. Código

```bash
git clone https://github.com/menestrel-mkmb/PWA-manager.git
cd PWA-manager
```

> ⚠️ **Branch.** O `origin/main` contém só `docs/`. O runtime de produção
> (installer, unit, smoke test, `cmds.txt` §2.1) vive na branch de feature —
> hoje `feat/ffpwa-guard-n-fresh-start-docs`:
>
> ```bash
> git checkout feat/ffpwa-guard-n-fresh-start-docs
> ```
>
> Confira com `git ls-tree --name-only origin/<branch> | grep scripts` antes de
> seguir: se não houver `scripts/`, está na branch errada.

---

## 2. Runtime do Firefox PWA (`firefoxpwa`) — **obrigatório**

O manager **não sobe sem ele**: o `ExecStartPre=pwm deps-check` da unit aborta
o start (ver `docs/firefoxpwa-guard-and-fresh-start.md`, Parte A). Sem o
binário, Sync/Apply seriam no-op silencioso.

```bash
# 1. instale o PWAsForFirefox pro seu sistema
#    https://pwasforfirefox.filips.si/installation
#    (DEB/RPM/Arch/Flatpak/build-fonte — escolha a sua)

# 2. instale a extensão no Firefox e rode o wizard de runtime
#    (ele baixa um Firefox patched em ~/.local/share/firefoxpwa/runtime/)

# 3. verifique
command -v firefoxpwa && firefoxpwa profile list
```

Sem ele ainda? O installer avisa com a URL, e o serviço **não** sobe. Contorno
deliberado (dev/máquina sem Firefox):

```bash
# adicionar na unit ~/.config/systemd/user/pwa-manager.service, em [Service]:
Environment=PWM_SKIP_DEP_FIREFOXPWA=1
systemctl --user daemon-reload && systemctl --user start pwa-manager
```

> Esse valor é **env de processo**, só. **Nunca** ponha no `.env`: `Settings`
> usa `extra="forbid"` e qualquer chave desconhecida ali derruba o boot.

---

## 3. Instalação de produção — 1 comando

```bash
./scripts/install-service.sh
```

Interativo (prompt de porta, senha de admin, DATA_DIR, ENV_FILE). Ele faz, na
ordem: preflight → prefixo de código → porta → senha admin → paths → migração →
build (`pip install .`) → **`pwm init`** → unit + `enable --now` → linger →
shim `~/.local/bin/pwm` → smoke test.

```bash
./scripts/install-service.sh --help        # flags
./scripts/install-service.sh --yes          # não-interativo (exige hash pré-existente)
./scripts/install-service.sh --dev          # reaproveita o checkout/.venv
./scripts/install-service.sh --offline      # sem rede (usa ./wheelhouse)
./scripts/install-service.sh --uninstall    # remove serviço + shim, mantém dados
# opções: --port= --data-dir= --env-file= --keep-original
```

Layout que ele cria:

| O quê | Path |
| :--- | :--- |
| código | `~/.local/lib/pwa-manager/venv` |
| dados (DB, vault, backups, log) | `~/.local/share/pwa-manager` (`PWM_DATA_DIR`) |
| env / senha admin (0600) | `~/.config/pwa-manager/.env` (`PWM_ENV_FILE`) |
| unit | `~/.config/systemd/user/pwa-manager.service` |
| shim CLI | `~/.local/bin/pwm` |

> **`.env` aceita só `ADMIN_PASSWORD_HASH`** (e campos do `Settings`). Porta e
> paths vivem na `Environment=` da unit — nunca no `.env`.

---

## 4. Verificação

```bash
systemctl --user status pwa-manager                    # active + enabled
loginctl show-user "$USER" -p Linger                   # Linger=yes
systemd-analyze --user verify ~/.config/systemd/user/pwa-manager.service
./scripts/smoke-test.sh                                # checagem curta
PWM_TEST_PASSWORD='<senha admin>' ./scripts/smoke-test.sh   # + login 200 + apply
~/.local/bin/pwm db verify-integrity                   # DB íntegro
~/.local/bin/pwm deps-check                            # runtime presente
```

Depois: abra `http://127.0.0.1:<porta>/` e digite a senha de admin **uma
única vez** (senha única — `docs/misc-one-pass-tp-rule-them-all.md`): o
unlock roda automático com a mesma senha. Na **primeira** sessão o backend
pede a confirmação na tela de Unlock (mensagem dizendo que é só naquela vez;
é o que cria o sentinel `data/key-sentinel.aes`) — nas sessões seguintes é
um prompt só.

> Se a sessão expirar (TTL de 15 min) enquanto você usa a UI, aparece o modal
> **"Sua sessão expirou / Por favor, entre novamente"** — clique em **OK** e
> entre de novo (agora com 1 prompt). Não é bug, é o TTL.

---

## 5. Operação diária / dev

```bash
systemctl --user {start|stop|restart|status} pwa-manager
journalctl --user -u pwa-manager -f                    # logs
systemctl --user disable pwa-manager                   # desliga o auto-start

PWM_PORT=8770 ./scripts/dev.sh                         # dev com os dados de produção

# CLI global (mesmo serviço, mesma base):
pwm pending
pwm db verify-integrity
```

Auto-start: a unit já é `enabled` (sobe no login) e o installer ativa
`linger` (sobe no boot, sem login).

---

## 6. Qualidade (antes de commitar)

```bash
ruff check .
mypy pwm adapter
pytest                 # 332 testes
bash -n scripts/*.sh
systemd-analyze --user verify systemd/pwa-manager.service   # (unit renderizada)
```

---

## ⚠️ Não rode contra dados de produção

`scripts/validate_phase1.sh` faz `rm -rf data .env /tmp/pwm-*` (gate apenas
`PWM_ALLOW_RESET=1`). É de validação de fase, não de deploy.

---

## Ver também

- `docs/firefoxpwa-guard-and-fresh-start.md` — plano (guards, fresh start, modal)
- `docs/runtime-production.md` — arquitetura do runtime `systemd --user` + linger
- `docs/troubleshooting.md` — problemas comuns
- `cmds.txt` — guia completo de comandos (§2.1 PRODUÇÃO)
