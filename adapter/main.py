from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from adapter.dependencies import get_session_store
from adapter.routes import actions, auth, personas, recovery, sites, system
from pwm.db import initialize_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("🔐 PWA Manager Adapter iniciando...")
    # Idempotente: garante schema p/ runtime_state (crypto_salt, install_mode)
    initialize_db()
    yield
    # Shutdown: wipe ALL sessions (armadilha nº 7 — crash sem wipe = chave órfã)
    store = get_session_store()
    wiped = store.wipe()
    print(f"🧹 Shutdown: {wiped} sessões wiped da RAM")


app = FastAPI(title="PWA Manager v2 API", lifespan=lifespan)

# CORS restrito a localhost (armadilha nº 6: nunca "*" com credentials)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",  # Vite dev server (Fase 4)
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Registra rotas
app.include_router(auth.router)
app.include_router(personas.router)
app.include_router(actions.router)
app.include_router(system.router)
app.include_router(recovery.router)
app.include_router(sites.router)

# Serve UI estática (Fase 4 consome; mount por último para não sombrear /api)
ui_dir = Path(__file__).parent.parent / "ui"
if ui_dir.exists():
    app.mount("/", StaticFiles(directory=str(ui_dir), html=True), name="ui")
