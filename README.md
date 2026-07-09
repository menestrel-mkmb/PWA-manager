# PWA Manager - Personas handler

**Project & Objective:**  
The *Persona Isolate Manager* is a self-hosted, web-based administration tool designed to bring dynamic profile isolation to the Firefox PWA (Progressive Web App) ecosystem on Linux. Its primary objective is to replace static, monolithic runtime configurations with a flexible, persona-driven architecture. Instead of forcing users to maintain a single bulky `config.json` containing every installed web app, this application introduces a logical separation layer—allowing users to define distinct "Personas" (e.g., Work, Personal, Development, Banking). The core goal is to enable seamless, real-time switching of browser contexts, ensuring that only relevant web applications and their decrypted profile data are visible to the runtime environment at any given moment, thereby enhancing privacy, reducing system clutter, and streamlining daily digital workflows.

**Strategy & Use Cases:**  
The strategy employs a secure client-server model (FastAPI backend with a reactive web frontend) that runs persistently on the Linux host. It ingests a master manifest (`config.complete.json`) and dynamically merges the web apps assigned to *enabled* personas into a deduplicated runtime `config.json`, while managing the heavy lifting of AES-GCM profile folder encryption. A critical feature includes a pre-encryption hook that executes a user-provided bash script to clean browser caches, ensuring that encrypted archives remain lightweight and free of stale bloat. The "Installation Mode" further decouples external CLI installs from the live configuration, allowing new apps to be safely appended and assigned without disrupting active sessions. **Primary use cases** include: remotely managing a headless home server from a laptop or tablet to switch between work and leisure profiles; allowing teams to securely segregate sensitive corporate PWAs from personal browsing on shared Linux machines; and providing sysadmins with a centralized, password-protected interface to audit active profiles, trigger immediate encryption lock-downs, and maintain pristine browser environments without ever touching the terminal.

## 1. Architectural Shift: Client-Server Model

Instead of a Qt/GTK window, you will run a **lightweight Python web server** on your Linux machine. 
The UI is served via your browser. 

**Critical Security Rule:** Because profiles are decrypted in RAM and written to temporary disk, this web server **MUST** be protected by a strong admin password and ideally served over HTTPS (even if self-signed) to prevent credentials/profile paths from being sniffed over the local network.

---

## 2. Revised Tech Stack

| Layer | Technology | Justification |
| :--- | :--- | :--- |
| **Backend API** | **Python 3.10+ with FastAPI** | FastAPI handles background tasks (encryption/decryption can take time) beautifully with `asyncio`. It also auto-generates an OpenAPI spec for free. |
| **Frontend UI** | **Vue.js 3 (CDN) + Bootstrap 5** | Reactive UI without a massive build step. We can serve the `index.html` directly from the FastAPI static folder. (Alternative: React or plain vanilla JS; Vue offers the best two-way binding for checklist toggles). |
| **Web Server** | **Uvicorn / Gunicorn** | Run the FastAPI app. Bind to `0.0.0.0:8765` (or any port). |
| **Session Security** | **JWT (HTTP-only cookies)** or Server-side `sessions` | Store the decrypted Master Password *only in server memory* (per session). Never store the decryption key on disk. |
| **Background Tasks** | FastAPI `BackgroundTasks` | For long-running operations like encrypting 10 large profile folders simultaneously. Show a progress bar via WebSocket (optional) or simple polling. |

---

## 3. Revised Security & Encryption Flow (Web Context)

- **The Login:** The first screen you see in the browser is a login prompt asking for the **Admin Password** (to prevent strangers on your network from opening the app).
- **The Decryption Passphrase:** After login, you enter the **Profile Master Password**. 
- **Server-Side Memory:** The server derives the PBKDF2 key and stores it in the user's session cache (in-memory). 
- **No Disk Storage:** Under *no circumstances* does the server write the master password or derived key to a log file or disk.
- **Remote Access:** Because the server binds to `0.0.0.0`, you type `http://<your-linux-ip>:8765` into any browser on your LAN.

---

## 4. Revised User Interface (Web Pages)

| Page/View | Functionality |
| :--- | :--- |
| **Login Screen** | Standard username/password (hardcoded via environment variables or `settings.json`). |
| **Persona Dashboard** | Sidebar lists all personas. Toggle switch to Enable/Disable. Buttons for Create/Edit/Delete. |
| **Persona Detail View** | When clicking a persona, a dynamic checklist of **all** available webapps (from `config.complete.json`) appears. Check/uncheck to assign apps. |
| **Mode Toggle (Top Bar)** | A prominent switch: **Normal Mode** vs. **Installation Mode**. |
| **Installation View** | When enabled, the UI shows the full raw `complete.json` app list. A "Synchronize" button merges new external apps into the personas. |
| **Settings Page** | Set path to Bash cache-cleaner script, change Admin Password, change Master Passphrase (re-encrypts all archives). |
| **Activity Log** | A small terminal-like box showing real-time logs: *"Decrypting YouTube profile..."*, *"Running cache cleaner..."*, *"Merging config.json..."*. |

