# Runtime de produção — systemd --user + linger, multi-user modular

> Origem: pedido do usuário (2026-09-27): sair do "modo teste em venv"
> (uvicorn lançado na mão num terminal) e virar um **runtime de produção**,
> **systemwide** no sentido de "não depende de eu ativar o venv", e
> **modular por Linux user** — João e Maria (ou `home-user` e `company-user`)
> com instalações/configurações independentes. Escopo fechado pelo usuário:
> **1 instância por Linux user**; espelhamento entre instâncias e container
> ficam **fora**.
>
> Status: **plano — implementação não iniciada.**

---

## 0. Estado atual e evidências (só-leitura, máquina real 2026-09-27)

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| RP-1 | Servidor rodando **na mão**, não gerenciado | `ps -p 90154` → `.venv/bin/uvicorn adapter.main:app --host 127.0.0.1 --port 8765`, `VIRTUAL_ENV` setado no shell, started 13:24. |
| RP-2 | **Nenhuma unit instalada** (user nem system) | `ls ~/.config/systemd/user/` → só `appimagelauncherd`/`cyclone2`; `grep -rl pwa-manager /etc/systemd/system /lib/systemd/system` → nada. |
| RP-3 | `pwm` **fora** do PATH de login | `bash -lc 'command -v pwm'` → *NAO esta no PATH*. `~/.local/bin` sem shim. |
| RP-4 | Instalação **editável** = código vem do checkout | `.venv/lib/python3.12/site-packages/_editable_impl_pwa_manager.pth`. |
| RP-5 | systemd 255 / PID 1 = systemd / `Linger=no` | `systemctl --version`, `ps -p 1`, `loginctl show-user $USER -p Linger`. Serviço de usuário só nasce com login ativo **sem** linger. |
| RP-6 | **Hardening da unit nega 4 writes essenciais** | `systemd/pwa-manager.service:43-44` → `ProtectHome=read-only` + `ReadWritePaths=@@REPO_DIR@@/data /tmp`, mas a app escreve em: `~/.local/share/applications` (`pwm/desktop.py:10`, toggle `.desktop`↔`.deskcrypt`), `~/.local/share/firefoxpwa/config.json` (`pwm/firefoxpwa.py:30`, catalog lock), `~/.local/share/firefoxpwa/profiles/` (`pwm/profiles_io.py:29`, encrypt/decrypt dos profiles **reais**), `~/.config/pwa-manager/config.json` (`pwm/config.py:30`, config vivo). Todos os call sites engolem a exceção (`except ... pass`) → **falha silenciosa**: Sync/Apply/lock não fariam nada sob a unit. |
| RP-7 | **UI aponta para a porta errada** em runtime | `ui/lib/api.js:6` → `window.location.port === "8765" ? "/api" : "http://127.0.0.1:8765/api"`. Qualquer instância numa porta ≠8766 teria a UI falando com a instância da **8765** (cross-instance em localhost). |
| RP-8 | Wheel **não embute** `adapter`/`ui` | `pyproject.toml` → `[tool.hatch.build.targets.wheel] packages = ["pwm"]`. `pip install .` não-editável hoje perde a API e a UI (`adapter/main.py:130` resolve `Path(__file__).parent.parent / "ui"`). |
| RP-9 | Dados e segredo presos ao **checkout** | `pwm/config.py:11` `DATA_DIR = BASE_DIR/data` (DB, `vault.json`, `real-profiles/`, `backups/`, `pwm.log`) e `:15` `ENV_FILE = BASE_DIR/.env` (`ADMIN_PASSWORD_HASH`). `BASE_DIR = Path(__file__).parent.parent` (`:10`). Instalar em prefixo compartilhado **sem env** = DB+vault+senha+JWT compartilhados entre users. |
| RP-10 | **`.env` é exclusivo do `Settings`** | `Settings.model_config = extra="forbid"` (`config.py:46`) + `load_dotenv` (`:35`). **Provado**: `PWM_PORT=8766` no `.env` → `ValidationError: pwm_port — Extra inputs are not permitted`. Env do *processo* (`Environment=` da unit) é filtrada por campo e **não** quebra (`PWM_DATA_DIR`/`PWM_ENV_FILE`/`PWM_PORT` no ambiente → settings ok). Consequência: **porta nunca vai para o `.env`**. |
| RP-11 | Porta 8765 é single-instance por host | `ss -ltnp` → 127.0.0.1:8765 ocupada. Segunda instância no mesmo host = bind falha. |
| RP-12 | Docs prometem o system-wide, código não | `docs/Fase5.md:37-115` descreve `pwa-manager@$USER.service` em `/etc/systemd/system` + `/opt/pwa-manager` + symlinks em `/usr/local/bin` — **não implementado** (só no doc). O template real (`systemd/pwa-manager.service`) é unit de **usuário** e é o que `scripts/install-service.sh` instala. |
| RP-13 | `hatchling` fora do venv, mas rede OK | `.venv/bin/python -c "import hatchling"` → ModuleNotFoundError (build isolation resolve no `pip install .`); `curl -I pypi.org` → 200. |

