# Ciclo v3 de troca — duas senhas (mestra + admin) na troca de senha

> Status: **CONCLUÍDO (2026-10-19)** — §1-§10 código+docs em 2026-10-18
> noite (744 pytest / ruff / node --check + deploy); **§10.4 executada
> pelo dono** (2026-10-19: restore via console → estado verificado 16
> dirs, 0 `.aes`); **§11 (remediação na UI) executada** — 750 pytest / ruff / node --check; deploy `pip install . --no-deps` + restart.
> Origem: incidente real de login
> (2026-10-18, 21:21 — "mesmo ctrl+c, senha incorreta") revelou que o ciclo
> de troca ignora o modelo de DUAS senhas (mestra + admin): a troca muda
> SÓ a mestra, a senha de admin **não tem fluxo de troca nenhuma** (o
> `_write_admin_hash` recusa hash existente — `adapter/routes/setup.py:191`)
> e o login funde os dois gates em UM campo sem dizer qual recusou.
> Decisões fechadas com o dono via entrevista (2026-10-18, noite).
> Antecessores: `change-master-password-cycle.md` (saga + guard, ciclo v2).

## 1. Modelo de duas senhas (estado real do sistema)

| Senha | Onde vive | Como se prova | Como se troca |
|---|---|---|---|
| **Mestra** (cofre) | nunca sai do browser; sentinel `.aes` é o canário | PBKDF2 no browser → `verify_sentinel` | saga (rekey SQLCipher + sentinela; ciclo v2) |
| **Admin** (login) | `ADMIN_PASSWORD_HASH` (bcrypt, `.env` 0600) | `bcrypt.checkpw` no servidor | **NÃO EXISTE** — lacuna |

| Possibilidade | Consequência |
|---|---|
| Admin **replicada** da mestra (senha única, D-d do onboarding) | trocar uma = trocar as duas; o auto-unlock do login é transparente |
| Admin **diferente** da mestra | login OK (admin) + unlock falha (mestra) — a confusão do incidente |

**Incidente reconstruído (determinístico)**: master=nova (saga concluída às
20:14), admin=antiga → o MESMO ctrl+c (a mestra nova) falhou no bcrypt do
login 2× (invisible no journal — sem access log), a senha antiga passou no
login e FALHOU no sentinel (21:21:44), e o paste final passou no UNLOCK
(21:21:48) — a FSM trocou login→unlock sem avisar. Nada de
não-determinismo cripto: gates diferentes, telas diferentes.

## 2. Premissas fechadas (entrevista)

| # | Decisão |
|---|---|
| D-a | **Zero-knowledge impede o servidor comparar** as duas senhas — a checagem "é replicada?" é feita pela PESSOA digitando; a UI verifica as duas de forma real (bcrypt + sentinel) e compara client-side. |
| D-b | **Fluxo dinâmico**: pede a **mestra primeiro** → verifica no sentinel → **aproveita o MESMO input** contra o bcrypt admin: passou nas duas = **senha única** (troca as duas com uma senha nova); falhou no admin = **divergente** → pede a senha de admin → então a decisão (mestra / admin / ambas). Motivo do dono: no onboarding a senha única é tão transparente que a pessoa não sabe que existem 2. |
| D-c | **Troca só de admin = sem saga** (toca só o hash — instantânea; nada do cofre/DB é tocado). |
| D-d | **Prompt da senha antiga SEMPRE** (boa prática, replicada inclusive): mestra via sentinel + admin via bcrypt. |
| D-e | UI compatível com 2 senhas diferentes em TODAS as telas — inclui os fixes do incidente (login honesto + trim de `\r\n`). |

## 3. Backend (`adapter/routes/vault.py` + `pwm/`)

1. **`POST /api/vault/password-switch/verify-admin`** `{admin_password}` —
   JWT (`get_session_id`); `bcrypt.checkpw` contra `ADMIN_PASSWORD_HASH` →
   `{ok: true}` | 401 "Senha de administrador incorreta". **Não re-emite
   sessão** (o `/auth/login` re-emitiria o cookie e mataria a chave da RAM
   da sessão atual — por isso rota própria).
