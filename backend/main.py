import os
import json
import pathlib
import shutil
import uuid
import time
from dotenv import load_dotenv
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

# Import our custom crypto utilities
from crypto_utils import encrypt_profile, decrypt_profile

# Import SQLite database module
from database import (
    get_all_personas,
    create_persona as db_create_persona,
    update_persona as db_update_persona,
    delete_persona as db_delete_persona,
    set_persona_apps,
    save_config_state,
    get_config_state
)

load_dotenv()

# --- Configuration Paths ---
import subprocess
from typing import List, Dict, Any, Optional

# --- Configuration Paths Discovery ---
def find_fpwa_config() -> Optional[pathlib.Path]:
    """Finds the Firefox PWA config directory based on common install types."""
    home = pathlib.Path.home()
    
    # 1. Native / Deb / APT install
    native_path = home / ".local" / "share" / "firefoxpwa"
    if (native_path / "config.json").exists():
        return native_path

    # 2. Flatpak install
    flatpak_path = home / ".var" / "app" / "io.github.filippoocchiusi.firefoxpwa" / "config" / "firefoxpwa"
    if (flatpak_path / "config.json").exists():
        return flatpak_path

    # 3. Snap install (less common for this specific app, but good to have)
    snap_path = home / "snap" / "firefoxpwa" / "common" / ".config" / "firefoxpwa"
    if (snap_path / "config.json").exists():
        return snap_path

    return None

FPWA_DIR = find_fpwa_config()

if FPWA_DIR:
    CONFIG_COMPLETE_PATH = FPWA_DIR / "config.complete.json"
    CONFIG_RUNTIME_PATH = FPWA_DIR / "config.json"
else:
    # Fallback to native if nothing found, so we can create it later
    FPWA_DIR = pathlib.Path.home() / ".local" / "share" / "firefoxpwa"
    CONFIG_COMPLETE_PATH = FPWA_DIR / "config.complete.json"
    CONFIG_RUNTIME_PATH = FPWA_DIR / "config.json"

# Ensure the directory exists
FPWA_DIR.mkdir(parents=True, exist_ok=True)

# --- App Initialization ---
app = FastAPI(title="PWA Manager - Phase 5")

# Mount static files for the Vue frontend (built by Vite into static/dist)
STATIC_DIR = pathlib.Path(__file__).parent / "static" / "dist"
if STATIC_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(STATIC_DIR / "assets")), name="assets")

# --- Global State & Constants ---
TEMP_DIR = pathlib.Path("/tmp/pwa-personas")
MASTER_PASSWORD = "" 
TASK_STATUS = {}

# SQLite-backed persistence replaces in-memory mock database
# PERSONAS_DB is now fetched from database on each request

# --- Pydantic Models ---
class LoginRequest(BaseModel):
    password: str

class PersonaUpdate(BaseModel):
    enabled: bool

class UnlockRequest(BaseModel):
    password: str

# --- Core Logic: Merge Engine ---
def merge_configs(personas: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not CONFIG_COMPLETE_PATH.exists():
        raise FileNotFoundError("config.complete.json not found.")

    with open(CONFIG_COMPLETE_PATH, 'r') as f:
        complete_config = json.load(f)

    enabled_app_ids = set()
    for persona in personas:
        if persona.get('enabled'):
            enabled_app_ids.update(persona.get('app_ids', []))

    filtered_sites = []
    for site in complete_config.get('sites', []):
        if site['id'] in enabled_app_ids:
            filtered_sites.append(site)

    return {
        "sites": filtered_sites,
        "version": complete_config.get("version", 1)
    }

# --- Core Logic: Background Tasks ---
def ensure_complete_config():
    """If config.complete.json is missing, create it from the current config.json."""
    if not CONFIG_COMPLETE_PATH.exists():
        if CONFIG_RUNTIME_PATH.exists():
            print("⚠️ config.complete.json not found. Creating from current config.json...")
            shutil.copy2(CONFIG_RUNTIME_PATH, CONFIG_COMPLETE_PATH)
            return True
    return False

def process_decryption(task_id: str):
    """Simulates decrypting all enabled profiles"""
    try:
        TEMP_DIR.mkdir(exist_ok=True)
        # In a real scenario, we would iterate through personas and call decrypt_profile
        for i in range(1, 11):
            TASK_STATUS[task_id]["progress"] = i * 10
            time.sleep(0.2) # Simulate work
        TASK_STATUS[task_id]["status"] = "completed"
    except Exception as e:
        TASK_STATUS[task_id]["status"] = "failed"
        TASK_STATUS[task_id]["error"] = str(e)

def process_encryption(task_id: str):
    """Simulates encrypting all active profiles"""
    try:
        # Logic to iterate profiles, run cache cleaner, and call encrypt_profile
        time.sleep(1)
        TASK_STATUS[task_id]["status"] = "completed"
    except Exception as e:
        TASK_STATUS[task_id]["status"] = "failed"

# --- API Endpoints ---

@app.get("/")
async def read_root():
    index_path = STATIC_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"message": "Backend is running. Frontend not built yet."}