---

## 1. Decisões de arquitetura (fechadas com o usuário)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| RP-D1 | Modelo de runtime | **`systemd --user` + `loginctl enable-linger`**. Cada Linux user tem seu próprio user manager, unit em `~/.config/systemd/user/`, journal próprio e lifecycle próprio. Rootless, self-service (João/Maria instalam sem sudo), sobe no boot sem login via linger. |
| RP-D2 | Por que **não** system-wide `/etc/systemd/system` | Unit template `pwa-manager@%i` isola igual (`User=%i`, processos separados), mas exige root para instalar/atualizar e **não ganha isolamento algum**: a separação vem dos **paths**, não do escopo do systemd. Mantida como alternativa documentada, não implementada. |
| RP-D3 | Default de `DATA_DIR`/`ENV_FILE` | **Não mexer em `config.py`** (default `BASE_DIR/*` continua para o dev). O contrato de produção é a **env** (`PWM_DATA_DIR`, `PWM_ENV_FILE`) exportada pela unit e pelo shim da CLI. Zero risco para testes/dev. |
| RP-D4 | Escopo | **1 instância por Linux user**, multi-user modular. Espelhamento entre instâncias e 2 instâncias no mesmo user **fora do escopo** (§9). |
| RP-D5 | Porta | Env `PWM_PORT` na unit, com **prompt interativo no installer** que detecta conflito e sugere `porta-atual+1` se livre. |
| RP-D6 | Segredo admin | Prompt interativo no installer → bcrypt → `ENV_FILE` (0600). O `pwm init` continua sendo o fallback não-interativo. |
| RP-D7 | Layout XDG dos dados | `~/.local/share/pwa-manager` (dado mutável) · `~/.config/pwa-manager/.env` + `config.json` (segredo/config, 0600) · `~/.local/lib/pwa-manager/venv` (payload de código, **fora** do checkout) · `~/.local/bin/pwm` (shim no PATH). Rationale: XDG separa *data* (`~/.local/share`) de *config* (`~/.config`); o payload de app não tem home XDG definido e `~/.local/lib` é o análogo não-executável que evita misturar código com dado mutável. |
| RP-D8 | Código de produção | Instalado por `pip install .` (não-editável) no venv do prefixo → commits do checkout de dev **não** mudam produção por acidente. Flag `--dev` reaproveita checkout + `.venv` atual para quem quiser manter o fluxo antigo. |

---

## 2. O que já é modular por usuário × o que é por-instalação

A modularidade desejada **já existe** para a maior parte dos recursos — o plano
só precisa corrigir os pontos `RP-9`/`RP-7`/`RP-11`.

