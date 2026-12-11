# Vault & Backup v4 — lock de manutenção, snapshot de backup e recuperação

Status: **EXECUTADO (2026-12-11)** — backend `dd777d8`; CLI `c61bb27`; UI
`7b5b75a`. A especificação abaixo foi implementada e coberta pela suíte
completa, `ruff` e `mypy`.

Origem: revisão do fluxo de troca de senha da aba **Segurança** e do passo de
backup, com as decisões do dono registradas ao longo da conversa. O plano
estende `docs/plans/change-master-password-cycle-v3.md` e
`docs/plans/vault-n-backup-v3.md`; não substitui o motor de fases
(`run_password_switch`), apenas o cerca com lock, snapshot, recuperação e
restore.

Pré-requisito já corrigido: o wizard expunha `backup`/`verified` no template
sem retorná-los do `setup()` e o passo “Verificar” ficava em branco após o
`POST /vault/password-switch/backup` (`commit bbec001`). Este plano assume essa
correção e trata dos gaps de robustez que sobraram.

## 1. Problema

O fluxo atual garante parte dos gates, mas ainda permite:

1. **Concorrência**: `_switch_lock` serializa apenas trocas; `profile_ops` é
   por operação. Apply/lock, mutações de personas/sites/scripts e setup restore
   podem intercalar entre o POST e as fases.
2. **Backup auto-referente**: `verify_pre_switch_backup` confere o backup
   contra o próprio manifest. Um backup antigo (A/B) ou um C criado antes de
   uma alteração passa; não há comparação com o estado atual.
3. **`all` fora do backup**: `export_personas` exclui o balde `all` e sites
   órfãos; um site só em `all` não entra no backup e não há aviso.
4. **Identidade só no cliente**: o POST da mestra prova a mestra antiga no
   sentinel, mas não exige prova da admin. A admin pode ser trocada antes da
   mestra e ficar parcial em caso de falha.
5. **Sentinel obsoleto após rekey**: o sentinel antigo pode sobreviver a um
   crash entre o rekey e o reconfirm, apontando para uma chave que não abre mais
   o DB.
6. **Restore manual**: o backup pré-troca não tem restore guiado; o import é
   merge, não repõe o estado exato.
7. **Sessão curta**: uma manutenção longa pode começar com segundos de sessão;
   não há gate de atenção nem renovação.
8. **Sem `operation_id`/latest**: qualquer `pre-switch-*` é aceito; não há
   vínculo entre o backup, a operação e o estado atual.

## 2. Decisões

