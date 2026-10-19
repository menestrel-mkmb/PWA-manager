# Plano: senha única — login + unlock em um passo

> **Status: EXECUTADO (2026-10-01) — 398 testes, ruff/mypy/node verdes.**
> **Pendente: deploy (`./scripts/install-service.sh`) — pelo usuário.**
> Data: 2026-10-01 · Origem: pergunta do usuário — "ao logar aparecem 2
> prompts de senha (env + sessão); por que a segunda é necessária? Não
> seria mais fácil 1 senha?".
> Decisões fechadas com o usuário:
> **(1) merge login+unlock em 1 campo** (não mexer em TTL/logout) ·
> **(2) verificação por sentinel — sem chave gravada sem validação** ·
> **(3) mensagem de primeira execução aprovada (§3.3, texto literal)**.
> Execução: §2 (`config.SENTINEL_PATH`, helpers em `pwm/vault.py` +
> invalidação em `import_bundle`, `/unlock` com `confirmed`), §3
> (auto-unlock no `login()`, `backToLogin`), §4 (4 testes API + 2 de
> vault + 2 de UI; `conftest` passa a isolar `SENTINEL_PATH`), §5 (deltas
> Fase4/fresh-start/Fase3).

---

## 0. Contexto (por que existem 2 prompts hoje)

Na prática É COMUM ser a mesma string digitada duas vezes — mas nada no
código força que admin password e master password sejam iguais: **duas
senhas distintas são um estado legítimo e suportado** (ciclo v3, plano
`change-master-password-cycle-v2.md`: troca de mestra/admin/ambas com
provas independentes). O sentinel existe para tornar a SENHA ÚNICA
transparente, não para assumi-la.

| | Senha 1 (admin, `.env`) | Senha 2 (master, unlock) |
| :--- | :--- | :--- |
| Papel | Autenticar ("quem é você") → cookie JWT | **Decifrar perfis** `.aes` |
| Persistência | só hash bcrypt (`pwm/cli.py:45`) | **nada** — nem hash |
| Validação | `bcrypt.checkpw` (`adapter/routes/auth.py:47`) | nenhuma: só "32 bytes" (`auth.py:27-36`) |
| Vira | JWT `pwm_session` 15 min (`auth.py:16,63-80`) | chave AES no browser (PBKDF2, `ui/lib/crypto.js`) → RAM (`adapter/session_store.py:22-29`, TTL 900 s) |

A senha 2 é necessária porque é o **único segredo que não existe em
disco** (`data/vault.json` guarda só salt/iterações, `pwm/vault.py:102`).
"Gerar aleatoriamente" não funciona: a senha gerada teria de ser
recuperável na próxima sessão → gravada → ao lado do ciphertext →
criptografia decorativa. O bcrypt é unidirecional: não dá para derivar a
vault key dele.

### 0.1 O que impede o merge ingênuo (risco verificado)

Nada valida a chave de hoje: `get_aes_key` só checa **presença**
(`adapter/dependencies.py:66-71`). Com uma chave errada de 32 bytes:

- `/status`, `/effective/state`, `/personas`, `/recovery/manifest` **não
  decifram nada** → UI acha que deu certo;
- 1º erro visível = `runApply` do mount (`ui/components/Dashboard.js:31`)
  → `PermissionError` em `report.failed` (`pwm/effective.py:531`);
- **pior**: direções de **cifra** nunca falham — `lock_profile`/`lock_all`
  (`pwm/effective.py:501-513`), `/actions/lock` e lock de shutdown
  cifram **em silêncio com a chave errada** → `.aes` impossível de abrir
  depois com a senha certa = perda de dados.

Hoje esse risco é contido porque o usuário digita a master
deliberadamente. No merge automático (senha do `.env` alimentando o
unlock), um admin ≠ master viraria cifragem silenciosa errada → **o
merge exige verificação da chave antes de gravá-la na RAM**.

### 0.2 Por que não "trust on first use" cego

Criar o sentinel com a primeira chave recebida (auto, sem confirmação)
envenena: para um divergente (admin ≠ master), o auto-unlock gravaria
sentinel = chave admin; a digitação real da master depois falharia o
verificador → lockout. Por isso o sentinel nasce **apenas** em
confirmação explícita na tela de unlock (§2.1, caminho `confirmed`).

---

## 1. Decisão de design: sentinel (canário) de chave

Arquivo minúsculo `data/key-sentinel.aes` — ciphertext AES-GCM do texto
fixo `pwm-sentinel-v1`, cifrado com a vault key. Ele torna possível
**verificar** a chave derivada sem guardar a senha:

| Cenário | Antes | Depois |
| :--- | :--- | :--- |
| Uso normal (admin == master) | 2 prompts sempre | **1 prompt** (1ª sessão da vida: +1 confirmação) |
| Expiração/logout/restart | 2 prompts | **1 prompt** |
| Admin ≠ master | 2 prompts | 2 prompts (paridade, sem regressão) |
| Chave errada na RAM | possível | **impossível** (401, nada gravado) |

---

## 2. Backend

### 2.1 `pwm/config.py` + `pwm/vault.py`

- `SENTINEL_PATH` em `pwm/config.py` (env `PWM_SENTINEL_PATH`, default
  `DATA_DIR/key-sentinel.aes`) — mesmo padrão de `VAULT_PATH:20`;
  preserva isolamento dos envs de teste.
