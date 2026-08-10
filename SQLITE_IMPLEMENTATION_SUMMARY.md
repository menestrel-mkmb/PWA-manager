# SQLite Implementation Summary - Phase 3b

## Overview
Replaced in-memory mock database and frontend localStorage persistence with SQLite backend for robust, crash-resilient data storage.

## Files Created

### 1. `/workspace/backend/database.py` (NEW)
Complete SQLite persistence layer with 4 tables:

#### Schema:
- **personas**: Stores persona metadata (id, name, enabled, timestamps)
- **persona_apps**: Junction table for many-to-many relationship between personas and apps
- **config_state**: Key-value store for application state (e.g., enabled_personas, current_mode)
- **desktop_files**: Tracks hidden/restored .desktop files for hide/restore functionality

#### Functions Implemented:
**Personas CRUD:**
- `get_all_personas()` - Fetch all personas with their app_ids
- `create_persona(name)` - Create new empty persona
- `update_persona(persona_id, name, enabled)` - Update persona fields
- `delete_persona(persona_id)` - Delete persona and cascade delete apps

**Persona Apps Management:**
- `set_persona_apps(persona_id, app_ids)` - Replace all apps for a persona
- `add_app_to_persona(persona_id, app_id)` - Add single app
- `remove_app_from_persona(persona_id, app_id)` - Remove single app

**Config State:**
- `save_config_state(key, value)` - Save JSON-serializable state
- `get_config_state(key, default)` - Retrieve state value
- `delete_config_state(key)` - Remove state entry

**Desktop Files Tracking:**
- `track_desktop_file(app_id, hidden, original_path, hidden_path)` - Log hide/restore operations
- `get_hidden_desktop_files()` - Get all hidden desktop files
- `is_desktop_file_hidden(app_id)` - Check if specific file is hidden

## Files Modified

### 2. `/workspace/backend/requirements.txt`
**Added:** `aiosqlite` (async SQLite support for future enhancements)

### 3. `/workspace/backend/main.py`

#### Imports Added:
```python
from database import (
    get_all_personas,
    create_persona as db_create_persona,
    update_persona as db_update_persona,
    delete_persona as db_delete_persona,
    set_persona_apps,
    save_config_state,
    get_config_state
)
```

#### Global State Changes:
- **Removed:** `PERSONAS_DB` in-memory list
- **Added:** Comment indicating SQLite-backed persistence

#### API Endpoints Updated:

**GET /api/personas**
- Before: Returned hardcoded `PERSONAS_DB` list
- After: Calls `get_all_personas()` from SQLite

**POST /api/merge**
- Before: Used in-memory `PERSONAS_DB`
- After: 
  - Fetches live personas from SQLite via `get_all_personas()`
  - Saves enabled persona IDs to config_state table via `save_config_state()`

**POST /api/personas** (Create)
- Before: Generated ID manually, appended to in-memory list
- After: Calls `db_create_persona()` for database insertion

**PUT /api/personas/{persona_id}** (Update)
- Before: Updated in-memory dictionary
- After: 
  - Calls `db_update_persona()` for database update
  - Auto-triggers merge if `enabled` field changed

**DELETE /api/personas/{persona_id}** (Delete)
- Before: Filtered in-memory list
- After: 
  - Calls `db_delete_persona()` for database deletion
  - Auto-triggers merge to update runtime config

**PUT /api/personas/{persona_id}/apps** (NEW ENDPOINT)
- Purpose: Update app_ids during edit mode
- Calls `set_persona_apps()` to replace all apps
- Auto-triggers merge after update
- Returns updated persona object

**New Pydantic Model:**
```python
class PersonaAppUpdate(BaseModel):
    app_ids: List[str]
```

## Data Migration Strategy

### Frontend Changes Required:
The frontend currently uses localStorage for persistence. With SQLite backend:

1. **Remove localStorage watcher** in `appStore.ts` (optional, can keep as cache)
2. **Update fetchPersonas()** to always rely on backend (already implemented)
3. **Add API call** for updating persona apps during edit mode:
   ```typescript
   const updatePersonaApps = async (personaId: number, appIds: string[]) => {
     await fetch(`/api/personas/${personaId}/apps`, {
       method: 'PUT',
       headers: { 'Content-Type': 'application/json' },
       body: JSON.stringify({ app_ids: appIds })
     })
   }
   ```

### Backend Initialization:
- Database auto-initializes on first import of `database.py`
- Creates `persona_manager.db` in `/workspace/backend/`
- Safe to call `init_db()` multiple times (uses CREATE IF NOT EXISTS)

## Testing Results

All database operations tested successfully:
```
✓ Personas CRUD (create, read, update, delete)
✓ App assignment to personas
✓ Config state save/retrieve
✓ Desktop file hide/restore tracking
✓ Cascade deletes (deleting persona removes app associations)
✓ Module imports without errors
```

## Benefits Over Previous Approach

| Feature | In-Memory + localStorage | SQLite Backend |
|---------|-------------------------|----------------|
| Persistence across restarts | ❌ (backend resets) | ✅ |
| Crash resilience | ⚠️ (localStorage only) | ✅ (atomic transactions) |
| Single source of truth | ❌ (split storage) | ✅ (backend authoritative) |
| Multi-user support | ❌ | ✅ (future-ready) |
| Query flexibility | ❌ | ✅ (SQL queries) |
| Data integrity | ⚠️ | ✅ (foreign keys, constraints) |
| Desktop file tracking | ❌ | ✅ |

## Next Steps (Phase 4 Continuation)

1. **Frontend Integration:**
   - Update `AppChecklist.vue` to call new `/api/personas/{id}/apps` endpoint
   - Optionally remove localStorage persistence (or keep as offline cache)
   - Test edit mode flow with SQLite backend

2. **Desktop File Hide/Restore:**
   - Implement hide/restore logic using `desktop_files` table
   - Add daemon reload hook after merge operations

3. **Migration Script (Optional):**
   - If existing users have localStorage data, provide migration endpoint
   - Import localStorage personas into SQLite on first login

## Database Location
`/workspace/backend/persona_manager.db`

This file should be:
- ✅ Included in `.gitignore` (generated data)
- ✅ Backed up by user's backup solution
- ✅ Preserved during application updates