| # | Decisão | Racional |
|---|---|---|
| D1 | **Lock de manutenção em arquivo + `flock`** (`DATA_DIR/.maintenance.lock`) | O DB é SQLCipher, fica bloqueado antes do unlock e é re-chaveado no meio da troca; o lock não pode morar no DB. `flock` cai junto com o processo. |
| D2 | **`runtime_id`/`operation_id`/`generation`** no lock e no marker | `runtime_id` nasce no start do serviço; `operation_id` nasce no backup; `generation` é o fencing/observabilidade. Start novo detecta lock antigo; retry idempotente. |
| D3 | **Marker separado do lock** (`DATA_DIR/.maintenance-state.json`) | O lock é exclusão mútua; o marker é o estado de recuperação que precisa sobreviver ao crash e ao start. O start limpa o lock, não o marker. |
| D4 | **Guard central em todas as mutações** | Q7: tudo que pode alterar perfis, DB, personas/sites/scripts, addons, setup restore e lock de shutdown é bloqueado durante manutenção/recuperação. Leitura/status liberados. |
| D5 | **Sessão em janelas de 15 min** | Cada renovação/re-login abre **nova janela de 15 min**; não há teto absoluto entre renovações. O que não existe é lock de 30 min. |
| D6 | **10 min é gate de atenção no início, não limite** | Se restarem menos de 10 min ao clicar “Continuar”, mostrar modal e exigir re-login antes de criar o backup. O usuário decide dar atenção. |
| D7 | **Renovação silenciosa no POST** | Se a sessão chegar ao POST com menos de 10 min, renovar para uma nova janela de 15 min sem modal. Só sessão já expirada pede re-login. |
| D8 | **Snapshot canônico + `state_sha256`** | Comparar personas, sites por persona, scripts + prefs, `all_enabled` e vínculo de profiles; ignorar `exported_at` e `profiles.state`. |
| D9 | **Latest da operação, não latest global** | O backup C carrega `operation_id`; o ponteiro `pre-switch-latest` aponta o C da operação. A/B de tentativas anteriores → `backup_not_current`, mesmo com conteúdo igual. |
| D10 | **Hard block para stale/corrompido** | Conteúdo divergente (`backup_stale`), backup antigo (`backup_not_current`) ou C corrompido bloqueiam; sem override na UI nem `--force` no CLI. Exige novo backup. |
| D11 | **Sites sem persona: aviso + checkbox** | `unlinked_sites` no status/backup/verify; checkbox “Continuar sem vincular” no backup e no POST, exigido server-side. Export continua sem `all`. |
| D12 | **`temp-new` conta como persona real** | Só sites sem vínculo com persona além de `all` entram no aviso. `temp-new` é uma persona real criada quando `all` está desabilitado; não é tratada como sintética. |
| D13 | **Remover sentinel antes do rekey** | Invariante: sentinel presente abre o DB atual; sentinel ausente é estado intermediário válido. Nunca existe sentinel antigo depois do rekey. |
| D14 | **Recuperação sem sentinel** | Crash deixa sentinel ausente; o unlock com a mestra que abre o DB recria o sentinel; marker `interrupted` mostra “manutenção interrompida”; UI/CLI oferecem Retomar/Cancelar. |
| D15 | **Admin dentro do lock + `env.bak`** | O POST combinado prova a admin atual server-side, grava a nova admin e executa a mestra no mesmo lock. `env.bak` (hash bcrypt antigo, 0600) fica no backup para rollback em falha tratada e no one-click restore. |
| D16 | **Copy de falha por fase** | Antes do rekey: senhas anteriores. Depois do rekey: nova mestra; admin anterior. Fase desconhecida: “use a mestra que abre o banco”. Remover a frase “o cofre fica na senha ANTIGA”. |
| D17 | **One-click restore com replace** | Após `failed`: preview + digitar `RESTAURAR`; integridade + latest da operação, sem exigir igualdade com o estado atual; replace de personas/scripts + `env.bak` + `all_enabled`; preserva `all`, `temp-new`, sites unlinked e `desktop_files`. |
| D18 | **Descartar remove só o vínculo guiado** | Typed `DESCARTAR`; marker limpo; backup C e `env.bak` permanecem no disco; nova troca liberada; sem restore guiado. |
| D19 | **CLI com paridade** | `resume-pre-switch`, `restore-pre-switch`, `discard-pre-switch`; `change-master-password` recusa com marker pendente. |
| D20 | **`failed`/`interrupted` bloqueiam mutações** | Nova troca, só admin, novo backup, personas/sites/scripts, addons, setup restore e lock de shutdown bloqueados; leitura/status, unlock, restore, discard e resume permitidos. |
| D21 | **Restore não reverte o DB** | Depois do rekey, o DB continua na nova mestra; o restore repõe dados e admin anterior, não a chave. A UI diz isso explicitamente. |
| D22 | **Backup pré-troca continua plaintext e sem mestra** | A checagem de mestra só existe em bundle de cofre (`.tar.gz` com `vault.json`/`.aes`). Para o pré-troca, o gate é conteúdo + `salt_fp` + latest. |

## 3. Modelo de estados

### 3.1 Lock

```
livre ──acquire(10s)──▶ ativo ──heartbeat(2min)──▶ ativo
  │                        │
  │                        ├─ sucesso ─▶ libera + marker completed
  │                        ├─ falha tratada ─▶ libera + marker failed
  │                        ├─ cancel < rekey ─▶ libera + marker cancelled
  │                        └─ crash/restart ─▶ flock cai; marker interrupted
  └─ timeout ─▶ 409 maintenance_locked (dono/fase)
```

Parâmetros:

