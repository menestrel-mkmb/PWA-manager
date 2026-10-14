# Módulo `adapter` (FastAPI)

Aplicação HTTP que expõe a API do PWA Manager e serve a UI estática. Símbolos verificados contra os arquivos fonte: `adapter/main.py`, `adapter/dependencies.py`, `adapter/session_store.py` e `adapter/routes/*`.

## Aplicação (`adapter/main.py`)

- **@purpose** Instância FastAPI `title="PWA Manager v2 API"` com `lifespan` próprio, CORS restrito a localhost, 10 roteadores registrados e mount de UI estática por último (não sombreia `/api`).
- **@contract** Ver contratos de `lifespan` abaixo.

### `lifespan(app)`

- **@purpose** Executa inicialização e encerramento do processo do adapter como `asynccontextmanager`.
- **@contract**
  - **start** (nesta ordem, cada bloco tolera falha sem interromper o boot):
    1. `setup_logging()`.
    2. `initialize_db()` (idempotente, garante schema de `runtime_state`).
    3. `_import_sites_from_config()` — importa sites do `config.json` do firefoxpwa; imprime a contagem de sites importados; `_sync_live_config()` — sincroniza o config vivo com o DB (evita `config_drift` no primeiro boot).
    4. Calcula `has_encrypted_active_profiles()` e grava via `set_reconcile_pending(pending)` — perfis ativos criptografados marcam reconciliação a ser feita no unlock.
    5. `set_runtime_state(APPLY_PROGRESS_KEY, {"running": False})` — reseta o marcador de apply (o marcador morre com o processo; sem o reset ficaria "em uso" para sempre).
    6. Se `_read_install_mode()` é `True`, `_start_watcher()`.
  - **shutdown** (nesta ordem):
    1. `_stop_watcher()`.
    2. Lock de emergência: se `store.any_key()` retorna chave e `lock_on_logout` permite, executa `lock_all(key, force=False, deadline_seconds=25)` — apps ainda abertos ficam pendentes, nunca remove diretório de app rodando. Falha de leitura de `lock_on_logout` trata como `True` (cifrar por padrão).
    3. `store.wipe()` — remove todas as sessões da RAM.
  - **errors** Nunca interrompe o shutdown, mesmo com lock falho ou watcher falho.
- **@constraints** O lock de emergência usa a chave da sessão da RAM (o lock não é executado por comando externo, que não teria o segredo).

### `NoCacheStaticFiles`

- **@purpose** Classe `StaticFiles` cuja resposta de arquivo recebe o cabeçalho `Cache-Control: no-cache`.
- **@contract** `file_response()` copia a resposta base e em seguida grava `headers["Cache-Control"] = "no-cache"`.
- **@constraints** Mounted em `/` com `html=True` e `name="ui"`, só se o diretório `ui/` existir.

## Configuração de CORS

- **@constraints**
  - `allow_origins` contém apenas `http://localhost:5173` e `http://127.0.0.1:5173` (server de dev); nunca `"*"` junto com credenciais.
  - `allow_credentials=True`, `allow_methods=["*"]`, `allow_headers=["*"]`.

## Registro de roteadores

Um roteador por arquivo em `adapter/routes/`, todos com prefixo `/api` no nível do roteador:

| Roteador | Prefixo | Tag |
|---|---|---|
| `auth` | `/api/auth` | `auth` |
| `setup` | `/api/setup` | `setup` |
| `personas` | `/api/personas` | `personas` |
| `actions` | `/api/actions` | `actions` |
| `system` | `/api` | `system` |
| `recovery` | `/api/recovery` | `recovery` |
| `sites` | `/api/sites` | `sites` |
| `effective` | `/api/effective` | `effective` |
| `scripts` | `/api/scripts` | `scripts` |
| `addons` | `/api/addons` | `addons` |

Contrato completo das rotas: [../api.md](../api.md).

## Roteador `setup` (`adapter/routes/setup.py`) — on-board v1

- **@purpose** First-run e restauração de backup via bundle, com atestação de senha ANTES de sobrescrever o destino; acesso por JWT válido (`get_session_id`) — o fluxo roda pré-unlock.
- **@contract**
  - `GET /state` — snapshot `{vault_present, sentinel_present, archives: {manager, real}, vault_state}`; única fonte da visão de saúde do cofre.
  - `POST /inspect` (multipart: bundle) — lê manifest + vault.json do tar e devolve `{salt_b64, iterations, format, version, aes_manager, aes_real}`; 400 quando o bundle é inválido/sem vault.json.
  - `POST /restore-backup` (multipart: bundle + Form `aes_key_b64`) — 32 B validados; prova **todos** os `.aes` do bundle por streaming (`vault.validate_bundle_key`), importa com `confirm=True`, invalida sentinela; 204.
- **@constraints** 409 com mensagem GENÉRICA "salt ou senha mestra incorreta ou ausente" (R2 do mestre — não discrimina causa); 400 para chave b64/tamanho inválida ou tar ilegível; sentinela nasce no unlock-reconfirm padrão após a restauração.

## Dependências (`adapter/dependencies.py`)

Extração e validação de sessão centralizada. Hierarquia: `get_session_id` valida só o JWT (usado pelo `/unlock`, que roda antes de qualquer chave existir); `get_current_session` exige JWT + chave derivada registrada; `get_aes_key` entrega a chave em bytes (endpoints protegidos). Cookie usado: `pwm_session` (via `APIKeyCookie(name="pwm_session", auto_error=False)`).

### `get_session_store()`

