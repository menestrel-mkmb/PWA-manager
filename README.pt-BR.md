# <img src="ui/assets/mark.svg" width="32" height="32" alt="Logo do PWA Manager"> PWA Manager

> Leia este documento em inglês: [README.md](README.md)

Um gerenciador modular para o "PWAs for Firefox" que facilita a separação de personas e pode proteger o usuário de cookie hijack.

O PWA Manager não é um navegador nem um instalador de PWAs: ele mantém um banco de dados local como fonte de verdade, reconcilia o estado desejado com o filesystem do `firefoxpwa` e protege os dados dos Profiles com criptografia **zero-knowledge** — a **Senha mestra** nunca sai do navegador; apenas a chave derivada (32 bytes) é enviada ao servidor local.

- **Interface web**: `http://127.0.0.1:8765` (somente loopback), temas escuro e claro (Sistema, Escuro ou Claro), responsiva (desktop, tablet e mobile) e disponível em `pt-BR` e `en-US`.
- **CLI**: `pwm` para automação, diagnóstico, backup, recuperação e operações de serviço.
- **Serviço**: unidade `systemd --user`, sem `sudo`, um serviço por usuário Linux.

---

## Funcionalidades

### Personas

- Agrupamento nomeado de PWAs que podem ser ativados ou desativados como conjunto.
- Catálogo com cards para duas visões derivadas — `Todos/All` (todos os sites detectados) e `Sem persona` (pendentes/não atribuídos) — além das Personas reais, página interna da Persona, edição de sites e CRUD.
- Backup portátil: exportar/importar somente Personas ou o **Completo** (com vínculos site → Profile e estado `decrypted`/`locked`/`missing`).
- Controles globais no catálogo: **Cifra ao sair** (`lock_on_logout`) e modo **Normal** / **Instalação**.
- Exportação/importação pela UI (merge por id) e pela CLI (`--replace` exclusivo do CLI).

### Estado atual e reconciliação

- O banco é a verdade para relacionamentos e estado de reconciliação; o filesystem é derivado.
- A ação **Aplicar** (SSE `/api/actions/apply`) planeja e aplica o diff desejado ↔ real: cifra Profiles inativos, descriptografa Profiles ativos, oculta/exibe launchers `.desktop`/`.deskcrypt` e atualiza o catálogo do `firefoxpwa`.
- Perfis em uso viram **Pendências**, com painel para tentar novamente ou fechar o PWA com segurança (SIGTERM → cooldown → SIGKILL).
- A visão **Estado atual** mostra a convergência entre banco, configuração e filesystem, com progresso em tempo real.

### Scripts (`user.js`)

- Conjuntos declarativos de preferências aplicados aos Profiles reais dos PWAs.
- Aplicar/remover por seleção múltipla, com linha **template** herdada por novos Profiles.
- Status por perfil: `applied`, `divergent`, `missing`, `unavailable`.
- CRUD com edição de preferências tipadas (boolean, integer, string), importação/exportação JSON (`pwm-scripts` v1) e diagnóstico de conflitos (`pwm script doctor`).

### Add-ons

- Descoberta de add-ons instalados nos Profiles e instalação guiada (modo Diálogo) ou por política (modo Silencioso, com consentimento explícito).
- Captura de configuração por Profile em envelope `pwm-addon-storage` v1, verificação por re-leitura e rollback automático em divergência.
- Backup bruto por Profile com `sha256`, histórico de estados e restauração.
- Exportação/importação de envelopes e operações equivalentes via `pwm addon`.

### Segurança e criptografia

- **Senha de administrador** (bcrypt) para login e **Senha mestra** para o cofre de chaves; podem ser iguais ou distintas.
- Onboarding web no primeiro acesso: as senhas nascem no navegador, com medidor de força, sem senha padrão no instalador.
- **Zero-knowledge**: a Senha mestra é derivada localmente no navegador (`PBKDF2-SHA256`, 600.000 iterações) e apenas a chave de 32 bytes é enviada para desbloquear a sessão.
- Sessão em `cookie` JWT `HttpOnly` com TTL padrão de 15 minutos e chave mantida somente em RAM; expiração proativa na UI.
- **Profiles** cifrados em repouso com AES-256-GCM; banco SQLite em repouso é **SQLCipher**; metadados do manager são selados em repouso.
- **Cofre** (`vault.json` + `key-sentinel.aes` + **Sentinela**) valida a chave mestra antes de qualquer operação sensível.
- **Cifra ao sair** e lock de encerramento de sessão; o shutdown gracioso do serviço também aplica o lock de emergência.
- Troca de Senha mestra e/ou de administrador pela aba **Segurança** (wizard com backup obrigatório, fases retomáveis e reautenticação) ou via CLI.
- Fluxo de **Recovery** para anomalias de filesystem/configuração, com ações tipadas por anomalia.

