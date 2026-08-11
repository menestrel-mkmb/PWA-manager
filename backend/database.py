"""
SQLite Database Module for Persona Manager
Handles persistence for personas, persona_apps, config_state, and desktop_files
"""
import sqlite3
import json
import pathlib
from typing import List, Dict, Any, Optional
from contextlib import contextmanager

DB_PATH = pathlib.Path(__file__).parent / "persona_manager.db"

@contextmanager
def get_db_connection():
    """Context manager for database connections."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # Enable dict-like access to rows
    try:
        yield conn
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

def init_db():
    """Initialize the database schema and default data."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Create personas table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS personas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                enabled BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Create persona_apps junction table (many-to-many relationship)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS persona_apps (
                persona_id INTEGER NOT NULL,
                app_id TEXT NOT NULL,
                PRIMARY KEY (persona_id, app_id),
                FOREIGN KEY (persona_id) REFERENCES personas(id) ON DELETE CASCADE
            )
        """)
        
        # Create config_state table for application state
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS config_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Create desktop_files tracking table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS desktop_files (
                app_id TEXT PRIMARY KEY,
                hidden BOOLEAN DEFAULT FALSE,
                original_path TEXT,
                hidden_path TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Create cache_whitelist table for excluding profiles from batch operations
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS cache_whitelist (
                app_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Create indexes for better query performance
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_persona_apps_persona ON persona_apps(persona_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_persona_apps_app ON persona_apps(app_id)")
        
        # Check if personas table is empty - if so, initialize with "All" persona
        cursor.execute("SELECT COUNT(*) FROM personas")
        if cursor.fetchone()[0] == 0:
            print("📦 Initializing database with 'All' persona...")
            _initialize_default_persona(cursor)
        
        print(f"✓ Database initialized at {DB_PATH}")


def _initialize_default_persona(cursor):
    """Create config.complete.json if missing and initialize 'All' persona with all sites."""
    import shutil
    from pathlib import Path
    
    firefoxpwa_dir = Path.home() / '.local' / 'share' / 'firefoxpwa'
    config_complete = firefoxpwa_dir / 'config.complete.json'
    config_file = firefoxpwa_dir / 'config.json'
    
    # Strategy: Ensure config.complete.json exists
    if not config_complete.exists():
        if config_file.exists():
            print(f"📋 Copying config.json to config.complete.json...")
            shutil.copy2(config_file, config_complete)
            print(f"✅ Created config.complete.json from config.json")
        else:
            print(f"⚠️  WARNING: Neither config.complete.json nor config.json exist!")
            print(f"   Please run firefoxpwa first to generate initial config, or manually create config.complete.json")
            # Create empty structure as fallback
            config_complete.parent.mkdir(parents=True, exist_ok=True)
            with open(config_complete, 'w') as f:
                json.dump({"sites": {}, "profiles": {}}, f)
    
    # Load all site IDs from config.complete.json
    try:
        with open(config_complete) as f:
            config_data = json.load(f)
        
        all_sites = list(config_data.get('sites', {}).keys())
        print(f"📊 Found {len(all_sites)} sites in config.complete.json")
        
        if not all_sites:
            print("⚠️  No sites found in config.complete.json")
            return
        
        # Create "All" persona - ENABLED by default to ensure valid config.json
        cursor.execute(
            "INSERT INTO personas (name, enabled) VALUES (?, ?)",
            ("All", 1)  # Start ENABLED to provide valid fallback config
        )
        all_persona_id = cursor.lastrowid
        
        # Add all sites to "All" persona
        for site_id in all_sites:
            cursor.execute(
                "INSERT INTO persona_apps (persona_id, app_id) VALUES (?, ?)",
                (all_persona_id, site_id)
            )
        
        print(f"✅ Created 'All' persona with {len(all_sites)} sites (ID: {all_persona_id}) - ENABLED by default")
        print(f"💡 The 'All' persona ensures a valid config.json on first run")
        print(f"💡 Disable it and create custom personas to use selective mode")
        
    except Exception as e:
        print(f"❌ Error initializing default persona: {e}")
        import traceback
        traceback.print_exc()

# --- Personas CRUD Operations ---

def get_all_personas() -> List[Dict[str, Any]]:
    """Fetch all personas with their associated app_ids."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Get all personas
        cursor.execute("SELECT id, name, enabled FROM personas ORDER BY id")
        personas_rows = cursor.fetchall()
        
        personas = []
        for row in personas_rows:
            persona = {
                "id": row["id"],
                "name": row["name"],
                "enabled": bool(row["enabled"]),
                "app_ids": []
            }
            
            # Get associated app_ids
            cursor.execute(
                "SELECT app_id FROM persona_apps WHERE persona_id = ?", 
                (row["id"],)
            )
            app_rows = cursor.fetchall()
            persona["app_ids"] = [app_row["app_id"] for app_row in app_rows]
            
            personas.append(persona)
        
        return personas

