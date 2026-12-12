# Ciclo de troca de senha mestra — saga com backup forçado + guard de perfis `.aes`

> Status: **CONCLUÍDO** (2026-10-18). Origem: revisão do ciclo de troca de
> senha na UI (aba Segurança) — dois problemas: (1) `GET
> /api/vault/password-switch/status → 404` com alerta "Not Found" vermelho;
> (2) ausência de guard quando existem perfis criptografados (`.aes`).
> Decisões fechadas com o dono via entrevista (2026-10-18).
> Gates: 730 pytest / ruff / node --check verdes.
>
> **Sucessor (ciclo v3 — duas senhas + fix do restore):**
> `change-master-password-cycle-v2.md` — troca de mestra e/ou admin com
> provas independentes, `old_aes_key_b64` no POST e o fix que faz o
> restore consumir o `.aes` após extração conferida (§10).

## 1. Diagnóstico

| # | Sintoma | Causa raiz |
|---|---|---|
| B1 | `GET /vault/password-switch/status → 404` + "Not Found" vermelho; botão "Revisar troca" disabled | `adapter/routes/vault.py` existe e está completo, mas o router **nunca foi registrado**: `adapter/main.py:9-20` importa 10 rotas e `vault` não está nelas (`git log -S "vault.router"` em `main.py` = vazio). Nenhum teste cobre `app.routes` nem `/api/vault`, por isso passou. O alerta vem do `catch` do `loadStatus()` em `ui/components/ChangePasswordWizard.js:45-46`; o botão disabled é só o medidor vazio — mas o POST também 404. |
| B2 | Guard de perfil criptografado inexistente | `_preconditions()` (`adapter/routes/vault.py:50-87`) checa só perfis **em uso**, pendências, sentinela, migração e conflito D4; CLI (`pwm/cli.py:1380-1413`) idem. Em estado normal (servidor rodando, nada em uso) os perfis ficam selados como `.aes` — sem guard, a troca roda decrypt-all/reencrypt-all por cima deles. |

## 2. Decisões fechadas (entrevista com o dono)

| # | Decisão |
|---|---|
| D1 | **Guard `encrypted_profiles`**: qualquer `.aes` em `real-profiles/` + `profiles/` (via `archived_profiles()`) bloqueia a troca. Vale **sempre** (inclusive retomada de troca em andamento). Metadados selados já têm `meta_conflict`; `.tar.aes` de add-ons fica de fora. Paridade **CLI + API**. |
| D2 | **Saga web (cliente)**: step 1 backup → step 2 verificação → step 3 nova senha (medidor + confirmação) → step 4 SSE → step 5 re-login. A "flag de início" é **só no cliente** (recarregou a página → saga recomeça com backup novo, timestamped). O backend força a ordem via `backup_id` obrigatório no POST. |
| D3 | **Ritual CLI**: código de autorização split gerado pelo backend (um uso, `secrets.token_hex`, 2×28 hex): **metade A** exibida após o backup, **metade B** após a verificação; o operador digita A+B unidos → libera o prompt da nova senha (com teste de força) → troca → rekey → instrução de recarga do runtime. |
| D4 | **Ordem das fases internas preservada (P4)**: rekey do SQLCipher **antes** da troca de sentinela (`pwm/vault.py:401-405`) — depois do reconfirm a senha velha não existe mais e a retomada do rekey ficaria impossível. A saga é camada de UX; a ordem real do backend não muda. |
| D5 | **Backup = personas + scripts**: `data/backups/pre-switch-<ts>-<rand>/` com `personas.json` (`export_personas(include_profiles=True)`), `scripts.json` (`export_scripts()`) e `manifest.json` (contagens + sha256 por arquivo). Conteúdo "não sensível" conforme `pwm/personas.py:50`. Falha no backup **aborta** a troca. |

## 3. Núcleo compartilhado (novo em `pwm/vault.py` + `pwm/strength.py`)

1. **`switch_precondition() -> (reason, hint) | (None, None)`** — movida de
   `_preconditions()` do adapter para `pwm/vault.py` (paridade CLI/API por
   construção). Ordem: **`encrypted_profiles` (novo, primeiro)** →
   `profiles_in_use` → `pending` → `no_sentinel` → `db_migration` →
   `meta_conflict`. Hint do guard: desbloqueie/restaure todos os perfis
   (existam como diretórios no firefoxpwa); recuperação pós-falha na
   reencrypt via backup pré-troca.