### Backup, restauração e operação

- Backup do banco (`pwm db backup`) e reconstrução de metadados a partir de snapshot (`pwm db rebuild-from-snapshot`).
- Exportação/importação completa do cofre (`pwm vault export` / `pwm vault import`) em `tar.gz`, com manifesto, contagens e `salt_fp` para conferência.
- Exportação/importação de Personas e Scripts; envelopes de Add-ons preservados no bundle.
- Recuperação de anomalias via UI ou CLI (`pwm recovery --full-scan`, `pwm resolve`).
- Correção específica para KDE Plasma 6.8 (`pwm desktop doctor` / `pwm desktop fix-kde`), que evita o agrupamento indevido de janelas `FFPWA-*` no ícone do navegador.

---

## Capturas de tela

As imagens abaixo foram geradas com os dados fictícios do sandbox `demo/` (sem dados pessoais).

### Dashboard — catálogo de Personas (pt-BR)

![Dashboard do PWA Manager com catálogo de personas em pt-BR](docs/screenshots/01-dashboard-pt-br.png)

### Login (en-US)

![Tela de login do PWA Manager](docs/screenshots/02-login-en-us.png)

### Persona Familiar

![Página interna da persona Familiar](docs/screenshots/04-persona-family-en-us.png)

### Estado atual

![Visão Estado atual com convergência e pendências](docs/screenshots/05-current-state-en-us.png)

### Scripts

![Catálogo de Scripts](docs/screenshots/06-scripts-catalog-en-us.png)

![Detalhe de um Script](docs/screenshots/07-script-detail-en-us.png)

### Add-ons

![Catálogo de Add-ons](docs/screenshots/08-addons-catalog-en-us.png)

![Detalhe do Add-on uBlock Origin](docs/screenshots/09-addon-detail-en-us.png)

### Configuração

![Página Geral da Configuração](docs/screenshots/10-settings-en-us.png)

### Tema claro — dashboard (pt-BR)

![Dashboard do PWA Manager no tema claro em pt-BR](docs/screenshots/11-dashboard-light-pt-br.png)

---

## Instalação

### Requisitos