@app.get("/api/health")
async def health_check():
    return {"status": "ok"}

@app.post("/api/auth/login")
async def login(request: LoginRequest):
    admin_pass = os.getenv("ADMIN_PASSWORD", "default_admin_pass") 
    if request.password != admin_pass:
        raise HTTPException(status_code=401, detail="Invalid admin password")
    return {"message": "Login successful"}

@app.post("/api/auth/unlock")
async def unlock_profiles(request: UnlockRequest, background_tasks: BackgroundTasks):
    global MASTER_PASSWORD
    MASTER_PASSWORD = request.password
    task_id = str(uuid.uuid4())
    TASK_STATUS[task_id] = {"status": "started", "progress": 0}
    background_tasks.add_task(process_decryption, task_id)
    return {"task_id": task_id}

@app.get("/api/task/{task_id}/status")
async def get_task_status(task_id: str):
    return TASK_STATUS.get(task_id, {"status": "not_found"})

@app.get("/api/personas")
async def get_personas():
    """Fetch all personas from SQLite database."""
    return get_all_personas()

@app.get("/api/apps/complete")
async def get_complete_apps():
    if not CONFIG_COMPLETE_PATH.exists():
        raise HTTPException(status_code=404, detail="config.complete.json not found")
    
    try:
        # 1. Use jq to convert the 'sites' object into a list of values
        # '.sites | to_entries[] | .value' extracts each site object from the dictionary
        cmd = ['jq', '-c', '[.sites | to_entries[] | .value]']
        
        result = subprocess.run(
            cmd + [str(CONFIG_COMPLETE_PATH)],
            capture_output=True, text=True, check=True
        )
        
        output = result.stdout.strip()
        if not output or output == "[]":
            return []

        # 2. Parse the list returned by jq
        sites_list = json.loads(output)
        
        apps = []
        for site in sites_list:
            if isinstance(site, dict):
                config = site.get("config", {})
                ulid = site.get("ulid", site.get("id"))
                raw_name = config.get("name")
                url = config.get("document_url", config.get("start_url", ""))
                
                # Fallback for null names: use the domain from the URL
                display_name = raw_name
                if not display_name and url:
                    try:
                        parsed = urlparse(url)
                        display_name = parsed.netloc.replace("www.", "").capitalize()
                    except:
                        display_name = "Unknown App"

                apps.append({
                    "id": ulid,
                    "name": display_name,
                    "url": url
                })
                
        return apps

    except subprocess.CalledProcessError as e:
        raise HTTPException(status_code=500, detail=f"jq error: {e.stderr}")
    except FileNotFoundError:
        raise HTTPException(status_code=500, detail="jq is not installed.")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

def merge_configs(personas: List[Dict[str, Any]], is_install_mode: bool = False) -> Dict[str, Any]:
    """
    Merges enabled personas into a deduplicated runtime config.
    - If is_install_mode=True: includes ALL sites from complete config.
    - If no personas enabled (and not install mode): returns complete config as fallback.
    - Uses set() for O(1) deduplication across overlapping personas.
    """
    if not CONFIG_COMPLETE_PATH.exists():
        raise FileNotFoundError("config.complete.json not found.")

    with open(CONFIG_COMPLETE_PATH, 'r') as f:
        complete_config = json.load(f)

    # Normalize sites source (handle both Object and Array formats)
    sites_source = complete_config.get("sites", {})
    all_sites = {}
    if isinstance(sites_source, dict):
        all_sites = sites_source
    elif isinstance(sites_source, list):
        for s in sites_source:
            if isinstance(s, dict) and "id" in s:
                all_sites[s["id"]] = s

    # Determine which app IDs to include
    enabled_app_ids = set()
    
    if is_install_mode:
        # Installation Mode: Include EVERYTHING
        enabled_app_ids = set(all_sites.keys())
    else:
        # Runtime Mode: Union of all enabled personas
        for persona in personas:
            if persona.get('enabled'):
                enabled_app_ids.update(persona.get('app_ids', []))
        
        # Fallback: If no personas enabled, use complete config
        if not enabled_app_ids:
            enabled_app_ids = set(all_sites.keys())

    # Build filtered sites list (preserving original site objects)
    filtered_sites = []
    for site_id in enabled_app_ids:
        if site_id in all_sites:
            filtered_sites.append(all_sites[site_id])

    return {
        "sites": filtered_sites,
        "version": complete_config.get("version", 1),
        "profiles": complete_config.get("profiles", {}),
        "arguments": complete_config.get("arguments", {}),
        "variables": complete_config.get("variables", {})
    }