| Já é **por-Linux-user** (nenhuma mudança necessária) | Path | Fonte |
| :-- | :-- | :-- |
| Profiles reais (cookies/logins) | `~/.local/share/firefoxpwa/profiles/<id>/` | `pwm/profiles_io.py:26-29` (XDG/HOME) |
| Launchers do menu | `~/.local/share/applications/` | `pwm/desktop.py:10` |
| Catálogo do firefoxpwa | `~/.local/share/firefoxpwa/config.json` (ou `~/.var/app/...` Flatpak) | `pwm/firefoxpwa.py:29-33` |
| Config vivo | `~/.config/pwa-manager/config.json` | `pwm/config.py:30` |
| **Chave JWT** | gravada no `runtime_state` **do DB** | `pwm/security.py:18-27` → separa instâncias automaticamente |
| Session store | in-process, por processo | `--workers 1` obrigatório |

| É **por-instalação** (quebra multi-user sem env) | Path default | Fix |
| :-- | :-- | :-- |
| DB + `vault.json` + `.aes` + backups + logs | `BASE_DIR/data` | `PWM_DATA_DIR=%h/.local/share/pwa-manager` |
| `ADMIN_PASSWORD_HASH` | `BASE_DIR/.env` | `PWM_ENV_FILE=%h/.config/pwa-manager/.env` |
| Porta de bind | hardcoded `8765` na unit | `PWM_PORT` + prompt do installer |
| Origem da API no browser | `api.js` hardcoded 8765 | same-origin (`F1.1`) |

**Isolamento verificado:** DBs distintos → JWTs distintos
(`security.py:18-27` lê/grava no DB da própria instância) → cookie de João
é rejeitado por Maria (401, sem vazamento). Entre users diferentes os *cookie
jars* são de navegadores distintos (perfil no home de cada um) → sem colisão.

---

## 3. F1 — Fixes de código (pré-requisito)

### F1.1 — `ui/lib/api.js` same-origin

Hoje (`ui/lib/api.js:6`):

```js
window.location.port === "8765" ? "/api" : "http://127.0.0.1:8765/api"
```

Alvo:

```js
// Mesmo origin (adapter serve API + UI). Fallback só para o Vite dev (:5173).
const BASE_URL = window.location.port === "5173"
    ? "http://127.0.0.1:8765/api"
    : "/api";
```

- Remove a dependência de porta 8765 em runtime (obrigatório para
  `RP-D5`: porta por instância).
- **Teste guard:** asserção de que nenhuma ocorrência de `127.0.0.1:8765`
  sobra fora do branch do Vite (grep em `scripts/validate_phase4.sh` ou
  teste novo).

### F1.2 — `pyproject.toml`: wheel com `adapter` + `ui`

```toml
[tool.hatch.build.targets.wheel]
packages = ["pwm", "adapter"]

[tool.hatch.build.targets.wheel.force-include]
"ui" = "ui"
```

- `adapter/main.py:130` (`Path(__file__).parent.parent / "ui"`) resolve **sem
  mudança de código** nos dois layouts: checkout → `<repo>/ui`,
  wheel → `<site-packages>/ui`.
- `adapter/__init__.py` e `pwm/__init__.py` existem (verificado) → ambos são
  pacotes válidos para o hatch.
- **Teste guard:** `pip install .` em venv limpo + `python -c "import adapter;
  from pathlib import Path; assert (Path(adapter.__file__).parent.parent/'ui'/'index.html').exists()"`.

### F1.3 — Não tocar em `config.py`

Contrato é a env (`RP-D3`). Documentar no `cmds.txt` que `.env` aceita **só**
`ADMIN_PASSWORD_HASH` (e os campos do `Settings`) — qualquer outra chave
derruba o boot (`RP-10`).

---

## 4. F2 — Template `systemd/pwa-manager.service`

