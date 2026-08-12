import os
import json
import pathlib
import shutil
import uuid
import time
import subprocess
import tempfile
import logging
from dotenv import load_dotenv
from urllib.parse import urlparse
from typing import List, Dict, Any, Optional

from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

# Configure logging
logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)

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
    get_config_state,
    log_desktop_file_action,
    get_cache_whitelist,
    add_to_cache_whitelist,
    remove_from_cache_whitelist,
    sync_new_sites,
    get_db_connection
)

# Import Phase 5 Foundation modules
from desktop_manager import (
    detect_desktop_environment,
    reload_desktop_environment,
    hide_desktop_file,
    restore_desktop_file,
    bulk_hide_desktop_files,
    bulk_restore_desktop_files,
    get_all_firefoxpwa_desktop_files
)
from cache_manager import (
    get_all_profiles,
    get_cache_config_status_by_app_id,
    apply_cache_limit_to_profile,
    remove_cache_limit_from_profile,
    apply_cache_limit_batch,
    remove_cache_limit_batch,
    get_whitelisted_profiles,
    add_to_whitelist,
    remove_from_whitelist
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
    """
    If config.complete.json is missing, try to create it from:
    1. Current config.json (if exists)
    2. Or initialize with empty structure if firefoxpwa hasn't been run yet
    
    Returns True if file was created/found, False if still missing.
    """
    if CONFIG_COMPLETE_PATH.exists():
        return True
    
    # Try to copy from existing config.json
    if CONFIG_RUNTIME_PATH.exists():
        print("⚠️ config.complete.json not found. Creating from current config.json...")
        shutil.copy2(CONFIG_RUNTIME_PATH, CONFIG_COMPLETE_PATH)
        return True
    
    # firefoxpwa hasn't been run yet - create minimal valid structure
    print("⚠️ No firefoxpwa config found. Initializing empty config.complete.json...")
    FPWA_DIR.mkdir(parents=True, exist_ok=True)
    
    empty_config = {
        "sites": {},
        "profiles": {},
        "arguments": {},
        "variables": {},
        "version": 1
    }
    
    with open(CONFIG_COMPLETE_PATH, 'w') as f:
        json.dump(empty_config, f, indent=2)
    
    # Also create empty config.json
    with open(CONFIG_RUNTIME_PATH, 'w') as f:
        json.dump(empty_config, f, indent=2)
    
    print(f"✅ Created empty config files at {FPWA_DIR}")
    print("💡 Run firefoxpwa and add some sites first, then use 'Site Sync' to populate config.complete.json")
    return True

def check_profile_lock(profile_path: str) -> bool:
    """
    Checks if a Firefox profile is currently locked.
    Returns True if locked (running), False if safe to encrypt.
    """
    profile_dir = pathlib.Path(profile_path)
    lock_files = ['lock', 'parent.lock']
    
    for lock_file in lock_files:
        lock_path = profile_dir / lock_file
        if lock_path.exists():
            logger.warning(f"Profile lock detected: {lock_path}")
            return True
    
    return False


def run_cache_cleaner_script(profile_path: str) -> bool:
    """
    Runs the bash cache cleaner script before encryption.
    Returns True if successful or script not found, False on error.
    """
    script_path = pathlib.Path(__file__).parent / "scripts" / "clean_cache.sh"
    
    if not script_path.exists():
        logger.warning(f"Cache cleaner script not found: {script_path}")
        return True
    
    try:
        result = subprocess.run(
            ['bash', str(script_path), profile_path],
            capture_output=True,
            text=True,
            timeout=60
        )
        if result.returncode == 0:
            logger.info(f"Cache cleaner completed for {profile_path}")
            return True
        else:
            logger.warning(f"Cache cleaner returned {result.returncode}: {result.stderr}")
            return True  # Non-blocking
    except subprocess.TimeoutExpired:
        logger.error("Cache cleaner timed out")
        return True
    except Exception as e:
        logger.error(f"Cache cleaner error: {e}")
        return True


def inject_user_js(profile_path: str) -> bool:
    """
    Injects user.js with cache limits into a decrypted profile.
    Called after decryption, before the profile is used.
    """
    from cache_manager import apply_cache_limit_to_profile
    return apply_cache_limit_to_profile(profile_path)


def get_profile_path_from_app_id(app_id: str) -> Optional[str]:
    """
    Finds the Firefox profile path for a given app_id.
    Searches profiles.ini for profiles containing the app_id reference.
    """
    from cache_manager import find_firefox_profiles_dir
    
    profiles_dir = find_firefox_profiles_dir()
    if not profiles_dir:
        return None
    
    for profile_path in profiles_dir.iterdir():
        if profile_path.is_dir():
            prefs_file = profile_path / "prefs.js"
            if prefs_file.exists():
                try:
                    with open(prefs_file, 'r') as f:
                        content = f.read()
                        if app_id in content:
                            return str(profile_path)
                except Exception as e:
                    logger.debug(f"Error reading prefs.js for {profile_path}: {e}")
    
    return None


def process_decryption(task_id: str):
    """
    Decrypts all enabled profiles to temp directory.
    Updates task status with progress.
    """
    try:
        TEMP_DIR.mkdir(exist_ok=True)
        
        # Get enabled personas
        personas = get_all_personas()
        enabled_personas = [p for p in personas if p.get('enabled')]
        
        if not enabled_personas:
            logger.info("No personas enabled for decryption")
            TASK_STATUS[task_id]["status"] = "completed"
            TASK_STATUS[task_id]["progress"] = 100
            return
        
        # Collect all unique app_ids from enabled personas
        app_ids = set()
        for persona in enabled_personas:
            app_ids.update(persona.get('app_ids', []))
        
        total_apps = len(app_ids)
        processed = 0
        
        for app_id in app_ids:
            # Find profile path for this app
            profile_path = get_profile_path_from_app_id(app_id)
            if not profile_path:
                logger.warning(f"No Firefox profile found for app_id: {app_id}")
                processed += 1
                TASK_STATUS[task_id]["progress"] = int((processed / total_apps) * 100)
                continue
            
            # Check if encrypted archive exists (in firefoxpwa dir)
            # Encrypted files are stored as <app_id>.enc in FPWA_DIR
            encrypted_archive = FPWA_DIR / f"{app_id}.enc"
            
            if not encrypted_archive.exists():
                logger.info(f"No encrypted archive for {app_id}, skipping")
                processed += 1
                TASK_STATUS[task_id]["progress"] = int((processed / total_apps) * 100)
                continue
            
            # Decrypt to temp folder
            extract_path = TEMP_DIR / app_id
            extract_path.mkdir(exist_ok=True)
            
            try:
                decrypt_profile(
                    str(encrypted_archive),
                    MASTER_PASSWORD,
                    str(extract_path)
                )
                logger.info(f"Decrypted profile {app_id} to {extract_path}")
                
                # Inject user.js with cache limits
                inject_user_js(str(extract_path))
                
            except Exception as e:
                logger.error(f"Failed to decrypt {app_id}: {e}")
                TASK_STATUS[task_id]["error"] = f"Failed to decrypt {app_id}: {e}"
            
            processed += 1
            TASK_STATUS[task_id]["progress"] = int((processed / total_apps) * 100)
        
        TASK_STATUS[task_id]["status"] = "completed"
        TASK_STATUS[task_id]["progress"] = 100
        
        # Save decryption state to database
        save_config_state("decrypted_profiles", list(app_ids))
        
    except Exception as e:
        logger.error(f"Decryption task failed: {e}", exc_info=True)
        TASK_STATUS[task_id]["status"] = "failed"
        TASK_STATUS[task_id]["error"] = str(e)


def process_encryption(task_id: str):
    """
    Encrypts all decrypted profiles and cleans up temp folder.
    Runs cache cleaner before encryption and checks for profile locks.
    """
    try:
        # Get list of decrypted profiles from state
        decrypted_profiles = get_config_state("decrypted_profiles", [])
        
        if not decrypted_profiles:
            logger.info("No decrypted profiles to encrypt")
            TASK_STATUS[task_id]["status"] = "completed"
            TASK_STATUS[task_id]["progress"] = 100
            return
        
        total_profiles = len(decrypted_profiles)
        processed = 0
        
        for app_id in decrypted_profiles:
            extract_path = TEMP_DIR / app_id
            
            if not extract_path.exists():
                logger.info(f"Temp profile {app_id} not found, skipping")
                processed += 1
                TASK_STATUS[task_id]["progress"] = int((processed / total_profiles) * 100)
                continue
            
            # Check for profile locks
            if check_profile_lock(str(extract_path)):
                logger.error(f"Profile {app_id} is locked! Skipping encryption.")
                TASK_STATUS[task_id]["error"] = f"Profile {app_id} is currently running. Please close the PWA."
                processed += 1
                TASK_STATUS[task_id]["progress"] = int((processed / total_profiles) * 100)
                continue
            
            # Run cache cleaner script
            run_cache_cleaner_script(str(extract_path))
            
            # Encrypt profile
            encrypted_archive = FPWA_DIR / f"{app_id}.enc"
            
            try:
                encrypt_profile(
                    str(extract_path),
                    MASTER_PASSWORD,
                    str(encrypted_archive)
                )
                logger.info(f"Encrypted profile {app_id} to {encrypted_archive}")
                
                # Remove temp folder
                shutil.rmtree(extract_path, ignore_errors=True)
                
            except Exception as e:
                logger.error(f"Failed to encrypt {app_id}: {e}")
                TASK_STATUS[task_id]["error"] = f"Failed to encrypt {app_id}: {e}"
            
            processed += 1
            TASK_STATUS[task_id]["progress"] = int((processed / total_profiles) * 100)
        
        # Clear decryption state
        save_config_state("decrypted_profiles", [])
        
        TASK_STATUS[task_id]["status"] = "completed"
        TASK_STATUS[task_id]["progress"] = 100
        
    except Exception as e:
        logger.error(f"Encryption task failed: {e}", exc_info=True)
        TASK_STATUS[task_id]["status"] = "failed"
        TASK_STATUS[task_id]["error"] = str(e)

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


def backup_config_file(config_path: pathlib.Path) -> pathlib.Path:
    """Creates a timestamped backup of the config file."""
    if not config_path.exists():
        return None
    
    backup_dir = config_path.parent / "backups"
    backup_dir.mkdir(exist_ok=True)
    
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"{config_path.stem}_{timestamp}.json"
    shutil.copy2(config_path, backup_path)
    return backup_path

def validate_firefoxpwa_config(config_path: pathlib.Path) -> bool:
    """Validates that the config file is valid JSON.
    
    Note: firefoxpwa CLI can return non-zero exit codes for various reasons
    (like profile issues) that don't necessarily mean the config JSON is invalid.
    We primarily validate JSON syntax and treat CLI errors as warnings.
    """
    try:
        # Primary validation: JSON syntax
        with open(config_path, 'r') as f:
            json.load(f)
        
        logger.info("Config JSON syntax is valid")
        
        # Secondary check: firefoxpwa CLI (optional, non-blocking)
        try:
            result = subprocess.run(
                ['firefoxpwa', 'profile', 'list'],
                capture_output=True,
                text=True,
                timeout=10
            )
            
            logger.debug(f"firefoxpwa CLI - exit code: {result.returncode}")
            
            if result.returncode != 0:
                # Log as warning but don't fail validation
                logger.warning(f"firefoxpwa CLI returned exit code {result.returncode}")
                logger.warning(f"stderr: {result.stderr[:500] if result.stderr else 'N/A'}")
                # Don't return False here - CLI issues don't mean config is invalid
            else:
                logger.info("firefoxpwa CLI validation passed")
                
        except (subprocess.TimeoutExpired, FileNotFoundError) as cli_err:
            logger.warning(f"firefoxpwa CLI not available or timed out: {cli_err}")
        
        # JSON is valid, so return True regardless of CLI status
        return True
        
    except json.JSONDecodeError as e:
        logger.error(f"Config JSON validation failed: {e}")
        return False
    except Exception as e:
        logger.error(f"Unexpected error during config validation: {e}")
        return False

def restore_from_backup(backup_path: pathlib.Path, original_path: pathlib.Path):
    """Restores config from backup if validation fails."""
    if backup_path and backup_path.exists():
        shutil.copy2(backup_path, original_path)
        print(f"✅ Restored config from backup: {backup_path}")

def reload_daemon():
    """Attempts to reload the firefoxpwa daemon."""
    try:
        # Try systemctl first (systemd-based systems)
        result = subprocess.run(
            ['systemctl', '--user', 'reload-or-restart', 'firefoxpwa'],
            capture_output=True,
            text=True,
            timeout=5
        )
        if result.returncode == 0:
            print("✅ Daemon reloaded via systemctl")
            return True
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    
    try:
        # Fallback: send SIGHUP to daemon process
        result = subprocess.run(
            ['pgrep', '-f', 'firefoxpwa'],
            capture_output=True,
            text=True,
            timeout=5
        )
        if result.stdout.strip():
            pids = result.stdout.strip().split('\n')
            for pid in pids:
                subprocess.run(['kill', '-HUP', pid], capture_output=True)
            print(f"✅ Sent SIGHUP to daemon processes: {pids}")
            return True
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    
    print("⚠️ Could not reload daemon (not running or no permission)")
    return False

def manage_desktop_files(personas: List[Dict[str, Any]], all_sites: Dict[str, Any]):
    """Hides/restores .desktop files based on enabled personas."""
    # Determine which app IDs should be visible
    enabled_app_ids = set()
    for persona in personas:
        if persona.get('enabled'):
            enabled_app_ids.update(persona.get('app_ids', []))
    
    # If no personas enabled, show all (install mode fallback)
    if not enabled_app_ids:
        enabled_app_ids = set(all_sites.keys())
    
    # Find desktop file directory
    desktop_dir = pathlib.Path.home() / ".local" / "share" / "applications"
    if not desktop_dir.exists():
        return
    
    # Hide/show desktop files based on enabled state
    for app_id, site_data in all_sites.items():
        # Desktop file naming convention varies; try common patterns
        possible_names = [
            f"firefoxpwa-{app_id}.desktop",
            f"io.github.filippoocchiusi.firefoxpwa.{app_id}.desktop",
            f"firefox-pwa-{app_id}.desktop"
        ]
        
        desktop_file = None
        for name in possible_names:
            candidate = desktop_dir / name
            if candidate.exists():
                desktop_file = candidate
                break
        
        if not desktop_file:
            continue
        
        # Check current visibility state
        is_hidden = desktop_file.name.startswith('.')
        should_be_visible = app_id in enabled_app_ids
        
        if should_be_visible and is_hidden:
            # Restore: rename to remove leading dot
            new_name = desktop_file.name.lstrip('.')
            new_path = desktop_dir / new_name
            try:
                desktop_file.rename(new_path)
                log_desktop_file_action(app_id, str(desktop_file), "restored")
                print(f"✅ Restored desktop file: {new_name}")
            except Exception as e:
                print(f"⚠️ Failed to restore {desktop_file.name}: {e}")
                
        elif not should_be_visible and not is_hidden:
            # Hide: rename to add leading dot
            hidden_name = '.' + desktop_file.name
            hidden_path = desktop_dir / hidden_name
            try:
                desktop_file.rename(hidden_path)
                log_desktop_file_action(app_id, str(hidden_path), "hidden")
                print(f"✅ Hidden desktop file: {hidden_name}")
            except Exception as e:
                print(f"⚠️ Failed to hide {desktop_file.name}: {e}")

@app.post("/api/merge")
async def trigger_merge(payload: dict = None):
    """Triggers the merge engine with optional install mode flag."""
    is_install = payload.get("is_install_mode", False) if payload else False
    backup_path = None
    
    try:
        # Ensure config files exist before merging
        ensure_complete_config()
        
        # Fetch current personas from SQLite
        personas = get_all_personas()
        
        # Load complete config to get all sites
        with open(CONFIG_COMPLETE_PATH, 'r') as f:
            complete_config = json.load(f)
        
        # Normalize sites to dictionary format
        sites_source = complete_config.get("sites", {})
        all_sites = {}
        if isinstance(sites_source, dict):
            all_sites = sites_source
        elif isinstance(sites_source, list):
            for s in sites_source:
                if isinstance(s, dict) and "id" in s:
                    all_sites[s["id"]] = s
        
        # Build set of enabled app IDs
        enabled_app_ids = set()
        if is_install:
            enabled_app_ids = set(all_sites.keys())
        else:
            for persona in personas:
                if persona.get('enabled'):
                    enabled_app_ids.update(persona.get('app_ids', []))
            if not enabled_app_ids:
                enabled_app_ids = set(all_sites.keys())
        
        logger.info(f"Merging {len(enabled_app_ids)} sites from {len([p for p in personas if p.get('enabled')])} enabled personas")
        
        # Filter sites directly in Python (handles both dict and list formats)
        if isinstance(sites_source, dict):
            # Sites is an object keyed by site ID
            filtered_sites = {
                site_id: site_data
                for site_id, site_data in sites_source.items()
                if site_id in enabled_app_ids
            }
        else:
            # Sites is an array
            filtered_sites = [
                site for site in sites_source
                if isinstance(site, dict) and site.get("id") in enabled_app_ids
            ]
        
        logger.debug(f"Filtered {len(filtered_sites) if isinstance(filtered_sites, dict) else len(filtered_sites)} sites successfully")
        
        # Build final config preserving other sections
        new_config = {
            "sites": filtered_sites,
            "version": complete_config.get("version", 1),
            "profiles": complete_config.get("profiles", {}),
            "arguments": complete_config.get("arguments", {}),
            "variables": complete_config.get("variables", {})
        }
        
        # Check if config actually changed to avoid unnecessary backups
        config_changed = True
        if CONFIG_RUNTIME_PATH.exists():
            try:
                with open(CONFIG_RUNTIME_PATH, 'r') as f:
                    old_config = json.load(f)
                # Compare normalized JSON
                if json.dumps(old_config, sort_keys=True) == json.dumps(new_config, sort_keys=True):
                    config_changed = False
                    logger.info("Config unchanged, skipping write and backup")
            except Exception as e:
                logger.warning(f"Could not compare configs: {e}")
        
        if config_changed:
            # Create single static backup (no timestamp)
            backup_path = CONFIG_RUNTIME_PATH.parent / "config_backup.json"
            if CONFIG_RUNTIME_PATH.exists():
                shutil.copy2(CONFIG_RUNTIME_PATH, backup_path)
                logger.info(f"Created backup at {backup_path}")
            
            # Write to temporary file first, then atomic replace
            temp_fd, temp_path = tempfile.mkstemp(suffix='.json', dir=CONFIG_RUNTIME_PATH.parent)
            try:
                with os.fdopen(temp_fd, 'w') as f:
                    json.dump(new_config, f, indent=2, sort_keys=True)
                
                # Atomic replace
                shutil.move(temp_path, CONFIG_RUNTIME_PATH)
                logger.info("Config written successfully")
            except Exception as e:
                logger.error(f"Failed to write config: {e}")
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
                raise
        else:
            logger.info("Skipping config write (no changes)")
        
        # Validate the new config (only if we wrote changes)
        if config_changed:
            if not validate_firefoxpwa_config(CONFIG_RUNTIME_PATH):
                logger.error("Validation failed, restoring backup...")
                if backup_path and backup_path.exists():
                    shutil.copy2(backup_path, CONFIG_RUNTIME_PATH)
                    logger.info(f"Restored config from backup: {backup_path}")
                raise HTTPException(status_code=500, detail="Config validation failed, restored backup")
            
            # Save current enabled persona state to SQLite
            enabled_persona_ids = [p["id"] for p in personas if p["enabled"]]
            save_config_state("enabled_personas", enabled_persona_ids)
            
            # Manage desktop files (hide/show based on enabled state)
            manage_desktop_files(personas, all_sites)
            
            # Reload daemon to apply changes
            reload_daemon()
            logger.info("Daemon reloaded due to config changes")
        else:
            logger.info("Skipping daemon reload (no config changes)")
        
        mode_label = "INSTALLATION" if is_install else "RUNTIME"
        return {
            "status": "ok", 
            "message": f"{mode_label} config merged successfully. {len(enabled_app_ids)} sites active."
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Merge failed: {e}", exc_info=True)
        # Restore from backup on any error
        if backup_path and backup_path.exists():
            shutil.copy2(backup_path, CONFIG_RUNTIME_PATH)
            logger.info(f"Restored config from backup: {backup_path}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/encrypt/now")
async def encrypt_now(background_tasks: BackgroundTasks):
    task_id = str(uuid.uuid4())
    TASK_STATUS[task_id] = {"status": "started"}
    background_tasks.add_task(process_encryption, task_id)
    return {"task_id": task_id}

@app.post("/api/install-mode/enter")
async def enter_install_mode(background_tasks: BackgroundTasks):
    """
    Enters Installation (Sandbox) Mode.
    Enables all personas temporarily and decrypts all profiles.
    """
    # Store current state for restoration
    current_personas = get_all_personas()
    save_config_state("pre_install_personas", current_personas)
    
    # Enable all personas in database
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE personas SET enabled = TRUE")
        conn.commit()
    
    logger.info("Entered INSTALLATION MODE - all personas enabled")
    
    # Trigger merge to include all apps
    await trigger_merge({"is_install_mode": True})
    
    # Decrypt all profiles in background
    task_id = str(uuid.uuid4())
    TASK_STATUS[task_id] = {"status": "started", "progress": 0}
    background_tasks.add_task(process_decryption, task_id)
    
    return {"task_id": task_id, "message": "Installation mode entered. All personas enabled."}

@app.post("/api/install-mode/exit")
async def exit_install_mode(background_tasks: BackgroundTasks):
    """
    Exits Installation (Sandbox) Mode.
    Restores previous persona states and re-encrypts non-enabled profiles.
    Triggers sync to merge newly installed sites.
    """
    # Get stored pre-install state
    pre_install_personas = get_config_state("pre_install_personas", [])
    
    if not pre_install_personas:
        logger.warning("No pre-installation state found, using current personas")
        pre_install_personas = get_all_personas()
    
    # Restore enabled states in database
    with get_db_connection() as conn:
        cursor = conn.cursor()
        for persona in pre_install_personas:
            cursor.execute(
                "UPDATE personas SET enabled = ? WHERE id = ?",
                (persona.get('enabled', False), persona.get('id'))
            )
        conn.commit()
    
    logger.info("Exited INSTALLATION MODE - restoring previous state")
    
    # Trigger merge to revert config.json AND sync new sites to 'All' persona
    await trigger_merge({"is_install_mode": False})
    
    # Sync newly installed sites to 'All' persona
    try:
        await sync_new_sites()
        logger.info("Synced newly installed sites to 'All' persona")
    except Exception as e:
        logger.error(f"Failed to sync new sites: {e}")
    
    # Encrypt all decrypted profiles in background
    task_id = str(uuid.uuid4())
    TASK_STATUS[task_id] = {"status": "started", "progress": 0}
    background_tasks.add_task(process_encryption, task_id)
    
    return {"status": "ok", "message": "Installation mode exited. Previous state restored and new sites synced."}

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

# ============================================
# Phase 5 Foundation: Desktop & Cache Management
# ============================================

class ProfileCacheConfig(BaseModel):
    profile_name: str
    action: str  # 'apply' or 'remove'

class WhitelistAction(BaseModel):
    profile_name: str

@app.get("/api/desktop/files")
async def get_desktop_files():
    """Lists all firefoxpwa .desktop files with their visibility status."""
    return {"files": get_all_firefoxpwa_desktop_files()}

@app.post("/api/desktop/hide")
async def hide_single_desktop(payload: dict):
    """Hides a single .desktop file by app_id."""
    app_id = payload.get("app_id")
    if not app_id:
        raise HTTPException(status_code=400, detail="app_id required")
    
    success, path = hide_desktop_file(app_id)
    if success:
        reload_desktop_environment()
        return {"status": "ok", "message": f"Hidden {app_id}", "path": path}
    else:
        raise HTTPException(status_code=404, detail=f"Desktop file not found for {app_id}")

@app.post("/api/desktop/restore")
async def restore_single_desktop(payload: dict):
    """Restores a single hidden .desktop file by app_id."""
    app_id = payload.get("app_id")
    if not app_id:
        raise HTTPException(status_code=400, detail="app_id required")
    
    success, path = restore_desktop_file(app_id)
    if success:
        reload_desktop_environment()
        return {"status": "ok", "message": f"Restored {app_id}", "path": path}
    else:
        raise HTTPException(status_code=404, detail=f"Desktop file not found for {app_id}")

@app.post("/api/desktop/bulk-hide")
async def bulk_hide_desktop(payload: dict):
    """Hides multiple .desktop files by app_ids."""
    app_ids = payload.get("app_ids", [])
    if not app_ids:
        raise HTTPException(status_code=400, detail="app_ids list required")
    
    results = bulk_hide_desktop_files(app_ids, reload_de=True)
    return {"status": "ok", "results": results}

@app.post("/api/desktop/bulk-restore")
async def bulk_restore_desktop(payload: dict):
    """Restores multiple hidden .desktop files by app_ids."""
    app_ids = payload.get("app_ids", [])
    if not app_ids:
        raise HTTPException(status_code=400, detail="app_ids list required")
    
    results = bulk_restore_desktop_files(app_ids, reload_de=True)
    return {"status": "ok", "results": results}

@app.get("/api/cache/status")
async def get_cache_status():
    """Gets cache configuration status for all Firefox profiles."""
    return {"status": get_cache_config_status_by_app_id()}

@app.get("/api/profiles")
async def list_profiles():
    """Lists all Firefox profiles with their paths."""
    return {"profiles": get_all_profiles()}

@app.post("/api/cache/apply")
async def apply_cache_to_profile(payload: ProfileCacheConfig):
    """Applies 50MB cache limit to a specific profile."""
    profiles = get_all_profiles()
    profile = next((p for p in profiles if p['name'] == payload.profile_name), None)
    
    if not profile:
        raise HTTPException(status_code=404, detail=f"Profile '{payload.profile_name}' not found")
    
    if payload.action == 'apply':
        success = apply_cache_limit_to_profile(profile['absolute_path'])
    elif payload.action == 'remove':
        success = remove_cache_limit_from_profile(profile['absolute_path'])
    else:
        raise HTTPException(status_code=400, detail="action must be 'apply' or 'remove'")
    
    if success:
        return {"status": "ok", "message": f"Cache limit {payload.action}d for {payload.profile_name}"}
    else:
        raise HTTPException(status_code=500, detail="Failed to apply cache limit")

@app.post("/api/cache/batch-apply")
async def batch_apply_cache(payload: dict):
    """Applies 50MB cache limit to multiple profiles.
    
    payload: {
        "profile_names": ["profile1", "profile2"],  # empty = all
        "whitelist": ["excluded1"]  # optional
    }
    """
    profile_names = payload.get("profile_names", [])
    whitelist = set(payload.get("whitelist", []))
    
    results = apply_cache_limit_batch(profile_names, whitelist)
    return {"status": "ok", "results": results}

@app.post("/api/cache/batch-remove")
async def batch_remove_cache(payload: dict):
    """Removes cache limit from multiple profiles."""
    profile_names = payload.get("profile_names", [])
    whitelist = set(payload.get("whitelist", []))
    
    results = remove_cache_limit_batch(profile_names, whitelist)
    return {"status": "ok", "results": results}

@app.get("/api/scripts/cache/whitelist")
async def get_cache_whitelist_endpoint():
    """Gets the list of whitelisted profile app_ids."""
    return {"whitelist": list(get_whitelisted_profiles())}

@app.post("/api/scripts/cache/whitelist")
async def add_profile_to_whitelist(payload: dict):
    """Adds profiles to the whitelist (excluded from batch operations).
    
    payload: {"app_ids": ["id1", "id2"]}
    """
    app_ids = payload.get("app_ids", [])
    for app_id in app_ids:
        # Get profile name if available
        profiles = get_all_profiles()
        profile = next((p for p in profiles if p.get('app_id') == app_id), None)
        name = profile.get('name', '') if profile else ''
        add_to_whitelist(app_id, name)
    return {"status": "ok", "message": f"Added {len(app_ids)} profiles to whitelist"}

@app.delete("/api/scripts/cache/whitelist/{app_id}")
async def remove_profile_from_whitelist(app_id: str):
    """Removes a profile from the whitelist."""
    remove_from_whitelist(app_id)
    return {"status": "ok", "message": f"Removed {app_id} from whitelist"}

@app.get("/api/scripts/cache/profiles")
async def get_cache_profiles():
    """Gets all profiles with their cache limit status.
    
    Returns profiles from config.complete.json with app_id and name.
    Cache status is determined by checking user.js in Firefox profiles.
    If Firefox profiles directory doesn't exist, all profiles show as 'Default' status.
    """
    if not CONFIG_COMPLETE_PATH.exists():
        raise HTTPException(status_code=404, detail="config.complete.json not found")
    
    try:
        with open(CONFIG_COMPLETE_PATH) as f:
            data = json.load(f)
        
        # Get cache status by profile folder name (app_id)
        # This may return empty dict if Firefox profiles dir doesn't exist
        cache_status = get_cache_config_status_by_app_id()
        
        sites = data.get('sites', {})
        profiles = []
        
        for site_id, site_data in sites.items():
            config = site_data.get('config', {})
            name = config.get('name', 'Unknown')
            
            # Check if cache limit is applied
            # Direct match: site_id matches profile folder name
            has_limit = cache_status.get(site_id, False)
            
            profiles.append({
                "app_id": site_id,
                "name": name,
                "has_cache_limit": has_limit
            })
        
        return {"profiles": profiles}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/scripts/cache/apply")
async def apply_cache_limit_batch_endpoint(payload: dict):
    """Applies 50MB cache limit to selected profiles.
    
    payload: {"app_ids": ["id1", "id2"]}
    """
    app_ids = payload.get("app_ids", [])
    if not app_ids:
        raise HTTPException(status_code=400, detail="app_ids list required")
    
    results = []
    for app_id in app_ids:
        # Get profile path from firefoxpwa directory structure
        # Profile directories are typically in ~/.mozilla/firefox/
        success = apply_cache_limit_to_profile_by_app_id(app_id)
        results.append({"app_id": app_id, "success": success})
    
    return {"status": "ok", "results": results}

@app.post("/api/scripts/cache/revert")
async def revert_cache_limit_batch_endpoint(payload: dict):
    """Removes 50MB cache limit from selected profiles.
    
    payload: {"app_ids": ["id1", "id2"]}
    """
    app_ids = payload.get("app_ids", [])
    if not app_ids:
        raise HTTPException(status_code=400, detail="app_ids list required")
    
    results = []
    for app_id in app_ids:
        success = remove_cache_limit_from_profile_by_app_id(app_id)
        results.append({"app_id": app_id, "success": success})
    
    return {"status": "ok", "results": results}

@app.post("/api/sites/sync")
async def sync_sites_endpoint():
    """Manually trigger synchronization of new sites from config.json to config.complete.json."""
    new_sites = sync_new_sites()
    if new_sites:
        return {"status": "ok", "synced": new_sites, "count": len(new_sites)}
    else:
        return {"status": "ok", "message": "No new sites to sync"}

# At the bottom of main.py
ensure_complete_config()