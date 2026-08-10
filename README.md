# PWA Manager - Persona Context & Isolation Engine

## Project & Objective
The **Persona Isolate Manager** is a self-hosted, web-based administration tool designed to bring dynamic profile isolation and context-switching to the Firefox PWA (Progressive Web App) ecosystem on Linux. 

Its primary objective is to replace static, monolithic runtime configurations with a flexible, **single-user, multi-persona architecture**. Instead of forcing a user to maintain a single bulky `config.json` containing every installed web app, this application introduces a logical separation layer—allowing the user to define distinct "Personas" or Contexts (e.g., Work, Personal, Gaming, Banking). 

The core goal is to enable seamless, real-time switching of browser contexts. By ensuring that only relevant web applications and their decrypted profile data are visible to the runtime environment at any given moment, it enhances privacy, prevents cross-context cookie hijacking, reduces system clutter, and streamlines daily digital workflows.

## Strategy & Use Cases
The strategy employs a secure, zero-knowledge client-server model (FastAPI backend with a reactive web frontend) that runs persistently on the Linux host. It ingests a master manifest (`config.complete.json`) and dynamically merges the web apps assigned to **enabled** personas into a deduplicated runtime `config.json`, while managing the heavy lifting of AES-GCM profile folder encryption. 

**Primary Use Cases:**
*   **Context Isolation:** A single Linux user segregating sensitive corporate PWAs from personal or gaming PWAs. If the "Gaming" context is compromised via a malicious PWA, the attacker only accesses the decrypted "Gaming" temp folder; "Work" and "Banking" remain encrypted and physically isolated on the disk.
*   **Remote Management:** Remotely managing a headless home server from a laptop, phone, or tablet to switch between work and leisure profiles without touching the terminal.
*   **System Cleanliness:** Automatically hiding/showing `.desktop` shortcuts from the Linux application menu based on active contexts, preventing menu clutter and broken shortcuts.

---

### 1. Architectural Shift: Client-Server Model
You will run a lightweight Python web server on your Linux machine. The UI is served via your browser.
**Critical Security Rule:** Because profiles are decrypted in RAM and written to temporary disk, this web server MUST be protected by a strong admin password and served over HTTPS (even if self-signed) to prevent the derived decryption keys from being sniffed over the local network.

### 2. Revised Tech Stack
| Layer | Technology | Justification |
|---|---|---|
| **Backend API** | Python 3.10+ with FastAPI | Handles background tasks (encryption/decryption) beautifully with `asyncio`. Auto-generates OpenAPI spec. |
| **Frontend UI** | Vue.js 3 (CDN) + Bootstrap 5 | Reactive UI without a massive build step. Served directly from FastAPI static folder. Excellent for checklist toggles. |
| **Web Crypto** | Browser `SubtleCrypto` API | **Zero-Knowledge.** Derives the PBKDF2 key *in the browser*. The plaintext Master Password never touches the network or server RAM. |
| **Web Server** | Uvicorn / Gunicorn | Run the FastAPI app. Bind to `0.0.0.0:8765`. |
| **Session Security** | JWT (HTTP-only cookies) | Store the *derived key* only in server memory (per session). Never store the master password on disk. |
| **Background Tasks** | FastAPI `BackgroundTasks` | For long-running operations. Shows progress via polling. |

### 3. Zero-Knowledge Security & Encryption Flow
1. **The Login:** The first screen asks for the Admin Password (prevents unauthorized network access to the UI).
2. **The Decryption Passphrase:** You enter the Profile Master Password.
3. **Client-Side Derivation (Web Crypto):** The browser uses the native `SubtleCrypto` API to derive a 256-bit AES key using PBKDF2. 
4. **Secure Transmission:** The browser sends **only the derived key** (not the master password) to the FastAPI backend over HTTPS.
5. **Server-Side Memory:** The server stores the derived key in the user's session cache (in-memory). Under no circumstances does the server write the master password or derived key to disk or logs.

