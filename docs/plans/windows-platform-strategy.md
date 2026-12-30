# Estratégia de plataforma `linux | windows` — desacoplar, declarar e depois implementar

> Status: **PLANEJADO — revisado sobre a main atual** (2026-12-30). Base de
> código: `main` em `0550b99`, que inclui os dois refactors mergeados depois
> da primeira análise: **PR #21 `refactor/recovery-enhance`** (`3e8bbcc`) e
> **PR #22 `fix/audit-post-encrypt-cookies`** (`0550b99`). A análise anterior
> (feita em `f781ee5`) foi refeita contra esse código. Este documento é só
> plano: nenhuma linha de produto foi alterada.
>
> **Etapa 1 (este doc, §5–§7):** retirar o Linux de dentro do núcleo,
> transformar o que o produto exige de um SO em contrato + manifesto
> declarativo (`strategy = linux | windows`) e declarar o escopo completo do
> Windows. O Linux continua com o comportamento atual; o Windows ainda **não
> roda** ao final dela.
>
> **Etapa 2 (§8):** implementar os provedores Windows atrás do contrato,
> instalador/ciclo de vida e validação em Windows 10/11. Só começa depois que
> a Etapa 1 estiver fechada e revisada.

Decisões já aceitas pelo usuário (não reabrir sem pedido explícito):

- **Launchers/atalhos no Windows:** melhor esforço sobre os atalhos que o
  runtime cria (Menu Iniciar + Inicialização). Atalhos fixados/copiados à mão
  e entradas de registro ficam fora da garantia.
- **Logout:** significa somente o logout do PWA Manager (limpar sessão e
  cifrar perfis conforme a política atual). Logoff/desligamento do Windows
  tem comportamento incerto e **não** é garantia do produto.
- **Serviço no Windows:** agente por usuário iniciado no logon. Não é um
  Windows Service clássico (SCM/Session 0), não roda como `SYSTEM` e não
  exige administrador.
- **Núcleo único:** sem fork do produto e sem `if windows:` espalhado pelo
  domínio.

---

## 1. Resultado esperado

Ao final da **Etapa 1**:

1. O domínio, o adapter HTTP e a CLI não importam `fcntl`, não leem `/proc`,
   não chamam `systemctl`/`loginctl`/`systemd-run`/`lsof`, não renomeiam
   `.desktop`/`.deskcrypt`, não fazem `chmod` de segurança nem decidem pelo
   SO. Eles pedem capacidades à plataforma selecionada.
2. Existe um **manifesto declarativo por estratégia**
   (`linux.toml`, `windows.toml`) descrevendo roots, stores, capacidades,
   limites e o que cada estratégia exige do núcleo.
3. `PWM_STRATEGY=linux|windows` (ou `auto`) seleciona a estratégia; valor
   inválido, manifesto inválido, host incompatível ou capacidade obrigatória
   sem provedor falham **antes** de criar diretório, banco ou lock. Não há
   fallback silencioso para Linux.
4. O **escopo Windows está declarado por inteiro** no manifesto e na matriz
   §4: o que será suportado, o que é melhor esforço, o que é explicitamente
   não suportado e quais capacidades ainda estão `planned`. O manifesto
   Windows é válido e inspecionável em qualquer host, mas selecioná-lo para
   execução real é recusado enquanto os provedores obrigatórios não existirem.
5. O Linux permanece funcional e com o mesmo comportamento observável,
   caminhos, dados, comandos e respostas; a unit ganha apenas
   `PWM_STRATEGY=linux` explícito e existe o novo comando de leitura
   `pwm platform describe`. Não há migração de dados.
6. Testes provam três coisas: paridade Linux, carregamento/validação dos dois
   manifestos e ausência de chamadas de SO fora de `pwm/platform/`.

Não é objetivo da Etapa 1: provedores Windows reais, MSI/instalador Windows,
Tarefa Agendada, atalhos `.lnk`, TLS/named pipe Windows, CI Windows ou
prometer que o core já sobe em Windows. Isso é a Etapa 2.

---

## 2. Recon: onde o Linux está hoje

O problema não é só o instalador. O SO aparece em módulos de domínio e em
constantes criadas no import; por isso não basta um `adapter` novo.