2. **`POST /api/vault/password-switch/verify-master`** `{aes_key_b64}` —
   `verify_sentinel(key)` → `{ok: true}` | 401 "Senha mestra incorreta".
3. **`POST /api/vault/admin-password`**
   `{current_admin_password, new_admin_password}` — JWT; prova da senha
   admin ATUAL (`checkpw`) → sobrescreve o hash no `ENV_FILE` (0600) via
   novo helper `overwrite_admin_hash` (mesmo padrão do `_write_admin_hash`,
   que hoje recusa hash presente) + `get_settings.cache_clear()`.
   401 se a atual não confere. Sessões JWT existentes não são invalidadas.
4. **`POST /password-switch`** ganha `old_aes_key_b64` **obrigatório**
   (b64 de 32 B — o prompt da mestra antiga): `verify_sentinel(old_key)`
   substitui a prova pela sessão; `run_args = (old_key, new_key)`. O
   `get_aes_key` continua como gate de sessão destravada.
5. Guardas mantidos: mudança de MESTRA exige `switch_precondition()`
   (incl. `encrypted_profiles`); mudança de ADMIN não exige guard de
   cofre (não toca no cofre).

## 4. Wizard (saga reorganizada)

Stepper dinâmico (passos pulados conforme o caminho):

1. **Senhas atuais** (sempre): campo mestra → `verify-master` → o MESMO
   string no `verify-admin`: ok → banner "senha única detectada — a troca
   mudará AS DUAS"; falhou → campo "Senha de administrador (atual)" +
   `verify-admin` → decisão (radio): **mestra / admin / ambas**.
   As chaves derivadas ficam na RAM do browser (nada re-digitado).
2. **Backup** (só se mestra/ambas) → igual ciclo v2
   (`/password-switch/backup`).
3. **Verificar** (só se mestra/ambas) → igual ciclo v2.
4. **Nova(s) senha(s)**: replicada → 1 campo (+confirm); divergente
   mestra → mestra nova; divergente admin → admin nova; ambas divergentes
   → dois pares independentes. Checklist de requisitos sempre visível
   (PasswordRequirements; medidor de força em cada).
5. **Conclusão**: mudança de admin **primeiro** (`/vault/admin-password`),
   depois o saga da mestra (o `complete` da troca invalida a sessão —
   `reauth_required` → re-login com a senha nova; admin já trocado).
   Caminho admin-only: sucesso **sem** re-login.

## 5. CLI (`pwm vault change-master-password`) — paridade

1. "Senha mestra (atual)" → sentinel (loop atual).
2. "Senha de administrador (atual)" → `bcrypt.checkpw` direto (o CLI lê o
   hash do `.env` — sem HTTP).
3. Strings iguais → **replicada**: uma senha nova para as duas; diferentes
   → menu: `mestra / admin / ambas` (typer choice).
4. Mestra: saga do backup (metades A/B, código de autorização) + teste de
   força + `run_password_switch`. Admin: re-hash (gensalt) + escrita 0600.
5. Mensagens finais por caminho (mestra → restart do serviço + re-login).

## 6. Fixes do incidente (UI compatível com 2 senhas)

| # | Fix | Onde |
|---|---|---|
| F1 | **Login honesto**: bcrypt OK + auto-unlock 401 → mensagem "Senha de administrador correta — a senha mestre é diferente; informe-a" (hoje mostra o cru "Senha mestre incorreta.", que parece negar o login que acabou de passar) | `ui/stores/auth.js::login` + UnlockView |
| F2 | **Trim de `\r\n`** nas pontas dos campos de senha — só quebra de linha, **nunca espaço** (senha legítima pode conter espaço; CLI por linha nunca tem `\n` — trim de `\n` MELHORA a paridade browser×CLI) | LoginView, UnlockView, SetupView (3 pares), Wizard; helper em `ui/lib/crypto.js`; regra documentada |
| F3 | **Diagnóstico no 401**: contagem de caracteres digitada (client-side) + hint "(se colou, confira o conteúdo do campo)" | LoginView + UnlockView |

## 7. Testes

