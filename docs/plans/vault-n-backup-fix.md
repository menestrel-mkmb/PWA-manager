# Vault & Backup — fix do deadlock login↔unlock (FS-mode)

Status: **EXECUTADO** (633 testes / ruff / mypy — exceto os 2 preexistentes em `addons.py`). Implementação: fallback em `pwm/security.py::get_jwt_secret` (D1, única mudança de produto) + testes de regressão em `tests/test_security.py` (3) e `tests/test_auth_flow.py` (3). Verificação de causa: com o fix **revertido**, 3 dos 6 novos testes falham reproduzindo o 403 do incidente; com o fix, tudo verde. Corrige o bug reportado após a execução de `docs/plans/vault-n-backup-v3.md`: login com a senha **correta** devolvia 403 e a UI mostrava *"Unlock necessário: faça login e desbloqueie."* — sem caminho de saída na UI.

Fontes de fato: `pwm/security.py` (`get_jwt_secret`), `pwm/db.py` (`get_connection` → `DatabaseLockedError`), `adapter/routes/auth.py` (`login`), `adapter/dependencies.py` (`get_session_id`), `adapter/main.py` (handler global 403), `adapter/warmup.py` (set da db_key), `tests/conftest.py`.

## 1. Problema

### 1.1 Cadeia do bug

```
POST /api/auth/login
  → bcrypt.checkpw ok (settings — não toca DB)          adapter/routes/auth.py:74-83
  → get_jwt_secret()                                     adapter/routes/auth.py:96
      → initialize_db() → get_connection()               pwm/security.py:20
      → DB cifrado em repouso + db_key ausente da RAM
      → raise DatabaseLockedError                        pwm/db.py:218-220
  → handler global                                       adapter/main.py:175-183
  → 403 {"detail": "Unlock necessário: faça login e desbloqueie."}
```

A mesma trava vale para **tudo** que depende de `get_session_id` — `/auth/unlock`, `/config/crypto-params`, `/setup/*` — porque `adapter/dependencies.py:37` chama `get_jwt_secret()` **antes** do candidato legacy `admin_password_hash` (linhas 38-39, inalcançável quando o DB está travado). Resultado: deadlock circular

```
login → segredo JWT → mora no DB cifrado → exige db_key → db_key nasce só no unlock
unlock → exige JWT válido → exige login → …
```

### 1.2 Gatilho

A `db_key` vive só na RAM do processo (`pwm/db.py:36-84`) e sai por: **restart do serviço** (lifespan shutdown → `post_lock_cleanup`) ou **qualquer lock/logout** (SSE lock → `post_lock_cleanup`). Depois que o DB já foi migrado para cipher (acontece automaticamente no **primeiro unlock** pós-via `warmup.post_unlock_warmup` → `migrate_db_to_cipher`), a **próxima login** após restart/lock morre. Com DB ainda plaintext (pré-migração) o bug não se manifesta.

### 1.3 Escopo histórico (diagnóstico honesto)

O deadlock é **latente desde a Fase 2** (commit `3169f51`, DB cifrado + FS-mode) — o v3 (`6a42464`) **não introduziu** `auth.py`/`security.py`/`dependencies.py` e não mudou o fluxo de auth; foi apenas o contexto (restart/relock após o v3 expôs o caminho). A causa raiz está em `pwm/security.py` (Fase 6, `b52d252`): o segredo dedicado do JWT passou a morar no `runtime_state` do DB **sem considerar** o estado FS-mode posterior da Fase 2.

### 1.4 Por que a suíte não pega

- `tests/conftest.py:61/89` limpa a `db_key` só **entre** testes, nunca entre sessões **dentro** de um teste — a chave do primeiro unlock sobrevive para o resto do processo de teste e mascara exatamente o caminho de produção.
- Nenhum teste reinicia a sessão (wipe do session store + `clear_database_key`) com DB cipher antes de logar de novo.

## 2. Decisões

| # | Decisão | Racional |
|---|---|---|
| D1 | **`get_jwt_secret()` degrada para `settings.admin_password_hash` em `DatabaseLockedError`** (comportamento pré-Fase-6), nunca lendo/gravando o DB nesse estado; sem hash configurado → propaga o erro | Ponto único: corrige assinatura (login) **e** validação (`get_session_id`) com uma só mudança. O candidato legacy `admin_password_hash` **já existe** em `dependencies.py:38-39` — tokens assinados com o hash validam sem alterar `dependencies.py` |
| D2 | **Nenhuma mudança** em `adapter/dependencies.py`, `adapter/routes/auth.py`, handler 403, nem em `pwm/meta.py`/warmup | O fix é cirúrgico no choke point; o handler 403 segue correto para as demais rotas DB-dependentes pré-unlock (contrato FS-mode) |
| D3 | **Nunca tentar `set_runtime_state` (criar segredo) com o cofre fechado** | Escrita pré-unlock levantaria a mesma exceção — o fallback cobre só a leitura |

### Alternativas rejeitadas

- **Cache do segredo em RAM do processo**: não resolve — o primeiro `get_jwt_secret()` após um restart ainda precisa **ler** do DB cifrado e morre igual.
- **Mover o segredo para arquivo próprio `0600`** (ao lado de `vault.json`): mais limpo estruturalmente, mas exige migração de segredo existente e amplia a superfície de segredos em disco — vira follow-up de hardening, não o fix do incidente.

