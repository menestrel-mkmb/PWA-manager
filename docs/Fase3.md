Este documento é o **Guia de Implementação Técnica da Fase 3: Adapter + Auth**. Ele assume que a Fase 2 (Core Logic) está completa e testada. Agora, transformaremos a CLI Python robusta em uma API HTTP segura e stateless-ready para a UI Vue.js.

O mantra desta fase é: **"Thin Adapter, Thick Core"**. O FastAPI não deve conter lógica de negócio; ele é apenas um tradutor HTTP↔CLI com gerenciamento de sessão criptográfica seguro.

---

# 📘 Docs de Implementação: Fase 3 - Adapter + Auth (Semana 5)

## 0. Checklist de Entregáveis da Fase 3
Ao final desta fase, você deve ter:
1.  Servidor FastAPI rodando em `127.0.0.1:8765` com CORS configurado.
2.  Login via bcrypt hash do `.env` retornando JWT HTTP-only.
3.  Endpoint `/unlock` aceitando chave AES derivada no browser e armazenando-a em RAM.
4.  Session Store com TTL automático e método `wipe()` explícito.
5.  Endpoints CRUD mapeados para módulos `pwm.db`, `pwm.merge`, `pwm.sync`.
6.  Endpoint `/lock` com SSE para progresso em tempo real.
7.  Testes de integração validando auth flow completo e key wiping.

> 📦 **Novas dependências desta fase:** runtime → `fastapi`, `uvicorn`, `pyjwt>=2.8` (o doc original usava `import jwt` sem declarar o pacote); dev → `httpx`, `pytest-asyncio`.

---

## 1. Arquitetura do Adapter e Segurança de Sessão

### 1.1 Princípios Inegociáveis
-   **Zero Disk Keys:** A chave AES mestre NUNCA toca o disco. Vive apenas em dict Python na RAM do processo uvicorn.
-   **JWT ≠ Key:** O JWT carrega apenas `sub` (session ID) e `exp`. A chave AES é buscada via session store usando o sub como índice.
-   **TTL Duplo:** JWT tem expiração curta (15min). Session store tem TTL independente. Ambos devem ser validados.
-   **Wipe Explícito:** No lock/shutdown/crash, a chave é sobrescrita com zeros antes de ser deletada do dict.
-   **Localhost Only:** Bind em `127.0.0.1`. Nunca expor em `0.0.0.0` sem reverse proxy + TLS.

### 1.2 Fluxo de Autenticação Completo
```
Browser                          Adapter                         PWM Core
   |                                |                               |
   |-- POST /auth/login (pwd) ----->|                               |
   |                                |-- bcrypt.verify(pwd, .env) -->|
   |<-- Set-Cookie: JWT (httponly) -|                               |
   |                                |                               |
   |-- deriveKey(PBKDF2) [browser]  |                               |
   |-- POST /auth/unlock (aes_b64)->|                               |
   |                                |-- session_store.set(jwt_sub, aes_key)
   |<-- 204 No Content -------------|                               |
   |                                |                               |
   |-- GET /personas -------------->|                               |
   |                                |-- session_store.get(jwt_sub) -> aes_key
   |                                |-- pwm.db.get_personas() ------>|
   |<-- JSON response --------------|                               |
   |                                |                               |
   |-- POST /actions/lock --------->|                               |
   |                                |-- SSE stream start ---------->|
   |<-- event: progress {n/total} --|-- pwm.session.secure_lock() ->|
   |<-- event: complete {stats} ----|                               |
   |                                |-- session_store.wipe()        |
   |<-- Set-Cookie: JWT=; Max-Age=0 |                               |
```

> **Senha única (2026-10-01, `docs/misc-one-pass-tp-rule-them-all.md`)**:
> na prática o passo `POST /auth/unlock` roda **automático dentro do
> login** com a mesma senha (só os 32 bytes derivados saem do browser).
> O backend só aceita a chave depois de verificar o **sentinel**
> (`data/key-sentinel.aes`, canário criptográfico sob a vault key):
> sem sentinel → `409` com a mensagem de primeira execução (o usuário
> confirma na tela de Unlock e o canário nasce); com sentinel → `204` se a
> chave bater, `401` (sem gravar nada) se não bater. `confirmed=true` é o
> caminho explícito da tela de Unlock, o único que cria o sentinel.