| Parâmetro | Valor |
|---|---|
| Aquisição | 10 s |
| Lease/TTL | 10 min |
| Heartbeat | 2 min |
| Duração máxima | 15 min |
| Roubo de lock vivo | proibido |

O start do serviço tenta `LOCK_EX|LOCK_NB`:

- conseguiu: não há dono vivo; lê o JSON, detecta `runtime_id` antigo e limpa o lock;
- não conseguiu: há processo vivo; não limpa; o fluxo devolve 409.

O `flock` libera na morte do processo; o lease é metadado/observabilidade, não
uma janela de 10 min de espera. Se o processo estiver vivo e travado, o máximo
de 15 min aborta e libera; reiniciar resolve.

### 3.2 Marker

Arquivo `DATA_DIR/.maintenance-state.json` (0600), separado do lock:

```json
{
  "state": "active|completed|cancelled|interrupted|failed|restored|discarded",
  "operation_id": "uuid",
  "backup_id": "pre-switch-...",
  "phase": "prepared|decrypt|rekey|reconfirm",
  "rekey_done": false,
  "admin_changed": false,
  "env_bak": "pre-switch-.../env.bak",
  "started_at": "ISO",
  "updated_at": "ISO",
  "failure": {"phase": "rekey", "error": "..."}
}
```

Transições:

| Estado | Entrada | Saída | UI |
|---|---|---|---|
| `active` | POST inicia a manutenção | sucesso/falha/crash | progresso; mutações bloqueadas |
| `completed` | sucesso | limpa marker | re-login; perfis seguem descriptografados |
| `cancelled` | cancel antes do rekey | limpa marker | senhas anteriores |
| `interrupted` | start com marker `active` e sem lock vivo | Retomar/Cancelar | “manutenção interrompida” |
| `failed` | exceção tratada | Restaurar/Descartar | copy por fase; mutações bloqueadas |
| `restored` | one-click restore | limpa marker | nova troca liberada; DB na mestra atual |
| `discarded` | typed `DESCARTAR` | limpa marker | backup/env.bak permanecem; nova troca liberada |

`active`/`interrupted`/`failed` bloqueiam **todas as mutações**. Leitura/status,
unlock, restore, discard e resume são permitidos. O atalho “só admin” também é
bloqueado nesses estados.

### 3.3 Fases da troca

```
POST:
  renew silencioso se necessário
  → acquire lock
  → recheck preconditions
  → snapshot/latest/content compare
  → prova admin + mestra
  → grava env.bak / troca admin (se incluída)
  → remove sentinel
  → decrypt (no-op; metadados)
  → rekey SQLCipher
  → reconfirm (cria sentinel novo)
  → libera lock / marker completed
```

A ordem `remove sentinel → rekey → reconfirm` é deliberada: nunca existe
sentinel antigo com DB novo. O DB é a fonte de verdade do unlock quando o
sentinel está ausente.

## 4. Arquivos e formatos

### 4.1 Lock

`DATA_DIR/.maintenance.lock` — `flock` + JSON:

```json
{
  "runtime_id": "uuid do start do serviço",
  "operation_id": "uuid",
  "generation": 42,
  "owner": "adapter|cli",
  "pid": 1234,
  "boot_id": "...",
  "operation": "password_switch",
  "phase": "decrypt|rekey|reconfirm",
  "state": "active",
  "acquired_at": "ISO",
  "heartbeat_at": "ISO",
  "expires_at": "ISO",
  "backup_id": "pre-switch-..."
}
```

### 4.2 Marker

`DATA_DIR/.maintenance-state.json` — ver §3.2. O start lê o marker para
classificar `active` como `interrupted`; não apaga o marker.

### 4.3 Latest do backup

`DATA_DIR/backups/pre-switch-latest.json` (0600):

```json
{
  "operation_id": "uuid",
  "backup_id": "pre-switch-...",
  "created_at": "ISO"
}
```

O servidor grava no `POST /password-switch/backup`; um novo backup supersede o
anterior. O verify/POST exigem que o `backup_id` seja o latest da operação.

### 4.4 Diretório do backup

