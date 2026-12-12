# Web first-run setup — instalação sem senha + onboarding visual + wizard de troca

> Status: **CONCLUÍDO**. Origem: pedido do dono — "quero só uma
> forma VISUAL e via WEB de ter a instalação e a configuração do manager, ao
> invés de ser apenas via terminal", **sem tocar no zero-knowledge**. Escopo
> fechado: **SetupView (on-board) + wizard de troca de senha** (Fase 5/P3 do
> mestre `docs/plans/vault-n-backup-v2.md`) + **Fase F** (cliente
> transportável + harness web de testes, §10).
>
> Progresso: Fase A (máquina virgem instala/serve sem senha) ✅ · Fase B
> (bootstrap/initialize/admin-password) ✅ · API da Fase D
> (`/api/vault/password-switch` + rekey do SQLCipher — bug P4×D5 corrigido)
> ✅ · Fase C (onboarding UI: SetupView + strength + FSM bootstrap) ✅ ·
> D-UI (ChangePasswordWizard + aba Segurança) ✅ · Fase F (cliente
> transportável + `scripts/first-run-node.mjs`) ✅ · Fase E (docs:
> runtime/api/operations/ui/vault-n-backup-v2/install-service-messages) ✅.
> Gates finais: **720 pytest / ruff / node --check / bash -n** verdes.
> Loop manual de telas reais: `docs/loop-test.md`.
> Correção pós-execução (2026-10-16): `db verify-integrity` barava o boot
> virgem no ExecStartPre — defer first-run no CLI (§11).

## 0. Premissas e decisões fechadas

| # | Decisão |
|---|---|
| D-a | **Instalador não pede senha nenhuma.** Fresh = só o manager (estrutura, serviço, unidade, shim). Senhas nascem na web no primeiro acesso. |
| D-b | **Zero-knowledge intacto**: master existe só no browser (derivação PBKDF2 local; só 32 bytes viajam — mesmo contrato do `/auth/unlock` atual). `vault.json` guarda apenas `salt+iterations` → servidor pode criá-lo sem saber a senha. Admin = bcrypt em `ADMIN_PASSWORD_HASH` (0600) — mesmo nível de confiança do `/auth/login`. |
| D-c | **Stateless em config válida**: com hash+cofre existentes o gerenciador não percebe "primeira vez" — login normal, sem tela de setup (bootstrap nega). |
| D-d | **Onboarding com senha única**: um input de senha (medidor de força + confirmação) com checkbox **"usar a mesma senha (recomendado)" pré-marcado**; senhas diferentes = modo avançado. Preserva a senha única pós-onboarding (`ui/stores/auth.js` login → auto-unlock). |
| D-e | **Estado virgem é estado de bootstrap** — rota pública nova (`/api/setup/bootstrap`) autorizada só nos estados não-logáveis; tudo fora disso continua exigindo JWT/login como hoje. |
| D-f | **`.aes` > 0 nunca é sobrescrito** pela web: guards do init v1 valem também na API (bloqueio absoluto, sem escape remoto). |
| D-g | CLI `pwm init` em TTY continua pedindo senha (ação humana explícita); só o instalador usa o modo estrutura-por-expressão. |
| D-h | **Loop de teste = as próprias telas da UI existente** (Vue via CDN + Bootstrap, mesmo origin em 8765). Sem projeto paralelo, sem servidor extra, sem npm/CORS: "testes simples" = percorrer os fluxos (onboarding, restore, login/unlock, wizard) pelas telas reais. Loop definido em `docs/loop-test.md`. |
| D-i | **Cliente único transportável**: todo fetch/SSE passa por uma abstração de transporte (`lib/pwa-manager.js`); web = transport browser, Node = transport node (cookie jar). Trocar ambiente = trocar o transport — zero suposição de SPA no núcleo. |

## 1. Estado atual (auditoria — o que já existe)

- **API de setup pronta e testada** (`adapter/routes/setup.py`, 7 testes em
  `tests/test_vault_v1.py`): `GET /api/setup/state`, `POST /api/setup/inspect`
  (salt+iterações do bundle), `POST /api/setup/restore-backup` (prova TODOS
  os `.aes`, deselo pré-extração v3/D12, sentinela invalidada no fim).
  Documentada em `docs/reference/api.md` §Setup.
- **`SetupView` nunca existiu** (nem no histórico do git): a promessa de UI
  mínima do plano v1 §4.6 ficou só no papel. FSM atual (`ui/stores/auth.js`):
  `login → unlock → recovery → dashboard`.