---

## 2. Session Store Seguro (`adapter/session_store.py`)

Implementação customizada. **Não use Redis/Memcached** — a chave não pode sair do processo.

```python
# adapter/session_store.py
import time
import secrets
import threading
from typing import Optional
from cryptography.hazmat.primitives.constant_time import bytes_eq

class SecureSessionStore:
    """Armazenamento de chaves AES em RAM com TTL e wipe seguro."""
    
    def __init__(self, ttl_seconds: int = 900):
        self._store: dict[str, tuple[bytes, float]] = {}  # session_id -> (key, expires_at)
        self._ttl = ttl_seconds
        self._lock = threading.RLock()
        
    def create_session(self) -> str:
        """Cria novo session ID criptograficamente seguro."""
        return secrets.token_urlsafe(32)
    
    def set_key(self, session_id: str, aes_key: bytes) -> None:
        """Armazena chave com TTL. Valida tamanho da chave."""
        if len(aes_key) != 32:
            raise ValueError(f"AES-256 requer 32 bytes, recebeu {len(aes_key)}")
            
        with self._lock:
            expires = time.monotonic() + self._ttl
            self._store[session_id] = (aes_key, expires)
    
    def get_key(self, session_id: str) -> Optional[bytes]:
        """Retorna chave se válida e não expirada. Thread-safe."""
        with self._lock:
            entry = self._store.get(session_id)
            if entry is None:
                return None
                
            key, expires = entry
            if time.monotonic() > expires:
                del self._store[session_id]
                return None
            return key
    
    def wipe(self, session_id: Optional[str] = None) -> int:
        """Sobrescreve chaves com zeros antes de deletar.
        Se session_id=None, limpa TODAS as sessões."""
        wiped = 0
        with self._lock:
            targets = [session_id] if session_id else list(self._store.keys())
            for sid in targets:
            entry = self._store.pop(sid, None)
            if entry is not None:
                key, _ = entry
                # Best-effort overwrite: solta a referência antiga.
                # ⚠️ NUNCA reinserir nada no dict — o código original fazia
                # `self._store[sid] = ... else None` após o pop, criando
                # entradas mortas None que quebravam o unpack de cleanup_expired
                key = b"\x00" * len(key)
                del key
                wiped += 1
        return wiped
    
    def cleanup_expired(self) -> int:
        """Remove sessões expiradas. Chamado periodicamente ou on-access."""
        now = time.monotonic()
        expired = []
        with self._lock:
            for sid, (_, expires) in self._store.items():
                if now > expires:
                    expired.append(sid)
            for sid in expired:
                self.wipe(sid)
        return len(expired)
```

> ⚠️ **Limitação Honesta:** Python não garante overwrite de memória devido ao GC e internamento de strings. Este `wipe()` é **defesa em profundidade**, não garantia criptográfica. Para segurança real contra memory dumps, combine com:
> - TTL curto (15min max)
> - Processo dedicado (uvicorn worker único)
> - Swap desativado (`swapoff -a`)
> - `mlock()` via ctypes em produção crítica

---

## 3. Auth Routes (`adapter/routes/auth.py`)