- Linux com **systemd `--user`** (o serviço roda por usuário, sem `sudo`).
- **Python ≥ 3.11**.
- Runtime **`firefoxpwa`** instalado e no `PATH` ([PWAsForFirefox](https://pwasforfirefox.filips.si/installation)). O serviço recusa iniciar sem ele; para desenvolvimento deliberado, use `PWM_SKIP_DEP_FIREFOXPWA=1` na unit.
- Git e acesso à internet para o PyPI (ou um diretório `wheelhouse/` para instalação offline).

### Produção (recomendado)

```bash
git clone https://github.com/menestrel-mkmb/PWA-manager.git
cd PWA-manager
./scripts/install-service.sh
```

O instalador:

- cria o venv em `~/.local/lib/pwa-manager/venv` e instala o pacote (incluindo `adapter/` e `ui/`);
- inicializa a estrutura em `~/.local/share/pwa-manager` (dados) e `~/.config/pwa-manager/.env` (hash da senha de administrador, `0600`);
- renderiza e habilita a unidade `systemd --user` em `~/.config/systemd/user/pwa-manager.service`;
- cria o shim `~/.local/bin/pwm` e o autostart de login em `~/.config/autostart/pwa-manager.desktop`;
- valida o healthcheck da UI na porta padrão `8765`.

Opções úteis:

```bash
./scripts/install-service.sh --custom-install   # perguntas interativas de porta e caminhos
./scripts/install-service.sh --smoke-test       # validação pós-instalação completa
./scripts/install-service.sh --dev              # reutiliza checkout + .venv
./scripts/install-service.sh --offline          # usa wheels de ./wheelhouse
./scripts/install-service.sh --migrate-checkout # copia repo/data + repo/.env para XDG (instalação nova)
./scripts/install-service.sh --uninstall        # remove serviço, shim e autostart (preserva dados)
```

O instalador **não pede senhas**. Após subir o serviço, abra:

```text
http://127.0.0.1:8765
```

No primeiro acesso, o onboarding web cria a Senha de administrador e a Senha mestra (há uma opção pré-marcada para usar a mesma senha nas duas funções). Se a porta `8765` estiver ocupada, o instalador sugere a próxima livre — use a URL exibida no resumo final.

Atualização: execute `./scripts/install-service.sh` novamente no checkout atualizado. A instalação anterior (DB, serviço, metadados, `.env`) é detectada e preservada. O diretório `data/` e o `.env` do checkout não são consumidos pela produção, a menos que `--migrate-checkout` seja usado em uma instalação nova.

### Desenvolvimento

```bash
git clone https://github.com/menestrel-mkmb/PWA-manager.git
cd PWA-manager
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
PWM_PORT=8770 PWM_DATA_DIR="$PWD/data" PWM_ENV_FILE="$PWD/.env" ./scripts/dev.sh
```

A UI é same-origin; abra `http://127.0.0.1:8770`. O `scripts/dev.sh` usa por padrão os caminhos de produção (`~/.local/share/pwa-manager` e `~/.config/pwa-manager/.env`) — os overrides `PWM_DATA_DIR`/`PWM_ENV_FILE` acima isolam o desenvolvimento.

### Demo isolado (dados fictícios)

```bash
./demo/run.sh                    # dados em inglês (en-US) — padrão
./demo/run.sh --lang=pt-BR       # dados em português (pt-BR)
# abra http://127.0.0.1:8766 — senha: pwa-demo-2026
```

O demo recria `.demo/` do zero a cada execução (7 Personas, as visões derivadas `Todos/All` e `Sem persona`, 29 sites, 29 Profiles fictícios, 2 Scripts e o Add-on fake `uBlock Origin`), com um stub de `firefoxpwa` no `PATH`. Ele não lê nem grava dados reais e aborta se a porta `8766` estiver ocupada. O padrão são dados em inglês; `--lang=pt-BR` seleciona dados em português.

---

## Comandos básicos

Com o serviço instalado, o shim `pwm` aponta para os mesmos dados do serviço. Use `pwm --lang pt-BR --help` para ajuda localizada.

### Serviço e logs

```bash
systemctl --user status pwa-manager.service
systemctl --user start pwa-manager.service
systemctl --user stop pwa-manager.service
systemctl --user restart pwa-manager.service
journalctl --user -u pwa-manager.service -f
pwm service enable                  # daemon-reload + enable em default.target + start
```

Logs rotativos adicionais: `~/.local/share/pwa-manager/pwm.log` (3 × 1 MB).

### Diagnóstico e convergência

```bash
pwm deps-check                      # valida firefoxpwa e stores do host
pwm sync                            # relatório de anomalias (somente leitura)
pwm merge                           # gera a config do DB
pwm recovery --full-scan --strict   # manifesto de recuperação
pwm resolve --type <tipo> --id <id> --action <ação>
pwm pending                         # lista pendências de lock
pwm retry                           # reaplica pendências
pwm lock --force                    # cifra todos os Profiles (força perfis em uso)
pwm kill <app_id> --force           # encerra um PWA e reaplica pendências
```

### Personas, Scripts e Add-ons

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
pwm addon import <arquivo> --profile <profile_id>
pwm addon verify <addon_id> --profile <profile_id>
pwm addon rollback <addon_id> --profile <profile_id>
```

### Cofre, banco e backup

```bash
pwm vault export backup-pwm.tar.gz
pwm vault import backup-pwm.tar.gz
pwm vault change-master-password

pwm db verify-integrity
pwm db backup
pwm db rebuild-from-snapshot ~/.local/share/pwa-manager/config.last_valid.json
```

### Desktop e catálogo

```bash
pwm catalog status
pwm catalog restore
pwm desktop toggle <app_id> --hide
pwm desktop doctor --json
pwm desktop fix-kde --dry-run
pwm desktop fix-kde --restore
```

Códigos de saída: `0` sucesso; `1` falha de domínio; `2` erro de uso (Click/Typer). Contratos completos em [`docs/reference/cli.md`](docs/reference/cli.md).

---

## Detalhamento técnico

### Arquitetura

Três camadas desacopladas:

```text
┌────────────────────────────────────────────────┐
│  ui/            Vue 3 + Pinia (SPA, sem build) │
│  Fetch same-origin /api · SSE over fetch        │
└──────────────┬─────────────────────────────────┘
               │ HTTP (127.0.0.1, cookie HttpOnly)
┌──────────────▼─────────────────────────────────┐
│  adapter/       FastAPI (uvicorn, workers=1)   │
│  Sessão em RAM · JWT cookie · SSE               │
└──────────────┬─────────────────────────────────┘
               │ import direto
┌──────────────▼─────────────────────────────────┐
│  pwm/           Núcleo (Python ≥ 3.11)          │
│  DB SQLite · criptografia · perfis firefoxpwa  │
└────────────────────────────────────────────────┘
```

- **`pwm/`**: toda a lógica de domínio, sem dependência de HTTP. Responsável por banco (`db.py`), criptografia (`crypto.py`, `vault.py`), sessão/lock de Profiles (`session.py`), convergência (`effective.py`), Scripts (`scripts.py`, `userjs.py`), Add-ons (`addons.py`), catálogo e launchers (`firefoxpwa.py`, `desktop.py`, `catalog.py`, `profiles_io.py`), recuperação (`recovery.py`) e metadados selados (`meta.py`).
- **`adapter/`**: FastAPI fino — rotas, autenticação/sessão, SSE e warm-up pós-unlock. Sem lógica de domínio própria.
- **`ui/`**: Vue 3 + Pinia, ESM vendorizado em `ui/vendor/` (sem build step e sem CDN), Bootstrap CSS + Bootstrap Icons. Consome exclusivamente `/api`; nunca acessa disco nem executa comandos.

### Stack

- **Backend**: Python ≥ 3.11, FastAPI, Uvicorn (`--workers 1` obrigatório), Pydantic v2, Typer, Rich, PyJWT, bcrypt, `cryptography` (AES-256-GCM, PBKDF2), `sqlcipher3-wheels`.
- **Frontend**: Vue 3.4 + Pinia 2, Bootstrap 5.3 (CSS) e Bootstrap Icons, i18n por catálogos JSON (`ui/locales/pt-br.json`, `ui/locales/en-us.json`).
- **Persistência**: SQLite/SQLCipher (WAL) + arquivos e envelopes JSON/`.aes` no filesystem.
- **Serviço**: `systemd --user` com hardening (`ProtectSystem=strict`, `ProtectHome=read-only`, `ReadWritePaths` restritos, `MemoryDenyWriteExecute`, `MemoryMax=512M`, `CPUQuota=80%`, `PrivateTmp`).

### Modelo de dados: banco é verdade, filesystem é derivado

| Armazenamento | Papel | Conteúdo |
|---|---|---|
| `data/persona_manager.db` | Fonte de verdade — SQLCipher em repouso | `personas`, `sites`, `persona_sites`, `runtime_state`, `desktop_files`, `scripts` |
| `data/config.complete.json` / `config.last_valid.json` | Snapshot derivado do banco (selado em repouso) | Config gerada por `merge.generate_config()` e último snapshot válido |
| `data/profiles/` e `data/real-profiles/` | Payloads dos Profiles | Diretórios em claro quando desbloqueados; arquivos `.aes` quando cifrados (nunca coexistem em repouso) |
| `data/vault.json` | Parâmetros de derivação | Apenas `salt` + iterações; a Senha mestra nunca é gravada |
| `data/key-sentinel.aes` | **Sentinela** | Cifra de teste que valida a chave do cofre |
| `~/.config/pwa-manager/config.json` | Config viva do `firefoxpwa` | Escrita por `publish_config()`; observada por watcher a cada 3 s |
| `~/.local/share/firefoxpwa/` | Runtime do `firefoxpwa` | `config.json`, `profiles/<ulid>/`, templates e políticas |
| `~/.local/share/applications/FFPWA-*.desktop` | Launchers | Renomeados para `.deskcrypt` quando ocultos |

O banco guarda `runtime_state` com chaves como `reconcile_pending`, `apply_progress`, `last_apply`, `pending_lock`, `lock_on_logout`, `install_mode`, `session_status` e `vault` (fases da troca de senha/DB). Detalhes completos em [`docs/reference/data-model.md`](docs/reference/data-model.md).

### Reconciliação e ciclo de vida

1. Toda mutação de Persona, sites, `install-mode` ou sync responde rápido e marca `reconcile_pending`.
2. A UI dispara `POST /api/actions/apply` (SSE): `converge_state()` planeja o diff entre o estado desejado e o real e aplica até o estado estacionário — cifra Profiles inativos, descriptografa ativos, ajusta visibilidade de launchers e o catálogo do `firefoxpwa`.
3. Perfis em uso não bloqueiam a UI: viram **Pendências** (`pending_lock`), com retry ou encerramento do PWA.
4. O encerramento de sessão (`POST /api/actions/lock`) cifra todos os Profiles gerenciados (quando `lock_on_logout` está ativo), oculta launchers, sela os metadados, limpa a chave da RAM e invalida o cookie. O mesmo lock de emergência ocorre no shutdown gracioso do processo (deadline de 25 s).
5. Lock de escrita serializado por processo/thread via `pwm/oplock.py` (`flock` em `data/.op.lock`) envolvendo toda mutação de Profile.

### Pilha de segurança

```text
bcrypt (Senha de administrador)
  → JWT HS256 em cookie HttpOnly (TTL padrão 15 min)
  → chave de sessão em RAM do processo

PBKDF2-SHA256 600.000 iterações (Senha mestra, derivada no navegador)
  → AES-256-GCM (Profiles e arquivos .aes)

db_key = HKDF(vault_key, info="pwm-db") → SQLCipher (banco em repouso)
meta_key = HKDF(vault_key, info="pwm-meta") → selo PWM2 dos metadados
```

- A Senha mestra termina em disco apenas dentro de `.aes` no fluxo de troca de senha; nos demais fluxos existe somente em RAM.
- A **Sentinela** prova a chave antes de desbloquear qualquer `.aes`; a guarda `assert_key_matches_archives` impede operações de cifragem com chave incorreta.
- Boot em **FS-mode**: com o banco cifrado em repouso e sem chave, o serviço sobe e adia leitura do banco até o unlock; rotas dependentes do banco respondem `403 Unlock necessário`.
- O `.env` (`~/.config/pwa-manager/.env`) guarda `ADMIN_PASSWORD_HASH` e configurações (`pbkdf2_iterations`, `aes_key_size`, `session_ttl_seconds`) com validação `extra="forbid"`. Variáveis de processo e caminhos `PWM_*` ficam na unidade systemd, não no `.env`.
- `--workers 1` é obrigatório: a sessão e o watcher vivem no processo.

### Runtime e variáveis de ambiente

A unidade `systemd --user` executa, em ordem:

```text
ExecStartPre: pwm deps-check
ExecStartPre: pwm recovery --full-scan --strict
ExecStartPre: pwm db verify-integrity
ExecStart:    uvicorn adapter.main:app --host 127.0.0.1 --port $PWM_PORT --workers 1
```

Variáveis principais (referência completa em [`docs/reference/runtime.md`](docs/reference/runtime.md)):

| Variável | Efeito / padrão |
|---|---|
| `PWM_PORT` | Porta HTTP em `127.0.0.1` (padrão `8765`; somente na unit/systemd) |
| `PWM_DATA_DIR` | Raiz de dados (`~/.local/share/pwa-manager` em produção; `<repo>/data` em dev) |
| `PWM_ENV_FILE` | Arquivo `.env` (`~/.config/pwa-manager/.env` em produção) |
| `PWM_PROFILES_DIR`, `PWM_BACKUP_DIR`, `PWM_DB_PATH`, `PWM_VAULT_PATH`, `PWM_SENTINEL_PATH`, `PWM_REAL_ARCHIVE_DIR` | Sobreposições finas de caminhos sob `DATA_DIR` |
| `PWM_LOG_LEVEL` | Nível de log (padrão `INFO`) |
| `PWM_HOST_STORES=1` | Autoriza escrita nos stores externos do host (definido na unit) |
| `PWM_EXTERNAL_HOME` | Sandbox: reposiciona a raiz dos stores do host (usado pelo demo) |
| `PWM_REAL_PROFILES_DIR`, `PWM_FIREFOX_CONFIG`, `PWM_APPS_DIR`, `PWM_LIVE_CONFIG`, `PWM_TEMPLATE_DIR` | Sobreposições finas dos stores do host |
| `PWM_INIT_MASTER_PASSWORD` | Fuga não interativa para `pwm init`/gate do CLI (nunca logada) |
| `PWM_SKIP_DEP_FIREFOXPWA=1` | Fuga deliberada do `deps-check` (somente env) |

Portas e caminhos vivem na unit (`Environment=`); `PWM_PORT` no `.env` derruba o boot por causa do `extra="forbid"`. Em instalação com home criptografado (ecryptfs), o instalador grava `~/.config/autostart/pwa-manager.desktop` para executar `pwm service enable` após o login gráfico.

### API e UI

- Base HTTP same-origin em `/api`; a UI nunca fala com outra instância.
- Erros seguem o envelope `{"detail": {"code", "message", "params"}}`; `message` é localizada por `Accept-Language` (`pt-BR` / `en-US`).
- SSE por `POST` sobre `fetch` para `POST /api/actions/apply`, `/api/actions/lock` e `/api/vault/password-switch`, com heartbeats de 0,5 s.
- `GET /api/status` expõe `reconcile_pending`, `pending`, `firefoxpwa_ok`, progresso e último apply; clientes externos fazem polling a cada 2,5 s.
- A UI usa um shell responsivo: desktop ≥ 1024 px com navbar, abas e sidebar contextual; compacto < 1024 px com app bar, bottom taskbar e sheet **Ações**. O seletor de idioma (Automático, PT ou EN) aparece nas telas de autenticação e no header/sheet.
- A UI é servida pelo próprio `adapter` (same-origin), com assets vendorizados localmente para funcionar sem rede e sem executar código de terceiros na tela de senha.

Superfície completa de rotas, schemas e erros em [`docs/reference/api.md`](docs/reference/api.md) e contratos de UI em [`docs/reference/ui.md`](docs/reference/ui.md).

### Estrutura do repositório

```text
pwm/            núcleo de domínio Python (banco, cripto, sessão, scripts, add-ons, recovery)
adapter/        API FastAPI, sessão HTTP, SSE, warm-up
ui/             SPA Vue 3 + Pinia, componentes, stores, locales e vendor
demo/           sandbox isolado para screenshots (fixture pwm-personas v1)
scripts/        install-service.sh, dev.sh, smoke-test.sh, validadores
systemd/        template da unidade systemd --user
tests/          suíte pytest (unidade, API, UI estática, integração)
docs/reference/ documentação técnica canônica (arquitetura, API, CLI, dados, operações)
docs/plans/     planos de implementação históricos
```

### Testes e qualidade

```bash
pytest
ruff check .
mypy pwm adapter
node --check ui/app.js
```

Documentação técnica canônica: [`docs/reference/README.md`](docs/reference/README.md).

---

## Documentação

- [Arquitetura](docs/reference/architecture.md)
- [Modelo de dados](docs/reference/data-model.md)
- [Máquinas de estado](docs/reference/state-machines.md)
- [Workflows](docs/reference/workflows.md)
- [API HTTP](docs/reference/api.md)
- [CLI `pwm`](docs/reference/cli.md)
- [Runtime e operação](docs/reference/runtime.md)
- [UI](docs/reference/ui.md)
- [Runbook de operações e troubleshooting](docs/reference/operations.md)
- [Glossário de termos canônicos](GLOSSARY.md)

## Avisos importantes

- **A Senha mestra não é recuperável**: ela não é armazenada em disco. Guarde-a em local seguro e mantenha backups do `DATA_DIR` e do `.env`; sem a Senha mestra, arquivos `.aes` (incluindo Profiles) não podem ser recuperados.
- O PWA Manager grava em stores do `firefoxpwa` (catálogo, Profiles, launchers e config viva). Faça backup antes de atualizações ou de operações de lock/restore.
- A UI fica restrita a `127.0.0.1`; não exponha a porta publicamente.