- **@purpose** Retorna o singleton process-level `SecureSessionStore`, criado com `ttl_seconds=get_settings().session_ttl_seconds`.
- **@contract** Sem argumentos; retorno `SecureSessionStore`; sem efeitos colaterais.

### `get_session_id(token)`

- **@purpose** Valida o JWT e retorna o session id (claim `sub`).
- **@contract**
  - **inputs** token extraído do cookie por `cookie_scheme` (`Depends` FastAPI).
  - **outputs** `str` (session id).
  - **errors** Verificados contra o código: `401 "Não autenticado"` se sem token; `401 "Sessão expirada"` se `jwt.ExpiredSignatureError`; `401 "Token inválido"` se nenhum segredo aceita o token ou se `sub` está ausente/não é string.
  - **Verificação do JWT:** tenta os segredos candidatos na ordem `[get_jwt_secret(), admin_password_hash]` (o segundo só entra em `candidates` se `admin_password_hash` estiver configurado); aceita `admin_password_hash` apenas como compat de tokens emitidos antes da migração; algoritmo fixo `HS256`.
- **@constraints** Nenhum acesso ao `session_store` (não exige chave).

### `get_current_session(session_id)`

- **@purpose** Sessão válida COM chave derivada já armazenada; retorna o session id.
- **@contract**
  - **inputs** session id via `Depends(get_session_id)`.
  - **outputs** `str` (session id).
  - **errors** `401 "Chave não derivada para esta sessão"` se `get_session_store().get_key(session_id) is None`.
- **@example**
  ```python
  @app.get("/exemplo")
  def exemplo(session_id: str = Depends(get_current_session)): ...
  ```

### `get_aes_key(session_id)`

- **@purpose** Dependência para endpoints que precisam da chave AES; retorna os 32 bytes.
- **@contract**
  - **inputs** session id via `Depends(get_session_id)`.
  - **outputs** `bytes` (chave AES).
  - **errors** `403 "Chave mestre não disponível. Faça unlock."` se `get_key` retorna `None`.
- **@constraints** É a dependência padrão dos endpoints protegidos (ver tabela em [../api.md](../api.md)).

## `SecureSessionStore` (`adapter/session_store.py`)

Armazenamento de chaves AES em RAM com TTL; nada toca disco. Estrutura interna: `dict[str, tuple[bytes, float]]` de `sid -> (key, expires_at)`, protegido por `threading.RLock`. `__init__(ttl_seconds: int = 900)` define o TTL.

### `create_session() -> str`

- **@purpose** Gera um session id criptograficamente seguro (`secrets.token_urlsafe(32)`).
- **@contract** Sem argumentos, sem acesso ao store (não persiste nada); retorno `str` usável como chave do dict interno.
- **@example**
  ```python
  store = SecureSessionStore(ttl_seconds=900)
  sid = store.create_session()
  store.set_key(sid, aes_key_32_bytes)
  ```

### `set_key(session_id: str, aes_key: bytes) -> None`

- **@purpose** Armazena a chave com TTL.
- **@contract**
  - **inputs** chave do session e bytes da chave.
  - **sideEffects** grava `expires = time.monotonic() + ttl` como tuple `(bytes(aes_key), expires)` no dict.
  - **errors** `ValueError(f"AES-256 requer 32 bytes, recebeu {len(aes_key)}")` se len != 32.
- **@constraints** Sobrescreve silenciosamente entradas já existentes para o mesmo sid (comportamento observável: última chamada vence).

### `get_key(session_id: str) -> bytes | None`

- **@purpose** Retorna a chave se válida e não expirada; thread-safe.
- **@contract**
  - **inputs** session id.
  - **outputs** `bytes` se válido e não expirado; `None` se ausente.
  - **sideEffects** entrada expirada é removida do dict (`del self._store[session_id]`) e a chamada retorna `None` — a expiração é lazy: chamar `get_key` de novo não recupera nada.
- **@constraints** Comparação com `time.monotonic()`; por isso o TTL é monotônico e imune a ajustes de wall clock.

### `any_key() -> bytes | None`

- **@purpose** Retorna a primeira chave viva do store (single-user, qualquer serve). Usada pelo lock de emergência no shutdown do adapter.
- **@contract** Sem argumentos; retorno `bytes` da primeira entrada viva ou `None` se vazio.

### `wipe(session_id: str | None = None) -> int`

- **@purpose** Remove sessões da RAM; se `session_id=None`, limpa todas.
- **@contract**
  - **inputs** session id ou `None` para wipe total.
  - **outputs** `int` — número de sessões removidas.
  - **sideEffects** sobrescreve a referência local da chave com `b"\x00" * len(key)` (best-effort; o GC decide o resto); nenhuma entrada morta permanece no dict.
- **@example**
  ```python
  # wipe total (shutdown): limpa todas as sessões e devolve a contagem
  n = store.wipe()

  # wipe de uma sessão específica
  n = store.wipe(session_id=sid)
  ```
- **@constraints** A variável `session_id` é avaliada por truthiness (`if session_id`) — valores falsy incluem a string vazia e `None`.

### `cleanup_expired() -> int`

- **@purpose** Remove sessões expiradas via wipe; retorna quantas foram removidas.
- **@contract** Sem argumentos; retorno `int`.
- **@constraints** Chama `wipe` internamente; o agendamento da chamada é externo (comentário indicado "on-access ou periódico" — quem chama é `any_key`, que faz cleanup antes de iterar).

## Modelo de erros (resumo)

Referência de todos os contratos de rota, erro de domínio e manifestos: [../api.md](../api.md) e [../state-machines.md](../state-machines.md).
