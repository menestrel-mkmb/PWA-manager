import os
from dotenv import load_dotenv

# Load .env file into environment variables
load_dotenv()

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

app = FastAPI(title="PWA Manager - Phase 1")

# Mount the static folder to serve Vue/Bootstrap frontend
app.mount("/static", StaticFiles(directory="static"), name="static")

class LoginRequest(BaseModel):
    password: str

# Serve the main frontend page
@app.get("/")
async def read_root():
    return FileResponse("static/index.html")

# Simple health check to verify backend is alive
@app.get("/api/health")
async def health_check():
    return {"status": "ok", "message": "FastAPI backend is running!"}

# Phase 1 Login Endpoint (Reads from Environment Variable)
@app.post("/api/auth/login")
async def login(request: LoginRequest):
    # Fetch password from environment, fallback to default for testing
    admin_pass = os.getenv("ADMIN_PASSWORD", "default_admin_pass") 
    
    if request.password != admin_pass:
        raise HTTPException(status_code=401, detail="Invalid admin password")
    
    # In Phase 1, we just return a mock token. JWT implementation comes later.
    return {"message": "Login successful", "token": "mock_jwt_token_phase_1"}

# Mock data for Phase 3 testing
MOCK_PERSONAS = [
    {"id": 1, "name": "Work", "enabled": True, "app_ids": ["app1"]},
    {"id": 2, "name": "Personal", "enabled": False, "app_ids": ["app2"]}
]

MOCK_APPS = [
    {"id": "app1", "name": "Slack", "url": "https://slack.com"},
    {"id": "app2", "name": "YouTube", "url": "https://youtube.com"}
]

@app.get("/api/personas")
async def get_personas():
    return MOCK_PERSONAS

@app.put("/api/personas/{persona_id}")
async def update_persona(persona_id: int, payload: dict):
    # In Phase 4, we will actually update the database/file
    return {"status": "ok", "message": f"Persona {persona_id} updated"}

@app.get("/api/apps/complete")
async def get_complete_apps():
    return MOCK_APPS