def create_persona(name: str) -> Dict[str, Any]:
    """Create a new persona with empty app_ids."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute(
            "INSERT INTO personas (name, enabled) VALUES (?, ?)",
            (name.strip(), False)
        )
        persona_id = cursor.lastrowid
        
        return {
            "id": persona_id,
            "name": name.strip(),
            "enabled": False,
            "app_ids": []
        }

def update_persona(persona_id: int, name: Optional[str] = None, enabled: Optional[bool] = None) -> Optional[Dict[str, Any]]:
    """Update persona name and/or enabled status."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Check if persona exists
        cursor.execute("SELECT id, name, enabled FROM personas WHERE id = ?", (persona_id,))
        row = cursor.fetchone()
        if not row:
            return None
        
        updates = []
        values = []
        
        if name is not None:
            updates.append("name = ?")
            values.append(name.strip())
        
        if enabled is not None:
            updates.append("enabled = ?")
            values.append(enabled)
        
        if updates:
            values.append(persona_id)
            cursor.execute(
                f"UPDATE personas SET {', '.join(updates)}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                values
            )
        
        # Fetch updated persona
        return _get_persona_by_id(conn, persona_id)

def delete_persona(persona_id: int) -> bool:
    """Delete a persona and its associated apps."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute("DELETE FROM personas WHERE id = ?", (persona_id,))
        return cursor.rowcount > 0

def _get_persona_by_id(conn, persona_id: int) -> Optional[Dict[str, Any]]:
    """Helper to fetch a single persona with app_ids."""
    cursor = conn.cursor()
    
    cursor.execute("SELECT id, name, enabled FROM personas WHERE id = ?", (persona_id,))
    row = cursor.fetchone()
    
    if not row:
        return None
    
    persona = {
        "id": row["id"],
        "name": row["name"],
        "enabled": bool(row["enabled"]),
        "app_ids": []
    }
    
    cursor.execute("SELECT app_id FROM persona_apps WHERE persona_id = ?", (persona_id,))
    app_rows = cursor.fetchall()
    persona["app_ids"] = [app_row["app_id"] for app_row in app_rows]
    
    return persona

# --- Persona Apps Management ---

def set_persona_apps(persona_id: int, app_ids: List[str]) -> bool:
    """Replace all app_ids for a persona."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Check if persona exists
        cursor.execute("SELECT id FROM personas WHERE id = ?", (persona_id,))
        if not cursor.fetchone():
            return False
        
        # Remove existing associations
        cursor.execute("DELETE FROM persona_apps WHERE persona_id = ?", (persona_id,))
        
        # Add new associations
        for app_id in app_ids:
            cursor.execute(
                "INSERT OR IGNORE INTO persona_apps (persona_id, app_id) VALUES (?, ?)",
                (persona_id, app_id)
            )
        
        return True

def add_app_to_persona(persona_id: int, app_id: str) -> bool:
    """Add a single app to a persona."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        try:
            cursor.execute(
                "INSERT OR IGNORE INTO persona_apps (persona_id, app_id) VALUES (?, ?)",
                (persona_id, app_id)
            )
            return True
        except sqlite3.IntegrityError:
            return False

def remove_app_from_persona(persona_id: int, app_id: str) -> bool:
    """Remove a single app from a persona."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute(
            "DELETE FROM persona_apps WHERE persona_id = ? AND app_id = ?",
            (persona_id, app_id)
        )
        return cursor.rowcount > 0

# --- Config State Management ---

def save_config_state(key: str, value: Any) -> None:
    """Save a configuration state value."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute(
            """INSERT OR REPLACE INTO config_state (key, value, updated_at) 
               VALUES (?, ?, CURRENT_TIMESTAMP)""",
            (key, json.dumps(value))
        )

def get_config_state(key: str, default: Any = None) -> Any:
    """Retrieve a configuration state value."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute("SELECT value FROM config_state WHERE key = ?", (key,))
        row = cursor.fetchone()
        
        if row:
            return json.loads(row["value"])
        return default

def delete_config_state(key: str) -> None:
    """Delete a configuration state entry."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM config_state WHERE key = ?", (key,))

# --- Desktop Files Tracking ---

def track_desktop_file(app_id: str, hidden: bool, original_path: Optional[str] = None, hidden_path: Optional[str] = None) -> None:
    """Track the hide/restore status of a desktop file."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute(
            """INSERT OR REPLACE INTO desktop_files (app_id, hidden, original_path, hidden_path, updated_at)
               VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)""",
            (app_id, hidden, original_path, hidden_path)
        )