- **`tests/test_vault_api.py`**:
  - `verify-admin`: ok / errada → 401; não re-emite sessão (cookie intacto);
  - `verify-master`: ok / errada → 401;
  - `/vault/admin-password`: atual errada → 401; correta → hash trocado
    (0600) e login com a nova funciona;
  - `POST /password-switch` sem `old_aes_key_b64` → 409/400; old errada →
    401 (sentinel não confere); old correta → saga completa;
  - caminho **replicada** E2E: admin trocado + mestra trocada com a MESMA
    senha nova (re-login ok);
  - admin-only: hash trocado, cofre/sentinel intactos.
- **CLI**: replicada (as duas trocadas com uma senha), divergente
  mestra-only, admin-only; prompts na ordem mestra→admin.
- **`test_ui_static`**: asserts do wizard (rotas novas, decisão,
  `old_aes_key_b64`), do login honesto (F1) e do trim (F2).
- **Gates**: `pytest`, `ruff`, `node --check` ESM (cópia `.mjs` — o gate
  novo do `test_ui_static`).

## 8. Docs

- `docs/reference/api.md`: rotas novas (verify-admin, verify-master,
  admin-password) + `old_aes_key_b64` obrigatório no POST.
- `docs/reference/operations.md`: modelo de 2 senhas + árvore de decisão
  (replicada/divergente) + troca de admin sem saga.
- `docs/reference/ui.md`: wizard reorganizado + login honesto + trim.
- `docs/reference/state-machines.md`: máquina do login com os dois gates
  e a divergência admin≠mestra (incidente).
- `docs/plans/change-master-password-cycle.md`: ponteiro para este plano.
- `docs/misc-one-pass-tp-rule-them-all.md`: revisar §"senha única" com o
  modelo explícito de 2 senhas.

## 9. Riscos / observações

- A decisão "qual trocar" é client-side (radio) — mas cada troca tem
  PROVA server-side independente (admin: bcrypt da atual; mestra:
  sentinel + guards): um cliente malicioso não pula nenhuma prova.
- Ordem admin→mestra no caminho "ambas": se a mestra falhar depois, o
  admin já está trocado — estado consistente (re-login com o admin novo;
  mestra retomável pela fase gravada).
- `verify-admin` é brute-force-able como o `/auth/login` (localhost,
  mesma exposição — sem rate limit por escopo).
- bcrypt piso/teto: server `min_length=8, max_length=72`; medidor do
  cliente exige ≥10 + 2 classes (mesma regra do onboarding D-d).

## 10. Fix: restore do manager apaga o `.aes` após extração conferida

> Descoberto no diagnóstico do dono (2026-10-18, pós-incidente, antes da
> implementação deste plano): a troca de senha ficou **bloqueada para
> sempre** pelo guard `encrypted_profiles`, e o remédio que o próprio
> guard anuncia **não funciona no código atual**. O dono aprovou o fix
> (2026-10-18, noite): *"esse fix de deletar após confirmar a extração
> era o que eu esperava"*.

### 10.1 Diagnóstico comprovado (só leitura, produção real)

- `data/profiles/` (prod: `~/.local/share/pwa-manager/profiles/`) contém
  **16 `.aes`** — selos das stores de persona criados pelo **lock global
  às 20:14:20 de 2026-10-18**, no mesmo segundo do `reconfirm` da troca
  (journal: `sentinel da chave criado` → `Arquivando perfil <id>: 0
  arquivos` ×16 → `Profile real criptografado` …). Estado **selado
  normal** pós-lock — não é lixo nem corrupção.
- **Conteúdo de cada `.aes` = tar VAZIO** (`10240 bytes` = tar de 0
  arquivos; journal `0 arquivos, 0.0 MB` ×16). As mesmas 16 personas
  estavam vazias desde a migração v1→v2:
  `backups/legado-persona-vazio-20261006/` guarda **os mesmos 16 ids**
  como archives de 49 B (overhead idêntico: `10289 - 10240 = 49`).
  Os dados reais das personas vivem no **DB** (intacto, re-chaveado) e
  nos **perfis reais** (94 dirs em `~/.local/share/firefoxpwa/profiles/`,
  todos restaurados às 20:18) — esses `.aes` não carregam dado nenhum.
- `switch_precondition()` confirmado ao vivo: `reason=encrypted_profiles`
  com os 16 `.aes` — o wizard da troca está bloqueado AGORA.

