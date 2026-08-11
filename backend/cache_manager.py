"""
Cache Configuration Manager for Phase 5 Foundation
Handles batch cache limit configuration (50MB) in user.js files across profiles
"""
import pathlib
import json
import re
from typing import List, Dict, Optional, Set
from database import save_config_state, get_config_state, get_cache_whitelist, add_to_cache_whitelist, remove_from_cache_whitelist

# Cache configuration constants
CACHE_LIMIT_BYTES = 52428800  # 50 MB in bytes
CACHE_PREFS = {
    "browser.cache.disk.capacity": CACHE_LIMIT_BYTES // 1024,  # KB
    "browser.cache.memory.capacity": -1,  # Auto-managed
    "browser.cache.memory.max_entry_size": -1,
}

def find_firefox_profiles_dir() -> Optional[pathlib.Path]:
    """
    Finds the Firefox profiles directory.
    Checks both native and Flatpak installations.
    """
    home = pathlib.Path.home()
    
    # Native Firefox profiles
    native_path = home / ".mozilla" / "firefox"
    if native_path.exists():
        return native_path
    
    # Flatpak Firefox profiles
    flatpak_path = home / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox"
    if flatpak_path.exists():
        return flatpak_path
    
    return None


def parse_profiles_ini(profiles_ini_path: pathlib.Path) -> Dict[str, Dict[str, str]]:
    """
    Parses the profiles.ini file to extract profile names and paths.
    Returns dict mapping profile_name -> {'path': relative_path, 'absolute': absolute_path}
    """
    profiles = {}
    
    if not profiles_ini_path.exists():
        return profiles
    
    with open(profiles_ini_path, 'r') as f:
        content = f.read()
    
    # Simple parser for profiles.ini format
    current_profile = {}
    current_name = None
    
    for line in content.split('\n'):
        line = line.strip()
        
        if line.startswith('[Profile'):
            # Save previous profile if exists
            if current_name:
                profiles[current_name] = current_profile
            
            current_profile = {}
            current_name = None
        elif '=' in line and current_profile is not None:
            key, value = line.split('=', 1)
            key = key.strip()
            value = value.strip()
            
            if key == 'Name':
                current_name = value
                current_profile['name'] = value
            elif key == 'Path':
                current_profile['path'] = value
            elif key == 'IsRelative':
                current_profile['relative'] = value == '1'
    
    # Save last profile
    if current_name:
        profiles[current_name] = current_profile
    
    # Resolve absolute paths
    base_dir = profiles_ini_path.parent
    for name, profile in profiles.items():
        if profile.get('relative', False) and 'path' in profile:
            profile['absolute'] = str(base_dir / profile['path'])
        elif 'path' in profile:
            profile['absolute'] = profile['path']
    
    return profiles


def get_all_profiles() -> List[Dict[str, str]]:
    """
    Gets all Firefox profiles with their paths.
    Returns list of dicts with keys: 'name', 'path', 'absolute_path'
    """
    profiles_dir = find_firefox_profiles_dir()
    if not profiles_dir:
        return []
    
    profiles_ini = profiles_dir / "profiles.ini"
    profiles = parse_profiles_ini(profiles_ini)
    
    result = []
    for name, data in profiles.items():
        if 'absolute' in data:
            result.append({
                'name': name,
                'path': data.get('path', ''),
                'absolute_path': data['absolute']
            })
    
    return result


def check_user_js_cache_config(profile_path: str) -> Dict[str, bool]:
    """
    Checks if a profile's user.js has cache limits configured.
    Returns dict with status for each cache preference.
    """
    profile_dir = pathlib.Path(profile_path)
    user_js = profile_dir / "user.js"
    
    result = {
        'exists': False,
        'configured': False,
        'prefs': {}
    }
    
    if not user_js.exists():
        return result
    
    result['exists'] = True
    
    with open(user_js, 'r') as f:
        content = f.read()
    
    # Check each cache preference
    for pref, expected_value in CACHE_PREFS.items():
        pattern = rf'user_pref\("{pref}",\s*(-?\d+)\);'
        match = re.search(pattern, content)
        
        if match:
            actual_value = int(match.group(1))
            result['prefs'][pref] = {
                'found': True,
                'value': actual_value,
                'correct': actual_value == expected_value
            }
        else:
            result['prefs'][pref] = {
                'found': False,
                'value': None,
                'correct': False
            }
    
    # Overall configured status (all prefs correct)
    result['configured'] = all(
        p.get('correct', False) for p in result['prefs'].values()
    )
    
    return result


