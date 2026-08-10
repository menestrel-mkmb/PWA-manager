"""
Desktop Environment Manager for Phase 5 Foundation
Handles .desktop file hiding/renaming and DE-specific reload commands
"""
import pathlib
import subprocess
import os
from typing import List, Dict, Optional, Tuple
from database import track_desktop_file, is_desktop_file_hidden

DESKTOP_APPS_DIR = pathlib.Path.home() / ".local" / "share" / "applications"

def detect_desktop_environment() -> str:
    """
    Detects the current desktop environment (cinnamon, kde, gnome, etc.)
    Returns: 'cinnamon', 'kde', 'gnome', 'xfce', or 'unknown'
    """
    try:
        # Check environment variables first (most reliable)
        de = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        if "cinnamon" in de:
            return "cinnamon"
        elif "kde" in de:
            return "kde"
        elif "gnome" in de:
            return "gnome"
        elif "xfce" in de:
            return "xfce"
        
        # Fallback: check running processes
        result = subprocess.run(["ps", "e"], capture_output=True, text=True)
        output = result.stdout.lower()
        if "cinnamon" in output:
            return "cinnamon"
        elif "plasma" in output or "kwin" in output:
            return "kde"
        elif "gnome-shell" in output:
            return "gnome"
        elif "xfce" in output:
            return "xfce"
        
        return "unknown"
    except Exception as e:
        print(f"⚠️  Could not detect DE: {e}")
        return "unknown"


def get_de_reload_command(de_type: str) -> Optional[List[str]]:
    """
    Returns the command to refresh desktop environment after .desktop changes.
    Returns None if no specific action needed or unknown DE.
    """
    if de_type == "cinnamon":
        # Cinnamon: trigger nemo desktop reload
        return ["nemo", "--quit"]  # Nemo will auto-reload on restart
    elif de_type == "kde":
        # KDE: refresh plasma shell
        return ["qdbus", "org.kde.plasmashell", "/PlasmaShell", 
                "org.kde.PlasmaShell.evaluateScript", 
                "location.reload()"]
    elif de_type == "gnome":
        # GNOME: update desktop database (GNOME Shell monitors changes automatically)
        return ["update-desktop-database", str(DESKTOP_APPS_DIR)]
    elif de_type == "xfce":
        # XFCE: reload panel
        return ["xfce4-panel", "-r"]
    else:
        # Generic: update desktop database
        return ["update-desktop-database", str(DESKTOP_APPS_DIR)]


def reload_desktop_environment(de_type: Optional[str] = None) -> bool:
    """
    Reloads the desktop environment to reflect .desktop file changes.
    If de_type is None, auto-detects the DE.
    """
    if de_type is None:
        de_type = detect_desktop_environment()
    
    cmd = get_de_reload_command(de_type)
    if not cmd:
        print(f"ℹ️  No reload command for DE: {de_type}")
        return False
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            print(f"✅ Desktop environment ({de_type}) reloaded successfully")
            return True
        else:
            print(f"⚠️  DE reload failed: {result.stderr}")
            return False
    except subprocess.TimeoutExpired:
        print(f"⚠️  DE reload timed out")
        return False
    except FileNotFoundError:
        print(f"⚠️  Command not found for DE: {de_type}")
        return False
    except Exception as e:
        print(f"⚠️  DE reload error: {e}")
        return False


def find_desktop_file(app_id: str) -> Optional[pathlib.Path]:
    """
    Finds the .desktop file for a given app_id.
    Tries multiple naming conventions.
    """
    if not DESKTOP_APPS_DIR.exists():
        return None
    
    # Common naming patterns for firefoxpwa desktop files
    possible_names = [
        f"firefoxpwa-{app_id}.desktop",
        f"io.github.filippoocchiusi.firefoxpwa.{app_id}.desktop",
        f"firefox-pwa-{app_id}.desktop",
        f"pwamanager-{app_id}.desktop",
    ]
    
    for name in possible_names:
        candidate = DESKTOP_APPS_DIR / name
        if candidate.exists():
            return candidate
        
        # Also check hidden version (with leading dot)
        hidden_candidate = DESKTOP_APPS_DIR / f".{name}"
        if hidden_candidate.exists():
            return hidden_candidate
    
    return None


