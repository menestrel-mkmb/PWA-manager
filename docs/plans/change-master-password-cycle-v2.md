# Ciclo v3 de troca — duas senhas (mestra + admin) na troca de senha

> Status: **PLANO (não implementado)**. Origem: incidente real de login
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