- **Troca de senha mestra**: CLI completo (`pwm vault change-master-password`
  → `run_password_switch` em `pwm/vault.py:369`, 3 fases, retomável por
  `runtime_state["vault"]`, re-selo D9). **Wizard UI (Fase 5/P3): não existe.**
- **Troca de senha admin**: não existe (nem comando, nem rota — lacuna
  registrada em `docs/plans/misc-one-pass-tp-rule-them-all.md:213`; fica
  fora deste plano, exceto o "reset de admin" do §B2).
- **Bloqueios atuais ao fluxo web**:
  1. Cookie JWT só nasce no `/auth/login` (`adapter/routes/auth.py:100`) e
     `get_session_id` exige JWT (`adapter/dependencies.py:27`) → no zero-hash
     **nenhuma rota de setup é alcançável** (ovo-e-galinha).
  2. `pwm recovery --strict` aborta sem DB (`pwm/recovery.py:61,169`) → o
     serviço não sobe sem `pwm init` ter criado DB (que exige senha).
  3. Login sem hash = 500 (`adapter/routes/auth.py:72`).

## 2. Matriz de estados (fonte: `/api/setup/state` + `ADMIN_PASSWORD_HASH`)

| # | hash | vault | sentinel | `.aes` | Tela |
|---|---|---|---|---|---|
| S1 | ✗ | ✗ | ✗ | 0 | **Onboarding**: criar senha única (admin+master) → initialize → unlock confirmed → sentinel |
| S2 | ✓ | ✗ | ✗ | 0 | Login → crypto-params sem salt ⇒ guia "config incompleta: criar cofre novo" (sem dado a perder) |
| S3 | ✗ | ✓ | ✓ | ≥0 | **Reset de admin** (paridade com o bootstrap TTY do `pwm init`: cripto íntegra, só o hash falta) → login normal |
| S4 | ✗ | ✓ | ✗ | 0 | Reset de admin + unlock confirmed cria o sentinel |
| S5 | ✗ | ✓ | ✗ | ≥0 | **Guia de backup incompleto** (nunca avançar) |
| S6 | ✗ | ✗ | — | ≥0 | **Guia de bloqueio** (guards v1: cofre ausente com `.aes` → perda irrecuperável; escape = recolocar `vault.json`/sentinel ou start-over manual) |
| S7 | ✓ | ✓ | ✗ | ≥0 | Login → unlock `confirmed=true` (mensagem atual `FIRST_RUN_CONFIRM_MESSAGE`) → sentinel |
| S8 | ✓ | ✓ | ✓ | ≥0 | **Stateless**: login → senha única → dashboard (nenhuma tela de setup) |
| S9 | (qualquer) | `vault_state.mode == "password_switch"` | — | — | Retomada do wizard de troca (Fase D) |

Falhas de senha em qualquer tela: 401/409 com **guia** — "backup antigo
restaurado, mas as senhas não coincidem; você precisa da senha antiga para
restaurar os dados" + instrução de escape.

## 3. Fase A — máquina virgem instala e sobe

1. **`pwm/recovery.py`**: exceção *virgem* — `DB_PATH` inexistente **e**
   `load_vault() is None` **e** 0 `.aes` **e** sem sentinel ⇒
   `db_ok=None` (como FS-mode), `strict` não aborta, anomalias vazias.
   Cobertura: teste unitário dos 4 flags combinados (não aborta) × flag
   ausente (aborta como hoje).
2. **`pwm init`**: env `PWM_INIT_STRUCTURE_ONLY=1` ⇒ cria só os dirs,
   **zero prompts, zero vault, zero DB, zero hash**; os guards de abort
   (`.aes` > 0 com `vault.json`/sentinel/`.env` faltando) continuam
   obrigatórios (S5/S6 valem aqui). Sem a env, TTY = comportamento atual
   (D-g).
3. **`scripts/install-service.sh`**:
   - remove o bloco `prompt_secret` de admin e o prompt de master;
   - no fresh (UPGRADE=0) exporta `PWM_INIT_STRUCTURE_ONLY=1` antes do
     `pwm init`; update inalterado (já é prompt-free);
   - nova saída após o healthcheck:
     `first-run: open http://127.0.0.1:<port> to create your passwords`
     (e linha equivalente no Summary);
   - `--custom-install` perde só os prompts de senha (paths/porta/kill
     permanecem).