| Capacidade | Onde está hoje | Por que bloqueia `strategy` |
|---|---|---|
| Caminhos e stores | `pwm/config.py` (constantes `DATA_DIR`, `DB_PATH`, `ENV_FILE`, `LIVE_CONFIG_PATH` no import), `pwm/external.py` (raiz `$HOME` + XDG + Flatpak), `pwm/profiles_io.py:REAL_PROFILES_DIR`, `pwm/desktop.py:APPS_DIR` | O layout depende de `$HOME`/XDG e de monkeypatch de módulo; Windows usa Known Folders (`%LOCALAPPDATA%`/`%APPDATA%`) e o runtime fica em outro root |
| Permissões e paths privados | Dezenas de `os.chmod(0600/0700)` em `config`, `vault`, `crypto`, `meta`, `db`, quarantine/backups, `addons`, `maintenance`, `cli`; `quarantine` cria staging 0700, cápsulas `.aes` e chaves 0600 com `os.symlink`/tar | No Windows `chmod` não restringe ACL; staging, cápsulas, chaves e extração precisam de política privada + tratamento de symlink/reparse |
| Validação de paths/IDs | `pwm/paths.py` (`safe_component`, `resolve_under`) rejeita vazio, absoluto, `..`, `/`/`\` e escape por symlink; usado por profiles/personas/paths de quarentena | A regra é POSIX: no Windows faltam ADS (`nome:stream`), nomes reservados (`CON`, `NUL`), drive relativo (`C:foo`), caixa, trailing dot/space, UNC e junctions; a validação precisa ser capacidade de `paths` |
| Lock e manutenção | `pwm/oplock.py` e `pwm/maintenance.py` usam `fcntl.flock`; `RLock`, timeout, bypass de manutenção por thread (`maintenance.internal`) e marker/heartbeat são portáveis | `flock` não existe no Windows; metadados no mesmo arquivo/faixa do lock e o probe por segundo handle precisam de contrato próprio |
| Perfil em uso / encerrar PWA | `pwm/profiles_io.py`: `/proc/*/cmdline`, `flock` em `.parentlock`, `lsof`, `os.kill(SIGTERM/SIGKILL)` | No Windows são outros locks, outra enumeração de processos e outro encerramento |
| Runtime PWAsForFirefox | `pwm/firefoxpwa.py` (`shutil.which("firefoxpwa")`, fallback Flatpak), chamadas CLI em `runtime_sync`, `runtime_profiles`, `addons` e `catalog`; `addons._spawn_launch` usa `systemd-run`/`DISPLAY` | Localizar `firefoxpwa.exe`, validar versão e lançar na sessão do usuário é específico de SO |
| Launchers / integração desktop | `pwm/desktop.py` (rename `.desktop`/`.deskcrypt`, `chmod`, `update-desktop-database`, KDE/collision/`kbuildsycoca`); chamadas em `effective`, `sync`, `recovery`, `catalog`, CLI e rotas | O contrato de "visibilidade" é o mesmo; a implementação Windows é `.lnk` e o KDE é capacidade Linux opcional |
| Backups, quarentena e recuperação | Novos `pwm/quarantine.py`, `recovery_auto.py`, `recovery_state.py`, `adapter/routes/backups.py`, `ui/components/ConfigBackupsView.js`; cápsulas cifradas + chaves envoltas em `BACKUP_DIR/quarantine`, staging em `DATA_DIR`/`BACKUP_DIR`, swaps de restore, `profile_ops`, `external.assert_writable`, symlinks, tar e `os.chmod` | É funcionalidade de produto que precisa funcionar no Windows sem perder dados: caminhos, ACL, tar/symlink/junction, arquivo aberto, perfil em uso, troca de senha/rekey e API/CLI de restore |
| Ciclo de vida / serviço | `pwm/service.py` (`systemctl --user`, `loginctl`, `systemd-cat`), `scripts/install-service.sh`, `systemd/pwa-manager.service`, `adapter/main.py` (shutdown gracioso/lock de emergência, guards de manutenção) | O núcleo chama conceitos systemd; a CLI `pwm service` e o encerramento precisam de um contrato de ciclo de vida |
| Acesso local / onboarding | `adapter/main.py` (CORS; o bind real está no `ExecStart` do systemd), `adapter/routes/setup.py` (`bootstrap` emite sessão sem senha), `adapter/routes/auth.py` (cookie/JWT/chave), novas rotas de backups | A segurança do primeiro acesso e da API não pode ser assumida igual no Windows multi-usuário; a CLI é local (arquivos/DB), não HTTP |
| Async / threads / watcher | Rotas migradas para `asyncio.to_thread`/`run_in_executor` (SSE publica eventos no loop); watcher de config tenta de novo após falha e respeita `maintenance.mutation_blocked()`; `runtime_sync` marca `reconcile_pending`; `sync` serializa e substitui live config atomicamente | Provedores não podem bloquear o event loop; escritas em background concorrem com manutenção/locks; o shutdown/lifecycle precisa parar watcher/executors e o lock de saída no Windows |
| Logs / empacotamento | `logging_config.py` (rotação por rename com arquivo possivelmente aberto em dois processos); wheel só com `pwm`, `adapter`, `ui` | Manifestos precisam entrar no wheel; rotação/arquivo de log precisa caber no SO |

Consequências para o plano (revisadas após os dois refactors):

- **Ordem de import importa.** Hoje `config` importa `external` e cria
  constantes no import; `desktop.APPS_DIR`, `profiles_io.REAL_PROFILES_DIR`,
  binds `from pwm.config import ...`, `get_settings()` em
  `adapter/dependencies.py` e o `import fcntl` no topo de
  `oplock`/`maintenance`/`profiles_io` congelam ou quebram o import antes de
  qualquer seleção de estratégia. Testes isolam com monkeypatch de módulo.
  O desenho novo precisa de uma direção de dependência única, inicialização
  sem efeitos colaterais de caminho/Settings e um contexto de plataforma
  substituível em teste.
- **Backups/quarentena não são um módulo lateral.** Eles já usam os mesmos
  roots (`DATA_DIR`, `PROFILES_DIR`, `BACKUP_DIR`, `REAL_PROFILES_DIR`,
  `LIVE_CONFIG_PATH`), os mesmos locks e a mesma guarda de stores; entram
  como consumidores de `paths`, `private_fs`, `locks` e `processes` desde
  S1.3, e têm caminhos de restore que precisam ser testados no Windows em W3.
- **Async virou parte do ciclo de vida.** Escritas de config, watcher e
  `runtime_sync` agora rodam em threads/background e respeitam manutenção; o
  contrato não pode oferecer primitiva bloqueante sem thread-offload, e o
  shutdown Windows precisa parar watcher/executores antes do lock final.
- **Validação de path é plataforma.** `pwm.paths` é o ponto único para
  validar componentes/IDs; a semântica Windows (ADS, device names, drive,
  reparse) precisa entrar aí, não espalhada por `quarantine`, `profiles` ou
  `personas`.
- **Compatibilidade Linux é contrato.** Caminhos de desenvolvimento
  (`<repo>/data`, `<repo>/.env`) e de produção (XDG injetado pelo instalador),
  precedência de overrides `PWM_*`, `PWM_EXTERNAL_HOME`, fallback Flatpak e
  mensagens de erro atuais precisam ficar iguais.
- **Segurança não é detalhe de provedor.** A costura de acesso local existe
  na Etapa 1 para o Windows não herdar o onboarding/loopback atual por
  omissão; no Linux ela preserva o comportamento existente.

---

## 3. Decisão de arquitetura: contrato + manifesto, sem condicionais de SO

```text
pwm/ (domínio), adapter/, ui/
                 │  pedem capacidades (nunca perguntam o SO)
                 ▼
        pwm/platform/  ── manifesto selecionado (linux.toml | windows.toml)
        contracts + registry + paths
          │                         │
   pwm/platform/linux/*      pwm/platform/windows/*   (Etapa 2)
```

Regras da fronteira:

1. **Só `pwm/platform/` conhece SO.** `sys.platform`, `os.name`, variáveis
   de caminho, ACL, lock, processos, `.lnk`, systemd e bootstrap local vivem
   ali (ou em scripts de instalação, que não são importados pelo produto).
2. **O domínio não pergunta "é Windows?".** Ele chama `oplock.profile_ops(...)`
   (que por dentro usa `platform.require("locks")`) ou
   `platform.require("runtime").launch_site(...)`. Se a capacidade não serve
   na estratégia, recebe `CapabilityUnavailable` tipado — nunca cai em outra
   implementação.
3. **Dependência aponta para dentro.** `platform` pode usar stdlib e
   **Pydantic apenas para validar o schema do manifesto** (dependência já
   existente; sem FastAPI/Typer/domínio). Na Etapa 2 pode usar Win32 via
   provedor. Não importa `pwm.config`, `pwm.errors`/`i18n`, domínio, `adapter`
   nem UI. Erros próprios ficam em `pwm/platform/errors.py` com códigos
   estáveis; a borda (adapter/CLI) traduz para `ApiError`/erro localizado. A
   allowlist de imports de `pwm/platform/` é verificada pela guarda de S1.11.
4. **Estratégia é fixa por processo.** Um objeto imutável `Platform` é criado
   uma vez após validar o manifesto; caminhos são um snapshot. Testes criam
   contexto isolado e resetam o cache explicitamente, sem monkeypatch de
   constantes de módulo.
5. **Manifestos são dados empacotados e somente leitura.** Não são editáveis
   pelo usuário, não contêm código, segredo nem caminho absoluto. O schema é
   fechado (campo desconhecido falha). O usuário escolhe uma estratégia
   conhecida; não escolhe provider arbitrário.
6. **Sem plugin framework.** Nada de entry points, descoberta dinâmica ou
   DSL de condições. O conjunto de capacidades é fixo e tipado; o manifesto
   só declara layout, suporte, implementação e limite.

### 3.1 Seleção e modos

| Situação | Comportamento |
|---|---|
| `PWM_STRATEGY` ausente ou `auto` | `sys.platform == "linux"` → `linux`; `"win32"` → `windows`; outro → erro acionável |
| `PWM_STRATEGY=linux` em host Linux | Estratégia Linux normal |
| `PWM_STRATEGY` inválido | Falha antes de qualquer efeito colateral, listando os IDs aceitos |
| `PWM_STRATEGY` diverge do host | Execução normal falha; não há fallback nem escape de ambiente |
| `pwm platform describe --strategy windows` | Carrega, valida e imprime o manifesto/gaps em qualquer host, sem resolver Known Folders nem importar provedor |
| Estratégia com capacidade obrigatória `planned`/`unsupported`/sem provider | Seleção para execução falha; `describe` mostra o gap |
| Capacidade opcional indisponível | Estratégia pode rodar; chamada à capacidade falha com erro tipado; UI/CLI omitem ou explicam |

`PWM_STRATEGY` é lido de `os.environ` **antes** de `load_dotenv`/`Settings`
(assim como os demais controles de processo, não do `.env` com
`extra="forbid"`). A unit Linux e a futura tarefa Windows passam o valor
explícito; `auto` continua sendo o default de desenvolvimento.

**Ordem de bootstrap (normativa):** módulos não resolvem plataforma nem
paths no import. `pwm --help`, `pwm platform describe` e o carregador de
manifesto não instanciam `Platform`; comandos normais, adapter e provedores
resolvem a estratégia de forma lazy antes de abrir DB, lock ou criar
diretório. `PWM_STRATEGY`/variáveis de path no `.env` recebem erro acionável
(“controle de processo deve vir do ambiente/unit, não do .env”), nunca
`ValidationError` genérico; `describe` continua funcionando mesmo com
`PWM_STRATEGY` inválido no ambiente. Testes em subprocesso cobrem essa ordem
e a ausência de efeitos colaterais.

### 3.2 Modelo do manifesto (esboço normativo)

`pwm/platform/manifests/linux.toml` e `windows.toml`, validados por modelos
Pydantic fixos (Pydantic já é dependência). Campos ilustrativos; os nomes
finais são fechados em `S1.1` e não podem ganhar expressões arbitrárias:

```toml
schema = 1
strategy = "windows"
hosts = ["win32"]

# Roots simbólicos; quem resolve é o provedor de paths da estratégia.
[roots.local]
resolver = "known_folder"
folder = "LocalAppData"

[roots.roaming]
resolver = "known_folder"
folder = "RoamingAppData"

# Store lógico -> root + sufixo relativo + override explícito (se houver).
[stores.app_data]
root = "local"
suffix = "PWA Manager/data"
env = "PWM_DATA_DIR"

[stores.runtime_config]
root = "roaming"
suffix = "FirefoxPWA/config.json"
env = "PWM_FIREFOX_CONFIG"

[core]
requires = ["paths", "private_fs", "locks", "processes", "runtime", "launchers", "lifecycle", "local_access"]

[capabilities.paths]
support = "supported"          # supported | best_effort | unsupported
implementation = "planned"     # available | planned | unavailable
provider = "windows.paths"     # alias conhecido; não é import livre

[capabilities.launchers]
support = "best_effort"
implementation = "planned"
provider = "windows.shortcuts"
limits = ["start_menu_and_startup_shortcuts_only"]

[capabilities.desktop_kde]
support = "unsupported"
implementation = "unavailable"
```

Semântica:

- `support` é a promessa do produto; `implementation` é o estado real do
  código. `planned` permite declarar o alvo antes de existir e é recusado na
  seleção para execução.
- `core.requires` lista capacidades obrigatórias para rodar. Capacidade
  `best_effort` pode ser obrigatória (ex.: `launchers`), mas registra seus
  limites; capacidade `unsupported` não pode estar em `core.requires`.
- `provider` é um alias validado contra o registro fechado da estratégia.
  Uma capacidade `available` sem provider resolvível invalida o manifesto;
  `planned` pode citar um alias reservado no registro, mas não carrega código
  nem libera execução. Um alias fora do registro invalida o manifesto.
- Roots/stores seguem precedência declarada: override do store
  (`PWM_DATA_DIR`, etc.) > override de root (`PWM_EXTERNAL_HOME` no Linux,
  `FFPWA_USERDATA` quando aplicável) > default do manifesto. Um store pode
  derivar de um root ou de outro store (`base = "app_data"` + sufixo, para
  DB/perfis/backups/real-profiles), preservando overrides finos
  independentes. Os nomes de env são dados do manifesto, não `if`s no core.
  Overrides continuam vindo do ambiente do processo.
- O inventário fecha todos os stores lógicos, inclusive `runtime_dir` e
  `template_dir`; `PWM_TEMPLATE_DIR`, `PWM_APPS_DIR` e os demais overrides
  finos são declarados por store/root. `PWM_FIREFOX_CONFIG` apontando para
  arquivo inexistente continua sem fallback.
- Regras condicionais legadas do Linux entram como **conjunto fechado de
  candidatos/flags tipados**, sem linguagem de expressão: XDG honrado só sem
  raiz declarada, Flatpak só sem `PWM_EXTERNAL_HOME`, `XDG_CONFIG_HOME`
  deliberadamente ignorado em `live_config`, `PWM_HOST_STORES` como guarda.
  O que não couber no schema fica em código do provedor Linux e é declarado
  como tal; os golden tests de S1.0/S1.2 provam cada caso.
- O Linux declara os MESMOS defaults de hoje (inclusive `<repo>/data` e
  `<repo>/.env` quando rodando do checkout e o installer injetando XDG em
  produção), o fallback Flatpak e os overrides finos já existentes.

### 3.3 Capacidades do contrato

| Capacidade | Operações que o core consome | Consumidores principais | Linux (Etapa 1) | Windows (Etapa 2) |
|---|---|---|---|---|
| `paths` | roots/stores resolvidos, override, `assert_writable` lógico e validação de componente/containment (`safe_component`/`resolve_under`) | `config`, `external`, `pwm.paths`, `profiles_io`, `profiles`, `personas`, `quarantine`, `sync`, `recovery`, `vault`, `catalog`, `adapter` | Mesmos caminhos e regras atuais, inclusive validação POSIX atual | Known Folders + `%APPDATA%\FirefoxPWA` + validação Windows (ADS, device names, drive, reparse) |
| `private_fs` | garantir diretório/arquivo privado, escrita atômica com retry, remoção segura de árvore, staging/cópia de cápsulas e tratamento de symlink/reparse | dezenas de `chmod`, escritas `.tmp`+replace, journals, backups, logs, `quarantine` (staging, `.aes`, chaves, tar, `os.symlink`), live config atômico | `chmod`/symlink/tar atuais embrulhados | DACL protegida + retry de sharing violation + política de symlink/reparse |
| `locks` | lock exclusivo entre processos com timeout, probe e ciclo de vida do handle; metadados de manutenção não dependem da faixa bloqueada; `RLock`/bypass por thread continuam no core | `oplock.profile_ops`, `maintenance`, `quarantine.restore`, `sync`, `vault` | `flock` atual embrulhado | lock nativo (ex.: `LockFileEx`) com semântica de probe/metadados testada |
| `processes` | perfis em uso, PIDs do perfil, encerrar gracioso/forçado | `profiles_io`, `session`, `effective`, rotas `close/kill`, `addons`, CLI `kill` | `/proc` + `flock` + `lsof` + sinais atuais | detecção nativa + árvore de processos |
| `runtime` | localizar CLI/versão, rodar comandos de perfil/site, lançar PWA/add-on (config vem do store `runtime_config` de `paths`) | `firefoxpwa`, `runtime_sync`, `runtime_profiles`, `addons`, `catalog` | `firefoxpwa` + fallback Flatpak do path/modelo atuais | `firefoxpwa.exe` + versão mínima |
| `launchers` | estado de visibilidade, ocultar/restaurar, drift, reaplicar, diagnóstico do SO | `desktop`, `effective`, `sync`, `recovery`, rotas, CLI `desktop` | `.desktop`/`.deskcrypt` atuais | `.lnk` Menu Iniciar/Inicialização (melhor esforço) |
| `desktop_kde` | diagnóstico/correção de agrupamento KDE | CLI `desktop doctor/fix-kde`, `desktop.py` | Implementação atual | `unsupported` (não aparece como ação) |
| `lifecycle` | habilitar/status do serviço, deadline de shutdown gracioso, pista/log de evento e resultado no serviço; o adapter para watcher/executores e aplica o lock final dentro desse deadline | `service.py`, CLI `service`, `adapter/main`, watcher de config | systemd/`systemctl`/`loginctl`/`systemd-cat` atuais embrulhados | Tarefa no logon + fallback Inicialização (W5) |
| `local_access` | política/valores do adapter (origens, cookie/transporte, grants de bootstrap/reset) e base URL pública da instância para XPI; o bind/start do servidor é do entrypoint (systemd hoje; W2/W5 no Windows), não do contrato | `adapter/main`, rotas `auth/setup`, `ui/lib/api.js`, rota de XPI em `addons` | HTTP loopback + bootstrap atuais preservados (legado explícito) | contrato transport-neutral; HTTPS por usuário + grant por instância ou WebView2 + pipe com SID |

A CLI `pwm` **não é cliente HTTP**: ela abre os mesmos arquivos/DB localmente.
Seu limite de confiança no Windows é ACL + lock + owner/SID do processo, não
um canal de rede; por isso `local_access` não cria transporte para a CLI.
Na Etapa 1, `local_access` só tem o provedor Linux com o comportamento atual e
valores de entrada do entrypoint; server lifecycle/grants reais do Windows
são W2.

Abrir o navegador/UI e metadados de instalação não entram na Etapa 1: não
há chamador Python atual (quem hoje abre a UI é o instalador/usuário). Isso
fica em W5, no launcher/instalador Windows.

`pwm.paths` deixa de ser uma regra POSIX solta: validação de componente,
containment e rejeição de escapes viram operação do provedor `paths`; os
módulos (incluindo `quarantine`, `profiles`, `personas` e recovery) chamam o
contrato. `quarantine`, recovery/backups e o watcher entram como
consumidores normais dessas capacidades, não como exceções.

`addons._spawn_launch` deixa de conhecer `systemd-run`/`DISPLAY`: vira
`runtime.launch_addon_dialog(...)` ou operação equivalente do provedor de
runtime, mantendo o comportamento Linux atual dentro do provedor. O offload
para threads (`asyncio.to_thread`/`run_in_executor`) e a serialização de
escritas em background continuam no adapter/domínio; provedores precisam ser
seguros para chamadas concorrentes dentro do contrato de locks.

### 3.4 Alternativas rejeitadas

| Alternativa | Por que não |
|---|---|
| `if sys.platform == "win32"` nos módulos atuais | Espalha decisões, mantém imports Linux no topo e não produz escopo declarativo nem testável sem Windows |
| Fork `pwa-manager-windows` | Duplica segurança, correções e UI; diverge o schema do DB |
| Contexto de plataforma passado por parâmetro em toda função | Refatoração invasiva em ~20 módulos e centenas de testes sem ganho sobre um contexto de processo imutável |
| Framework de plugins/entry points | Superfície de supply chain e complexidade sem necessidade; só existem duas estratégias empacotadas |
| Adotar `platformdirs`/`psutil` e considerar resolvido | Ajuda em paths/processos, mas não resolve lock, ACL, launchers, lifecycle, runtime e acesso local; dependência nova não substitui o contrato |
| Implementar Windows já na Etapa 1 | Mistura refatoração comportamental com código que não pode ser validado no Linux; a Etapa 2 tem portões próprios |

---

## 4. Escopo declarativo do Windows

Esta é a fonte para `windows.toml`. Na Etapa 1 tudo que exige código Windows
fica `implementation = "planned"` (ou `unavailable` para não suportado); na
Etapa 2 cada slice vira `available` somente com teste Windows correspondente.

| Item | Alvo Windows 10 22H2 / Windows 11 x64 | Nível | Limite / observação |
|---|---|---|---|
| Instalação | Por usuário, sem admin, Python empacotado | Obrigatório | Sem `Program Files` obrigatório; sem MSIX na primeira versão |
| Dados do manager | `%LOCALAPPDATA%\PWA Manager\` via Known Folder; nunca Roaming | Obrigatório | DB, perfis, `.aes`, cofre, logs, backups, cápsulas/chaves de quarentena e staging |
| Runtime externo | `%APPDATA%\FirefoxPWA\` (respeitando `FFPWA_USERDATA` se declarado) e `firefoxpwa.exe` instalado; versão mínima validada | Obrigatório | Não recria o runtime nem instala a extensão; PortableApps fica fora até ser testado |
| Validação de paths/IDs | `safe_component`/`resolve_under` rejeitam vazio, absoluto, separadores, `..`, ADS (`nome:stream`), device names (`CON`, `NUL`), drive relativo, trailing dot/space, UNC e escape por symlink/junction/reparse | Obrigatório | Regra única em `pwm.paths`/provedor `paths`; consumidores como profiles, personas, quarantine e restore não reimplementam |
| Arquivos privados | DACL protegida, sem herança, dono = usuário atual; temporários/logs/backups iguais; o mesmo vale para stores do runtime (`%APPDATA%\FirefoxPWA\profiles`, config/policies), cápsulas `.aes`, chaves de quarentena, staging e overrides | Obrigatório | `%LOCALAPPDATA%` sozinho não basta; override fora de Known Folder privado, ACL de outro usuário ou reparse point é recusado; revalidar após extração/restore/rename; symlink/junction em cápsula só se seguro, senão rejeitar |
| Lock entre processos | Lock nativo de arquivo por store, com timeout; instância única por usuário; metadados de manutenção separados da faixa bloqueada; probe por segundo handle definido | Obrigatório | Substitui `flock`; não pode ser no-op; precisa preservar bypass de manutenção por thread e concorrência com watcher/workers |
| Backups / quarentena / recuperação | Cápsulas cifradas + chaves envoltas sob `backups/quarantine`, snapshots `backups/catalog-forget`, `addon-policy.json`, staging privado, restore transacional com pré-quarentena, rekey/rewrap, auto-resolução e API/CLI de backups funcionando no Windows | Obrigatório | Mesmos locks, detecção de perfil em uso, checagens de path/ACL e recuperação de falha parcial; sem perda de dados em arquivos abertos/antivírus. Cápsulas já são cifradas; `catalog-forget`/config são cópias de metadados e ficam sob ACL/retenção (decisão explícita sobre selo em S1.4/W3) |
| Perfil em uso / fechar PWA | Detecção nativa de arquivos/processos do perfil; fechar graciosamente e depois forçar só quando pedido | Obrigatório | Perfil ocupado continua virando Pendência; nunca cifrar perfil aberto |
| Runtime CLI / config | `firefoxpwa.exe` para criar/atualizar perfil e site, re-registrar integração e lançar; leitura/escrita de `config.json` preserva campos desconhecidos | Obrigatório | Testes contra versões reais; sem escrever `.lnk`/registro à mão quando o CLI puder fazer |
| Lançar add-on / diálogo | Pelo runtime na sessão do usuário | Obrigatório | Sem `systemd-run`/`DISPLAY`; consta no provedor `runtime` |
| Atalhos / visibilidade | Ocultar/restaurar `.lnk` do Menu Iniciar e da pasta Inicialização; detectar recriação e reaplicar | Melhor esforço | Atalhos fixados, cópias do usuário e registro (Aplicativos instalados, protocolos) permanecem; “Atualizar web apps” pode recriar e o drift corrige |
| KDE / desktop Linux | Fora do Windows | Não suportado | `desktop_kde` e comandos correspondentes retornam capacidade indisponível |
| Ciclo de vida / autostart | Tarefa Agendada no logon, escopo no SID, `InteractiveToken`, privilégio limitado; fallback atalho em Inicialização | Obrigatório | Sem Windows Service/SCM, `SYSTEM`, credencial salva ou elevação; política corporativa pode exigir fallback |
| Logout / lock | Apenas logout explícito do PWA Manager é contratual | Obrigatório no que existe hoje | Shutdown gracioso continua tentando o lock de emergência; logoff/desligamento do SO, `Win+L` e suspensão não têm garantia |
| Encerramento gracioso / background | Parar watcher/executores/tarefas de sync e aplicar lock de saída dentro do deadline do provedor | Obrigatório | Escritas de config/backups em background concorrem com manutenção; seguir o mecanismo de `maintenance.mutation_blocked` e `profile_ops` já existente |
| Acesso local / onboarding | Servidor autenticado antes de receber senha/chave; porta efêmera já vinculada; `Host`/`Origin`; sem CORS de dev; onboarding/reset e rotas pré-sessão só com grant de uso único/TTL por instância ou identidade de peer (SID) conforme o transporte; rota de XPI com o mesmo cuidado | Obrigatório | Decisão de mecanismo em `W0`: (A) HTTPS com certificado por usuário + grants de launch ou (B) WebView2 + named pipe com DACL/SID. No caso A, outro usuário local ainda alcança o login por TCP; o risco de força bruta/DoS do throttle global precisa ser aceito e documentado. Default proposto: A com grants; B se o aceite desse risco não for aceitável |
| Recusa de elevação / SID | Todos os entry points (adapter, CLI, comandos de serviço, instalador, tarefa e launcher) recusam `SYSTEM`, outro SID e token elevado; store existente com owner divergente falha fechado | Obrigatório | Instalador por usuário aborta ou de-eleva; não cria dados sob admin; guarda compartilhada, não só no boot |
| Pacote / operação | Runner autocontido, instalador por usuário, atalhos do PWA Manager, CLI `pwm`, health check, atualização e desinstalação preservando dados | Obrigatório | Código assinado; escolha MSI/EXE e empacotamento Python/SQLCipher fechada em `W0` |
| Fora do escopo inicial | Windows SCM, ARM64, instalação all-users, MSIX, importação automática de dados Linux→Windows, garantia em logoff do SO | Não suportado | Documentar em runtime/operations; pode virar plano próprio |

O manifesto Windows também declara os stores lógicos usados pelo core
(`app_data`, `env_file`, `runtime_config`, `runtime_dir`, `real_profiles`,
`template_dir`, `launchers`, `live_config`, `logs`, `backups`) e seus
overrides, inclusive `PWM_TEMPLATE_DIR` e `PWM_APPS_DIR`. Quarentena/backups
e staging usam esses mesmos roots (não há root novo para o refactor). Nenhuma
tabela de caminho fica duplicada no Python.

---

## 5. Etapa 1 — slices de execução

Branch de integração sugerida: `feat/windows-platform`, criada de `main`
atual (`0550b99`), que já contém os PRs #21 e #22. Cada slice sai dela em
branch/worktree próprio, faz commits convencionais e só entra depois de
revisão + gates. `S1.0` é pré-requisito de tudo; depois disso, só slices com
arquivos disjuntos rodam em paralelo.

| ID | Slice | Depende | Pronto quando |
|---|---|---|---|
| `S1.0` | Baseline, ADR e escopo | — | Comportamento Linux atual caracterizado; ADR do contrato/manifesto aprovada |
| `S1.1` | Kernel de plataforma | `S1.0` | Manifestos validam, estratégia seleciona, `pwm platform describe` funciona, erros tipados existem |
| `S1.2` | Paths: resolução e manifestos (entrega atômica com `S1.3`) | `S1.1` | Snapshot resolvido e defaults Linux idênticos; shims de compatibilidade só vivem até `S1.3` entrar |
| `S1.3` | Consumidores de paths | `S1.2` | Nenhum módulo lê as constantes antigas de `config`/`external`; usos de SO restantes ficam atribuídos a `S1.6`–`S1.9` (proibição global só em `S1.11`) |
| `S1.4` | `private_fs` (política privada) + logging/temp | `S1.3` | `os.chmod` de segurança e escrita sensível/temp/log só no provedor Linux; `logging_config` e `crypto-test` migrados |
| `S1.5` | `locks` + identidade de boot | `S1.3` | `fcntl` só existe no provedor Linux; `oplock`/`maintenance` preservam semântica, incluindo metadados e probe |
| `S1.6` | `processes` | `S1.3` | `/proc`, `lsof`, sinais e `flock` de `.parentlock` saem do core para o provedor Linux |
| `S1.7` | `runtime` | `S1.2`, `S1.3`, `S1.5` | Só o provedor Linux chama `firefoxpwa`; env do filho e launch de add-on usam o contrato |
| `S1.8` | `launchers` + KDE opcional | `S1.3`, `S1.7` | `.desktop`/KDE só no provedor Linux, inclusive `catalog.py`; CLI/rotas gateiam `desktop_kde` |
| `S1.9` | `lifecycle` + background/shutdown | `S1.3`, `S1.4`, `S1.5`, `S1.6`, `S1.7` | `service`/shutdown/watcher/log de serviço passam pelo contrato; Linux igual; sem abrir UI nem metadados de instalação |
| `S1.10` | `local_access` | `S1.3`, `S1.4`, `S1.9` | Adapter/rotas pré-sessão usam o contrato fail-closed; Linux preserva HTTP/bootstrap atuais; sem bind novo |
| `S1.11` | Fechamento: manifesto Windows, guardas, wheel, docs | `S1.3`–`S1.10` | Escopo Windows completo, `describe --strategy windows` correto, guardas estáticas/AST e docs verdes |

Ondas de execução (paralelismo só onde os arquivos forem realmente disjuntos;
na dúvida, sequencial):

1. `S1.0` → `S1.1`.
2. `S1.2` + `S1.3` como **uma entrega atômica** (shims permitidos só entre os
   dois; nenhum release intermediário).
3. Base: `S1.4`, `S1.5`, `S1.6` (compartilham fixtures de teste; coordenar
   `conftest`/testes ou rodar em série).
4. `S1.7` → `S1.8` e `S1.9` → `S1.10`. `S1.8` (launchers) pode rodar em
   paralelo com `S1.9`/`S1.10` somente se `cli.py`/rotas não tiverem edição
   concorrente; `S1.10` vem depois de `S1.9` para não reeditar o mesmo
   adapter.
5. `S1.11`.

### S1.0 — Baseline, ADR e escopo

- Caracterizar, primeiro com testes de caracterização, a resolução de paths e
  precedências atuais: default de checkout, produção com env XDG,
  `PWM_DATA_DIR`/`PWM_PROFILES_DIR`/`PWM_DB_PATH`/`PWM_ENV_FILE`/
  `PWM_VAULT_PATH`/`PWM_SENTINEL_PATH`/`PWM_REAL_ARCHIVE_DIR`,
  `PWM_EXTERNAL_HOME`, overrides finos (`PWM_REAL_PROFILES_DIR`,
  `PWM_FIREFOX_CONFIG`, `PWM_APPS_DIR`, `PWM_LIVE_CONFIG`,
  `PWM_TEMPLATE_DIR`), candidatos de `template_dir` por mtime, `runtime_dir`,
  fallback Flatpak, `PWM_HOST_STORES`, `PWM_SKIP_DEP_FIREFOXPWA` e ausência
  de config.
- Congelar as invariantes observáveis do Linux antes de mexer: exit codes de
  `deps-check`, mensagens de bloqueio de host store, lock/timeout de
  `profile_ops`, saída de `platform`/`service` existente, layout criado por
  `pwm init` e escrita atômica.
- Fotografar a suíte atual (base `0550b99`: **69 módulos, 1034 testes
  coletados**, 29 módulos/217 testes async, 45 dos 69 importam
  `tests/db_helpers.py`) e seu acoplamento: `tests/conftest.py` patcheia 21
  constantes de módulo + env, há **187 `setattr` em 33 arquivos de teste**,
  `db_helpers.py` importa `fcntl` no topo e novos testes mudam
  `PWM_EXTERNAL_HOME`/`PWM_HOST_STORES`/`PWM_FIREFOX_CONFIG` depois do
  `app_env`. Criar um workflow Linux mínimo (pytest/ruff/mypy/node) porque
  hoje só existe o workflow da landing; sem isso os gates continuam só
  locais.
- Inventariar cada seam de teste e atribuir a um slice (mapa detalhado por
  módulo fica no brief de execução): `conftest`/`db_helpers`/45 módulos +
  subprocessos chaos + `test_catalog_forget`/`test_recovery_auto`/
  `test_quarantine` (S1.3); `desktop.run`/`APPS_DIR`/testes de `.desktop`
  (S1.8); `profiles_io.os.kill`/`_scan_running_profiles`/`InUse` (S1.6);
  `service.shutil.which`/`ensure(run=...)`/`log_to_journal` e
  `test_service_command_never_escalates` (S1.9); `oplock`/`maintenance`/
  `test_recovery_locking`/`test_vault_v4`/`test_cli_v4` (S1.5);
  `test_backups_api`/`test_quarantine`/`test_install_mode`/`test_vault_v4`
  nos slices de locks/FS/lifecycle; `test_event_loop_io` no lifecycle.
  Fixtures que mudam env depois do `app_env` passam a resetar o contexto de
  plataforma explicitamente; subprocessos não importam mais constantes de
  `pwm.config`.
- ADR em `docs/reference/` ou no próprio doc de plano: schema do manifesto,
  IDs de capacidade, semântica `support`/`implementation`, regras de seleção
  e a fronteira permitida para código de SO.
- Nenhuma mudança de produto. Verificação: nova suíte de caracterização
  verde contra o código atual.

### S1.1 — Kernel de plataforma

- Criar `pwm/platform/`: `contracts.py` (Protocols/dataclasses),
  `errors.py` (erros tipados, sem importar `pwm.errors`/`i18n`),
  `manifest.py` (schema fechado + loader `tomllib`), `registry.py`
  (seleção/`auto`/checagem de host, allowlist de providers, instanciação
  lazy), `paths.py` (tipos de root/store) e `manifests/linux.toml` +
  `windows.toml` iniciais.
- `Platform` imutável com acesso por capacidade; cache de processo e API de
  reset/contexto para testes; nenhum import de `pwm.config`/`adapter`.
  Resolução é lazy: importar `pwm.cli`/`adapter.main` não instancia
  `Platform`, não lê paths e não cria diretório; `describe` instancia só o
  carregador de manifesto. Fornecer construtor/contexto **de teste** com
  providers injetados (fora do caminho de produção); a seleção por ambiente
  continua fechada e é testada contra qualquer escape.
- `CapabilityUnavailable` e erro de seleção com códigos estáveis; a borda
  ganha handler: capacidade indisponível → HTTP `501` com envelope
  `{"detail":{"code":"platform.capability_unavailable",...}}` (sem alterar
  códigos existentes no Linux) e CLI exit `1` com mensagem localizada; erro
  de seleção no boot/CLI é falha fechada com mensagem acionável. Testes de
  contrato para ambos.
- `pwm platform describe [--strategy linux|windows] [--json]` somente
  leitura; mostra estratégia, host, roots simbólicos, stores, capacidades,
  suporte, implementação, providers, limites e gaps. **Não** alterar
  `pwm deps-check` neste slice: a saída atual depende de paths (S1.2) e do
  runtime (S1.7) e continua preservada até esses slices migrarem, com
  validação final em S1.11.
- Testes: schema inválido/campo desconhecido, `auto` por `sys.platform`,
  valor inválido, host divergente, `planned` bloqueando execução, `describe`
  funcionando para Windows em host Linux (inclusive com `PWM_STRATEGY`
  inválido no ambiente), `--help` sem instanciar plataforma, ausência de
  efeitos colaterais ao falhar e `PWM_STRATEGY`/path no `.env` rejeitados com
  erro específico.

### S1.2 — Paths: resolução declarativa

- Implementar o resolvedor genérico: roots do manifesto, expansão pelo
  provedor da estratégia, stores com precedência e validação de path
  (incluindo `assert_writable` lógico baseado em store/root resolvido).
- `pwm.paths` (`safe_component`/`resolve_under`) deixa de ser utilidade de
  domínio e vira fachada sobre operações do provedor `paths`:
  `validate_component`, `resolve_under`/`is_within` e normalização canônica.
  No Linux preserva exatamente a regra atual (vazio, `..`, `/`, `\`,
  absoluto, escape por symlink); no Windows (W1) acrescenta ADS, device
  names, drive relativo, trailing dot/space, caixa, UNC, long paths e
  reparse/junction. Migrar todos os callers (`session`, `profiles_io`,
  `profiles`, `personas`, `sync`, `addons`, `quarantine._ensure_under`,
  `quarantine._apply_metadata` para ids restaurados, `vault.safe_extractall`,
  rotas `actions`/`recovery`) para essa operação, sem regra duplicada.
- Store lógico é a identidade de todo artefato, não caminho absoluto:
  `quarantine_index`/manifestos devem resolver `store + relativo` para
  `quarantine`, `real_archive`, `catalog-forget`, `policy-backups`,
  `addon-policy`, `restore staging`, `profiles`, `backups`, `vault` e
  `sentinel`; caminho absoluto/escape vindo do DB ou de cápsula é rejeitado.
  Criar/apagar/expurgar cápsula e backups de policy também passa pela
  autorização lógica de store, não só o restore.
- `config` deixa de criar `DATA_DIR` etc. no import: funções/estrutura
  `resolved_paths` obtidas do contexto de plataforma. `external.py` deixa de
  ser a raiz oculta de XDG/flatpak; vira fachada fina ou é absorvido por
  `paths`/`private_fs`, sem guardar regra de SO.
- `linux.toml` reproduz exatamente os defaults e candidatos atuais,
  incluindo Flatpak só sem root declarado e o comportamento de
  `PWM_FIREFOX_CONFIG` apontando para arquivo ausente.
- `platform/linux/paths.py` só encapsula resolução de roots Linux
  (`HOME`, XDG, app root).
- Paths são um snapshot por processo capturado do ambiente **antes** de
  `load_dotenv`; `.env` só carrega `Settings` e não altera nenhum store.
  Shims temporários para consumidores não migrados só existem até S1.3
  entrar (S1.2+S1.3 = uma entrega atômica; não liberar S1.2 sozinho).
- Testes de caracterização de S1.0 passam sem alterar expectativas; um teste
  de hermeticidade prova que nenhum default escapa para `$HOME` quando
  overrides/sandbox estão ativos.

### S1.3 — Consumidores de paths

- Migrar os módulos que hoje leem constantes no import ou chamam
  `external.*` diretamente: `profiles_io`, `firefoxpwa`, `desktop`, `sync`,
  `recovery`, `session`, `effective`, `catalog`, `merge`, `scripts`,
  `addons`, `policy`, `vault`, `db`, `meta`, `profiles`, `personas`,
  `runtime_profiles`, `pwm.paths`, `quarantine`, `recovery_auto`,
  `recovery_state`, `logging_config`, CLI, novas rotas/módulos
  (`adapter/routes/backups.py`, recovery/quarantine/backups) e demais rotas
  do adapter.
- Consolidar a fixture de isolamento (`tests/conftest.py`, hoje com 21
  patches de módulo, e `tests/db_helpers.py`, que importa `fcntl`) num único
  contexto de plataforma/paths por teste. A migração é slice a slice: os
  testes de caracterização devem falhar se um patch antigo for ignorado ou
  se o teste tocar o host real. Mudar `PWM_EXTERNAL_HOME`/`PWM_HOST_STORES`
  depois de criar o contexto exige reset explícito; subprocessos (chaos) não
  importam mais constantes de `pwm.config`.
- Eliminar binds `from pwm.config import LIVE_CONFIG_PATH` e afins; acesso
  sempre pelo contexto atual. `get_settings()` deixa de ser chamado no import
  de `adapter/dependencies.py` e `pwm/cli.py` não congela `ENV_FILE`; a
  leitura de `.env` continua após a seleção da estratégia e nunca influencia
  paths. Testes passam a usar fixture de plataforma isolada em vez de
  `monkeypatch.setattr(modulo, "CONSTANTE", ...)`.
- `recovery_auto` também é consumidor de `paths`/`private_fs`/`locks`: validar
  `entity_id` com o contrato, remover diretório (ex.: `pending_decrypt`) sob
  `profile_ops` e passar staging/restore por `private_fs`, em vez de
  `shutil.rmtree` solto. O comportamento Linux bem-sucedido continua igual;
  falha vira `auto_failure`/pendência como já ocorre.
- Eliminar a inconsistência atual em que `config.LIVE_CONFIG_PATH` é
  calculado antes de `load_dotenv`, enquanto chamadas posteriores a
  `external.*` leem o ambiente já carregado: após S1.2/S1.3, todo caminho é
  resolvido do mesmo snapshot.
- Pronto quando: nenhum módulo de produção lê as constantes antigas de
  `config`/`external` nem cria paths no import; o layout e o conteúdo dos
  diretórios Linux são iguais. Usos de SO que ainda restam em
  `firefoxpwa`/`desktop`/`runtime_profiles`/`addons` são dívida explicitamente
  atribuída a S1.6–S1.9; a proibição global e o teste de import sem módulos
  POSIX ficam para S1.11, depois que todos os slices tiverem entrado.

### S1.4 — `private_fs` (permissões + escrita atômica)

- Contrato ampliado para além de `chmod`+replace: `make_private_dir`/
  `make_private_temp` (privacidade já na criação, antes do primeiro byte),
  `atomic_write`/`atomic_replace` com temp único, `fsync` conforme política e
  retry de sharing violation, `safe_move` (atômico no mesmo volume;
  cross-volume explícito como copy+verify+delete), `safe_rmtree`/`unlink`,
  `safe_copy_tree`, `safe_extract_archive` (rejeita escape/symlink/reparse
  conforme política), `restore_swap` com journal/idempotência para trocar
  alvo/staged/backup, `verify_private_tree` (owner/DACL/reparse após
  extração/restore/rename) e limpeza no start de órfãos `.tmp-capsule-*`,
  `.q-restore-*`, `.unlock-*`, `.restore-*`, `.rewrap*`. Erros novos têm
  mapeamento estável na borda (409/423/403, nunca 500). O
  `/tmp/pwm-test.aes` do CLI `crypto_test` e temporários do setup passam a
  usar o helper, sem literal `/tmp` no core.
- Implementação Linux move `chmod 0600/0700`, symlink/cópia de árvore e o
  padrão `.tmp` → `replace`/swap para o provedor; não altera modos, conteúdo
  ou mensagens. Em `quarantine.restore_capsule`, o swap staged↔target e o
  rollback passam a ser operações do contrato, com teste de queda entre
  fases e recuperação no start.
- Manifesto de cápsula ganha identidade de estratégia/dialeto de caminho
  (`strategy = linux|windows`; manifesto antigo sem campo é legado Linux).
  Restauração cross-strategy é recusada por padrão, salvo migração explícita
  futura; todos os paths relativos e ids de metadados são validados pelo
  provedor antes de qualquer swap/INSERT. `create_capsule` escreve em store
  autorizado (`assert_writable` também na criação/expurgo), nunca em caminho
  absoluto arbitrário.
- Inventário de callers de `private_fs` inclui `crypto` (decrypt/encrypt
  criam o destino privado antes de escrever), `meta`, `policy` (incl.
  `_backup_policy` e `policies.json` do runtime), `merge._atomic_copy`,
  `catalog`, `vault` (rewrap/restore pre-switch), `session` (tar/journal/
  `.unlock-*`/restore), `maintenance._write_json`/marker, `quarantine`,
  `sync` (moves/renames/rmtree), `addons`, `logging_config`, CLI
  `pwm backup restore --out`. `os.chmod` e `os.symlink` de dados só podem
  existir em `pwm/platform/linux/` (ou helper do provedor); `tempfile`
  privado, `os.replace` com retry e extração segura de tar passam pelo
  helper.
- Dono também de `logging_config`: o log resolve pelo store `logs`, é criado
  com a política privada e a rotação Linux é preservada. A rotação que não
  quebre com dois processos/arquivo aberto no Windows fica para W1; aqui só
  se encapsula a criação/rotação Linux atual sem mudar o formato.
- Dono do I/O privado de `quarantine`/backups e recuperação: staging e
  cápsulas/chaves sob `backups/quarantine` (0700/0600), swaps/restore com
  escrita atômica, `os.symlink`/cópia de árvore com symlink e extração de
  tar passam pelo contrato ou por helper de arquivo do provedor. O Linux
  preserva o comportamento atual de symlinks (inclusive quebrados) e
  permissões; a política Windows de reparse/symlink fica para W1/W3.
- Dono das escritas restantes que ainda não seguem o padrão (ex.:
  `profiles._edit_at` para `user.js` — escrita direta sem chmod/atômico —
  e `prefs.js` de add-ons); `policy._save_managed` já foi corrigido no PR
  #22 para `_atomic_write_text`, mas passa a usar o helper comum.
- Fechar a política dos novos artefatos dos PRs #21/#22: `backups/quarantine`
  (cápsulas `.tar.aes`, sidecars `.key`, `.rewrap*`), `backups/catalog-forget`,
  `addon-policy.json` e staging `.q-restore-*` usam `private_fs`/ACL; definir
  explicitamente se `catalog-forget`/config viva entram no selo de metadados
  (hoje `meta.py` não os sela) ou se ficam só sob ACL/retenção. Em
  `quarantine`, ordem de publicação cápsula→chave→índice, `fsync`/durabilidade
  e recuperação de órfãos entram no contrato (Linux preserva formato).
- Testes: nenhum arquivo temporário sobra em falha; conteúdo/permissões
  Linux iguais; contrato exercitado com fake Windows que simula falha de
  sharing violation; cápsula maliciosa (ADS/device/`..`/symlink/reparse/id
  inválido/cross-strategy) é rejeitada antes de swap/INSERT; queda entre
  fases de restore/rewrap é recuperada no start; erros de handle ocupado
  saem como 409/423 e nunca 500. ACL real do Windows fica para `W1`.

### S1.5 — `locks`

- Contrato de lock interprocessos definido no ADR/S1.0 e fechado aqui:
  região/arquivo dedicado ao lock, aquisição com timeout, probe por outro
  handle, lifetime do handle, liberação em erro/processo morto e semântica
  de metadados. `RLock`, profundidade, watchdog, `_caller_name` e timeout de
  `oplock` continuam no core.
- Em `maintenance`, metadados do lock **não podem depender de escrita na
  mesma faixa bloqueada** (`LockFileEx` pode bloquear leitura/escrita): ou o
  lock usa arquivo/região dedicada e os metadados ficam no state file já
  existente, ou o provedor oferece operação explícita para isso. A decisão
  precisa preservar o que `read_lock`/`lock_is_held`/heartbeat expõem hoje e
  ser coberta por testes multi-processo.
- Mover `fcntl` para `pwm/platform/linux/locks.py`, preservando semântica de
  poll, timeout, reentrância e lock compartilhado entre threads/processos.
  A identidade de boot usada pelo marker de manutenção (`/proc/sys/kernel/
  random/boot_id` no Linux) também vem do provedor; no Windows será a
  identidade de boot/sessão adequada (`W1`).
- O bypass `maintenance.internal()` continua com escopo por thread e precisa
  funcionar com `asyncio.to_thread`/`run_in_executor`: a aquisição pode
  ocorrer numa worker, o heartbeat em thread própria e a liberação em outra,
  sem vazar o bypass para o event loop. `adapter/main.maintenance_guard`
  deixa de chamar `guard_mutation()` síncrono no loop: usar API async ou
  `await asyncio.to_thread(...)`, com revalidação no ponto de mutação para
  fechar a janela de início de manutenção. Marker/heartbeat e JSON de
  manutenção passam por `private_fs`, e `read_lock`/`lock_is_held`/release
  continuam observáveis. O watcher e `runtime_sync` em background consultam
  `mutation_blocked()` e não escrevem durante manutenção. Cobrir com
  `test_recovery_locking`, `test_install_mode` (watcher), `test_vault_v4` e
  cenário de event loop livre durante probe/retry.
- Testes de concorrência atuais (`test_oplock`, manutenção, CLI concorrente)
  continuam verdes; testes novos cobrem probe por segundo handle, liberação
  após exceção, timeout e metadata separado; fake Windows prova que
  `OpLockTimeout` e liberação em erro não dependem de `flock`.

### S1.6 — `processes`

- Mover de `profiles_io` para `pwm/platform/linux/processes.py`: scan de
  `/proc`, cache de 2 s, `flock` de `.parentlock`, `lsof` opt-in, PIDs e
  `terminate_profile` (SIGTERM → espera → SIGKILL).
- Core mantém `profile_path`, conjunto sensível, empacotamento e a regra
  “ocupado vira pendência”; chama `platform.require("processes")`.
- Consumidores incluem os novos fluxos: `quarantine.restore_capsule`
  (bloqueia restore de `real_profile` em uso), `session.quarantine_profile_
  sensitive`, `recovery_auto`, `sync` e `catalog.forget_profile_sites`.
  Cadeias aninhadas (`unlock_profile` → quarentena, `resolve_*` → forget/
  publish) continuam sob `profile_ops` no mesmo thread; testar reentrância,
  timeout e lock entre processos com backend fake Windows.
- Preservar assinaturas públicas usadas por `session/effective/addons/rotas/
  CLI` como fachadas finas, ou migrar os chamadores no mesmo slice.
- Testes Linux atuais + fake Windows que devolve perfis ocupados/PIDs e prova
  que nenhum caminho do core usa `/proc`, `signal` ou `lsof`; reprisar
  `test_backups_api` (409 quando perfil ocupado), `test_quarantine` e
  `test_recovery_auto` com o provider fake.

### S1.7 — `runtime` (PWAsForFirefox)

- Contrato de runtime: leitura estável do catálogo (`read_catalog_snapshot`,
  com retry para sharing violation e erro tipado de config ocupada/inválida/
  versão), comandos de perfil/site usados hoje (`profile create`,
  `site install/update/...`, reinstall), `launch_site()`,
  `launch_addon_dialog()`, fingerprint estável do config para o watcher
  (`mtime_ns`+tamanho ou hash, não `stat` float solto no domínio), versão e
  overrides de ambiente do processo filho. Erros tipados para runtime
  ausente/incompatível/ocupado/operação falha. A localização do `config.json`
  vem do store `runtime_config` do provedor de paths (inclusive Flatpak só no
  default Linux), sem segunda regra de descoberta.
- Mover `shutil.which("firefoxpwa")`, o env do filho (`XDG_DATA_HOME` no
  Linux; `FFPWA_USERDATA` no Windows), parsing de saída e
  `systemd-run`/`DISPLAY` para `pwm/platform/linux/runtime.py`. O domínio
  continua responsável por regras (qual perfil/site, validação, rollback de
  add-on, persistência).
- `addons`, `runtime_sync`, `runtime_profiles`, `catalog`, `firefoxpwa`,
  `adapter/routes/system.py` (watcher/sync de config), `adapter/routes/sites.py`
  e CLI passam a usar o contrato; nenhum `subprocess` de `firefoxpwa` nem
  `stat`/`read_text` direto do config do runtime fora do provedor.
- `sync_runtime_sites`/reconcile: sites, vínculos de persona, eventos e
  `reconcile_pending` precisam ficar consistentes na mesma transação/lock;
  falha de `publish_config`/store não pode ser engolida como sucesso
  log-only. O domínio mantém a regra e propaga erro tipado; o provedor só
  executa comando/leitura e devolve resultado.
- Testes com runtime fake continuam cobrindo instalação/rollback, inclusive
  `test_runtime_sync`, `test_catalog_forget`, `test_addons*` e watcher;
  Linux real segue usando o binário do host.

### S1.8 — `launchers` + capacidade Linux opcional

- Contrato de launchers independente de extensão: consultar estado, ocultar/
  restaurar, detectar drift, reaplicar, restaurar catálogo. Implementação
  Linux move rename `.desktop`/`.deskcrypt`, `update-desktop-database` e
  `chmod` do oculto; a parte KDE (`detect_de`, colisões, `kbuildsycoca`,
  backup/restore) vira capacidade opcional `desktop_kde` em
  `pwm/platform/linux/kde.py`.
- `effective`, `sync`, `catalog` (`restorable_sites`/`rebuild`), `runtime_sync`,
  `recovery`, `recovery_auto` (auto-resolve de `desktop_visibility_drift`),
  `adapter/routes/recovery.py` (reapply de drift), CLI `desktop` e os demais
  consumidores chamam o contrato. `SUFFIX_VISIBLE/HIDDEN` viram estado lógico
  (`visible`/`hidden`), sem vazar extensão de arquivo ao domínio. Comandos
  `pwm desktop doctor/fix-kde` consultam `desktop_kde` e, numa estratégia sem
  ela, devolvem o erro tipado “não suportado” (HTTP 501 na rota, exit 1 no
  CLI), em vez de importar Linux. `recovery_auto` só chama a operação do
  provedor; no Windows (W4) o auto-resolve de drift de atalho precisa existir
  ou virar pendência explícita, nunca importar `.desktop`.
- O schema de `desktop_files` já é lógico (`app_id`, `original_name`,
  `is_hidden`) e não guarda caminho absoluto: **não há migração de schema**
  neste slice. O backend Windows apenas escreve o nome do `.lnk` no campo
  existente; backup/restore continuam compatíveis.
- Testes atuais de desktop/KDE verdes; teste com fake sem `desktop_kde`
  garante que CLI/rotas não oferecem a operação como disponível e retornam o
  código estável definido em S1.1.

### S1.9 — `lifecycle`

- Contrato de ciclo de vida com **somente operações que têm chamador hoje**:
  habilitar/consultar serviço (`service.ensure`), deadline de encerramento
  gracioso usado por `adapter/main`, pista/resultado de log do serviço
  (`log_to_journal`/`JOURNAL_HINT`). Não inclui abrir UI, metadados de
  instalação, template systemd nem script Bash; esses ficam no instalador
  Linux ou em W5.
- Mover `systemctl --user`/`loginctl`/`systemd-cat` e `JOURNAL_HINT` de
  `pwm/service.py` para `pwm/platform/linux/service.py`; `pwm service
  enable`, textos e `ServiceResult` Linux preservados. `adapter/main` obtém o
  deadline/config do provedor; shutdown continua chamando o lock atual.
- Dono do ciclo de vida de background no `adapter/main`/event loop:
  - iniciar/parar watcher apenas na thread do loop (corrigir o warm-up em
    `to_thread`, onde `asyncio.get_running_loop()` falha em FS-mode);
  - `_stop_watcher` cancela **e espera** task + `to_thread`/executor em
    andamento dentro de um deadline; não pode haver sync/publish mutando DB/
    config depois do lock final/wipe;
  - pausar/parar o watcher em lock/logout e antes de manutenção, e
    revalidar a guarda no ponto de mutação; não republicar config em texto
    claro depois do selo;
  - leitura/fingerprint do config via provedor `runtime`, sem globais
    `_last_mtime/_last_size` vazando entre lifespans; resetar no start.
  As rotas em `asyncio.to_thread`/`run_in_executor` não mudam o contrato,
  mas `test_event_loop_io`, `test_recovery_locking`, `test_install_mode`
  (watcher/manutenção) e novos testes de shutdown com sync lento + unlock em
  FS-mode devem passar; no Windows (W5), o mesmo fluxo vale para o
  encerramento do runner.
- `systemd/pwa-manager.service`, `scripts/install-service.sh` e o shim `pwm`
  ganham `PWM_STRATEGY=linux` explícito (inclusive nas chamadas `pwm init`,
  `deps-check` e validação); `auto` segue funcionando em dev.
- Testes de `service_enable`/enable-on-boot continuam verdes;
  `test_service_command_never_escalates` passa a inspecionar o provedor.
  O adapter não exige que o serviço esteja habilitado/instalado para subir;
  um fake de lifecycle com operação de serviço indisponível só faz
  `pwm service` retornar erro, sem derrubar o boot. Capacidade obrigatória
  ausente continua bloqueando a seleção da estratégia, conforme §3.1.

### S1.10 — `local_access`

- Contrato **transport-neutral** para a política/valores que o adapter
  aplica (origens/CORS, cookie/transporte, identidade do chamador quando o
  transporte oferecer — ex.: SID via named pipe —, grant de uso único/TTL
  por instância e base URL pública usada pela rota de XPI). O contrato não
  presume HTTP, cookie ou TLS e **não é dono do bind/start do servidor**:
  isso continua no entrypoint (systemd `ExecStart` hoje; W2/W5 no Windows).
  A UI recebe apenas o necessário para abrir a sessão.
- **Default deny e choke point único:** toda rota que emite sessão, altera
  admin/master ou restaura backup antes do unlock (`setup/bootstrap`,
  `setup/initialize`, `setup/admin-password`, `setup/restore-backup` e
  qualquer fluxo equivalente de vault) passa por uma única verificação de
  `local_access`. Sem provedor/capacidade, a seleção bloqueia; sem grant ou
  identidade válida, nega. O provedor Linux legado é a única exceção que
  autoriza o bootstrap atual sem grant — e isso fica declarado.
- Implementação Linux (`platform/linux/access.py`) preserva exatamente as
  origens/CORS atuais, cookie/JWT e o comportamento de
  `POST /api/setup/bootstrap`; o bind/porta continuam vindo do entrypoint.
  Nenhuma mudança de segurança ou de bind no Linux neste slice; o provedor
  Linux não exige grant, então a UI não muda na Etapa 1. A CLI continua
  local (arquivos/DB), sem transporte HTTP.
- A base URL pública para XPI vem do provedor/entrypoint, não de `PWM_PORT`
  lido pelo domínio: `addons._xpi_install_url` e a rota correspondente
  passam a derivá-la do contrato; no Linux o valor continua o mesmo. No
  Windows, porta efêmera/autenticação não podem ser substituídas por
  `127.0.0.1:8765`.
- Testes: auth/setup/sessão atuais verdes no Linux; provider fake
  **não-HTTP** (ex.: pipe) exercita o choke point em todas as rotas
  pré-sessão, com grant válido/expirado/reusado/ausente e peer de outro SID;
  provider sem capacidade nunca autoriza por omissão; nenhum teste existente
  passa a chamar bootstrap fora da política.
- `W0` da Etapa 2 escolhe o mecanismo Windows (A: TLS + grants; B: WebView2 +
  named pipe com SID); o manifesto já declara `local_access` obrigatório e
  os requisitos, sem fixar o transporte no contrato.

### S1.11 — Fechamento da Etapa 1

- `windows.toml` completo: todos os stores, `core.requires`, capacidades
  `planned`/`best_effort`/`unsupported`, limites e itens fora de escopo da
  matriz §4. `linux.toml` sem `planned` e com todas as capacidades exigidas
  `available`.
- Guardas de fronteira em **AST** (não grep de comentário/localização):
  imports POSIX (`fcntl`, `termios`, etc.); chamadas `os.chmod`, `os.kill`,
  `Path.home`, `sys.platform`/`os.name`, `shutil.which("firefoxpwa")` e
  `subprocess` com comandos `systemctl`, `loginctl`, `systemd-cat`,
  `systemd-run`, `journalctl`, `lsof`, `update-desktop-database`,
  `kbuildsycoca*` ou `firefoxpwa`; uso de `signal` para encerrar processo;
  `os.symlink`/`os.readlink` de dados; validação de path duplicada
  (`resolve`/`is_relative_to`/`_ensure_under` fora de `pwm.paths`/provedor);
  defaults de path literais (`/tmp/`, `.desktop`/`.deskcrypt` como caminho,
  `XDG_*`). O teste deve falhar com arquivo/linha e ignorar comentários/
  locales. Incluir allowlist fechada de imports de `pwm/platform/`
  (stdlib + Pydantic; Win32 só na Etapa 2), rever `test_hygiene` e testes que
  leem fontes. Exceções só em `pwm/platform/` e scripts de instalação.
- Teste de importabilidade em subprocesso com um import hook que bloqueia
  módulos POSIX-only (`fcntl`, `termios`, `pwd`, `grp`, `resource`): importar
  `pwm.cli`, `adapter.main` e `pwm.platform` e rodar `describe --strategy
  windows` deve funcionar sem selecionar provedor Linux. Isso pega imports
  Linux escondidos em tempo de import, que o grep sozinho não vê.
- Manifestos carregados via `importlib.resources` (pacote de dados
  `pwm.platform.manifests`, sem caminho relativo ao checkout).
- Teste de que o wheel contém os manifestos; instalação em venv limpo os
  carrega sem acesso ao checkout. Atualizar `pyproject.toml` só se o teste
  mostrar que falta inclusão de dados. A validação em runner congelado
  (PyInstaller/onefile) é W5.
- Atualizar documentação canônica e de módulos: arquitetura (camada de
  plataforma), `docs/reference/modules/*` afetados, runtime (variável
  `PWM_STRATEGY`, manifestos, `pwm platform`, installer/shim exportando
  `PWM_STRATEGY=linux`), CLI, operações, glossário e AGENTS/README apenas
  onde a execução mudou.
- Rodar todos os gates; registrar no delivery record o que foi verificado e
  o que só será na Etapa 2. Critério de saída: matriz de aceite abaixo.

### Matriz de aceite da Etapa 1

| Critério | Evidência exigida |
|---|---|
| Linux idêntico | Suíte completa + testes de caracterização de paths, locks, processos, desktop, service e auth sem mudança de expectativa; layout de `pwm init` igual |
| Estratégia declarativa | Testes de seleção/`auto`/inválido/host divergente/`planned`; `describe` dos dois manifestos |
| Fronteira de SO | Guarda estática verde; revisão de `pwm/platform/` sem import de domínio/config |
| Escopo Windows completo | `windows.toml` valida; toda capacidade do contrato tem entrada; gaps `planned` aparecem no `describe`; capacidades obrigatórias `planned` bloqueiam execução |
| Sem regressão de segurança Linux | Testes de setup/auth/sessão verdes; comportamento de onboarding Linux inalterado e declarado como legado a preservar (aceite explícito pendente, §8) |
| Distribuição | Wheel inclui manifestos; `describe --json` funciona de instalação limpa |
| Documentação | Referência atualizada; decisões e limites registrados; nenhuma promessa de Windows funcional antes da Etapa 2 |

---

## 6. Etapa 2 — plano de implementação Windows (detalhado após a Etapa 1)

A Etapa 2 só altera provedores em `pwm/platform/windows/`, manifestos,
instalador/empacotamento, UI/transporte quando necessário e testes Windows.
Não adiciona `if windows:` no domínio. Branch sugerida:
`feat/windows-runtime`, criada a partir do commit/tag de aceite da Etapa 1
(ou a mesma `feat/windows-platform`, se o usuário preferir uma integração
contínua).

| ID | Slice | Depende | Pronto quando |
|---|---|---|---|
| `W0` | Spikes, decisões e CI Windows | Etapa 1 | Mecanismo de acesso local, versão mínima do PWAsForFirefox, pacote/instalador e VMs/CI decididos com prova |
| `W1` | Paths, ACL, private_fs, locks, logs, guarda de contexto | `W0` | Provedores e CLI/harness passam testes Windows com DACL/lock reais; estratégia de produção continua não selecionável porque `local_access` segue `planned` |
| `W2` | Acesso local seguro e onboarding | `W1` | Servidor autenticado, porta efêmera, grants de uso único/TTL ou peer SID, onboarding/reset/rotas pré-sessão fail-closed, auditoria; revisão de segurança |
| `W3` | Processos, runtime, backup/quarentena | `W1`, `W2` | Detecção/fechamento de PWA real, `config.json` preservado, instalação/extração de perfil, add-on launch, backups/quarentena/restore e rekey funcionam com estratégia executável |
| `W4` | Launchers `.lnk` e drift | `W3` | Ocultar/restaurar Menu Iniciar + Inicialização, recuperar recriação após update; limites aceitos documentados |
| `W5` | Ciclo de vida, instalador e CLI | `W2`, `W3` | Instalação limpa sem admin/Python, tarefa no logon/fallback, atalhos, update/uninstall preservando dados, assinatura e health check |
| `W6` | Validação Win10/11 e entrega | `W4`, `W5` | Matriz manual/CI cumprida; relatório de evidências, riscos residuais e docs finais |

### W0 — Decisões e provas

- Fixar versão mínima/máxima testada do PWAsForFirefox Windows e o formato
  real de `config.json`/perfis; confirmar CLI e comportamento de atualização
  de integração.
- Provar em VM descartável: Tarefa Agendada no logon com SID/`InteractiveToken`
  sem elevação (e fallback quando política bloqueia), `SHGetKnownFolderPath`,
  ACL protegida, `LockFileEx`, detecção de uso/encerramento do FirefoxPWA e
  notificações/limites de logoff (só para documentar o que não é garantido).
- Decidir `local_access` entre: **(A)** HTTPS loopback com certificado por
  usuário no `CurrentUser` (autentica o servidor) + grant de uso único/TTL
  por instância para onboarding/reset/rotas pré-sessão e XPI, aceitando e
  documentando que outro usuário local ainda alcança o login e pode consumir
  o throttle; ou **(B)** WebView2 + named pipe com DACL e verificação de
  SID do cliente. A CLI continua local (arquivos/DB) nos dois casos. Default
  proposto: A; se o risco de login/DoS entre usuários não for aceitável, B.
- Decidir empacotamento (Python embarcado + PyInstaller/outro, SQLCipher
  incluído, instalador MSI ou EXE por usuário), assinatura, limpeza/revogação
  do certificado no uninstall e compatibilidade com políticas corporativas, e
  runner de CI Windows. Fixar a versão Python compatível com a wheel Windows
  de `sqlcipher3-wheels==0.5.7` (o `requires-python>=3.11` não tem teto).
  Sem código de produto neste slice.

### W1 — Base de arquivos e arranque

- `platform/windows/paths.py`: Known Folders, `%LOCALAPPDATA%\PWA Manager`,
  `%APPDATA%\FirefoxPWA`, overrides declarados, `SHGetKnownFolderPath` sem
  confiar em `HOME`/env herdada. Implementar a validação Windows de
  `safe_component`/`resolve_under`: ADS (`:`), device names reservados,
  drive relativo/UNC, trailing dot/space, caixa e reparse/junction; golden
  tests provam que IDs que passam no Linux (ex.: `a:b`, `CON`) são tratados
  corretamente e não escapam do root.
- `private_fs` com DACL protegida e verificada, owner = SID atual, sem
  herança; staging/temp/backups/logs, cápsulas/chaves de quarentena e live
  config; escrita atômica com retry para sharing violation; rotação de log
  que não quebre com dois processos. A mesma verificação cobre stores do
  runtime (`%APPDATA%\FirefoxPWA`, config, policies, profiles), overrides
  `PWM_*`/`FFPWA_USERDATA` e arquivos após extração/restore/rename: owner
  divergente, ACL larga ou reparse point é recusado, não “corrigido”
  silenciosamente em diretório de terceiro.
- Política de symlink/reparse para `private_fs`/tar/cápsulas: não seguir
  links para fora do root; symlink/junction em cápsula ou staging só é
  aceito se o formato e o privilégio permitirem, senão falha fechado com
  restauração do swap. Preservar no Linux o comportamento atual (inclusive
  symlink quebrado de `.parentlock`/testes); no Windows, criar symlink sem
  privilégio não pode ser requisito implícito do restore.
- Live config/backups em background: `_atomic_copy`/`publish_config` e o
  watcher respeitam `profile_ops`/`maintenance.mutation_blocked`; em Windows
  o replace atômico pode falhar com arquivo aberto/antivírus e vira retry
  limitado ou erro tipado, sem corromper config nem acordar manutenção.
- Implementar no Windows o contrato ampliado de `private_fs` (privacidade na
  criação, `safe_move` cross-volume, `safe_extract_archive`, swap/journal de
  restore e limpeza de órfãos) e a guarda de manutenção fora do event loop;
  testar queda entre fases, arquivo aberto e recuperação no start. `locks`
  via lock de arquivo nativo, com timeout, abandonado por processo morto e
  instância única; identidade de boot/sessão para manutenção; testes de
  concorrência multi-processo.
- Guarda compartilhada de contexto em adapter, CLI, comandos de serviço,
  instalador, tarefa e launcher: recusar `SYSTEM`, outro SID e token elevado;
  store existente com owner divergente falha fechado. Instalador por usuário
  aborta ou de-eleva antes de criar dados (detalhado em W5).
- Todo containment de path (`assert_writable`, stores, extração) normaliza
  drive, caixa e reparse points/junctions antes de comparar prefixos; nunca
  usar comparação de string case-sensitive do Linux. Revisar APIs que recebem
  caminho como string (ex.: URI SQLite `file:...?mode=ro`) e encoding UTF-8
  explícito nos testes novos.
- `windows.toml` vira `available` nas capacidades de W1, mas
  `local_access` continua `planned`; portanto a estratégia Windows de
  produção **não é selecionável** e nenhum servidor HTTP/onboarding sobe. A
  validação de core/DB/cofre em W1 ocorre só em harness de teste que injeta
  um provider de `local_access` fake que nega tudo; nenhuma chave mestra real
  ou dado de usuário transita antes de W2.

### W2 — Acesso local seguro (Must antes de dados reais)

- Implementar a opção de W0: endpoint efêmero já vinculado, autenticação do
  servidor antes de senha/chave, validação de `Host`/`Origin`, remoção do
  CORS de dev em produção, falha fechada se a porta não for reservável.
- O choke point de `local_access` cobre todas as rotas que emitem sessão ou
  alteram admin/master/restauram backup antes do unlock. Onboarding, reset e
  rotas pré-sessão exigem grant de uso único/TTL por instância ou peer de SID
  válido; sem grant/identidade, negam. Grant é entregue por fragmento/lançador
  ou pipe com ACL, nunca em query/histórico/log, e expira.
- Se a opção A for escolhida, outro usuário local ainda alcança o login por
  TCP: registrar explicitamente esse risco residual (tentativas e DoS do
  throttle global) e decidir em W0 se será aceito; não afirmar isolamento
  por SID que o TLS não oferece. A CLI continua local, sem named pipe; o
  named pipe só existe na opção B (UI) ou em controles que o exijam.
- A rota que serve XPI para instalação de add-on usa o endpoint/grant do
  provedor (ou caminho local autorizado equivalente), nunca uma URL fixa
  `http://127.0.0.1:8765` sem autenticação.
- Auditoria local (arquivo com DACL, rotação e retenção definidas) registra
  SID/instância/resultado sem segredo para: onboarding/reset permitido e
  negado, falha/bloqueio de login, export/import/restore, listar/restaurar/
  apagar/expurgar backups, negação de ACL e lock/logout.
- Revisão obrigatória de `security-auditor`; testes de outro usuário local,
  grant expirado/reusado/ausente, processo ocupando a porta, reset após
  remoção de `.env` e abuso do throttle. `windows.toml:local_access =
  available` e estratégia executável só depois disso.

### W3 — Processos, runtime, backup/quarentena

- `processes`: detectar perfil em uso pelo mecanismo real do Firefox/
  PWAsForFirefox e por processos do usuário; encerrar graciosamente, esperar
  liberar arquivos e forçar somente quando pedido; antivírus/indexador vira
  ocupado/pendência, nunca corrupção.
- `runtime`: achar `firefoxpwa.exe` instalado (não `PATH` arbitrário em
  contexto elevado), validar versão, ler/escrever config preservando campos
  desconhecidos, usar CLI para criar/atualizar perfil/site e re-registrar
  integração, lançar PWA e diálogo de add-on na sessão interativa.
- Backups/quarentena/recuperação (código novo dos PRs #21/#22): criar/listar/
  restaurar/apagar cápsulas (`pwm/quarantine.py`, `/api/backups`), staging
  privado, manifesto, tar, `os.symlink`/cópia de árvore, swaps com pré-
  quarentena e rollback, `rewrap_all`/recover/commit no switch de senha,
  auto-resolução/recovery e `catalog.forget_profile_sites`. Perfil em uso ou
  arquivo compartilhado continua bloqueando restore com 409/`PermissionError`
  e Pendência, sem apagar dados. Testar rekey/rewrap e retomada de falha
  parcial no Windows. O manifesto lógico de cápsula continua com roots
  `data|profiles|backups|live_config|real_profile` e paths relativos POSIX;
  a conversão/validação para NTFS acontece no provedor. Fechar durabilidade
  (cápsula→chave→índice, `fsync`/órfãos), política de `catalog-forget`/
  `addon-policy.json` no selo/ACL e expurgo/retenção.
- `sync_runtime_sites`/watcher no Windows: publish/read de config com retry
  de sharing violation, erro tipado quando não recuperável e
  `reconcile_pending` garantido; não engolir falha de publish. Testar
  concorrência com manutenção e shutdown.
- Testes com runtime real em VM: aplicar, trancar, destrancar, extrair perfil,
  instalar add-on, perfil em uso vira pendência, fechar e reaplicar sem
  perda; falhas de arquivo compartilhado não deixam plaintext nem `.aes`
  parcial. Revalidar DACL/owner dos perfis extraídos/restaurados e recusar
  override em diretório compartilhado. Restore de cápsula com caminho
  Windows (ADS/device/reparse), symlink e arquivo aberto deve ser rejeitado
  ou concluído atomicamente, nunca parcial.

### W4 — Launchers `.lnk` (melhor esforço)

- Localizar atalhos do Menu Iniciar e Inicialização pelo alvo/argumentos do
  PWA, não pelo nome; ocultar/restaurar; notificar o Shell; registrar estado
  lógico em `desktop_files`; drift quando o runtime recriar.
- Re-registrar integração via CLI quando restaurar; nunca editar registro de
  ARP/protocolos à mão. Documentar que fixados/cópias do usuário/registro
  permanecem e que “Atualizar web apps” pode exigir reaplicação.
- Sem KDE no Windows: capacidade `unsupported`, CLI/UI não oferecem.
  `recovery_auto` no Windows chama o provedor de launchers para drift ou
  registra pendência explícita; jamais executa `desktop.py` Linux.
- Testes em VM com atalhos reais + atualização do runtime + `pwm sync`/
  auto-resolve de `desktop_visibility_drift`; teste de regressão garante que
  nenhuma operação de launcher toca arquivos fora dos dois diretórios e do
  backup do manager.

### W5 — Ciclo de vida, instalador e operação

- Tarefa no logon com SID, `InteractiveToken`, privilégio limitado, sem
  segredo em argumentos/XML; detecção de política bloqueando e fallback para
  Inicialização; tarefa restrita enquanto o usuário está logado.
- Runner autocontido (Python + deps + SQLCipher + UI + manifestos), instalador
  por usuário que recusa execução elevada (ou de-eleva antes de criar dados),
  atalho “PWA Manager” abrindo a UI, shim `pwm`, logs e health check;
  atualização preserva dados; desinstalação preserva dados por padrão e só
  remove com opção explícita, incluindo o certificado/CA do `CurrentUser` se
  a opção A tiver sido escolhida. Validar manifestos/`describe` no runner
  congelado, não só em venv. Assinatura de código e smoke test; incluir
  `pwm backup restore --out` (extração standalone) no smoke/undo.
- Shutdown gracioso chamado por parada explícita; logoff do Windows continua
  fora de garantia (documentado). Nenhum serviço SCM/SYSTEM.
- Validar clean VM sem Python, conta padrão, caminhos com espaços/acentos,
  atualização, desinstalação e política de Tarefa Agendada restrita.

### W6 — Validação e entrega

- Matriz em Windows 10 22H2 e Windows 11 x64: primeira execução/onboarding,
  personas, apply, lock/unlock, pendências, scripts, add-ons, backups/
  quarentena/restore (inclusive perfil em uso, arquivo aberto, expurgo,
  auto-resolução e retomada de crash), troca de senha com rewrap de cápsulas,
  launchers + drift, sessão/logout, kill/crash, upgrade e uninstall. Repetir
  os casos novos dos PRs #21/#22 (`test_quarantine`, `test_backups_api`,
  `test_recovery_auto`, `test_recovery_locking`, `test_vault_v4`,
  `test_catalog_forget`) em VM Windows quando aplicável.
- CI Windows para lógica pura/contratos; VM interativa para Shell, Tarefa
  Agendada, FirefoxPWA real, ACL e notificações. Nada é declarado paridade
  sem evidência; diferenças e riscos aceitos vão no delivery record.

---

## 7. Verificação e evidências

Gates mínimos da Etapa 1 (workflow Linux criado em `S1.0` + execução local;
hoje o repositório só tem workflow de deploy da landing):

```bash
pytest
ruff check .
mypy pwm adapter
node --check ui/app.js
bash -n scripts/*.sh
# unit renderizada: systemd-analyze --user verify, como já previsto em runtime.md
```

Cobertura nova obrigatória:

- **Manifesto/seleção:** schema, campos desconhecidos, aliases de provider,
  capacidades obrigatórias, `planned` bloqueando execução, host divergente,
  `describe --json` dos dois manifestos em host Linux, `--help` sem instanciar
  plataforma e erro específico para `PWM_STRATEGY`/path no `.env`.
- **Descrição sem execução:** `describe --strategy windows` em subprocesso
  com trap para `winreg`, `msvcrt`, `ctypes`, `subprocess` e sem escrita em
  disco prova que só carrega/valida dados, sem resolver Known Folders nem
  instanciar provider.
- **Erros de capacidade:** `CapabilityUnavailable` vira HTTP 501 com código
  estável e exit 1 no CLI; nenhum caminho cai em `500 internal.unexpected`.
- **Path golden tests:** matriz de env/roots/stores comparando resolução atual
  vs. nova; hermetismo de sandbox; `PWM_FIREFOX_CONFIG` ausente; Flatpak só no
  default Linux; nenhum arquivo/diretório criado em falha de seleção.
- **Contrato:** testes dos provedores Linux reais e de fakes Windows para cada
  capacidade; `CapabilityUnavailable` em capacidade opcional ausente;
  operações core não importam nem chamam backend diretamente.
- **Segurança:** testes atuais de auth/setup/sessão sem alteração de
  expectativa no Linux; provider fake **não-HTTP** exercita o choke point de
  `local_access` em todas as rotas que emitem sessão ou alteram
  admin/master/restauram backup antes do unlock, com grant válido, expirado,
  reusado, ausente e peer de outro SID; ausência de capacidade nunca
  autoriza. A exceção legada do provedor Linux é explícita e testada.
- **Guardas de fronteira e import:** AST descrito em `S1.11` (sem grep em
  comentários/locales); exceções explícitas e justificadas somente para
  `pwm/platform/` e scripts de instalação. O teste deve falhar por mensagem
  clara com arquivo/linha. O teste de import com módulos POSIX-only
  bloqueados prova que CLI, adapter e descrição dos manifestos carregam sem
  `fcntl`/`pwd`/etc.
- **Empacotamento:** wheel em venv limpo contém e carrega manifestos; CLI
  `pwm platform describe` funciona fora do checkout.
- **Refactors #21/#22:** os 70 casos novos (`test_quarantine`,
  `test_backups_api`, `test_recovery_auto`, `test_recovery_locking`,
  `test_recovery_paths`, `test_catalog_forget`, mudanças em
  `test_vault_v4`/`test_install_mode`/`test_event_loop_io`) continuam verdes
  no Linux; os aplicáveis a path/lock/FS/API/CLI são repetidos no Windows em
  W3/W6. O baseline `0550b99` é 69 módulos/1034 testes, sem skips.
- **Sem skips compensatórios:** não usar `importorskip`/`skipif(win32)` para
  esconder falha de coleta; testes Linux-specific (flock real, `/proc`,
  `.desktop`, KDE, systemd) continuam rodando no job Linux. Testes de contrato
  com fake Windows são adicionais e não substituem os reais.

Evidência a registrar no delivery record da Etapa 1: comandos, contagem de
testes, saída de `describe` para Linux e Windows, diff de layout Linux e
lista de exceções da guarda. Na Etapa 2, acrescentar versões exatas de
Windows/PWAsForFirefox/Python, saídas de smoke/health, resultados manuais e
capturas de log sem segredos.

---

## 8. Riscos, decisões abertas e mitigação

| Risco / decisão | Impacto | Mitigação / default |
|---|---|---|
| Refatoração de paths quebrar defaults de checkout/dev ou testes que usam monkeypatch | Alto: perda de dados ou regressão Linux | S1.0 caracteriza antes; S1.2/S1.3 migram juntos com fixture única; layout testado; sem migração de dados |
| Constantes no import continuarem em algum módulo | Alto: Windows pega caminho Linux/importa `fcntl` | S1.11 guarda AST + teste de import em ambiente limpo; revisão de cada slice |
| Teste continuar verde por monkeypatch ignorado ou tocando o host | Alto: falso positivo e risco a dados reais | S1.0 inventaria seams por slice; fixture única com reset explícito; caracterização falha se o patch antigo não tiver efeito |
| Lock de manutenção gravar metadados na faixa bloqueada (`LockFileEx`) | Médio/Alto: deadlock ou marker ilegível no Windows | ADR/S1.5 separa lock de metadados ou define região compatível; guarda HTTP sai do event loop; testes de probe, timeout, bypass thread-local e liberação |
| Cápsula/quarentena restaurar no Windows ou entre SOs | Alto: perda de dados/escrita fora do store | Manifesto com estratégia, índice sempre store+relativo, validação de todos os paths/ids antes do swap, swap/journal recuperável, política de symlink/reparse e testes de cápsula maliciosa em S1.4/W3 |
| Watcher/background concorrendo com lock/logout/manutenção | Alto: config republicada em claro depois do selo ou DB limpo durante thread viva | S1.9 vira dono do start/stop/await do watcher, pausa em lock/logout/manutenção, fingerprint via runtime e teste de shutdown lento; W5 repete no runner |
| `runtime_sync`/publish falhando em silêncio | Médio/Alto: DB e config divergem sem erro | S1.7 torna sync transacional, propaga erro tipado de publish/leitura e cobre reinstall/reconcile; W3 testa sharing violation |
| Caminhos absolutos/legados em backup/API e nomes Windows | Médio: vazamento de layout ou colisão/escape | Stores lógicos em S1.2; API pode exibir caminho somente como display; validação Windows em `pwm.paths`/provider; testes com ADS, device, casefold e long paths |
| Manifesto virar plugin framework/DSL | Médio: complexidade e superfície de ataque | Schema fechado, providers allowlist, sem entry points; YAGNI explícito |
| Escopo Windows declarado como suportado antes de existir | Alto: falsa sensação de paridade | `implementation` separado de `support`; `planned` bloqueia execução; `describe` mostra gaps; W slices só flipam com teste |
| Acesso local fraco herdado do Linux | Alto: captura de senha/chave, sequestro de onboarding/reset | Capacidade `local_access` já no contrato, default deny e choke point único; `W0`/`W2` são portões Must; certificado TLS autentica o servidor, não o SID do cliente. Linux legado fica preservado só com aceite explícito |
| ACL/override fora do perfil privado | Alto: perfis em texto claro em pasta compartilhada | `private_fs` valida owner/DACL/reparse em stores do runtime, overrides e após extração/restore; recusa em vez de confiar em `%LOCALAPPDATA%` |
| Ameaças fora do modelo | Alto se prometido além do desenho | DACL/HTTPS/grants protegem contra outro usuário local não-admin; não contra malware do mesmo usuário, admin/`SYSTEM`, EDR, VSS/backups ou disco sem BitLocker. Perfis abertos ficam em texto claro e logoff do SO não sela — documentar na UI/docs |
| Config do PWAsForFirefox mudar entre versões | Alto: perda de sites/perfis | Fixar faixa testada em W0, preservar campos desconhecidos, fixtures reais, usar CLI para integração |
| Janela entre versões de manifesto e código | Médio: erro tardio | Versão de schema + validação no boot + teste de wheel; manifesto e provider viajam no mesmo pacote |
| Política corporativa bloquear Tarefa Agendada | Médio: autostart falha | Fallback documentado para Inicialização; detecção explícita; nunca elevar |
| Windows 10 22H2 sem suporte normal desde 2025 | Baixo/Médio: ambiente sem atualizações | Alvo explícito do usuário; testar na build final; documentar risco de segurança do SO |
| Logoff/desligamento não selar com garantia | Aceito pelo usuário | Fora da promessa; logout do PWM é o contrato; manter journal/recuperação e documentar limite |
| Atalhos fixados/registro continuarem visíveis | Aceito pelo usuário | Escopo “melhor esforço” no manifesto, UI e docs; drift do que é gerenciado |
| Empacotamento Python/SQLCipher/assinatura | Médio: retrabalho na Etapa 2 | Spike W0 antes de W5; wheel Windows x64 do SQLCipher já existe para Python 3.11, mas bundling/DLL e licença precisam de prova |

Decisões abertas (fecham em `W0`, não bloqueiam a Etapa 1): mecanismo de
`local_access` no Windows (A: HTTPS efêmero com certificado por usuário +
grants por instância, aceitando o risco de login/throttle por outro usuário
local; B: WebView2 + named pipe com SID; default proposto A, B se o risco não
for aceitável), faixa de versões do PWAsForFirefox, formato do instalador
(MSI vs EXE), ferramenta de empacotamento Python e limpeza do certificado.

**Aceite necessário antes de executar S1.10:** o plano preserva o
onboarding/reset Linux atual (bootstrap sem prova local) para não mudar
comportamento na Etapa 1. Isso mantém o sequestro de onboarding/reset em host
Linux multi-usuário; o usuário precisa aceitar explicitamente esse legado ou
autorizar uma correção separada do provedor Linux. O default do contrato é
negar; só o provedor Linux legado libera sem grant. Todos os demais limites
aceitos já estão refletidos no manifesto.

---

## 9. Times, bots e processo de execução

Bots são os especialistas disponíveis no runtime (subagentes OpenCode); não
há nomes de salas/bots Orca inventados. A orquestração só será acionada na
execução, se o usuário pedir. Nesta criação do plano, a descoberta/revisão
consultou `explore` (acoplamento Linux), `qa-engineer` (mapa de testes),
`security-auditor` (fronteira local/ACL) e `backend-dev` (contrato/slices).

| Especialista | Papel no plano | Onde entra |
|---|---|---|
| `orchestrator` | Coordena waves, briefs, revisão, integração e delivery record; não codifica sem necessidade | Etapas 1 e 2 |
| `explore` | Descoberta somente leitura de chamadores, testes e convenções antes de cada slice | S1.0 e dúvidas pontuais |
| `backend-dev` | Implementa contrato, manifests, provedores Linux e depois Windows; mantém domínio sem SO | S1.1–S1.10; W1–W4 |
| `qa-engineer` | Caracterização Linux, testes de contrato/fakes, guardas, matriz Windows | S1.0, S1.11, W6 |
| `security-auditor` | Revisão Must de `local_access`, ACL/onboarding/transporte e limites aceitos | S1.10, W0/W2, revisão final |
| `devsecops` | CI Linux (hoje ausente) e Windows, empacotamento/assinatura, wheel/manifestos e checks de supply chain | S1.0, S1.11, W0/W5 |
| `release-manager` | Instalador, upgrade/uninstall, notas de operação e rollback | W5/W6 |
| `frontend-dev` | Ajustes de UI para capacidades indisponíveis e troca de token do onboarding, se o transporte escolhido exigir | W2 (não há mudança visual na Etapa 1) |
| `engineering-manager` | ADR, registro de decisões e delivery record | S1.0, S1.11, W6 |

Fluxo por slice (quando a execução for autorizada): branch/worktree a partir
de `feat/windows-platform`, brief com escopo/arquivos/aceite, commits
convencionais, verificação local, revisão de QA e de segurança quando o slice
tocar fronteira de confiança, merge na integração, delivery record. Revisões
usam `Must / Should / Nice`; `Must` não resolvido bloqueia o merge. Não há
push, force-push, instalação de ferramenta ou criação de bots sem pedido
explícito. Alterações deste plano após cada slice são registradas aqui.

---

## 10. Definição de pronto

**Etapa 1:** todos os critérios da §5 verdes; `PWM_STRATEGY=linux|windows`
funciona como declarado (`describe` para ambos; execução só no Linux);
nenhuma capacidade obrigatória do Windows está marcada `available`; o core
não conhece SO; wheel/docs/guardas atualizados; delivery record publicado no
repositório.

**Etapa 2:** `windows` com todas as capacidades de `core.requires`
`available`; matriz §4 validada em Windows 10/11; limites aceitos (atalhos,
logoff do SO, SCM/SYSTEM, fora de escopo) explícitos na UI/docs; security
review sem `Must` aberto; delivery record com evidências e itens não
verificados.

> Próximo passo após aprovação: iniciar a execução por `S1.0` em sessão
> própria. Nada neste documento deve ser tratado como implementado antes
> disso.