`DATA_DIR/backups/pre-switch-<timestamp>-<hex>/` (0700):

| Arquivo | Conteúdo |
|---|---|
| `personas.json` | `pwm-personas` com personas, sites vinculados e `profiles` (sem `all`) |
| `scripts.json` | `pwm-scripts` com scripts e `prefs` |
| `manifest.json` | `backup_id`, `operation_id`, `created_at`, `salt_fp`, `state_sha256`, `counts`, `files` (sha256/contagem), `acknowledge_unlinked`, `unlinked_sites` |
| `env.bak` | hash bcrypt da admin anterior (0600) |

O manifest precisa ser validado: `manifest`/`files` dicionários, `personas.json`
e `scripts.json` presentes, payload dicionário, contagens/listas válidas. JSON
válido mas estruturalmente inválido → `backup_corrupt` (409), não 500.

## 5. Snapshot canônico e comparação

### 5.1 Conteúdo

Uma única transação/connection para personas e scripts; nada de duas leituras
separadas que possam capturar estados diferentes.

Payload canônico:

```json
{
  "personas": [{"id", "name", "enabled", "sort_order", "site_ids"}],
  "sites": [{"app_id", "name", "url", "icon_url"}],
  "profiles": [{"app_id", "profile_id"}],
  "all_enabled": true,
  "scripts": [{"id", "title", "description", "prefs", "sort_order"}]
}
```

Regras:

- ordenar listas por id/app_id; `site_ids` ordenado;
- ignorar `exported_at`;
- ignorar `profiles.state` (runtime); comparar só o vínculo `app_id → profile_id`;
- `all` e sites só em `all` **não** entram no snapshot;
- `temp-new`, se existir, é persona real e entra no snapshot.

`state_sha256 = sha256(json_canônico)`.

### 5.2 Comparação

`compare_backup_to_current(backup_id)` devolve:

- `ok`;
- `backup_counts` × `current_counts` (personas, sites, profiles, scripts);
- `differences`: listas de personas/sites/scripts adicionados, removidos ou
  alterados (nome, enabled, sort_order, `site_ids`, `prefs`);
- `unlinked_sites` atuais;
- `backup_created_at`, `operation_id`, `salt_fp`.

No `/verify-backup` (preview) e no `/password-switch` (autoritativo, sob lock):

- `backup_not_current` se não for o latest da operação;
- `backup_wrong_installation` se `salt_fp` divergir;
- `backup_corrupt` se manifest/arquivos inválidos;
- `backup_stale` se `state_sha256` divergir.

Sem override: conteúdo divergente exige **novo backup**. A UI mostra o diff
resumido (contagens + nomes, detalhes expansíveis), nunca só “Backup
verificado”.

## 6. Sessão e renovação

- TTL: 15 min por janela; cada renovação/re-login abre nova janela.
- Gate de atenção: no “Continuar” (caminho principal), se restarem < 10 min,
  modal bloqueante; não cria backup.
- Renovação silenciosa: no POST, se restarem < 10 min, renova para nova janela
  de 15 min; se já expirou, re-login.
- Expiração durante o switch: o switch continua no servidor; SSE termina; ao
  final, re-login. Abortar no meio do rekey é proibido.
- Lock máximo: 15 min; se estourar, aborta/libera e gera `failed`.

`POST /api/auth/renew` (proposta):

```http
POST /api/auth/renew
{ "min_remaining_seconds": 600 }
→ 200 { "expires_in": 900, "extended": true }
→ 409 { "reason": "session_renewal_required", "remaining_seconds": X }
```

Requisitos: JWT válido + chave da sessão (`get_current_session`); reemite o
cookie com o mesmo `sub`/chave e `exp = now + 15min`; atualiza o TTL do store.
Não cria nova sessão/chave.

Copy do modal (aprovada):

> **Renove a sessão para continuar a troca**
>
> Para garantir o ciclo de verificação e manutenção, pedimos que você renove a
> sessão do PWA Manager. Feche todos os PWAs e dê atenção à troca de senha para
> evitar perda de dados sensíveis ou relevantes.
>
> A sessão atual tem **X min** restantes; o mínimo para iniciar a manutenção é
> **10 min**.