Mantém: `Type=simple`, `--workers 1`, `TimeoutStopSec=120`,
`Restart=on-failure` + limites, `NoNewPrivileges`, `ProtectSystem=strict`,
`PrivateTmp`, `MemoryDenyWriteExecute`, `MemoryMax=512M`, `CPUQuota=80%`,
`ExecStartPre` (**deps-check** + recovery --strict + db verify-integrity).

### F2.1 — Placeholders novos

```ini
Environment=PWM_DATA_DIR=%h/.local/share/pwa-manager
Environment=PWM_ENV_FILE=%h/.config/pwa-manager/.env
Environment=PWM_PORT=@@PORT@@
Environment=PWM_LOG_LEVEL=INFO
# Guarda dos stores externos do host (docs/external-stores-isolation.md):
# sem ela o deps-check recusa o boot com exit 1 (ES-D7). Só aqui e no
# shim — NUNCA no .env (extra="forbid", RP-10).
Environment=PWM_HOST_STORES=1
WorkingDirectory=%h/.local/share/pwa-manager   # criado ANTES do start (installer)

# 1º ExecStartPre: aborta se o runtime `firefoxpwa` não estiver no PATH
# (contorno: Environment=PWM_SKIP_DEP_FIREFOXPWA=1 — nunca no .env)
# Também é o hard block da guarda de stores do host: imprime os 4 caminhos
# resolvidos e recusa o boot sem autorização (ES-D7).
ExecStartPre=@@VENV_BIN@@/pwm deps-check
ExecStartPre=@@VENV_BIN@@/pwm recovery --full-scan --strict
ExecStartPre=@@VENV_BIN@@/pwm db verify-integrity
ExecStart=@@VENV_BIN@@/uvicorn adapter.main:app \
    --host 127.0.0.1 \
    --port $PWM_PORT \
    --workers 1
```

- `Environment=` vale para `ExecStartPre` **e** `ExecStart` (as envs resolvem
  `DATA_DIR`/`ENV_FILE` já na importação de `pwm.config`).
- `$PWM_PORT` é substituído pelo systemd (substituição de variável em
  `ExecStart`).
- **`PWM_HOST_STORES=1` autoriza os 4 stores que vivem fora de `DATA_DIR`**
  (profiles reais do firefoxpwa, catálogo, launchers, config vivo). A
  alternativa é declarar a raiz única `PWM_EXTERNAL_HOME=%h` — os dois
  caminhos resolvem para os mesmos destinos; a flag é a que o installer
  escolheu (ES-D1/ES-D8).

### F2.2 — Hardening corrigido (corrige `RP-6`)

```ini
ProtectHome=read-only
ReadWritePaths=%h/.local/share/pwa-manager \
               %h/.local/share/firefoxpwa \
               %h/.local/share/applications \
               %h/.config/pwa-manager \
               -%h/.var/app/org.mozilla.firefox/.local/share/firefoxpwa \
               /tmp
```

- `%h` é expandido pelo systemd em `ReadWritePaths` (specifiers suportados).
- Prefixo `-` = caminho ignorado se não existir (cobre a variante Flatpak do
  catálogo sem quebrar installs nativos).
- `ReadWritePaths` reabre furos rw dentro de `ProtectHome=read-only`
  (padrão documentado do systemd).

### F2.3 — `[Install]`

`WantedBy=default.target` (user unit, inalterado).

---

## 5. F3 — `scripts/install-service.sh` → installer interativo

> **Atualização 2026-10-27:** o linger foi removido do installer (operação
> manual) e a unit passou a `WantedBy=default.target`; o instalador agora grava
> um autostart XDG que chama `pwm service enable` no login. Ver
> `docs/plans/enable-on-boot.md`.

Mantém `--uninstall`. Passos:

1. **Preflight**: `systemctl --user` disponível · `python3 ≥ 3.11` · rede
   (pypi) senão `--offline` (exige wheelhouse) · imprime o commit atual
   (`git rev-parse --short HEAD`) e avisa se o checkout está sujo ·
   **`firefoxpwa` no PATH** (senão warn + URL; o `ExecStartPre deps-check`
   impede o start — ver `docs/firefoxpwa-guard-and-fresh-start.md` Parte A).