### 3.1 Data Persistence Layer (SQLite)
All application state and configuration data is persisted in a local SQLite database (`persona_manager.db`) to ensure data survives server restarts and remains synchronized across sessions.

**Database Schema:**
| Table | Columns | Description |
|---|---|---|
| `personas` | `id`, `name`, `enabled`, `created_at`, `updated_at` | Stores persona definitions and their enabled state |
| `persona_apps` | `persona_id`, `app_id` | Junction table mapping personas to their assigned web app IDs |
| `config_state` | `key`, `value`, `updated_at` | Key-value store for runtime state (e.g., `current_mode`, `last_merge_timestamp`) |
| `desktop_files` | `app_id`, `original_path`, `hidden_path`, `is_hidden` | Tracks `.desktop` file locations and visibility state |

**Persistence Strategy:**
- **Personas & App Assignments:** Stored in `personas` and `persona_apps` tables. Replaces in-memory lists.
- **Enabled State:** The `enabled` flag in `personas` table replaces frontend localStorage for authoritative state.
- **Runtime Config:** `config_state` table tracks installation mode status, last merge time, and other transient states previously stored in `state.json`.
- **Desktop File Tracking:** `desktop_files` table maintains the mapping of hidden/visible `.desktop` shortcuts for reliable restore operations.
- **Migration:** On first run with SQLite, existing `config.complete.json` is parsed and imported; any legacy JSON state files are migrated and archived.

**Backend Integration:**
- All CRUD endpoints for personas now read/write directly to SQLite.
- Merge operations update `config_state` with timestamps and mode flags.
- Boot hook queries `personas` table to rebuild runtime `config.json` on startup.
- Desktop file hide/restore operations log entries in `desktop_files` for idempotent operations.

### 4. Revised User Interface (Web Pages)
| Page/View | Functionality |
|---|---|
| **Login Screen** | Standard admin password prompt. |
| **Unlock Screen** | Master Password prompt. Handles Web Crypto derivation locally before sending to backend. |
| **Persona Dashboard** | Sidebar lists all personas. Toggle switch to Enable/Disable. Buttons for Create/Edit/Delete. |
| **Persona Detail View** | Dynamic checklist of all available webapps. Check/uncheck to assign apps to the persona. |
| **Mode Toggle (Top Bar)** | Prominent switch: **Normal Mode** vs. **Installation (Sandbox) Mode**. |
| **Installation View** | Shows the full raw `complete.json` app list. Allows assigning newly installed CLI apps to personas. |
| **Settings Page** | Set path to Bash cache-cleaner script, change Admin Password, change Master Passphrase (triggers full re-encryption). |
| **Activity Log** | Terminal-like box showing real-time logs: *"Checking profile locks..."*, *"Decrypting..."*, *"Updating Desktop Menu..."*. |