Botões: **Entrar de novo e renovar** / **Cancelar**. Após o login, volta para a
aba Segurança e mostra “Sessão renovada. Comece a troca novamente.” O wizard
recomeça em “Senhas atuais”; o backup C antigo não é reaproveitado.

## 7. Sentinel, rekey e recuperação

### 7.1 Ordem e invariantes

1. `switch_precondition` exige sentinel presente (para uma troca nova).
2. O POST prova `old_aes_key_b64` no sentinel.
3. O switch **remove** o sentinel (delete; `.bak` não é auto-restaurado).
4. Fase `decrypt` (no-op com 0 `.aes`; desela metadados).
5. Fase `rekey` (`rekey_database(new_key)`, atômica via tmp+replace).
6. Fase `reconfirm` cria o sentinel novo.
7. Sucesso limpa o estado.

Invariante: **sentinel presente ⇒ abre o DB atual**. Sentinel ausente é estado
intermediário válido; o unlock verifica o DB e recria com a chave correta.

Janelas:

| Crash | DB | Sentinel | Recuperação |
|---|---|---|---|
| antes do rekey | antigo | ausente | unlock com a mestra antiga recria |
| durante/depois do rekey | novo | ausente | unlock com a nova mestra recria |
| depois do reconfirm | novo | novo | estado completo; relogin |

Não existe `.bak` automático: o sentinel antigo pode apontar para a chave
errada. Se um `.bak` for mantido para diagnóstico, nunca é usado pelo unlock.

### 7.2 Retomada sem sentinel

Com `vault.mode == "password_switch"` e sentinel ausente:

- `switch_precondition` não retorna `no_sentinel` para uma **retomada**; uma
  troca nova continua bloqueada;
- o status lê o marker e mostra “manutenção interrompida”;
- o unlock com a mestra que abre o DB recria o sentinel;
- a UI oferece **Retomar manutenção** / **Cancelar manutenção**;
- o CLI faz o mesmo via `pwm vault resume-pre-switch` / `discard-pre-switch`.

### 7.3 Copy de falha

Remover a frase atual “o cofre fica na senha ANTIGA”. Usar:

- antes do rekey: “A troca falhou antes do rekey. As senhas continuam as
  anteriores. A admin foi restaurada.”
- depois do rekey: “A troca falhou depois do rekey. O banco já está cifrado com
  a nova mestra; use a nova mestra para desbloquear. A admin foi restaurada
  para a anterior.”
- fase desconhecida: “A troca falhou; use a mestra que abre o banco. A admin
  foi restaurada para a anterior.”

A UI e o relatório do CLI usam a mesma fonte de fase. Nunca afirmam “senha
anterior” sem qualificar.

## 8. Sites sem persona

`unlinked_sites` = sites sem vínculo com persona além de `all`:

```sql
SELECT s.app_id, s.name, s.url
FROM sites s
WHERE NOT EXISTS (
  SELECT 1 FROM persona_sites ps
  WHERE ps.app_id = s.app_id AND ps.persona_id != 'all'
)
ORDER BY s.name;
```

- `temp-new` conta como persona real; não entra no aviso.
- O export de personas continua sem `all`; nenhuma mudança de comportamento.
- O aviso aparece no status, no backup e no verify, **antes** de criar o
  backup.
- Checkbox “Continuar sem vincular esses sites” (soft gate) no backup e no
  POST; o servidor exige `acknowledge_unlinked` se a lista atual não estiver
  vazia (`409 unlinked_sites_required`).
- Se o usuário vincular os sites depois do backup, o snapshot muda e o backup
  fica `backup_stale`; novo backup.
- Se um site só em `all` for adicionado depois do backup, o snapshot não muda;
  o aviso é atualizado no verify/POST.

Copy:

> **Sites sem persona não entram no backup.** Os sites X, Y e Z não têm persona
> vinculada; eles não são criptografados, mas não serão restaurados a partir
> deste backup. Vincule-os em Personas ou marque “Continuar sem vincular”.