2. **`backup_personas_scripts() -> dict`** — cria dir timestamped
   (`pre-switch-YYYYmmdd-HHMMSS-<rand4>`) dentro de `BACKUP_DIR` + manifest
   com sha256; falha de escrita = exceção (aborta a saga).
3. **`verify_pre_switch_backup(backup_id) -> dict`** — relê arquivos do
   disco, recomputa sha256, re-parseia JSON, compara contagens com o
   manifest; dir ausente → `FileNotFoundError`; checksum divergente →
   `RuntimeError`.
4. **`password_switch_backup_path(backup_id)`** — resolve/com valida o id
   (sem path traversal: só `[A-Za-z0-9-]`, dir estritamente dentro de
   `BACKUP_DIR`).
5. **`check_master_strength(pwd)`** (novo `pwm/strength.py`, espelho mínimo
   de `ui/lib/strength.js`): ≥ 10 chars, ≥ 2 classes de caractere, sem
   palavra comum da lista — usado só pelo CLI (a web continua com o JS).

`run_password_switch()` **não muda** — precondições/backup continuam
contrato do chamador (testes pwm-level em `tests/test_vault_v1.py` /
`tests/test_meta_v3.py` ficam intactos, exceto o CLI que ganha o novo
ritual).

## 4. API (`adapter/routes/vault.py` + `adapter/main.py`)

- **Fix B1**: `adapter/main.py` — adicionar `vault` ao import de
  `adapter.routes` e `app.include_router(vault.router)` junto aos demais.
- `GET /password-switch/status` — inalterado em forma, mas passa a usar
  `switch_precondition()` (UI já renderiza `encrypted_profiles` via o
  template de "Bloqueio" existente).
- **`POST /password-switch/backup`** (novo, `get_aes_key`) →
  `{backup_id, dir, personas, scripts, sha256}`.
- **`POST /password-switch/verify-backup`** `{backup_id}` (novo) →
  `{ok, personas, scripts}`; 404 id desconhecido; 409 backup corrompido.
- **`POST /password-switch`** — corpo ganha `backup_id` **obrigatório**
  (`PasswordSwitchBody`): sem/inválido → 409
  `{reason: "backup_required" | "backup_unknown"}`; o servidor
  **re-verifica** o backup antes de `run_password_switch`; payload do
  evento `complete` ganha `"backup": {backup_id, dir}`; guard
  `encrypted_profiles` → 409 (vale para retomada também).

## 5. UI — `ui/components/ChangePasswordWizard.js` (saga)

- Stepper Bootstrap (4 passos): **Backup** → **Verificar** → **Nova
  senha** → **Conclusão**.
- Passo 1: botão "Criar backup de personas e scripts" →
  `POST /vault/password-switch/backup`; exibe dir + contagens.
- Passo 2: "Verificar backup" → `POST /vault/password-switch/verify-backup`;
  só libera o passo 3 com `ok`.
- Passo 3 = formulário atual (medidor, confirmação em 2 toques); `submit`
  envia `backup_id` no corpo do SSE.
- Passo 4 = painel de sucesso atual (`reauth_required` → "Entrar de novo").
- Retomada (`status.active`, fases rekey/reconfirm/reencrypt) pula direto
  para o caminho atual — 0 `.aes` garante que fases pré-reencrypt são
  retomáveis; reencrypt interrompida cai no guard com o hint de
  recuperação por backup.
- Pré-condição `encrypted_profiles` usa o template de bloqueio existente
  (sem form; botão "Verificar de novo").

## 6. CLI (`pwm/cli.py::vault_change_master_password`)

Nova sequência interativa:

1. `_ensure_db_key(seal=False)` → `switch_precondition()` (guard `.aes`
   incluso) → aborta com mensagem se bloqueado.
2. Gera código de autorização; imprime "início da troca" → backup →
   imprime contagens + dir + **metade A**.
3. Verificação → imprime sha256 ok + **metade B**.
4. Prompt do código completo (A+B) — `hmac.compare_digest`; errado →
   re-pede (3 tentativas).
5. Prompt nova senha + confirmação + `check_master_strength` (falha →
   re-pede).
6. `run_password_switch` (ordem P4 intacta) → relatório → saída final
   instruindo restart do serviço (`systemctl --user restart
   pwa-manager`) e re-login (a RAM/sessões do serviço guardam a chave
   antiga).

## 7. Testes

- **`tests/test_vault_api.py` (novo)** — fixture `client` + `_auth` de
  `tests/test_phase4_api.py`:
  - rota registrada: `GET /api/vault/password-switch/status` → 200
    pós-unlock (regressão do 404/B1);
  - `.aes` fixture em `PROFILES_DIR` → `encrypted_profiles` no status;
    POST → 409;
  - saga: backup → verify → POST sem `backup_id` → 409
    `backup_required`; id desconhecido → 409; completo → evento
    `complete` com `backup` + sentinel re-selada sob a chave nova;
  - verify de backup corrompido (arquivo truncado) → 409.