```python
# adapter/routes/auth.py
import base64
import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Response, Request
from pydantic import BaseModel, field_validator
from pwm.config import get_settings
from adapter.session_store import SecureSessionStore
from adapter.dependencies import get_session_id, get_session_store

router = APIRouter(prefix="/api/auth", tags=["auth"])

class LoginRequest(BaseModel):
    password: str
    
class UnlockRequest(BaseModel):
    aes_key_b64: str
    
    @field_validator("aes_key_b64")
    @classmethod
    def validate_key(cls, v: str) -> str:
        try:
            key = base64.b64decode(v, validate=True)
            if len(key) != 32:
                raise ValueError
        except Exception:
            raise ValueError("Chave AES inválida: deve ser base64 de 32 bytes")
        return v

@router.post("/login")
async def login(body: LoginRequest, response: Response):
    settings = get_settings()
    
    if not settings.admin_password_hash:
        raise HTTPException(500, "ADMIN_PASSWORD_HASH não configurado. Rode 'pwm init'.")
    
    try:
        valid = bcrypt.checkpw(
            body.password.encode(), 
            settings.admin_password_hash.encode()
        )
    except Exception:
        valid = False
        
    if not valid:
        raise HTTPException(401, "Senha incorreta")
    
    # Cria sessão e JWT
    store = get_session_store()
    session_id = store.create_session()
    
    # Fase 6: segredo dedicado (aleatório, em runtime_state) em vez do hash admin
    from pwm.security import get_jwt_secret

    token = jwt.encode(
        {
            "sub": session_id,
            "exp": datetime.now(UTC) + timedelta(minutes=JWT_TTL_MINUTES),
        },
        get_jwt_secret(),
        algorithm="HS256",
    )
    
    response.set_cookie(
        "pwm_session", token,
        httponly=True, samesite="strict", secure=False,  # secure=True em prod com HTTPS
        max_age=900, path="/"
    )
    return {"status": "ok"}

@router.post("/unlock")
async def unlock(
    body: UnlockRequest,
    session_id: str = Depends(get_current_session),
    store: SecureSessionStore = Depends(get_session_store)
):
    aes_key = base64.b64decode(body.aes_key_b64)
    store.set_key(session_id, aes_key)
    return Response(status_code=204)
```

> 🔒 **O `/lock` real vive em `/api/actions/lock` (seção 5)** — não criar o placeholder `/api/auth/lock` do doc original: devolvia `null` e conflitava com o SSE.

---

## 4. Dependencies e Middleware (`adapter/dependencies.py`)

Extração e validação de sessão centralizada.

```python
# adapter/dependencies.py
from fastapi import Depends, HTTPException, Request
from fastapi.security import APIKeyCookie
from adapter.session_store import SecureSessionStore
import jwt
from pwm.config import get_settings

# Singleton global (process-level)
_session_store = SecureSessionStore(ttl_seconds=get_settings().session_ttl_seconds)

def get_session_store() -> SecureSessionStore:
    return _session_store

cookie_scheme = APIKeyCookie(name="pwm_session", auto_error=False)

def get_session_id(token: str = Depends(cookie_scheme)) -> str:
    """Valida APENAS o JWT (sem exigir chave derivada).

    Corrige deadlock do fluxo original: /unlock roda ANTES de qualquer
    chave existir — se depender de get_current_session (que exige chave),
    o unlock seria impossível (chicken-and-egg).

    Fase 6 (contrato atualizado): assina com segredo DEDICADO
    (`pwm.security.get_jwt_secret`, gravado em runtime_state.jwt_secret).
    O hash do admin só é candidato de compat para tokens pré-migração.
    """
    if not token:
        raise HTTPException(401, "Não autenticado")

    from pwm.security import get_jwt_secret

    settings = get_settings()
    candidates = [get_jwt_secret()]
    if settings.admin_password_hash:  # compat: tokens emitidos antes da migração
        candidates.append(settings.admin_password_hash)

    payload = None
    for secret in candidates:
        try:
            payload = jwt.decode(token, secret, algorithms=["HS256"])
            break
        except jwt.ExpiredSignatureError:
            raise HTTPException(401, "Sessão expirada")
        except jwt.InvalidTokenError:
            continue
    if payload is None:
        raise HTTPException(401, "Token inválido")

    session_id = payload.get("sub")
    if not session_id or not isinstance(session_id, str):
        raise HTTPException(401, "Token inválido")
    return session_id

def get_current_session(session_id: str = Depends(get_session_id)) -> str:
    """Sessão válida COM chave derivada presente."""
    if get_session_store().get_key(session_id) is None:
        raise HTTPException(401, "Chave não derivada para esta sessão")
    return session_id

async def get_aes_key(session_id: str = Depends(get_session_id)) -> bytes:
    """Dependência para endpoints que precisam da chave AES.

    403 (não 401): JWT é válido, mas unlock não aconteceu.
    """
    store = get_session_store()
    key = store.get_key(session_id)
    if key is None:
        raise HTTPException(403, "Chave mestre não disponível. Faça unlock.")
    return key
```