## 9. Admin, env.bak e partial failure

- O caminho principal grava a admin **dentro do lock**, no mesmo POST da
  mestra; o servidor exige a senha admin atual (bcrypt) e re-hasheia a nova.
- `env.bak` (0600) guarda o hash bcrypt anterior no diretório do backup.
- Falha tratada: restaurar `env.bak`; a UI diz que a admin voltou à anterior.
- Falha antes do rekey: mestra anterior; depois do rekey: mestra nova.
- O one-click restore repõe `env.bak`; o “só admin” continua fora do lock em
  operação normal e é bloqueado durante manutenção/recuperação.
- O atalho “só admin” não precisa do gate de 10 min; é instantâneo. Se a sessão
  estiver expirada, falha e pede re-login.

## 10. Restore, discard e resume

### 10.1 `interrupted`

- UI: **Retomar manutenção** / **Cancelar manutenção**.
- Retomar usa o marker/backup da operação; não cria troca nova.
- Cancelar limpa o marker; não faz rollback; as senhas são as anteriores se o
  rekey não ocorreu; se ocorreu, a mestra é a nova.

### 10.2 `failed`

- UI: **Restaurar backup** / **Descartar falha e continuar**.
- Enquanto `failed`: nova troca, só admin, novo backup e todas as mutações
  bloqueados; leitura/status liberados.
- Restore:
  - usa o `backup_id` do marker, não o latest global;
  - valida integridade + latest da operação; **não** exige igualdade com o
    estado atual;
  - preview com contagens/diff; typed `RESTAURAR`;
  - replace de personas/scripts + `env.bak` + `all_enabled`;
  - preserva `all`, `temp-new`, sites unlinked e `desktop_files`;
  - **não** reverte o DB para a mestra antiga; o DB continua na mestra atual;
  - limpa o marker; libera nova troca.
- Descartar:
  - typed `DESCARTAR`;
  - remove só o vínculo guiado (marker);
  - backup C e `env.bak` permanecem no disco;
  - nova troca liberada; sem restore guiado.

### 10.3 CLI

- `pwm vault change-master-password` recusa com marker `active`/`interrupted`/
  `failed`.
- `pwm vault resume-pre-switch` — marker `interrupted`.
- `pwm vault restore-pre-switch` — marker `failed`; preview + typed
  `RESTAURAR`; mesmo replace da UI.
- `pwm vault discard-pre-switch` — typed `DESCARTAR`; remove só o vínculo.
- O CLI adquire o mesmo lock de manutenção e respeita o guard.

## 11. Guard de mutações

Durante `active`/`interrupted`/`failed`, bloquear:

- apply/lock/unlock/restore de perfis e `lock_all`;
- personas, sites, scripts (CRUD/import/export que mute);
- addons (install/capture/policy/rollback);
- setup restore;
- lock de shutdown;
- nova troca, só admin e novo backup;
- qualquer comando CLI que mute.

Permitir:

- leitura/status/listagens;
- unlock (para recuperação);
- restore/discard/resume da manutenção;
- login/logout de sessão.

`profile_ops` continua sendo o lock de operações de arquivo; o lock de
manutenção é uma camada acima, checada por todas as rotas e comandos. Um
caminho que não checa o guard é um bug de cobertura.

## 12. API (proposta)

| Rota | Contrato |
|---|---|
| `POST /api/auth/renew` | `{min_remaining_seconds}` → `{expires_in, extended}`; 409 `session_renewal_required` |
| `GET /api/vault/password-switch/status` | preconditions + `maintenance` (state/phase/operation_id) + `unlinked_sites` + `latest_backup` |
| `POST /api/vault/password-switch/backup` | `{acknowledge_unlinked?}` → `{backup_id, operation_id, dir, created_at, counts, unlinked_sites}`; 409 `unlinked_sites_required` |
| `POST /api/vault/password-switch/verify-backup` | `{backup_id}` → `{ok, operation_id, created_at, backup_counts, current_counts, differences, unlinked_sites}`; 409 `backup_not_current`, `backup_stale`, `backup_corrupt`, `backup_wrong_installation` |
| `POST /api/vault/password-switch` | `{operation_id, backup_id, old_aes_key_b64, new_aes_key_b64, current_admin_password?, new_admin_password?, include_admin?, acknowledge_unlinked?}` → SSE; lock + recheck + compare + admin/mestra |
| `GET /api/vault/password-switch/restore/preview` | marker `failed` → preview do replace |
| `POST /api/vault/password-switch/restore` | `{operation_id, backup_id, confirm: "RESTAURAR"}` |
| `POST /api/vault/password-switch/discard` | `{operation_id, confirm: "DESCARTAR"}` |
| `POST /api/vault/password-switch/resume` | marker `interrupted` → retoma o fluxo |