### 5. Backend API Endpoints (RESTful)
| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/auth/login` | Validates admin pass, starts session. |
| POST | `/api/auth/unlock` | Accepts the **derived AES key** (from Web Crypto), stores in session. Triggers decryption of enabled profiles. |
| GET | `/api/personas` | Gets list of personas + their assigned app IDs from SQLite. |
| POST | `/api/personas` | Create new persona, persists to SQLite. |
| PUT | `/api/personas/{id}` | Update name or enabled status in SQLite. Triggers DE menu update & Daemon reload. |
| DELETE | `/api/personas/{id}` | Delete persona from SQLite (re-encrypts orphaned profiles if disabled). |
| GET | `/api/apps/complete` | Reads `config.complete.json` to show the master app list. |
| POST | `/api/merge` | **Core action:** Triggers the merge engine, updates `config.json`, reloads daemon, updates `.desktop` files, logs to `config_state`. |
| POST | `/api/install-mode/enter` | Enters Sandbox Mode. Decrypts *all* profiles and merges *all* apps into `config.json`. Updates `config_state`. |
| POST | `/api/install-mode/exit` | Exits Sandbox Mode. Reverts `config.json` to normal merged state. Updates `config_state`. |
| POST | `/api/encrypt/now` | Manually triggers cache-clean + lock check + encryption for a specific profile. |
| POST | `/api/shutdown` | Gracefully locks all profiles and shuts down the server remotely. |

### 6. Data Integrity, Daemon Sync & Desktop Integration
To ensure seamless operation with the native Linux environment and Firefox, the backend implements three critical hooks:

#### A. Profile Locking (Data Corruption Prevention)
Before encrypting a profile, the backend checks for the existence of `lock` and `parent.lock` files inside the profile directory. 
*   **If locked:** The backend aborts encryption and alerts the UI: *"Profile is currently running. Please close the PWA."*
*   **If unlocked:** Proceeds with the bash cache-cleaner and encryption.

#### B. Firefoxpwa Daemon Synchronization
Whenever the backend writes a new runtime `config.json` (during merge, persona toggle, or install mode exit), it immediately executes a daemon reload (e.g., `systemctl reload firefoxpwa` or sending `SIGHUP` to the daemon process). This ensures the browser runtime instantly reflects the added/removed PWAs without requiring a manual service restart.

#### C. Desktop Environment (`.desktop`) Hiding
When a persona is disabled, its associated `.desktop` shortcuts must disappear from the Linux app grid (GNOME/KDE/XFCE) to prevent menu clutter and broken shortcuts.
*   **Hiding:** The backend moves `~/.local/share/applications/firefoxpwa-<uuid>.desktop` files into a hidden subfolder: `~/.local/share/applications/.persona-manager-hidden/`.
*   **Restoring:** When enabled, files are moved back to the main `applications` directory.
*   **Menu Refresh:** After moving files, the backend runs `update-desktop-database ~/.local/share/applications/` to force the Desktop Environment to rebuild its menu cache instantly.

### 7. Resource Management & Crash Recovery
#### A. Cache & Disk Space Optimization
Firefox profiles can bloat rapidly. To prevent decrypted temp folders from consuming gigabytes of space:
*   **`user.js` Injection:** Before launching a decrypted profile, the backend injects a `user.js` file forcing strict limits:
    ```javascript
    user_pref("browser.cache.disk.capacity", 51200); // 50MB disk cache
    user_pref("browser.cache.memory.capacity", 10240); // 10MB memory cache
    ```
*   **Pre-Decryption Space Check:** Before bulk decryption, the backend runs `shutil.disk_usage(temp_dir)`. If required space exceeds available space, it aborts and warns the user.

#### B. State Tracking (SQLite `config_state` table)
To prevent plain-text profile leaks if the server crashes or restarts:
*   The backend maintains a `config_state` table in SQLite tracking which profiles are currently decrypted in the temp folder, installation mode status, and last merge timestamp.
*   **Boot Hook:** On startup, the server queries `config_state` to check for incomplete operations from a previous crashed session. If decrypted profiles are flagged, it automatically triggers the encryption routine to lock them down.
*   **Replaces `state.json`:** This SQLite-based approach eliminates the need for a separate `state.json` file, providing atomic transactions and better crash resilience.

### 8. Handling "Remote" Background Tasks
When you decrypt 20 profiles from a remote browser, you cannot keep the tab waiting.
*   The `/api/auth/unlock` endpoint returns immediately with a `task_id`.
*   The backend uses FastAPI's `BackgroundTasks` to decrypt profiles sequentially.
*   The Frontend polls `/api/task/{task_id}/status` every 2 seconds to update a progress bar.
*   Once finished, the UI automatically refreshes and triggers the Daemon Reload.

### 9. Deployment (Linux Systemd Service)
Service file (`/etc/systemd/system/persona-manager.service`):
```ini
[Unit]
Description=Persona Isolate Web Manager
After=network.target