4. **`scripts/smoke-test.sh`**: resposta 500 com
   `"ADMIN_PASSWORD_HASH não configurado"` ⇒ reportar
   `first-run pending (no admin hash)` e pular só as checagens de senha;
   serviço + `GET /status` seguem obrigatórios.
5. **DB no primeiro unlock**: `adapter/warmup.py:66` `initialize_db()`
   idempotente cria schema cipher do zero (verificar com teste E2E que
   arquivo novo nasce com `PRAGMA key`); import do `config.json` vivo já
   roda no mesmo warmup ("copia o config e afins" — automático).

## 4. Fase B — API de bootstrap (fecha o ovo-e-galinha)

1. **`POST /api/setup/bootstrap`** (pública), autorizada **só** fora de S8:
   - S1 → cria sessão (cookie igual ao login) + `state` completo;
   - S3/S4 → cria sessão + flag `admin_reset_only` (reset de admin; prova
     = cripto íntegra, mesma confiança do bootstrap TTY de hoje);
   - demais (S5–S7) → **401** (login normal, D-c).
2. **`POST /api/setup/initialize`** (sessão do bootstrap; corpos: só o hash
   admin — a senha master NUNCA sai do browser):
   - guards D-f (0 `.aes`, sem cofre existente);
   - grava `ADMIN_PASSWORD_HASH` no `ENV_FILE` (0600) — idempotente;
   - cria `vault.json` (salt aleatório) → resposta com
     `{salt_b64, iterations}` (= crypto-params);
   - cliente deriva localmente → `POST /auth/unlock {aes_key, confirmed}`
     com a sessão do bootstrap → sentinel + warmup + dashboard.
   - Reset de admin (S3/S4): rota irmã `POST /api/setup/admin-password`
     (só hash; sem tocar no cofre).
3. **Cara-crachá (salt fingerprint)**: `POST /api/setup/inspect` já devolve
   `salt_b64` do bundle; a UI compara com o salt local
   (`GET /config/crypto-params`) quando houver cofre local e **avisa antes
   de restaurar** se divergirem (`salt_fp` — mesmo helper do CLI em
   `pwm/vault.py`). Batida ≠ bloqueio: segue com aviso explícito.
4. **Guias**: textos novos no `UnlockView`/restore (401/409):
   - senha errada pós-restauração ⇒ "backup antigo restaurado, mas as
     senhas não coincidem, você precisa da senha antiga…";
   - sentinela órfã com 0 `.aes` ⇒ replace já suportado
     (`replace_sentinel`);
   - copy de tutorial: restauração exige a **mesma senha**; **troca de
     senha não acontece aqui** — só depois do login, em modo seguro.
5. `GET /api/setup/state` ganha `admin_hash_present` (+ expõe
   `vault_state` já existente) — entra na matriz §2.

## 5. Fase C — UI de onboarding

1. **`ui/stores/auth.js`**: estado inicial `bootstrap` (chama
   `/api/setup/bootstrap` no mount) → `setup` (S1/S3/S4) ou `login`
   (401 ⇒ normal; S8 continua stateless). FSM:
   `bootstrap → setup | login → unlock → (recovery) → dashboard`.
2. **`SetupView`** (novo componente; nunca existiu):
   - passo 1: senha única (input com **medidor de força** +
     confirmação) — checkbox "usar a mesma senha (recomendado)" pré-marcado
     ⇒ numa só tela define admin+master; desmarcado ⇒ dois passos
     (admin, depois master) com medidor em cada;
   - copy zero-knowledge ("não pode ser recuperada"), aviso de backup
     ("guarde o `.env` + `vault.json` + `sentinel`");
   - passo 2: submeter `initialize` → derivação local → unlock confirmed →
     dashboard (senha única assume o restante);
   - fluxos de guia (S5/S6) renderizados a partir do `state` (nunca
     oferecem "continuar" quando `.aes` > 0 incompleto).
3. **`ui/lib/strength.js`** (novo, sem dependências — repo não tem build
   npm): scoring por comprimento/classes/padrões comuns + barra
   (`fraca/média/forte`), exigência mínima configurada (ex.: ≥ 10 chars e
   classe mista) com razão legível.
4. **Restore no on-board** (`SetupView` etapa "Restaurar backup", herda o
   contrato D7): upload → `inspect` → cara-crachá → `aes_key_b64` derivada
   **no browser** com salt do bundle → `restore-backup` → sucesso ⇒
   sentinela invalidada ⇒ próximo login cai no reconfirm (mensagem atual);
   409 ⇒ guia §4.4.