def apply_cache_limit_to_profile(profile_path: str) -> bool:
    """
    Applies 50MB cache limit to a profile's user.js.
    Creates user.js if it doesn't exist.
    Idempotent: won't duplicate entries if already configured.
    """
    profile_dir = pathlib.Path(profile_path)
    user_js = profile_dir / "user.js"
    
    try:
        # Read existing content or start fresh
        if user_js.exists():
            with open(user_js, 'r') as f:
                content = f.read()
            lines = content.split('\n')
        else:
            lines = []
        
        # Remove existing cache prefs (to avoid duplicates)
        filtered_lines = []
        for line in lines:
            skip = False
            for pref in CACHE_PREFS.keys():
                if f'user_pref("{pref}"' in line:
                    skip = True
                    break
            if not skip:
                filtered_lines.append(line)
        
        # Add new cache prefs
        filtered_lines.append("")
        filtered_lines.append("// PWA Manager: Cache limit configuration (50MB)")
        for pref, value in CACHE_PREFS.items():
            filtered_lines.append(f'user_pref("{pref}", {value});')
        filtered_lines.append("")
        
        # Write back
        with open(user_js, 'w') as f:
            f.write('\n'.join(filtered_lines))
        
        print(f"✅ Applied cache limit to profile: {profile_path}")
        return True
        
    except Exception as e:
        print(f"❌ Failed to apply cache limit to {profile_path}: {e}")
        return False


def remove_cache_limit_from_profile(profile_path: str) -> bool:
    """
    Removes cache limit configuration from a profile's user.js.
    Idempotent: safe to call even if not configured.
    """
    profile_dir = pathlib.Path(profile_path)
    user_js = profile_dir / "user.js"
    
    if not user_js.exists():
        print(f"ℹ️  user.js not found in {profile_path}")
        return True
    
    try:
        with open(user_js, 'r') as f:
            content = f.read()
        
        lines = content.split('\n')
        
        # Filter out cache prefs and related comments
        filtered_lines = []
        skip_next_comment = False
        
        for i, line in enumerate(lines):
            # Skip cache-related comments
            if '// PWA Manager: Cache limit' in line:
                continue
            
            # Skip cache pref lines
            skip = False
            for pref in CACHE_PREFS.keys():
                if f'user_pref("{pref}"' in line:
                    skip = True
                    break
            
            if not skip:
                filtered_lines.append(line)
        
        # Write back
        with open(user_js, 'w') as f:
            f.write('\n'.join(filtered_lines))
        
        print(f"✅ Removed cache limit from profile: {profile_path}")
        return True
        
    except Exception as e:
        print(f"❌ Failed to remove cache limit from {profile_path}: {e}")
        return False


def get_cache_config_status() -> Dict[str, any]:
    """
    Gets cache configuration status for all Firefox profiles.
    Returns comprehensive status report.
    """
    profiles = get_all_profiles()
    
    results = {
        'profiles': [],
        'total_count': len(profiles),
        'configured_count': 0,
        'unconfigured_count': 0
    }
    
    for profile in profiles:
        status = check_user_js_cache_config(profile['absolute_path'])
        
        profile_result = {
            'name': profile['name'],
            'path': profile['absolute_path'],
            'configured': status['configured'],
            'user_js_exists': status['exists'],
            'prefs': status['prefs']
        }
        
        results['profiles'].append(profile_result)
        
        if status['configured']:
            results['configured_count'] += 1
        else:
            results['unconfigured_count'] += 1
    
    return results