[Service]
User=yourlinuxuser
WorkingDirectory=/home/yourlinuxuser/persona-manager
ExecStart=/usr/bin/python3 -m uvicorn main:app --host 0.0.0.0 --port 8765 --ssl-keyfile=./key.pem --ssl-certfile=./cert.pem
Environment="ADMIN_PASSWORD=your_strong_password"
Restart=always

[Install]
WantedBy=multi-user.target
```
*Note: Generate a self-signed cert using `openssl req -x509 -newkey rsa:4096 -keyout key.pem -out cert.pem -days 365` to enable HTTPS.*

### 10. Revised Summary of the Web Application Workflow
1. **Start & Connect:** Linux machine boots the systemd service. You open `https://<linux-ip>:8765` on your tablet.
2. **Login & Unlock:** Enter Admin password. Enter Master Password. Browser derives the key via Web Crypto and sends it to the server.
3. **Manage Contexts:** 
   * Toggle "Work" ON → Backend checks for file locks → decrypts folder → injects `user.js` → merges `config.json` → reloads daemon → moves `.desktop` files to visible folder → updates DE menu.
   * Toggle "Gaming" OFF → Backend checks for file locks → runs bash cache cleaner → encrypts folder → removes apps from `config.json` → reloads daemon → moves `.desktop` files to hidden folder → updates DE menu.
4. **Installation Mode (Adding new webapps):**
   * Flip the "Installation Mode" toggle in the UI.
   * Backend enters **Sandbox Mode**: Prompts for Master Password, decrypts *all* personas, and merges *every* PWA into `config.json`. Reloads daemon.
   * SSH into the Linux box, run `firefoxpwa site install <url>`. The new app appears in the browser because the sandbox `config.json` sees everything.
   * Open the web UI. The new app appears in the "Unassigned" list. Assign it to the "Work" persona.
   * Click "Exit Install Mode" → Backend reverts `config.json` to the normal state (only "Work" apps visible), reloads daemon, and re-encrypts the other personas.
5. **Lock/Shutdown:** Click "Lock Now" to re-encrypt all profiles, wipe the temp folder, hide all non-essential `.desktop` files, and shut down the server.

### 11. Core Logic Check
| Feature | How it translates to Web |
|---|---|
| **Deduplication** | Python backend uses `set()` merging. |
| **Bash Cache Hook** | Backend runs `subprocess.run([script, path])` before encryption. |
| **Profile Locking** | Checks for `lock` and `parent.lock` before encryption. |
| **Encryption** | Uses `cryptography` library. Compresses to `.tar.gz`, then AES-GCM encrypts. |
| **Path Rewriting** | Rewrites `profile` paths in JSON to point to the decrypted temp folder. |
| **Cache Control** | Injects `user.js` to limit cache to 50MB. |
| **Desktop Integration** | Moves `.desktop` files to `.persona-manager-hidden` and runs `update-desktop-database`. Logs to `desktop_files` table. |
| **Persistence** | All state (personas, app assignments, runtime config, desktop file tracking) stored in SQLite (`persona_manager.db`). |

### 12. Development Milestones
*   **Phase 1:** FastAPI boilerplate, static file serving, Login JWT system, SQLite database initialization with schema.
*   **Phase 2:** Build Vue/Bootstrap dashboard UI (mock data).
*   **Phase 3:** Implement Persona CRUD with SQLite persistence, App checklist, and Web Crypto API client-side derivation.
*   **Phase 4:** Implement the Merge Engine API, Daemon Reload hook, and `.desktop` file hiding/restoring logic.
*   **Phase 5:** Integrate Encryption/Decryption with Background Tasks, File Lock checking, and `user.js` injection.
*   **Phase 6:** Implement Installation (Sandbox) Mode toggle logic.
*   **Phase 7:** Add Bash script executor, SQLite-based crash recovery (replaces `state.json`), disk space checks, Systemd service, and HTTPS setup.