- **CLI**: `tests/test_meta_v3.py:527`
  (`test_change_master_password_cli_gains_gate_and_recrypts_seal`)
  atualizado — input ganha o código A+B extraído do output via regex
  `metade [AB] do código de autorização: (\S+)` (o teste já semeia dirs,
  passa no guard); teste novo: `.aes` presente → exit 1 com a mensagem
  do guard.
- **`tests/test_ui_static.py`**: asserts do wizard ganham `backup_id`,
  rotas `/password-switch/backup` e `/password-switch/verify-backup`.
- **Gates**: `pytest` completo, `ruff`, `node --check` nos `.js`
  tocados.

## 8. Docs

- `docs/reference/api.md` §Vault: novas rotas (backup/verify),
  `backup_id` obrigatório no POST, precondição `encrypted_profiles`.
- `docs/reference/operations.md`: desbloqueio do guard; recuperação
  pós-falha na reencrypt via `data/backups/pre-switch-*` (`pwm persona
  import` / `pwm script import` + `pwm lock` com a nova senha).
- `docs/reference/ui.md` + `docs/reference/state-machines.md`: passos do
  saga do wizard.
- `docs/plans/web-first-run-setup.md`: §12 "Correção pós-execução
  (2026-10-18)" — router nunca registrado + saga/guard, no formato da §11.

## 9. Riscos / consequências documentadas

- Guard só nos **chamadores** (CLI/API), não dentro de
  `run_password_switch` — qualquer caminho novo futuro precisará chamar
  `switch_precondition()` (documentado no docstring).
- A força do ritual web é client-side (passo avança no navegador); a
  garantia server-side real é o `backup_id` obrigatório + re-verificação
  no POST.
- Backup pré-troca é plaintext por contrato (personas/scripts não são
  sensíveis — `pwm/personas.py:50`); fica em `data/backups/` no mesmo
  disco dos dados (cobre falha de fase/DB, não falha de hardware).

## 10. Ciclo v2 — troca SEM re-encrypt (dono, 2026-10-18, noite)

**Incidente real**: com o ciclo v1 (reencrypt-all) implementado, o dono
executou a troca e o sistema saiu cifrando TODOS os perfis no fim
(visível só no journalctl — nada na UI) — e, como o guard D1 vale
**sempre**, o wizard amanheceu travado: "Bloqueio: Existem perfis
criptografados (.aes)…" com `encrypted_profiles`. **Deadlock por
desenho**: o reencrypt recriava os `.aes` que o guard recusa.

**Decisão do dono**: a troca **NÃO cifra perfis** — decrypt-all já é
pré-requisito (guard), então o pós-troca segue o **ciclo fresh-start**
(idêntico ao pós-first-run): tudo desbloqueado, personas ativas.

| Aspecto | v1 (revertido) | v2 (implementado) |
|---|---|---|
| Fases | decrypt → rekey → reconfirm → reencrypt | decrypt → rekey → reconfirm (fim) |
| Perfis | re-cifrados com a chave nova | **seguem desbloqueados** (dirs) |
| Metadados | re-selados com `meta_key_new` | seguem plaintext; o lock normal re-sela com a chave nova |
| Pós-troca | guard `encrypted_profiles` travava o wizard | 0 `.aes` — ciclo segue felicidade |
| Retomada | morta na reencrypt | todas as fases retomáveis (0 `.aes` sempre) |
| UI | muda durante o switch (só journalctl) | **fases ao vivo** via eventos SSE `stage` (heartbeat 0,5 s observa `runtime_state`): "criando o novo banco cifrado (SQLCipher)…", "gravando a sentinela…" |

- `rekey_database` JÁ é "criar novo SQLCipher e usar no lugar" (export
  para tmp + replace atômico) — reuso integral.
- Retomada final passa a `stage == "reconfirm"` (crash pós-troca de
  sentinela): API, CLI e wizard alinhados.
- O lock normal (`pwm lock` / logout) continua disponível para selar
  tudo com a chave nova quando o dono quiser — o at-rest cifrado volta
  a ser uma decisão de operação, não um efeito colateral da troca.
- Testes reescritos para o v2 (`test_vault_v1`, `test_meta_v3`,
  in-use movido para o chamador CLI); gates verdes (730+/ruff/node).