2. **Prefixo de código**: default `~/.local/lib/pwa-manager`
   (`--dev` = reaproveita `<checkout>/.venv`, sem `pip install`).
3. **Prompt de porta**:
   - testa `127.0.0.1:8765` (socket probe);
   - se ocupado → imprime PID + `cmd` e **sugere a primeira porta livre a
     partir de 8766** (`8766 (livre)`), com confirmação; se todas ocupadas,
     pede a porta explicitamente;
   - se livre → default 8765.
   - Atenção ao caso esperado: o uvicorn manual atual (pid 90154) **é** o
     conflito detectado — o installer deve oferecer encerrá-lo (`kill` + aviso)
     ou mudar de porta.
4. **Prompt de senha admin** (sem eco, com confirmação) →
   `bcrypt → ENV_FILE`, `chmod 0600`. Se `ENV_FILE` já existir com hash →
   oferece manter (default) ou redefinir.
5. **Prompt DATA DIR / ENV FILE** com defaults `RP-D7` (mostra o path
   sugerido; aceita override).
6. **Migração** (se `repo/data/` ou `repo/.env` existirem):
   - move `repo/data/` → `DATA_DIR` e `repo/.env` → `ENV_FILE`
     (default) ou copia (flag `--keep-original` → `.migrated.bak`);
   - **opt-in prompt**: symlink `repo/data → DATA_DIR` para o dev continuar
     enxergando a mesma base (o checkout sem as envs cairia num DB antigo —
     `RP-9`); também oferece um `scripts/dev.sh` que exporta as envs;
   - valida depois: `pwm db verify-integrity` no destino.
7. **Build**: `python -m venv <prefix>/venv` + `pip install .`
   (rede: `RP-13`); imprime versão/commit instalado. Com `--dev`, pula.
8. **Inicialização fresca**: `pwm init` (idempotente, não interativo porque o
   hash de admin já existe no passo 4) → cria `DATA_DIR` + DB. **Sem ele** o
   `ExecStartPre recovery --strict` aborta (`pwm/recovery.py:41,130`) e o
   installer morria em "servico nao subiu" (`FG-15`).
9. **Renderiza a unit** (`sed` dos placeholders `@@REPO_DIR@@`/`@@VENV_BIN@@`/
   `@@PORT@@`/paths) → `~/.config/systemd/user/pwa-manager.service` →
   `daemon-reload` → `enable --now`.
10. **Linger**: `loginctl enable-linger $USER`; se o polkit negar → degrada
    com instrução manual (o serviço ainda nasce no login; linger só acrescenta
    boot-headless).
11. **Shim PATH**: `~/.local/bin/pwm` (já no PATH do login, `RP-3`):

    ```sh
    #!/bin/sh
    export PWM_DATA_DIR="${PWM_DATA_DIR:-$HOME/.local/share/pwa-manager}"
    export PWM_ENV_FILE="${PWM_ENV_FILE:-$HOME/.config/pwa-manager/.env}"
    export PWM_HOST_STORES="${PWM_HOST_STORES:-1}"
    exec "$HOME/.local/lib/pwa-manager/venv/bin/pwm" "$@"
    ```
    (`PWM_PORT` não é necessária na CLI — só a unit/smoke-test usam.
    `PWM_HOST_STORES` autoriza os stores do host sem raiz declarada —
    `docs/external-stores-isolation.md`, ES-D8.)
12. **Pós-validação** (bloqueia sucesso/exit != 0):
    - `systemctl --user is-active` + `curl` na porta escolhida;
    - `scripts/smoke-test.sh` (F4) — inclui a checagem do runtime `firefoxpwa`;
    - se `PWM_TEST_PASSWORD` fornecida: login + `POST /api/actions/apply`
      com assert `failed == []` — **é a prova de que o `ReadWritePaths` do
      F2.2 está completo** (é exatamente a operação que a unit atual nega em
      silêncio);
    - `loginctl show-user $USER -p Linger`.