- Helpers (~30 linhas):
  - `create_sentinel(vault_key)` → `encrypt_profile(b"pwm-sentinel-v1",
    key, SENTINEL_PATH)` (`pwm/crypto.py:70`, one-shot);
  - `verify_sentinel(vault_key) -> bool` → `decrypt_profile(...) ==
    plaintext` (`pwm/crypto.py:138`), exceção → `False` (custo ~0,3 s:
    1× PBKDF2 600k num arquivo de bytes);
  - `invalidate_sentinel()` → unlink tolerante.

**Invalidação**: `import_bundle` (`pwm/vault.py`, bundle rescue) chama
`invalidate_sentinel()` — a chave do cofre pode ter mudado; volta ao
fluxo de "primeira vez". `export_bundle` **não** empacota o sentinel.

### 2.2 `adapter/routes/auth.py` — `/unlock` com verificação

`UnlockRequest` ganha `confirmed: bool = True` (default **True** →
clientes/testes existentes inalterados):

```
sentinel existe?
  ├─ verify ok        → store.set_key + 204
  └─ verify falha     → 401 "Senha mestre incorreta."      (NÃO grava a chave)
sem sentinel?
  ├─ confirmed=true   → create_sentinel + set_key + 204
  └─ confirmed=false  → 409 <mensagem de primeira execução, §3.3>  (NÃO grava)
```

---

## 3. Frontend

### 3.1 `ui/stores/auth.js` — auto-unlock no `login()`

- Após `POST /auth/login` OK (`:26`):
  1. `GET /config/crypto-params` (`adapter/routes/system.py:35` — exige
     só JWT; ordem válida logo após o login);
  2. PBKDF2 local (`ui/lib/crypto.js:12`) — a senha **não** sai do
     navegador para o unlock (só os 32 bytes derivados, como hoje);
  3. `POST /auth/unlock` com `confirmed: false`;
  4. **204** → lógica pós-unlock atual (`:50-55`: manifest →
     recovery/dashboard) — extraída num helper compartilhado;
  5. **409/401/erro** → `state = "unlock"` + `errorMessage` do servidor;
  6. falha **antes** do login OK → permanece na tela de login (bcrypt),
     como hoje.
- `unlock(masterPassword)` (`:34`, chamado só por `UnlockView.js:33`):
  envia `confirmed: true`.

### 3.2 `ui/components/UnlockView.js`

Sem lógica nova: exibe `auth.errorMessage` (canal atual, `api.js:51-53`).
Ajuste de rótulo quando o estado veio do auto-unlock (contexto de
confirmação) reusa a mesma string da §3.3 — um único lugar para mantê-la.

### 3.3 Mensagem de primeira execução (texto aprovado, literal)

`detail` do 409 em `adapter/routes/auth.py`:

> Antes de criptografar os arquivos de configuração e seus dados de
> navegação, preciso que você insira a senha certa para teste. OBS.: isso
> garante que você não perca seus dados, e só será requisitada nessa
> primeira execução.

Aparece **apenas** no caminho sem sentinel. Demais falhas seguem curtos:
401 → "Senha mestre incorreta."

---

## 4. Testes

### `tests/test_auth_flow.py` (novos)

1. unlock `confirmed: false` sem sentinel → **409** + rota protegida
   ainda **403** (chave não gravada) + `detail` contém "só será
   requisitada nessa primeira execução";
2. unlock `confirmed: true` → 204 + sentinel criado; repetir com a mesma
   chave → 204 (verificação ok);
3. depois do sentinel, chave errada → **401** + chave não gravada (403);
4. fluxo completo: login → derivação com o salt do vault (mesmo caminho
   da UI) → unlock `confirmed: false` → 204 → `/status` 200.

### `tests/test_ui_static.py` (novas asserções)

`auth.js` contém `confirmed: false`, o fallback `state = "unlock"` após
o login e o helper pós-unlock; `UnlockView`/mensagem da §3.3 presente.

Helpers existentes (`_auth`, `KEY_B64`) **não mudam** — `confirmed`
default True + sentinel inexistente no env novo por teste. Suíte
completa deve continuar verde (390 + novos).

---

## 5. Delta documental (após execução)

- `docs/Fase4.md` — diagrama de estados: seta "auto-unlock" no caminho
  feliz (`login → dashboard/recovery`) + nota do sentinel; Regra de Ouro
  (`:51`, "a UI NUNCA armazena a master password") **intacta**;
- `docs/fresh-start.md:124-128` — fluxo de senha única + primeira
  confirmação;
- `docs/Fase3.md:36-41` — mesma correção do fluxo.

---

## 6. Ordem de execução

1. `pwm/config.py` (`SENTINEL_PATH`) + `pwm/vault.py` (helpers +
   invalidação em `import_bundle`;
2. `adapter/routes/auth.py` (`confirmed` + verificação + mensagem §3.3);
3. `ui/stores/auth.js` (auto-unlock + helper pós-unlock) +
   `ui/components/UnlockView.js` (rótulo);
4. `tests/test_auth_flow.py` + `tests/test_ui_static.py` (gate parcial);
5. Gates completos: `ruff check .` → `mypy pwm adapter` → `pytest` →
   delta dos docs (§5) → atualizar Status deste arquivo.

## 7. Deploy (após implementação — executado pelo usuário)

`./scripts/install-service.sh` — na 1ª sessão pós-deploy aparece a
confirmação única (§3.3); depois, 1 prompt.

---

## Não-escopo

- TTL de 15 min / semântica de logout (decisão 1: só o merge);
- CLI (`pwm` prompts "Master Password") — inalterado;
- troca da senha admin/master como comando (não existe hoje).