---

## 5. SSE para Secure Lock (`adapter/routes/actions.py`)

Server-Sent Events para feedback em tempo real durante operações longas.

```python
# adapter/routes/actions.py
import asyncio
import json
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from adapter.session_store import SecureSessionStore
from adapter.dependencies import get_current_session, get_aes_key, get_session_store
from pwm.session import secure_lock

router = APIRouter(prefix="/api/actions", tags=["actions"])

@router.post("/lock")
async def secure_lock_sse(
    session_id: str = Depends(get_current_session),
    aes_key: bytes = Depends(get_aes_key),
    store: SecureSessionStore = Depends(get_session_store)
):
    async def event_generator():
        queue = asyncio.Queue()
        
        # Callback síncrono → bridge para async queue
        def sync_progress(current: int, total: int, msg: str):
            queue.put_nowait(("progress", {"current": current, "total": total, "message": msg}))
        
        # Roda lock em thread pool para não bloquear event loop
        loop = asyncio.get_event_loop()
        task = loop.run_in_executor(
            None, 
            lambda: secure_lock(aes_key, progress_cb=sync_progress)
        )
        
        # Stream até a task concluir, DRENANDO eventos pendentes:
        # sair no task.done() sem drenar perde progress já enfileirado
        while True:
            try:
                event_type, data = await asyncio.wait_for(queue.get(), timeout=0.5)
                yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
            except asyncio.TimeoutError:
                if task.done():
                    break
                # Heartbeat para manter conexão viva atrás de proxies
                yield ": heartbeat\n\n"

        # Drena o que sobrou na fila após task.done()
        while not queue.empty():
            event_type, data = queue.get_nowait()
            yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"

        # Resultado final (falha vira evento error, não conexão morta)
        try:
            result = task.result()
        except Exception as e:
            yield f"event: error\ndata: {json.dumps({'error': str(e)})}\n\n"
            store.wipe(session_id)
            return
        yield f"event: complete\ndata: {json.dumps(result)}\n\n"
        
        # Wipe imediato após conclusão
        store.wipe(session_id)
        yield "event: wiped\ndata: {}\n\n"
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"  # Desabilita buffering em nginx/proxies
        }
    )
```

> 💡 **Por que `run_in_executor`?** `secure_lock()` é CPU-bound e síncrono. Sem executor, bloquearia todo o event loop do FastAPI, travando SSE e outros requests. O bridge `queue` converte callbacks síncronos em eventos async.

---

## 6. CRUD Routes Mapeadas para Core (`adapter/routes/personas.py`)

Exemplo de padrão para todas as rotas CRUD. Thin adapter, core logic intacta.

```python
# adapter/routes/personas.py
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import List
from adapter.dependencies import get_aes_key
from pwm.db import get_connection

router = APIRouter(prefix="/api/personas", tags=["personas"])

class PersonaOut(BaseModel):
    id: str
    name: str
    enabled: bool
    sort_order: int

@router.get("/", response_model=List[PersonaOut])
async def list_personas(_: bytes = Depends(get_aes_key)):
    """Lista personas. Requer unlock (chave valida sessão ativa)."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, enabled, sort_order FROM personas ORDER BY sort_order, name"
        ).fetchall()
    return [dict(r) for r in rows]

@router.post("/{persona_id}/toggle")
async def toggle_persona(persona_id: str, _: bytes = Depends(get_aes_key)):
    """Toggle enabled/disabled. Idempotente."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE personas SET enabled = NOT enabled, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (persona_id,)
        )
        if cur.rowcount == 0:
            raise HTTPException(404, f"Persona {persona_id} não encontrada")
        
        # Re-gera config após mudança
        from pwm.merge import write_config
        from pwm.config import DATA_DIR
        write_config(DATA_DIR / "config.complete.json", DATA_DIR / "config.last_valid.json")
        
    return {"status": "toggled", "id": persona_id}
```