---

## 6. F4 — Smoke test e docs

- `scripts/smoke-test.sh`:
  - `PORT="${PWM_PORT:-8765}"` (hoje hardcoded `8765`);
  - bin pela CLI do shim (`PWM_BIN` default `~/.local/bin/pwm`, fallback
    `$PWD/.venv/bin/pwm`) — hoje hardcoded `PATH="$PWD/.venv/bin:$PATH"`;
  - mantém as checagens atuais (service, API 401/200, DB, crypto, UI, logs).
- `cmds.txt` — nova seção "PRODUÇÃO":
  `systemctl --user {start|stop|status} pwa-manager` ·
  `journalctl --user -u pwa-manager -f` ·
  `loginctl enable-linger $USER` ·
  porta/dados via env · aviso sobre chaves extras no `.env` (`RP-10`).
- `docs/troubleshooting.md`: item "serviço sobe mas Sync não faz nada" →
  checar `ReadWritePaths`/logs (heir do `RP-6`).

---

## 7. F5 — Verificação

| # | Checagem | Critério |
| :-- | :--- | :--- |
| 1 | `ruff check .` · `mypy pwm/` | limpos |
| 2 | `pytest` | suite verde (pré-condição de qualquer commit) |
| 3 | Build do wheel (F1.2) | `adapter` + `ui` presentes no wheel |
| 4 | Parar uvicorn manual (pid 90154) e rodar o installer | serviço `active`, porta escolhida responde |
| 5 | UI carga na porta nova | `GET /` 200 + `GET /api/sites` 200 (**valida F1.1**) |
| 6 | Sync Sites + toggle de persona sob a unit | `failed == []` no report (**valida F2.2**) |
| 7 | Linger | `loginctl show-user $USER -p Linger` → `Linger=yes` |
| 8 | Reinício do host (ou `systemctl --user daemon-reload` + reboot lógico) | serviço volta sozinho |
| 9 | Isolamento (documentado, não executado) | 2ª instância com `PWM_DATA_DIR`/`PWM_PORT` distintos → DB e JWT isolados |

---

## 8. Riscos e notas

| Risco | Mitigação |
| :-- | :-- |
| `PWM_PORT`/qualquer chave extra no `.env` derruba o boot (`RP-10`) | Porta só na `Environment=` da unit; aviso no installer + `cmds.txt`. |
| Venv novo exige rede (pypi) | Preflight testa conectividade; `--offline` com wheelhouse. |
| Cookie `pwm_session` ignora porta | Entre duas instâncias do **mesmo** user, uma sessão sobrescreve a outra no browser (fora do escopo — 1 instância/user). Entre users diferentes não há conflito (jar por home do browser). Se 2 instâncias/user entrar no futuro: nome/path do cookie por porta. |
| Polkit nega `enable-linger` | Degrada com instrução manual; serviço nasce no login de qualquer forma. |
| Dev checkout sem as envs usa DB antigo | Symlink opt-in (F3.6) ou `scripts/dev.sh` exportando as envs. |
| `firefoxpwa` Flatpak: `profiles_io` só resolve o path nativo | Comportamento **pré-existente** (`profiles_io.py:26-29`), fora do escopo; `-` no `ReadWritePaths` já cobre o catálogo Flatpak. |

---

## 9. Fora do escopo (registrado)

- **Espelhamento entre instâncias** (freela em 2 configs "espelhadas"):
  `pwm db rebuild-from-snapshot` copia a estrutura, mas os `app_id` são ULIDs
  gerados **localmente** pelo firefoxpwa → o snapshot de uma instância aponta
  para launchers que não existem na outra (sintoma idêntico ao diagnóstico do
  "Discord VaiDormirPudim" de 2026-09-27). Não há mapeamento por URL — seria
  feature nova. Profiles/logins **não** devem ser espelhados.