---

## 5. Backend API Endpoints (RESTful)

The Frontend communicates with these via `fetch()` calls.

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/api/auth/login` | Validates admin pass, starts session. |
| `POST` | `/api/auth/unlock` | Accepts Profile Master Password, derives key, keeps it in session. Decrypts enabled profiles. |
| `GET` | `/api/personas` | Gets list of personas + their assigned app IDs. |
| `POST` | `/api/personas` | Create new persona. |
| `PUT` | `/api/personas/{id}` | Update name or enabled status. |
| `DELETE` | `/api/personas/{id}` | Delete persona (re-encrypts orphaned profiles if disabled). |
| `GET` | `/api/apps/complete` | Reads `config.complete.json` to show the master app list. |
| `POST` | `/api/merge` | **Core action:** Triggers the merge engine. Reads enabled personas, deduplicates app IDs, writes to runtime `config.json`. |
| `POST` | `/api/install-mode/sync` | *Installation Mode only.* Updates `config.complete.json` with current UI state, then runs the merge. |
| `POST` | `/api/encrypt/now` | Manually triggers cache-clean + encryption for a specific profile. |
| `POST` | `/api/shutdown` | Gracefully locks all profiles (encrypts everything) and shuts down the server remotely. |

---

## 6. Handling "Remote" Background Tasks (The UX Challenge)

When you decrypt 20 profiles from a remote browser, you *cannot* keep the browser tab waiting for 2 minutes without a timeout.

**Solution:**
- The `/api/auth/unlock` endpoint returns immediately with a `task_id`.
- The backend uses FastAPI's `BackgroundTasks` to decrypt profiles one by one.
- The Frontend polls `/api/task/{task_id}/status` every 2 seconds to update a progress bar (e.g., *"Decrypting 3/10..."*).
- Once decryption finishes, the UI automatically refreshes the app list.

---

## 7. Deployment (Linux Systemd Service)

To make it truly "remote-controlled", the web server must survive terminal logouts. You will create a `systemd` service.

**Service file (`/etc/systemd/system/persona-manager.service`):**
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

---

## 8. Revised Summary of the Web Application Workflow (User POV)

1. **Start Server:** Linux machine boots up, the systemd service starts the FastAPI server.
2. **Connect Remotely:** From your Windows laptop or phone, open `https://<linux-ip>:8765`.
3. **Login:** Enter Admin password (bypasses network intruders).
4. **Unlock Profiles:** Enter the Master Passphrase. The backend decrypts the *enabled* profiles into the temp folder. (You see a progress bar).
5. **Manage:**
   - Toggle a persona OFF → Backend immediately runs the cache-cleaner bash script → re-encrypts that specific folder → updates `config.json` to remove its apps.
   - Toggle a persona ON → Backend decrypts that folder → merges its apps into `config.json`.
6. **Installation Mode (Adding new webapps):**
   - SSH into the Linux box, run `firefoxpwa site install <url>` (this updates the native `config.complete.json` outside the web app).
   - Open the web UI, flip the **"Installation Mode"** toggle.
   - The UI refreshes, showing the newly added app in the "Unassigned" list.
   - Drag-drop or check it into the desired Persona.
   - Click **"Save & Exit Install Mode"** → Backend merges the new app ID into `complete.json` permanently and rebuilds `config.json`.
7. **Lock/Shutdown:** Click "Lock Now" to re-encrypt all profiles and wipe the temp folder, or "Shutdown Server" to remotely turn off the management service.

---

## 9. Core Logic Check (Unchanged from Native Plan)

| Feature | How it translates to Web |
| :--- | :--- |
| **Deduplication** | Python backend uses `set()` merging. Remains identical. |
| **Bash Cache Hook** | Backend runs `subprocess.run([script, path])` before encryption. Output is streamed to the web log. |
| **Encryption** | Uses `cryptography` library. Still compresses to `.tar.gz`, then AES-GCM encrypts. |
| **Profile Path Rewriting** | Backend rewrites the `profile` paths in the output JSON to point to the decrypted temp folder. |

---

## 10. Development Milestones (Revised for Web)

1. **Phase 1:** FastAPI boilerplate + static file serving + Login JWT system.
2. **Phase 2:** Build the Vue/Bootstrap dashboard UI (hardcoded mock data).
3. **Phase 3:** Implement Persona CRUD and App checklist endpoints.
4. **Phase 4:** Implement the Merge Engine API (`/api/merge`) and write to disk.
5. **Phase 5:** Integrate Encryption/Decryption with Background Tasks and progress polling.
6. **Phase 6:** Implement Installation Mode toggle logic.
7. **Phase 7:** Add Bash script executor, Systemd service file, and HTTPS auto-setup script.

---

This web-based approach gives you a **centralized management plane** for your Firefox PWA ecosystem. You can sit on your couch, open your iPad, disable your "Work" persona to hide Slack/Outlook apps, and watch the runtime `config.json` update in real-time, all without touching the Linux terminal.