## 6. Fase D — wizard de troca de senha (Fase 5/P3 do mestre)

1. **API** (nova, `adapter/routes/vault.py`):
   - `POST /api/vault/password-switch` (sessão + `new_key_b64` derivada no
     browser; `old_key` = `aes_key` da sessão) → roda
     `run_password_switch(old, new)` (`pwm/vault.py:369`, `seal=False` —
     D9 mantido) com **SSE** no padrão SSE-over-fetch de `ui/lib/api.js`;
   - `GET /api/vault/password-switch/status` → fase atual
     (`runtime_state["vault"]`) p/ retomada e pré-condições
     (`in_use`, `pending`, conflito D4) traduzidas em motivos legíveis;
   - precondições falham ⇒ 409 estruturado `{reason, hint}` (nunca
     stacktrace).
2. **UI** (pós-login, Configurações/Segurança): wizard com as 3 fases
   visíveis (decrypt → reconfirm → reencrypt), barra de progresso via SSE,
   retomada automática se `vault_state.mode == "password_switch"` (S9),
   bloqueios exibidos com o motivo ("modo seguro" — nenhum perfil em uso,
   `pwm pending` vazio, sem conflito D4).
3. **Integração com o tutorial**: textos do on-board apontam para cá
   ("trocar senha: depois do login, em Segurança — nunca durante
   restauração"); textos do wizard reforçam a regra da restauração (mesma
   senha, exceto sentinela órfã).

## 7. Arquivos tocados

| Arquivo | Mudança |
|---|---|
| `pwm/recovery.py` | exceção virgem (`db_ok=None`) |
| `pwm/cli.py` | `PWM_INIT_STRUCTURE_ONLY` no `init` (+ guards intactos) |
| `scripts/install-service.sh` | sem prompts de senha; env estrutura; linha `first-run: …` |
| `scripts/smoke-test.sh` | caminho `first-run pending` no 500 de hash ausente |
| `adapter/routes/setup.py` | `bootstrap`, `initialize`, `admin-password`; `state` + `admin_hash_present` |
| `adapter/routes/vault.py` (novo) | `password-switch` SSE + status |
| `ui/stores/auth.js` | estado `bootstrap`/`setup` na FSM |
| `ui/components/SetupView.js` (novo) | onboarding + restore + guias |
| `ui/components/ChangePasswordWizard.js` (novo) | wizard pós-login |
| `ui/components/UnlockView.js` | copy de guia (401/409, restauração) |
| `ui/lib/strength.js` (novo) | medidor de força sem deps |
| `ui/lib/pwa-manager.js` (novo) | F — núcleo do cliente transportável (request/SSE/buses), servido pelo mount `/` atual |
| `ui/lib/transport-browser.js` (novo) | F — transport browser (`credentials: include`) |
| `ui/lib/transport-node.js` (novo) | F — transport Node (`fetch` global + cookie jar) |
| `ui/lib/api.js` | F — casca fina: BASE_URL (tokens 5173/8765 preservados) + transport browser + re-exports |
| `scripts/first-run-node.mjs` (novo) | F — prova Node do mesmo cliente (transport node), passo opcional do loop |
| `docs/loop-test.md` (novo) | F — o loop de teste web (telas reais; definido pelo dono via "eu defino e documento") |
| `tests/test_ui_static.py` | F — guards de origem seguem em `api.js`; guards de contrato de fluxo valem sobre `api.js` + `ui/lib/pwa-manager.js` |
| testes | ver §8 |
| docs | `runtime.md` (install sem senha + first-run), `api.md` (novas rotas + matriz), `operations.md` (troca via UI), `vault-n-backup-v2.md` (Fase 5 ao concluir) |

## 8. Testes e aceitação

- **T-recovery**: matriz virgem (4 flags) × não-virgem; `--strict` não
  aborta só no virgem.
- **T-init-structure**: estrutura-por-env não cria vault/DB/hash e **não
  promove** estado com `.aes` incompleto (aborta igual).
- **T-bootstrap**: S1 → 200+cookie; S8 → 401; S3/S4 → 200
  `admin_reset_only`; S5–S7 → 401.
- **T-initialize**: 0 `.aes` cria hash (0600)+vault+salt; re-chamada é
  idempotente/recusa; com `.aes` > 0 → 409.