### 10.2 O trap (inconsistência guard × restore)

| Fato | Prova |
|---|---|
| O guard conta TODOS os `.aes` dos dois namespaces, **com ou sem dir coexistente** | `pwm/vault.py:254-266` (`archived_profiles` = glob puro) |
| O hint do guard manda **"desbloqueie/restaure todos os perfis"** | `pwm/vault.py:390-398` |
| O restore do namespace manager **NÃO apaga o `.aes`** após extração conferida | `pwm/session.py:245` ("o archive só é lido, nunca apagado aqui") + nenhum `unlink` de `.aes` em `restore_profile` |
| O restore do namespace REAL **apaga** o `.aes` após conferência | `pwm/session.py:607` (`unlock_profile`, F11-D2) |
| Resoluções de `pending_decrypt` (dir + `.aes`) só **re-selam** ("completo", `sync.py:310-322`) ou **descartam o dir** ("descartar") | `sync.py:310-336` — nenhum caminho promove "dir e dropa o `.aes`" |
| Resultado | restore → `dir + .aes` → guard **continua bloqueado** + sync cria `pending_decrypt` ×16; "completo" re-sela (bloqueado), "descartar" volta a selado (bloqueado) — **loop fechado: nenhum fluxo sanctionado pela UI desbloqueia a troca** |

Contrato desejado (hint já promete): após restore, cada persona existe
como **diretório apenas** → `archived_profiles()` vazio → guard passa →
`pending_decrypt` nunca persiste.

### 10.3 Desenho do fix

1. **`restore_profile` (`pwm/session.py`, namespace manager)**: apagar o
   `.aes` (`aes_path.unlink()`) **depois** da extração conferida
   (`tmp.replace(dest)` + manifesto do blob conferido) — paridade
   exata com `unlock_profile` (F11-D2): o `.aes` só sai DEPOIS de o
   diretório estar completo e conferido; falha na extração preserva o
   `.aes` (I3 intacto — a única cópia não morre sem prova).
2. **`_switch_decrypt` (`pwm/vault.py:584`)**: continua idempotente —
   com o fix, restaurar consome o `.aes`, então o guard do chamador
   enxerga 0 `.aes` após o restore; nada muda no contrato.