def hide_desktop_file(app_id: str) -> Tuple[bool, Optional[str]]:
    """
    Hides a .desktop file by prefixing with '.' (dot).
    Returns: (success: bool, new_path: Optional[str])
    """
    desktop_file = find_desktop_file(app_id)
    if not desktop_file:
        return False, None
    
    # Already hidden?
    if desktop_file.name.startswith('.'):
        print(f"ℹ️  Desktop file already hidden: {desktop_file.name}")
        return True, str(desktop_file)
    
    # Rename to hidden version
    hidden_name = '.' + desktop_file.name
    hidden_path = desktop_file.parent / hidden_name
    
    try:
        desktop_file.rename(hidden_path)
        track_desktop_file(app_id, hidden=True, hidden_path=str(hidden_path))
        print(f"✅ Hidden desktop file: {hidden_name}")
        return True, str(hidden_path)
    except Exception as e:
        print(f"❌ Failed to hide {desktop_file.name}: {e}")
        return False, None


def restore_desktop_file(app_id: str) -> Tuple[bool, Optional[str]]:
    """
    Restores a hidden .desktop file by removing leading '.' (dot).
    Returns: (success: bool, new_path: Optional[str])
    """
    desktop_file = find_desktop_file(app_id)
    if not desktop_file:
        return False, None
    
    # Already visible?
    if not desktop_file.name.startswith('.'):
        print(f"ℹ️  Desktop file already visible: {desktop_file.name}")
        return True, str(desktop_file)
    
    # Rename to visible version
    visible_name = desktop_file.name.lstrip('.')
    visible_path = desktop_file.parent / visible_name
    
    try:
        desktop_file.rename(visible_path)
        track_desktop_file(app_id, hidden=False, original_path=str(visible_path))
        print(f"✅ Restored desktop file: {visible_name}")
        return True, str(visible_path)
    except Exception as e:
        print(f"❌ Failed to restore {desktop_file.name}: {e}")
        return False, None


def bulk_hide_desktop_files(app_ids: List[str], reload_de: bool = True) -> Dict[str, bool]:
    """
    Hides multiple .desktop files at once.
    Optionally reloads desktop environment after all changes.
    Returns: dict mapping app_id -> success status
    """
    results = {}
    for app_id in app_ids:
        success, _ = hide_desktop_file(app_id)
        results[app_id] = success
    
    if reload_de and any(results.values()):
        reload_desktop_environment()
    
    return results


def bulk_restore_desktop_files(app_ids: List[str], reload_de: bool = True) -> Dict[str, bool]:
    """
    Restores multiple hidden .desktop files at once.
    Optionally reloads desktop environment after all changes.
    Returns: dict mapping app_id -> success status
    """
    results = {}
    for app_id in app_ids:
        success, _ = restore_desktop_file(app_id)
        results[app_id] = success
    
    if reload_de and any(results.values()):
        reload_desktop_environment()
    
    return results


def get_all_firefoxpwa_desktop_files() -> List[Dict[str, str]]:
    """
    Scans the applications directory for all firefoxpwa-related .desktop files.
    Returns list of dicts with keys: 'app_id', 'filename', 'hidden'
    """
    if not DESKTOP_APPS_DIR.exists():
        return []
    
    results = []
    for file in DESKTOP_APPS_DIR.glob("*.desktop"):
        filename = file.name
        is_hidden = filename.startswith('.')
        visible_name = filename.lstrip('.')
        
        # Extract app_id from filename
        app_id = None
        if visible_name.startswith("firefoxpwa-"):
            app_id = visible_name[len("firefoxpwa-"):-len(".desktop")]
        elif visible_name.startswith("io.github.filippoocchiusi.firefoxpwa."):
            prefix = "io.github.filippoocchiusi.firefoxpwa."
            app_id = visible_name[len(prefix):-len(".desktop")]
        elif visible_name.startswith("firefox-pwa-"):
            app_id = visible_name[len("firefox-pwa-"):-len(".desktop")]
        
        if app_id:
            results.append({
                "app_id": app_id,
                "filename": filename,
                "hidden": is_hidden,
                "path": str(file)
            })
    
    return results