- **2 instâncias no mesmo Linux user** (`home`/`company`): exigiria
  `pwa-manager@<nome>` com data dir + porta próprios e separação de cookie.
- **Container (podman/docker)**: exige montar `~/.local/share/firefoxpwa`,
  `~/.local/share/applications`, data e `.env` — o app mexe em arquivos do
  host do navegador, fricção alta, benefício baixo.
- **Unit system-wide** `/etc/systemd/system/pwa-manager@%i.service`
  (`docs/Fase5.md:37-115`) — mantida como alternativa documentada (RP-D2).

---

## 10. Ordem de execução e checklist

Ordem: **F1 → F2 → F3 → F4 → F5** (F1 é pré-requisito: sem F1.1 a porta
variável vaza para a instância errada; sem F1.2 o prefixo novo não tem UI).

- [x] F1.1 `ui/lib/api.js` same-origin + guard de regressão (`tests/test_ui_static.py`)
- [x] F1.2 `pyproject.toml` (`adapter` + `ui` no wheel) + teste do wheel (`tests/test_packaging.py`)
- [x] F1.3 aviso sobre `.env` no `cmds.txt` (§2.1 + RP-10)
- [x] F2.1 placeholders (`PWM_*`, `@@PORT@@`, `WorkingDirectory`)
- [x] F2.2 `ReadWritePaths` com `%h` (corrige RP-6)
- [x] F2 extra: `StartLimit*` movido para `[Unit]` (verify limpo em systemd 255)
- [x] F3 installer interativo (porta/senha/paths/migração/linger/shim/pós-validação)
- [x] F3.6 migração de `data/` + `.env` (symlink opt-in via prompt; `scripts/dev.sh` sem symlink)
- [x] F4 smoke-test com `PWM_PORT` + shim (herda porta/dados da unit via `systemctl show`)
- [x] F4 docs de produção (`cmds.txt` §2.1 + `docs/troubleshooting.md`)
- [ ] **Guard do runtime + fresh start + modal de sessão** — plano completo em
      `docs/firefoxpwa-guard-and-fresh-start.md` (G1–G13, T1–T16):
      - [x] G1 `pwm deps-check` (+ escape hatch `PWM_SKIP_DEP_FIREFOXPWA`)
      - [x] G2 `ExecStartPre=…/pwm deps-check` como 1º da lista
      - [x] G3 preflight do installer avisa com a URL + falha de start legível
      - [x] G4 `/api/system/status.firefoxpwa_ok` + banner no Dashboard
      - [x] G5 checagem no `scripts/smoke-test.sh`
      - [x] G6 `pwm init` automático no installer (fecha FG-15)
      - [x] G7 `docs/fresh-start.md`
      - [x] G8 sincronia (`cmds.txt` · este doc · `troubleshooting.md`)
      - [x] G9 `api.js`: `err.status` + `onSessionExpired` (em `request` e
            `streamSSE`)
      - [x] G10 `auth.js`: `sessionExpired` + `ackSessionExpired`
      - [x] G11 `SessionExpiredModal.js` montado na raiz (`app.js`)
      - [x] G12 testes T13–T16
      - [x] G13 `addLog` de erro em vermelho
- [ ] F5.1–F5.8 verificação completa
      - [x] `ruff check .` · `mypy pwm adapter` · `pytest` (332) · `bash -n` · `systemd-analyze --user verify`
      - [x] install real: servico **ATIVO** na 8765 · `Linger=yes` · smoke PASSED · 0 erro read-only
      - [ ] apply end-to-end sob hardening (precisa da senha admin):
        `PWM_TEST_PASSWORD='<senha>' ./scripts/smoke-test.sh` → login 200,
        e `POST /api/actions/apply` com `failed == []` (bloco de
        pos-validação do installer, sem re-instalar)