3. **`switch_precondition` hint**: ajustar o texto para os DOIS
   namespaces ("restaure todos os perfis — reais (firefoxpwa) e cópias
   do manager") — hoje menciona só "firefoxpwa".
4. **`lock_all` / `archive_profile`**: nada muda (o re-selo continua
   re-criptografando o dir sobre o `.aes` — caminho normal de lock).
5. **Não fazer**: mudar `archived_profiles()` para ignorar `.aes` com
   dir coexistente — deixaria `pending_decrypt` persistir como estado
   "normal", quebrando a semântica da anomalia (recusado).

### 10.4 Migração do estado atual (produção, 16 `.aes` vazios)

Plano B aprovado como ponte (sem esperar o deploy do fix): usar o fluxo
sancionado de restore e, na sequência, **mover** (nunca apagar) os 16
`.aes` para `backups/` — mesmo mecanismo do `legado-persona-vazio-20261006`:

1. `POST /actions/restore` `{all: true}` (ou restauração por persona na
   UI) → nasce `dir + .aes` (16×).
2. Mover os 16 `.aes` → `backups/legado-persona-vazio-20261018/`
   (reversível; conteúdo = tar vazio, mas I3 é regra, não exceção).
3. Estado resultante: 16 dirs (vazios, legacy) + 0 `.aes` em
   `data/profiles/` → sync sem anomalia, guard desbloqueado, wizard
   utilizável.

Com o fix (10.3) implantado, os passos 1-2 passam a ser apenas o passo 1
(o `.aes` já sai sozinho) — o Plano B fica obsoleto e vira história.

### 10.5 Testes do fix

- **`tests/test_restore.py`** (ou novo arquivo): restore de store manager
  → dir criado E `.aes` removido; extração que falha (tar corrompido) →
  `.aes` PRESERVADO (I3) e dir temporário limpo; dir-alvo já existente →
  noop sem tocar no `.aes`.
- **`tests/test_vault_api.py`**: após restore, `switch_precondition()`
  NÃO retorna `encrypted_profiles`; com `.aes` selado (sem dir) o guard
  AINDA bloqueia.
- **`tests/test_sync*.py`**: após restore, `run_sync()` não sinaliza
  `pending_decrypt` para a store restaurada.
- **Gates**: `pytest`, `ruff`.

### 10.6 Docs do fix

- `docs/reference/operations.md`: ciclo de vida da store de persona
  (dir ⇄ `.aes`) com a simetria restore↔lock dos dois namespaces.
- `docs/reference/ui.md`: hint do guard corrigido.
- `docs/plans/change-master-password-cycle.md`: ponteiro para §10 deste
  plano (o guard do ciclo v2 assume restore consumidor de `.aes`).

## 11. Remediação na UI — 2 botões do check da aba Segurança (CONCLUÍDO)

> Origem (dono, 2026-10-19): *"depender só da CLI é considerado erro, a
> UI tem que ser equivalente"* — e detalhou o desenho: o check da aba
> Segurança deve ter DOIS botões (um "descriptografar tudo" no espírito
> do modo de instalação; outro "restaurar AES legados" condicionado).
> Contexto: §10.4 executada pelo dono no mesmo dia (restore via console:
> estado verificado = 16 dirs, 0 `.aes` em `profiles/`, guard limpo) —
> mas só foi possível com `fetch`/CLI passados pelo agente. O hint do
> guard manda "restaure todos os perfis" e **nenhum botão da UI chama
> `POST /actions/restore`**: o caminho sancionado não está exposto na
> interface. Esta seção fecha o gap.
> **Executado (2026-10-19)**: gates verdes — 750 pytest (+6 novos) /
> ruff / node --check; deploy `pip install . --no-deps` + restart.
> §11.5 confirmada pelo dono ao executar: refino do A (`sites_sealed > 0`)
> e ancoragem em `encrypted_profiles` saíram como especificado em §11.2.

### 11.1 Diagnóstico (só leitura)

| Fato | Onde |
|---|---|
| Painel de bloqueio só GUIA: `pre.hint` + `pre.reason` + "Verificar de novo" — zero ação remediadora | `ui/components/ChangePasswordWizard.js:415-421` |
| Status não informa qual remédio está disponível | `adapter/routes/vault.py:167-179` → `{active, stage, preconditions}` |
| `encrypted_profiles` é SEMPRE a primeira precondição → âncora segura para os botões | `pwm/vault.py:390` |
| Namespace **real** (`firefoxpwa/profiles/` ⇄ `data/real-profiles/*.aes`): gerido pelo APPLY — site com persona DESATIVADA fica selado por design (inativo → cifrado) | `lock_profile`/`unlock_profile`, `pwm/effective.py:504-558` |
| Namespace **manager** (`data/profiles/*.aes`): selado no logout, o apply NUNCA toca — só `restore_all` consome. É o "AES legado" | `secure_lock`, `pwm/session.py:622+`; `restore_all` `pwm/session.py:343` |
| Backend do botão 2 JÁ existe | `POST /actions/restore {all:true}` — `adapter/routes/actions.py:27-46` |
| Descriptografa+libera sites via SSE JÁ existe | `store.runApply()` → `/actions/apply` → `converge_state` |
| Padrão de mutação de persona = `UPDATE + publish_config() + _request_reconcile()` | `adapter/routes/personas.py:213-228` (toggle) |
| Finish do apply limpa o flag de reconcile (precondição `pending` não fica presa) | `pwm/effective.py:174` |

### 11.2 Design

O `status` ganha bloco `remediation` (fonte única ao lado de
`switch_precondition` — nova `remediation_state()` em `pwm/vault.py`):

```json
"remediation": {
  "sealed_real": 0,
  "sealed_manager": 16,
  "sites_sealed": 0,
  "sites_decrypted": true,
  "can_decrypt_all": false,
  "can_restore_legacy": true
}
```

Derivação:
- `sealed_real` / `sealed_manager` = glob dos dois namespaces;
- `sites_sealed` = `SELECT DISTINCT profile_id FROM sites` com
  `profiles_io.archive_path(pid)` existente (perfil real do site selado);
- `sites_decrypted = sites_sealed == 0`;
- `can_decrypt_all = sites_sealed > 0` (há site de fato a descriptografar);
- `can_restore_legacy = sites_decrypted && (sealed_real + sealed_manager > 0)`.

Fluxo no painel de bloqueio — renderizado **somente** quando
`pre.reason === 'encrypted_profiles'`:

1. **"Descriptografar tudo"** (`:disabled="!rem.can_decrypt_all || remedyBusy"`):
   `POST /personas/enable-all` (novo) → `store.runApply()` → `loadStatus()`.
   Efeito modo instalação: TODAS as personas `enabled=1` (persistente —
   requisito declarado), config republicada, reconcile aplicado via SSE
   (progresso na Atividade) → todos os sites descriptografados e liberados.
2. **"Restaurar AES legados"** (`:disabled="!rem.can_restore_legacy || remedyBusy"`;
   hint quando disabled: "disponível quando todos os sites estiverem
   descriptografados"): `POST /actions/restore {all:true}` → `loadStatus()`.

Propriedades do desenho:
- **Mutuamente exclusivos por construção**: com site selado, B está
  disabled; quando B habilita, os selos restantes são legado/orfãos —
  exatamente os que o `restore_all` alcança e o apply não toca.
- Sequência A → B → guard passa → wizard segue. Re-selo não volta: A
  deixou tudo ativo (nada inativo para o próximo apply cifrar).
- Com 0 selos `pre.ok=true` → painel e botões somem.
- Sem CLI, sem console — a equivalência exigida pelo dono.

### 11.3 Alterações por arquivo

| # | Arquivo | Mudança |
|---|---|---|
| 1 | `pwm/vault.py` | nova `remediation_state() -> dict` (glob dos 2 namespaces + query de sites → `archive_path().exists()` por perfil) |
| 2 | `adapter/routes/vault.py` | `password_switch_status` inclui `"remediation"` (`asyncio.to_thread`) |
| 3 | `adapter/routes/personas.py` | `POST /api/personas/enable-all`: `UPDATE personas SET enabled = 1, updated_at = CURRENT_TIMESTAMP WHERE enabled = 0` + `publish_config()` + `_request_reconcile()` → `{status, enabled, reconcile_pending}` (idempotente; mirror do toggle, dep `get_aes_key`) |
| 4 | `ui/components/ChangePasswordWizard.js` | bloco de remediação no template `pre && !pre.ok` (gate `encrypted_profiles`): 2 botões + `remedyBusy` + spinners + `loadStatus()` pós-ação; import `useDashboardStore` (padrão do `InstallModeToggle`) |
| 5 | `tests/test_vault_api.py` | status com `remediation`; `can_restore_legacy` false com site selado / true com só legado |
| 6 | `tests/test_personas_api.py` | `enable-all`: ativa tudo, idempotente (2ª chamada `enabled: 0`), `reconcile_pending: true` |
| 7 | `tests/test_ui_static.py` | strings dos 2 botões, chamadas `/personas/enable-all` e `/actions/restore`, binding `:disabled` de B, gate `encrypted_profiles` |
| 8 | Docs | `reference/api.md` (bloco `remediation` + `enable-all`), `reference/ui.md` (linha do wizard), `reference/operations.md` (remediação via UI — sem dependência de CLI) |

### 11.4 Efeito colateral declarado

O botão 1 é **persistente**: todas as personas ficam `enabled=1` depois
da ação (requisito: "ativa todas as personas e libera todos os sites —
requisito para a troca de senha"). Persona desativada depois volta a
selar seu site no próximo apply — coerente com o guard, e
`can_decrypt_all` reabre o botão nesse cenário.

### 11.5 Pendências de confirmação (dono) — resolvidas: "execute o plano" adotou o design de §11.2

1. Refino do botão A: habilitar **só** quando `sites_sealed > 0`
   (evita reativar personas à toa num bloqueio só-de-legados).
2. Ancoragem dos botões: **somente** no bloqueio `encrypted_profiles`
   (não em `profiles_in_use`, `pending`, etc., cujos remédios são outros).

### 11.6 Gates

`pytest` + `ruff` + node --check → deploy `venv/bin/pip install
. --no-deps` + `systemctl --user restart pwa-manager.service`.