O `GET /api/maintenance/state` (JWT-only) pode expor o marker antes do unlock
para a UI mostrar “manutenção interrompida”; não contém segredo.

## 13. Testes

### Lock e marker

- aquisição concorrente: uma vence, outra 409 após 10 s;
- heartbeat mantém o lease; lease expirado + processo morto é limpo no start;
- processo vivo travado: não rouba; máximo 15 min aborta/libera;
- start com marker `active` e lock livre → `interrupted`;
- start com lock de CLI vivo → não limpa;
- todas as mutações bloqueadas durante `active`/`interrupted`/`failed`;
- leitura/status/unlock/restore/discard/resume liberados.

### Sessão

- `renew` reemite 15 min, mesmo `sub`/chave;
- <10 min no “Continuar” → modal bloqueante, sem backup;
- <10 min no POST → renovação silenciosa;
- sessão expirada no POST → 409/re-login;
- expiração durante o switch → SSE termina, switch completa, re-login;
- modal: backdrop/Esc não fecham; “Cancelar” aborta sem lock/backup;
- retorno pós-login para Segurança e wizard recomeça.

### Snapshot e backup

- comparação de personas, sites por persona, scripts + prefs, `all_enabled`,
  vínculo de profiles;
- `exported_at`/`profiles.state` ignorados;
- A/B antigos → `backup_not_current`, mesmo com conteúdo igual;
- C criado antes de script/site → `backup_stale`;
- site só em `all` → aviso/checkbox, sem stale;
- `temp-new` conta como persona;
- manifest vazio/malformado → `backup_corrupt`;
- `salt_fp` divergente → `backup_wrong_installation`;
- latest corrompido → bloqueia e exige novo;
- hard block sem override (UI/CLI).

### Sentinel e rekey

- remoção do sentinel antes do rekey; nunca sentinel antigo com DB novo;
- crash em cada fase: `interrupted`, sem sentinel ou com sentinel novo;
- unlock com a mestra que abre o DB recria o sentinel;
- `switch_precondition` permite retomada, mas não troca nova;
- CLI `resume-pre-switch`/`discard-pre-switch`;
- copy por fase; sem “senha ANTIGA” falsa.

### Restore/discard

- restore usa backup do marker, não latest global;
- preview + typed `RESTAURAR`;
- replace repõe personas/scripts, `env.bak`, `all_enabled`;
- preserva `all`, `temp-new`, unlinked sites, `desktop_files`;
- não reverte a mestra do DB;
- discard typed `DESCARTAR`; marker limpo; backup/env.bak permanecem;
- `failed` bloqueia nova troca/só admin/novo backup; leitura liberada.

### CLI e UI

- `change-master-password` recusa marker pendente;
- paridade dos três comandos de recuperação;
- UI: cópia do modal, aviso de sites, diff, confirmações;
- testes estáticos/comportamentais do wizard (o bug de `backup`/`verified` já
  teve regressão em `tests/test_ui_static.py`).

## 14. Fases de implementação