### Segurança do fallback

Assinar JWT com o hash bcrypt enquanto o cofre está fechado é exatamente o que a Fase 6 **já aceita na validação** (`dependencies.py:38-39`, "compat de tokens emitidos antes da migração"). O token é de 15 min, httponly, samesite=strict. Após o unlock, `get_jwt_secret()` volta a ler o segredo dedicado no `runtime_state` e os tokens novos usam ele; tokens antigos assinados com o hash seguem validando pelo candidato legacy até expirarem.

Efeito colateral aceito e desejável: um token dedicado emitido **antes** do restart não valida mais (o segredo dedicado está no DB fechado → fallback tenta o hash → `401 Token inválido`). Isso já era de fato — o session store é RAM-only e foi wiped no restart, então a sessão anterior estava morta de qualquer forma; agora a UI recebe o 401 (modal "sessão expirada") em vez do 403 sem saída.

## 3. Implementação

### 3.1 `pwm/security.py` — `get_jwt_secret()` (mudança única)

```python
def get_jwt_secret() -> str:
    """Retorna (criando na primeira vez) o segredo de assinatura do JWT."""
    from pwm.config import get_settings
    from pwm.db import DatabaseLockedError

    try:
        initialize_db()  # idempotente: garante a tabela runtime_state
        state = get_runtime_state(JWT_SECRET_KEY)
    except DatabaseLockedError:
        # FS-mode: DB cifrado em repouso sem chave na RAM. Assina/valida com
        # o hash admin (segredo pré-Fase-6) — o candidato legacy de
        # get_session_id já o aceita. Nunca cria/gravada no DB fechado.
        settings = get_settings()
        if not settings.admin_password_hash:
            raise
        log.debug("DB em repouso: JWT usa hash admin (pré-unlock)")
        return settings.admin_password_hash

    if state and state.get("value"):
        return str(state["value"])

    secret = base64.b64encode(os.urandom(32)).decode()
    set_runtime_state(JWT_SECRET_KEY, {"value": secret})
    log.info("Novo segredo JWT gerado")
    return secret
```

- O `try` cobre a **leitura** (o `DatabaseLockedError` nasce em `get_connection`); o `set_runtime_state` de criação só é alcançado com o DB aberto (D3).
- Caminhos inalterados: DB plaintext (legado) e DB cipher **com** chave — leitura/criação do segredo dedicado como hoje.

### 3.2 Tocares que NÃO mudam (verificação de escopo)

| Ponto | Por que fica como está |
|---|---|
| `adapter/routes/auth.py` `login` | bcrypt + `get_jwt_secret()` — com o fix, o fluxo nunca levanta `DatabaseLockedError` |
| `adapter/dependencies.py` `get_session_id` | candidato legacy linha 38-39 passa a ser alcançável |
| `adapter/main.py` handler 403 | segue para as demais rotas DB-dependentes pré-unlock (contrato FS-mode F2.2) |
| `/config/crypto-params`, `/setup/*` | só exigem `get_session_id` — resolvido indiretamente |
| `warmup.post_unlock_warmup` | inalterado: com a chave postada, `set_database_key` → `initialize_db` normal |

## 4. Testes e aceitação

- **T-unit-lock**: DB cifrado sem chave + `admin_password_hash` → `get_jwt_secret()` devolve o hash (não levanta, não grava — `runtime_state` intocado); sem hash → `DatabaseLockedError`.
- **T-login-fs (regressão do incidente)**: `init_db` + `migrate_db_to_cipher` → `clear_database_key()` + session store wipe (simula restart) → `POST /api/auth/login` senha correta → **200 + cookie** → `GET /api/config/crypto-params` com cookie → **200** → `POST /api/auth/unlock` com a chave derivada → **204**.
- **T-login-fs-senha-errada**: mesma situação → senha errada → **401** (o bcrypt roda sem DB; garante que 401 não vira 403).
- **T-token-antigo-pós-restart**: token assinado com o segredo dedicado (lido antes do clear) não valida com cofre fechado → 401 (documenta a invalidação de sessão por restart).
- **T-idempotência**: após o unlock (chave de volta na RAM), `get_jwt_secret()` volta ao segredo dedicado do `runtime_state`.
- Regressão: `test_security.py`, `test_auth_flow.py`, `test_fase2_db.py` verdes (caminho plaintext/plain do segredo inalterado).
- **Aceitação manual**: com o serviço rodando e DB já cifrado, `systemctl --user restart pwa-manager` → UI → login com a senha correta entra (sem o 403) → unlock completa → dashboard.
- Gates: `pytest` ≥ 627 + novos verdes; `ruff`; `mypy` (2 preexistentes em `addons.py` seguem à parte).

## 5. Follow-ups (fora deste fix)

- **Hardening do segredo JWT**: cache em RAM após o primeiro read (evita leitura de DB por request) e/ou arquivo dedicado `0600` para o segredo sobreviver a cofre fechado sem depender do hash admin — ver §2 alternativas.
- **Teste de ciclo de vida FS-mode na suíte de auth**: fixture que limpa `db_key` + wipe de sessão **entre** requests (não só entre testes), para o caminho de restart ficar coberto permanentemente.
- F6.4/F6.5 e demais follow-ups do `vault-n-backup-v3.md` §6 permanecem válidos e independentes deste fix.