> 🔍 **Padrão Consistente:** Todo endpoint mutável chama `write_config()` após modificar o DB. Isso mantém a invariant "DB é fonte de verdade, config é derivado".

---

## 7. App Factory e Lifecycle (`adapter/main.py`)

```python
# adapter/main.py
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from adapter.routes import auth, personas, actions
from adapter.session_store import SecureSessionStore
from adapter.dependencies import get_session_store

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    print("🔐 PWA Manager Adapter iniciando...")
    yield
    # Shutdown: wipe ALL sessions
    store = get_session_store()
    wiped = store.wipe()
    print(f"🧹 Shutdown: {wiped} sessões wiped da RAM")

app = FastAPI(title="PWA Manager v2 API", lifespan=lifespan)

# CORS restrito a localhost
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],  # Vite dev server
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Registra rotas
app.include_router(auth.router)
app.include_router(personas.router)
app.include_router(actions.router)

# Serve UI estática (Fase 4, mas já prepara)
ui_dir = Path(__file__).parent.parent / "ui"
if ui_dir.exists():
    app.mount("/", StaticFiles(directory=str(ui_dir), html=True), name="ui")
```

---

## 8. Estratégia de Testes de Integração

Teste o fluxo completo, não apenas endpoints isolados.

### Teste de Auth Flow Completo
```python
# tests/test_auth_flow.py
import pytest
import base64
from httpx import AsyncClient, ASGITransport
from adapter.main import app
from adapter.dependencies import get_session_store

@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

@pytest.mark.asyncio
async def test_full_auth_unlock_lock_flow(client):
    # 1. Login
    resp = await client.post("/api/auth/login", json={"password": "testadmin"})
    assert resp.status_code == 200
    assert "pwm_session" in resp.cookies
    
    # 2. Unlock com chave AES válida
    fake_key = b'\x00' * 32  # Em teste, usamos chave dummy
    key_b64 = base64.b64encode(fake_key).decode()
    resp = await client.post("/api/auth/unlock", json={"aes_key_b64": key_b64})
    assert resp.status_code == 204
    
    # 3. Acesso protegido funciona
    resp = await client.get("/api/personas/")
    assert resp.status_code == 200
    
    # 4. Lock via SSE
    async with client.stream("POST", "/api/actions/lock") as resp:
        events = []
        current_event = None
        async for line in resp.aiter_lines():
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and current_event:
                events.append((current_event, line.split(":", 1)[1].strip()))

# ⚠️ nomes de evento vivem em linhas "event:", payload em "data:" —
# coletar só "data:" (bug do doc original) nunca encontra complete/wiped

names = [e for e, _ in events]
assert "complete" in names
assert names[-1] == "wiped"
    
    # 5. Após lock, acesso é negado
    resp = await client.get("/api/personas/")
    assert resp.status_code == 401
```

---

## 9. Critérios de Aceite e Validação da Fase 3

| Teste | Comando/Ação | Resultado Esperado |
| :--- | :--- | :--- |
| Server start | `uvicorn adapter.main:app --host 127.0.0.1 --port 8765` | Bind OK, lifespan startup log |
| Login válido | `curl -c cookies.txt -X POST .../login -d '{"password":"testadmin"}'` | Cookie JWT httponly retornado |
| Login inválido | Senha errada | 401, nenhum cookie |
| Unlock | POST `/unlock` com key b64 válida | 204, chave no store |
| Acesso sem unlock | GET `/personas` sem POST `/unlock` prévio | 403 "Chave mestre não disponível" |
| SSE Lock | POST `/actions/lock` | Stream com events progress → complete → wiped |
| Post-lock access | GET `/personas` após lock | 401, sessão wiped |
| Shutdown wipe | Ctrl+C no uvicorn | Log "N sessões wiped da RAM" |
| TTL expiry | Esperar 16min → GET `/personas` | 401 "Sessão expirada" |
| CORS | Request de origem não-listada | Bloqueado pelo middleware |
| Testes integração | `pytest tests/test_auth_flow.py -v` | Todos passam, cobertura >75% adapter |