| Fase | Entrega |
|---|---|
| 1 | `pwm/maintenance.py` (lock + marker + guard), start limpa lock, endpoints de estado, guard em rotas/CLI, testes de concorrência/restart. |
| 2 | `renew_session` + modal/retorno, gate de 10 min, renovação silenciosa no POST, testes de sessão. |
| 3 | Snapshot canônico, `state_sha256`, `salt_fp`, latest/operation_id, comparação no verify/POST, diff, hard block, testes A/B/C. |
| 4 | Remoção do sentinel antes do rekey, retomada sem sentinel, marker `interrupted`, copy de falha, testes de crash. |
| 5 | Admin no lock + `env.bak`, one-click restore/discard, CLI de recuperação, testes de restore e partial failure. |
| 6 | UI final (checkbox de sites, diff, typed confirmations, modal de sessão), testes de comportamento, glossário/ADR. |

## 15. Fora de escopo / pendências

- **Reverter o DB para a mestra antiga** após rekey: rejeitado (Q16a). O
  restore é de dados, não de chave.
- **Criptografar o backup pré-troca**: ele continua plaintext por contrato;
  `env.bak` é 0600.
- **Migrar backups `.aes`/DBs antigos**: eles continuam na chave antiga; o
  aviso de UI sobre “backups antigos não abrem com a senha nova” é follow-up
  separado.
- **Remover `temp-new`**: fora de escopo; ele só é ignorado no aviso de sites.
- **Perfis/PWA runtime**: desacoplados; não entram no backup nem no restore.
- **Lock de 30 min**: não existe.
- **UI de `admin_reset` com zero knowledge sempre**: follow-up separado do
  onboarding.

## 16. Referências

- `pwm/vault.py` — `switch_precondition`, `run_password_switch`,
  `_switch_decrypt`, `_switch_reconfirm`, `backup_personas_scripts`,
  `verify_pre_switch_backup`, `record_vault_state`.
- `adapter/routes/vault.py` — rotas do wizard, `_switch_lock`, SSE.
- `pwm/oplock.py` — `profile_ops`/flock de perfis.
- `adapter/session_store.py` — TTL/chave; `adapter/routes/auth.py` — JWT.
- `pwm/personas.py` — `export_personas`, `import_personas(replace=...)`.
- `pwm/scripts.py` — `export_scripts`, `import_scripts(replace=...)`.
- `ui/components/ChangePasswordWizard.js` — wizard; `SetupView`/`PasswordPairFields`.
- `docs/plans/change-master-password-cycle-v3.md` — ciclo de duas senhas.
- `docs/plans/vault-n-backup-v3.md` — selo dos metadados e fases.
- `docs/reference/operations.md` — backup/troca de máquina; `state-machines.md`.

## 17. Resultado da execução (2026-12-11)

| Commit | Escopo |
|---|---|
| `dd777d8` | Backend v4: `pwm/maintenance.py`, lock/marker/guard, `POST /auth/renew`, snapshot canônico, latest/compare, `env.bak`, sentinel antes do rekey, restore/discard/resume, `tests/test_vault_v4.py` + ajustes de `test_vault_api.py`. |
| `c61bb27` | CLI: guard de mutações, lock/marker na troca, comparação de backup, rollback da admin, `resume-pre-switch`/`restore-pre-switch`/`discard-pre-switch`, `tests/test_cli_v4.py`. |
| `7b5b75a` | UI: modal de renovação de 10 min, retorno à Segurança, aviso/ack de sites sem persona, operation/admin no POST, painel de recuperação failed/interrupted/active, `tests/test_ui_static.py`. |

Gates executados no venv de teste (`/tmp/pwm-test-venv`):

- suíte completa: verde (inclui os novos testes v4);
- `ruff check` nos arquivos tocados: limpo;
- `mypy` nos módulos tocados: limpo;
- `node --check` em `ui/components/ChangePasswordWizard.js` e
  `ui/stores/auth.js`: limpo.

Desvios conscientes da especificação:

- a prova da admin no `POST /password-switch` é obrigatória quando
  `include_admin`/`current_admin_password` é enviado (UI/CLI v4); chamadas
  antigas de master-only sem admin continuam aceitas para compatibilidade;
- o restore não reverte a mestra do DB (Q16a); ele repõe personas/sites/
  scripts, `env.bak` e `all_enabled`;
- o aviso de backups `.aes`/DBs antigos na UI e a copy de zero knowledge no
  `admin_reset` continuam como follow-ups separados.