def apply_cache_limit_batch(profile_names: List[str], whitelist: Optional[Set[str]] = None) -> Dict[str, bool]:
    """
    Applies cache limit to multiple profiles by name.
    Supports whitelist to exclude certain profiles.
    Returns dict mapping profile_name -> success status
    """
    profiles = get_all_profiles()
    results = {}
    
    # Build whitelist set if provided
    exclude_set = set(whitelist) if whitelist else set()
    
    for profile in profiles:
        # Skip if in whitelist (excluded)
        if profile['name'] in exclude_set:
            print(f"⏭️  Skipping excluded profile: {profile['name']}")
            continue
        
        # Process if in target list or no specific list given
        if not profile_names or profile['name'] in profile_names:
            success = apply_cache_limit_to_profile(profile['absolute_path'])
            results[profile['name']] = success
    
    # Save state to database
    save_config_state('cache_limit_applied', True)
    
    return results


def remove_cache_limit_batch(profile_names: List[str], whitelist: Optional[Set[str]] = None) -> Dict[str, bool]:
    """
    Removes cache limit from multiple profiles by name.
    Supports whitelist to exclude certain profiles.
    Returns dict mapping profile_name -> success status
    """
    profiles = get_all_profiles()
    results = {}
    
    # Build whitelist set if provided
    exclude_set = set(whitelist) if whitelist else set()
    
    for profile in profiles:
        # Skip if in whitelist (excluded)
        if profile['name'] in exclude_set:
            print(f"⏭️  Skipping excluded profile: {profile['name']}")
            continue
        
        # Process if in target list or no specific list given
        if not profile_names or profile['name'] in profile_names:
            success = remove_cache_limit_from_profile(profile['absolute_path'])
            results[profile['name']] = success
    
    # Save state to database
    save_config_state('cache_limit_applied', False)
    
    return results


def get_whitelisted_profiles() -> Set[str]:
    """
    Gets the set of profile app_ids excluded from batch operations.
    Uses SQLite database for persistence.
    """
    return set(get_cache_whitelist())


def add_to_whitelist(app_id: str, name: str = "") -> bool:
    """
    Adds a profile to the whitelist (excluded from batch operations).
    Uses SQLite database for persistence.
    """
    add_to_cache_whitelist(app_id, name)
    print(f"✅ Added {app_id} to whitelist")
    return True


def remove_from_whitelist(app_id: str) -> bool:
    """
    Removes a profile from the whitelist.
    Uses SQLite database for persistence.
    """
    remove_from_cache_whitelist(app_id)
    print(f"✅ Removed {app_id} from whitelist")
    return True


def apply_cache_limit_to_profile_by_app_id(app_id: str) -> bool:
    """
    Applies 50MB cache limit to a profile by app_id.
    Finds the profile directory based on app_id and modifies user.js.
    """
    # For firefoxpwa, profiles are typically named after the app_id
    # We need to find the actual Firefox profile directory
    profiles_dir = find_firefox_profiles_dir()
    if not profiles_dir:
        print(f"⚠️ Firefox profiles directory not found")
        return False
    
    # Search for profile matching app_id in profile name or in extensions
    for profile_path in profiles_dir.iterdir():
        if profile_path.is_dir():
            # Check if this profile contains the app_id in its configuration
            prefs_file = profile_path / "prefs.js"
            if prefs_file.exists():
                try:
                    with open(prefs_file, 'r') as f:
                        content = f.read()
                        if app_id in content:
                            # Found matching profile, apply cache limit
                            return apply_cache_limit_to_profile(str(profile_path))
                except Exception as e:
                    print(f"Error reading prefs.js for {profile_path}: {e}")
    
    print(f"⚠️ Profile for app_id {app_id} not found")
    return False


def remove_cache_limit_from_profile_by_app_id(app_id: str) -> bool:
    """
    Removes cache limit from a profile by app_id.
    Finds the profile directory based on app_id and modifies user.js.
    """
    profiles_dir = find_firefox_profiles_dir()
    if not profiles_dir:
        print(f"⚠️ Firefox profiles directory not found")
        return False
    
    # Search for profile matching app_id
    for profile_path in profiles_dir.iterdir():
        if profile_path.is_dir():
            prefs_file = profile_path / "prefs.js"
            if prefs_file.exists():
                try:
                    with open(prefs_file, 'r') as f:
                        content = f.read()
                        if app_id in content:
                            # Found matching profile, remove cache limit
                            return remove_cache_limit_from_profile(str(profile_path))
                except Exception as e:
                    print(f"Error reading prefs.js for {profile_path}: {e}")
    
    print(f"⚠️ Profile for app_id {app_id} not found")
    return False