def get_hidden_desktop_files() -> List[Dict[str, Any]]:
    """Get all tracked hidden desktop files."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute("SELECT app_id, hidden, original_path, hidden_path FROM desktop_files WHERE hidden = TRUE")
        rows = cursor.fetchall()
        
        return [
            {
                "app_id": row["app_id"],
                "hidden": bool(row["hidden"]),
                "original_path": row["original_path"],
                "hidden_path": row["hidden_path"]
            }
            for row in rows
        ]

def is_desktop_file_hidden(app_id: str) -> bool:
    """Check if a specific desktop file is marked as hidden."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute("SELECT hidden FROM desktop_files WHERE app_id = ?", (app_id,))
        row = cursor.fetchone()
        
        return bool(row["hidden"]) if row else False

def log_desktop_file_action(app_id: str, file_path: str, action: str) -> None:
    """Log a desktop file hide/restore action.
    
    Args:
        app_id: The application ID
        file_path: Current path of the desktop file
        action: Either 'hidden' or 'restored'
    """
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        if action == 'hidden':
            # Track as hidden
            cursor.execute(
                """INSERT OR REPLACE INTO desktop_files (app_id, hidden, hidden_path, updated_at)
                   VALUES (?, TRUE, ?, CURRENT_TIMESTAMP)""",
                (app_id, file_path)
            )
        elif action == 'restored':
            # Track as visible
            cursor.execute(
                """INSERT OR REPLACE INTO desktop_files (app_id, hidden, original_path, updated_at)
                   VALUES (?, FALSE, ?, CURRENT_TIMESTAMP)""",
                (app_id, file_path)
            )

# --- Cache Whitelist Management ---

def get_cache_whitelist() -> List[str]:
    """Get list of whitelisted profile app_ids."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT app_id FROM cache_whitelist ORDER BY name")
        rows = cursor.fetchall()
        return [row["app_id"] for row in rows]

def add_to_cache_whitelist(app_id: str, name: str) -> None:
    """Add a profile to the cache whitelist."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR REPLACE INTO cache_whitelist (app_id, name, added_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
            (app_id, name)
        )

def remove_from_cache_whitelist(app_id: str) -> None:
    """Remove a profile from the cache whitelist."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM cache_whitelist WHERE app_id = ?", (app_id,))

def sync_new_sites() -> List[str]:
    """Sync new sites from config.json to config.complete.json and 'All' persona.
    
    Compares config.json (current state) with config.complete.json (master list).
    Adds any missing sites to config.complete.json and the 'All' persona.
    
    Returns:
        List of newly synced site IDs
    """
    import shutil
    from pathlib import Path
    
    firefoxpwa_dir = Path.home() / '.local' / 'share' / 'firefoxpwa'
    config_complete = firefoxpwa_dir / 'config.complete.json'
    config_runtime = firefoxpwa_dir / 'config.json'
    
    if not config_complete.exists():
        print("⚠️ config.complete.json not found, cannot sync")
        return []
    
    if not config_runtime.exists():
        print("⚠️ config.json not found, nothing to sync")
        return []
    
    try:
        with open(config_complete) as f:
            complete_data = json.load(f)
        with open(config_runtime) as f:
            runtime_data = json.load(f)
        
        # Get site IDs from both configs
        complete_sites = set(complete_data.get('sites', {}).keys())
        runtime_sites = set(runtime_data.get('sites', {}).keys())
        
        # Find new sites in runtime that are not in complete
        new_site_ids = runtime_sites - complete_sites
        
        if not new_site_ids:
            print("✓ No new sites to sync")
            return []
        
        # Add new sites to config.complete.json
        for site_id in new_site_ids:
            if site_id in runtime_data['sites']:
                complete_data['sites'][site_id] = runtime_data['sites'][site_id]
        
        # Save updated config.complete.json
        with open(config_complete, 'w') as f:
            json.dump(complete_data, f, indent=2)
        
        # Add new sites to 'All' persona
        with get_db_connection() as conn:
            cursor = conn.cursor()
            
            # Find 'All' persona
            cursor.execute("SELECT id FROM personas WHERE name = 'All'")
            row = cursor.fetchone()
            
            if row:
                all_persona_id = row["id"]
                for site_id in new_site_ids:
                    cursor.execute(
                        "INSERT OR IGNORE INTO persona_apps (persona_id, app_id) VALUES (?, ?)",
                        (all_persona_id, site_id)
                    )
                print(f"✓ Added {len(new_site_ids)} new sites to 'All' persona")
            else:
                print("⚠️ 'All' persona not found, skipping persona assignment")
        
        print(f"✓ Synced {len(new_site_ids)} new sites to config.complete.json")
        return list(new_site_ids)
        
    except Exception as e:
        print(f"❌ Error syncing sites: {e}")
        import traceback
        traceback.print_exc()
        return []

# Initialize database on module import
init_db()