### Script de Validação Manual Rápida
```bash
#!/bin/bash
set -e

echo "🚀 Iniciando servidor..."
uvicorn adapter.main:app --host 127.0.0.1 --port 8765 &
SERVER_PID=$!
sleep 2

echo "🔐 Testando login..."
COOKIE=$(curl -s -c - -X POST http://127.0.0.1:8765/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"password":"testadmin"}' | grep pwm_session | awk '{print $NF}')

echo "🔓 Testando unlock..."
KEY_B64=$(python3 -c "import base64; print(base64.b64encode(b'\x00'*32).decode())")
curl -s -b "pwm_session=$COOKIE" -X POST http://127.0.0.1:8765/api/auth/unlock \
  -H "Content-Type: application/json" \
  -d "{\"aes_key_b64\":\"$KEY_B64\"}" -o /dev/null -w "%{http_code}\n" | grep 204

echo "📡 Testando SSE lock..."
curl -s -N -b "pwm_session=$COOKIE" -X POST http://127.0.0.1:8765/api/actions/lock | head -20

echo "🛑 Parando servidor..."
kill $SERVER_PID
wait $SERVER_PID 2>/dev/null || true

echo "✅ Fase 3 VALIDADA!"
```

---

## 10. Armadilhas Comuns na Fase 3 (Evite!)

1.  **Lógica de negócio no adapter:** Se você está escrevendo `if/else` complexo em routes, pare. Mova para `pwm/*`. Adapter é cola.
2.  **JWT com segredo fraco:** ~~Usar `admin_password_hash` como signing key é aceitável para PoC localhost-only.~~ **Resolvido na Fase 6:** `pwm.security.get_jwt_secret()` gera segredo dedicado (32 bytes, `runtime_state.jwt_secret`); o hash admin continua só como compat de tokens antigos (`docs/Fase6.md` §7).
3.  **Session store global mutável sem lock:** Python GIL não protege contra race conditions em dicts compartilhados. Use `threading.RLock` sempre.
4.  **SSE sem heartbeat:** Proxies e browsers fecham conexões idle. Envie `: heartbeat\n\n` a cada 30s.
5.  **Chave AES como string:** Sempre `bytes`. Base64 só na fronteira HTTP. Internamente, bytes puros.
6.  **CORS aberto:** `allow_origins=["*"]` + `allow_credentials=True` = vulnerabilidade. Restrinja a origens conhecidas.
7.  **Esquecer wipe no shutdown:** Lifespan handler é obrigatório. Crash sem wipe = chave órfã na RAM até reboot.
8.  **Testar crypto real em testes de adapter:** Use chaves dummy (`b'\x00'*32`). Testes de adapter validam fluxo HTTP, não criptografia.
9.  **Blocking calls no event loop:** Qualquer chamada a `pwm.*` que faça I/O ou CPU pesado DEVE ir para `run_in_executor`.
10. **Cookies sem SameSite=Strict:** Previne CSRF. Em localhost dev, `secure=False` é aceitável; em prod, sempre `True`.

---

## Próximo Passo Pós-Fase 3

Quando o script de validação passar e os testes de integração estiverem verdes:
1.  Commit taggeado `v0.3.0-adapter-auth`
2.  Documente endpoints no OpenAPI (`/docs`) para consumo da UI
3.  Inicie **Fase 4: UI Flux-Based** — agora você tem API segura e documentada para consumir

A Fase 3 é a ponte entre o core robusto e a experiência do usuário. **Segurança aqui não é negociável.** Cada shortcut tomado nesta fase será uma vulnerabilidade explorável nas fases seguintes.