@app.post("/api/merge")
async def trigger_merge(payload: dict = None):
    """Triggers the merge engine with optional install mode flag."""
    is_install = payload.get("is_install_mode", False) if payload else False
    try:
        # Fetch current personas from SQLite
        personas = get_all_personas()
        new_config = merge_configs(personas, is_install)
        with open(CONFIG_RUNTIME_PATH, 'w') as f:
            json.dump(new_config, f, indent=2)
        
        # Save current enabled persona state to SQLite
        enabled_persona_ids = [p["id"] for p in personas if p["enabled"]]
        save_config_state("enabled_personas", enabled_persona_ids)
        
        mode_label = "INSTALLATION" if is_install else "RUNTIME"
        return {
            "status": "ok", 
            "message": f"{mode_label} config merged successfully. {len(new_config['sites'])} sites active."
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/encrypt/now")
async def encrypt_now(background_tasks: BackgroundTasks):
    task_id = str(uuid.uuid4())
    TASK_STATUS[task_id] = {"status": "started"}
    background_tasks.add_task(process_encryption, task_id)
    return {"task_id": task_id}

@app.post("/api/init/complete-config")
async def create_complete_config():
    if CONFIG_COMPLETE_PATH.exists():
        raise HTTPException(status_code=400, detail="config.complete.json already exists.")
    
    if not CONFIG_RUNTIME_PATH.exists():
        raise HTTPException(status_code=404, detail="No config.json found to copy from.")
        
    try:
        shutil.copy2(CONFIG_RUNTIME_PATH, CONFIG_COMPLETE_PATH)
        return {"status": "ok", "message": "config.complete.json created successfully."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# --- Pydantic Models ---
class LoginRequest(BaseModel):
    password: str

class PersonaCreate(BaseModel):
    name: str

class PersonaUpdate(BaseModel):
    enabled: Optional[bool] = None
    name: Optional[str] = None

class PersonaAppUpdate(BaseModel):
    app_ids: List[str]

@app.post("/api/personas")
async def create_persona(payload: PersonaCreate):
    """Creates a new empty persona."""
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="Persona name cannot be empty")
    
    # Create persona in SQLite database
    new_persona = db_create_persona(payload.name)
    return new_persona

@app.put("/api/personas/{persona_id}")
async def update_persona(persona_id: int, payload: PersonaUpdate):
    """Updates persona name or enabled status."""
    # Update in SQLite database
    updated_persona = db_update_persona(persona_id, name=payload.name, enabled=payload.enabled)
    
    if not updated_persona:
        raise HTTPException(status_code=404, detail="Persona not found")
    
    # Trigger merge to update config.json immediately after enabling/disabling
    if payload.enabled is not None:
        try:
            await trigger_merge(None)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to merge config: {str(e)}")
        
    return {"status": "ok", "message": f"Persona '{updated_persona['name']}' updated.", "persona": updated_persona}

@app.delete("/api/personas/{persona_id}")
async def delete_persona(persona_id: int):
    """Deletes a persona. If enabled, it will be removed from runtime config on next merge."""
    success = db_delete_persona(persona_id)
    
    if not success:
        raise HTTPException(status_code=404, detail="Persona not found")
    
    # Trigger merge to update config.json
    await trigger_merge(None)
    
    return {"status": "ok", "message": "Persona deleted."}

@app.put("/api/personas/{persona_id}/apps")
async def update_persona_apps(persona_id: int, payload: PersonaAppUpdate):
    """Updates the list of app_ids for a persona (used during edit mode)."""
    success = set_persona_apps(persona_id, payload.app_ids)
    
    if not success:
        raise HTTPException(status_code=404, detail="Persona not found")
    
    # Trigger merge to update config.json
    await trigger_merge(None)
    
    # Return updated persona
    updated_persona = db_update_persona(persona_id)  # Just fetch, no changes
    return {"status": "ok", "message": "Persona apps updated.", "persona": updated_persona}

# At the bottom of main.py
ensure_complete_config()