- **T-restore-guia**: 409 com mensagem de guia; cara-crachá divergente
  sinalizado na UI (nó do componente).
- **T-password-switch**: rota SSE 3 fases happy path; precondição
  falhando → 409 estruturado; retomada por fase (espelha T-change do CLI);
  **rekey do SQLCipher** (db_key nova abre o DB; idempotente na retomada).
- **T-transport** (F): `node --check` nos 3 módulos; prova Node
  (`scripts/first-run-node.mjs`) roda bootstrap→initialize→login→unlock
  num sandbox com cookie jar; `test_ui_static` verde com o facade.
- **T-loop** (F): fluxos do checklist `docs/loop-test.md` percorridos
  pelas telas reais num sandbox (virgem → onboarding → dashboard; restore
  senha certa/errada + cara-crachá; wizard completo + retomada).
- **T-installer**: fresh não contém `prompt_secret` no caminho; saída tem
  `first-run:`; update inalterado; smoke virgin.
- **Gates**: `pytest` completo, `ruff`, `node --check` em todos os `.js`
  novos, `bash -n` nos scripts.
- **E2E manual (checklist)**: fresh real → abrir URL → medidor → senha
  única → dashboard; restore de bundle com senha certa/errada; wizard de
  troca completo + kill no meio (retomada).

## 9. Riscos a confirmar na implementação

1. `initialize_db()` de zero a partir do warmup (arquivo novo + `PRAGMA
   key`) — provar com teste E2E antes de mexer no instalador.
2. Boot do adapter com `ENV_FILE` inexistente (`get_settings`) e sem
   `vault.json` — lifespan em FS-mode já tolera cofre ausente? (verificar
   `adapter/main.py`).
3. Smoke/E2E existentes que pressupõem hash instalado — atualizar os
   guards de teste junto com a mudança do instalador (não depois).
4. `/config/crypto-params` pré-unlock com sessão do bootstrap — confirmar
   que `get_session_id` basta (sim, `system.py:37`) e que o salt existe
   após `initialize` (S1) mas não antes.
5. Recusa explícita: nenhum caminho novo permite derivar/recriar vault
   sob `.aes` existente (invariante v1 F1/F2 preservada — D-f).

## 10. Fase F — cliente transportável + loop nas telas reais (D-h/D-i)

> Pedido do dono: "o web tem uma suposição oculta de SPA no fetch/SSE do
> `lib/pwa-manager.js` — que o transporte seja uma abstração: do web para
> Node é só adaptar o transport. Como ele NÃO existe, faça de modo que
> exista." O arquivo não existia; esta fase o cria com a abstração desde o
> dia 1, **dentro da `ui/` existente** (mesma arquitetura/estilização —
> decisão D-h: sem projeto/servidor paralelo; o loop é o uso das telas
> reais, definido em `docs/loop-test.md`).

1. **`ui/lib/pwa-manager.js` (novo)** — núcleo sem `window`/cookies/baseUrl:
   - `createPwmClient({ transport, matchExpired? })` devolve:
     - `request(path, options)` / `get` / `post` — mesmo contrato do `Api`
       atual (204 → `null`, `err.status`/`err.detail`, barramento de log);
     - `streamSSE(path, body, handlers)` — parse idêntico ao atual
       (EventSource não faz POST; heartbeats `:` ignorados) sobre
       `ReadableStream` — serve browser e Node;
     - `onLog`/`onSessionExpired` por instância; 401 em `/auth/login`
       continua **não** sinalizando expiração.
   - Contrato de transporte (o único ponto que muda por ambiente):
     ```js
     transport = {
       resolve(path) → URL completa,
       fetch(url, init) → Promise<Response>,
     }
     ```
   - Vive em `ui/lib/` (servido pelo mount `/` do adapter — **sem** mudança
     em `adapter/main.py`, sem CORS novo).
2. **`ui/lib/transport-browser.js` (novo)**: `resolve = p => baseUrl + p`;
   `fetch` com `credentials: "include"` (cookies httponly — armadilha nº 6).
3. **`ui/lib/transport-node.js` (novo)**: mesmo contrato com
   `globalThis.fetch` (Node ≥ 18) + cookie jar próprio (parse de
   `getSetCookie()`, `Max-Age=0` deleta, header `Cookie`). "Do web para
   Node = trocar o transport".
4. **`ui/lib/api.js` vira casca** (componentes não mudam): mantém os tokens
   guardados pelo `tests/test_ui_static.py` (branch `5173` → única URL
   absoluta `http://127.0.0.1:8765/api`, `"/api"` same-origin) e re-exporta
   `Api`/`onLog`/`onSessionExpired` do cliente default (transport browser).
5. **`scripts/first-run-node.mjs` (novo)**: mesmo fluxo em Node com
   transport node (prova a porta de Node num só comando — passo opcional do
   loop, não gate do pytest).
6. **`tests/test_ui_static.py`**: asserts de origem (BASE_URL) continuam
   só em `api.js`; asserts de contrato de fluxo (`maybeSessionExpired` ≥ 3,
   `err.status = status`, login-path) passam a valer sobre a **união**
   `api.js` + `ui/lib/pwa-manager.js` — o código migrou, o contrato fica.
7. Ordem de execução: **F.1–F.4 primeiro** (o transporte embasa a UI das
   fases C/D-UI e a prova Node), depois C → D-UI → E → gates finais §8.

## 11. Correção pós-execução — `verify-integrity` barava o boot virgem (2026-10-16)

**Sintoma** (instalação fresh real, instalador novo): installer termina ok
("structure initialized (service + dirs, no secrets)"), mas
`pwa-manager.service` morre no start — journal: recovery sai honesto
(`db_ok: null`, exit 0) e em seguida `db verify-integrity` imprime
`{"ok": false, "quick_check": "missing", "fk_violations": -1}` → `exit 1`
→ ExecStartPre #3 aborta o start (StartLimitBurst=3 → "Start request
repeated too quickly").

**Causa**: o adiamento FS-mode (F2.2) cobre só *DB cifrado sem chave*; não
cobre *DB inexistente*, que com o installer sem senha (Fase A,
`PWM_INIT_STRUCTURE_ONLY`) virou estado legítimo — o DB nasce no boot do
adapter (lifespan `initialize_db()` plaintext) e migra no primeiro unlock.

**Decisão** (dono, 2026-10-16): defer no CLI (`pwm/cli.py::db_verify_integrity`),
espelhando o FS-mode; `verify_integrity()` em `db.py` continua estrita:

| Estado | Comportamento |
|---|---|
| DB ausente/vazio **sem** `vault.json` (virgem) | amarelo `First-run pending: no database yet (created on first unlock)` → **exit 0** (boot segue; DB nasce no unlock/onboarding) |
| DB ausente **com** `vault.json` | **exit 1** honesto — estado suspeito (backup incompleto / DB apagado); integridade não é proveável |

Testes: `test_db_verify_virgin_is_first_run_exit_0` e
`test_db_verify_missing_db_with_vault_fails`
(`tests/test_phase5_cli.py`). Docs: `runtime.md` §First-run,
`operations.md` (troubleshooting "fresh: service did not start").

**Deploy em instalação já existente**: o venv de prod é non-editable →
`systemctl --user reset-failed pwa-manager.service` (unit no start-limit) →
re-executar `./scripts/install-service.sh` (re-pip-install + start).

## 12. Correção pós-execução — router `/api/vault` nunca registrado + saga de troca (2026-10-18)

**Sintoma**: na aba Segurança, o wizard mostrava "Not Found" vermelho e
`GET /api/vault/password-switch/status → 404` — o botão "Revisar troca"
ficava travado.

**Causa**: `adapter/routes/vault.py` (Fase D) existia, mas o router
**nunca foi registrado** em `adapter/main.py` (10 rotas inclusas, `vault`
fora; `git log -S "vault.router"` = vazio). Nenhum teste cobria
`app.routes` nem `/api/vault` — o 404 passou limpo.

**Correção + evolução** (plano `docs/plans/change-master-password-cycle.md`,
decisões do dono): `vault` registrado em `main.py`; guard novo
**`encrypted_profiles`** em `pwm.vault.switch_precondition()` (fonte única
CLI/API) — a troca **não roda com nenhum perfil `.aes`** (D1: vale sempre,
inclusive retomadas); **saga com backup forçado** — UI em 4 passos
(backup → verificação sha256 → nova senha → re-login) e CLI com código de
autorização split (metade A pós-backup, metade B pós-verificação, A+B
digitado unido autoriza a senha nova, agora com teste de força —
`pwm/strength.py`, espelho de `ui/lib/strength.js`); o POST exige
`backup_id` re-verificado no servidor. Testes: `tests/test_vault_api.py`
(7, incl. a regressão do 404) + CLI/UI estáticos atualizados; docs em
api/operations/ui/state-machines.
