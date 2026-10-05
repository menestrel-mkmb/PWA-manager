Este é o **Plano de Implementação Completo e Atualizado para a Tentativa 2** do PWA Manager. Ele integra a arquitetura modular, a segurança em camadas, a resiliência determinística e os dois novos requisitos críticos (Secure Lock e Boot Reconciliation) discutidos, alinhando-se perfeitamente aos fluxos descritos no `PWA Manager v2.md`.

---

# 🏗️ Plano de Implementação: PWA Manager v2 (Tentativa 2)

> **Status (2026-09-24) — documento histórico.** As Fases 1–5 abaixo foram
> implementadas; as Fases 6–11 (perfis reais, auth dedicada, catálogo,
> PoC/desenvolvimento de personas, hardening de sessão e consistência) estão em
> `docs/Fase6.md` … `docs/Fase11.md`. Estado atual da suíte: **302 testes
> verdes**, `ruff`/`mypy` limpos, **87% de cobertura em `pwm`**. Onde a
> implementação divergiu deste plano, o ponto divergente está marcado com
> *⚠️ divergente* e aponta para o doc autoritativo.

## 1. Visão Geral da Arquitetura
O sistema adota uma abordagem **"CLI-First, Web-Second"**. A lógica de negócio reside inteiramente em uma CLI Python modular (`pwm`). O backend FastAPI atua apenas como um adaptador HTTP fino para a UI Vue.js. O Systemd garante supervisão e hooks de ciclo de vida.

### Pilares Fundamentais
-   **Modularidade Extrema:** Cada domínio (crypto, merge, desktop, db, sync) é um módulo independente e testável. Scripts bash/fish são opcionais e chamados pela CLI.
-   **Segurança em Camadas:** SSH (L1) + Admin Hash .env (L2) + Master Password RAM-only via Web Crypto (L3).
-   **DB como Fonte de Verdade:** SQLite guarda intenção e metadata; `config.json` e filesystem são estados derivados reconciliáveis.
-   **Resiliência Determinística:** Recuperação pós-falha via re-derivação PBKDF2 + reconciliação proativa no boot (incluindo mudanças externas não gerenciadas).
-   **UI Baseada em Fluxo:** Fim das abas complexas. Dashboard único com ações contextuais, feedback em tempo real e tela de recuperação guiada.
-   **Operações Idempotentes:** Edição bottom-up de user.js, rename atômico de .desktop/.deskcrypt, merge ordenado de JSON.

---

## 2. Estrutura de Diretórios e Módulos

```
pwa-manager/
├── pwm/                      # Core CLI (lógica de negócio pura)
│   ├── __init__.py
│   ├── cli.py                # Entry point Typer/Click
│   ├── crypto.py             # AES-GCM encrypt/decrypt, PBKDF2 verify, atomic write
│   ├── merge.py              # Merge engine, config.json generation, ordered JSON output
│   ├── desktop.py            # .desktop/.deskcrypt rename, DE detection, daemon reload
│   ├── profiles.py           # user.js editing (bottom-up), cache cleaning, lock check
│   ├── db.py                 # SQLite DAO, migrations, schema
│   ├── sync.py               # Reconciliação DB ↔ config.json ↔ filesystem + unmanaged detection
│   ├── recovery.py           # Boot hook, state validation, pending decrypt/anomalies list
│   ├── session.py            # Secure lock logic, key wiping, session invalidation
│   └── config.py             # Constants, paths, env loading (.env hash only)
├── adapter/                  # Thin FastAPI Backend
│   ├── main.py               # App factory, static files, CORS
│   ├── auth.py               # JWT session, admin password verify (bcrypt)
│   ├── routes/
│   │   ├── personas.py       # CRUD → chama pwm.db / pwm.merge
│   │   ├── sites.py          # List/assign → chama pwm.sync
│   │   ├── actions.py        # install-mode, encrypt-now, secure-lock → chama pwm.cli
│   │   ├── recovery.py       # Recovery manifest, anomaly resolution endpoints
│   │   └── status.py         # Task polling, SSE progress
│   └── session_store.py      # In-memory key store (dict + TTL + wipe method)
├── ui/                       # Vue.js 3 SPA (sem build step complexo)
│   ├── index.html
│   ├── app.js                # Vue app, Pinia store
│   ├── components/
│   │   ├── Dashboard.vue     # View única baseada em fluxo
│   │   ├── PersonaList.vue   # Toggle enable/disable inline
│   │   ├── SiteList.vue      # Filtrada por contexto, badges de status
│   │   ├── RecoveryView.vue  # UI completa de restauração/anomalias pós-boot
│   │   ├── SecureLockBtn.vue # Botão encerramento seguro com progresso
│   │   ├── ActionLog.vue     # Logs em tempo real (SSE)
│   │   └── InstallModeToggle.vue
│   └── lib/
│       ├── crypto.js         # Web Crypto PBKDF2 derivation
│       └── api.js            # Fetch wrapper + error handling
├── scripts/                  # Bash/Fish helpers (chamados pela CLI)
│   ├── cache-clean.sh
│   └── desktop-reload.sh
├── systemd/
│   └── pwa-manager.service   # Unit file com ExecStartPre=pwm recovery --full-scan
├── data/                     # Runtime data (gitignored)
│   ├── persona_manager.db
│   ├── config.complete.json  # Backup completo ordenado
│   ├── config.last_valid.json # Último estado válido ordenado
│   └── backups/
├── .env                      # ADMIN_PASSWORD_HASH apenas
├── pyproject.toml            # Deps: fastapi, uvicorn, cryptography, typer, bcrypt
└── README.md
```

---

## 3. Schema SQLite (Fonte de Verdade)

```sql
CREATE TABLE personas (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    enabled BOOLEAN DEFAULT 0,
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE sites (
    app_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    icon_url TEXT,
    source ENUM('manager', 'external', 'imported') DEFAULT 'manager',
    last_seen TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE persona_sites (
    persona_id TEXT REFERENCES personas(id) ON DELETE CASCADE,
    app_id TEXT REFERENCES sites(app_id) ON DELETE CASCADE,
    PRIMARY KEY (persona_id, app_id)
);

CREATE TABLE runtime_state (
    key TEXT PRIMARY KEY,
    value TEXT, -- JSON serializado
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE desktop_files (
    app_id TEXT PRIMARY KEY REFERENCES sites(app_id),
    original_name TEXT NOT NULL,
    is_hidden BOOLEAN DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

---

## 4. Fluxos Críticos Detalhados

### 4.1 Autenticação e Derivação de Chave (Zero-Knowledge)
1.  **Login:** POST `/api/auth/login` → verifica bcrypt hash do `.env` → retorna JWT HTTP-only.
2.  **Unlock:** Frontend deriva chave via `SubtleCrypto.deriveKey(PBKDF2, salt_from_aes_header, 600k iterations)` → POST `/api/auth/unlock` com **apenas a chave AES (32 bytes base64)**.
3.  **Session:** Backend armazena chave em `session_store[jwt_sub] = aes_key`. TTL configurável. **Nunca escrita em disco.**
4.  **Operações:** Endpoints crypto buscam chave da sessão ativa ou recebem via header efêmero.

### 4.2 Boot Hook com Reconciliação Proativa
```ini
# pwa-manager.service
ExecStartPre=/usr/bin/python -m pwm.cli recovery --full-scan --strict
ExecStart=/usr/bin/python -m uvicorn adapter.main:app --host 127.0.0.1 --port 8765 --workers 1
# ⚠️ divergente: NÃO há ExecStop=pwm lock — o systemd não tem TTY para a
# master password. O lock de emergência acontece no lifespan shutdown do
# adapter (chave AES já em RAM, deadline 25s). Unit real: systemd/pwa-manager.service
# e a decisão está em docs/Fase5.md §1.
```

**`pwm recovery --full-scan` executa:**
1.  Valida integridade do DB e `config.complete.json`.
2.  Scan completo de `profiles/`:
    -   Perfis descriptografados sem entrada no DB → `unmanaged_decrypted`
    -   Arquivos `.aes` sem entrada no DB → `orphan_archives`
    -   Entradas no DB sem perfil correspondente → `missing_profiles`
3.  Compara `config.json` atual do FFPWA com DB:
    -   Sites novos não registrados → `external_installs`
4.  Detecta personas ativas com perfis criptografados → `pending_decrypt`
5.  Gera `/tmp/pwm-recovery-manifest.json` com todas as anomalias.
6.  Se `requires_auth == true`, bloqueia dashboard normal até autenticação + resolução.

### 4.3 Encerramento Seguro de Sessão ("Secure Lock")
1.  Usuário clica "Encerrar Sessão Segura" ou `pwm lock`.
2.  Backend valida sessão → inicia processo assíncrono.
3.  **Criptografia Batch:**
    -   Lista perfis descriptografados ativos.
    -   Para cada: check lock → clean cache2 → encrypt AES-GCM (atomic write) → remove temp folder.
    -   Progresso via SSE para UI.
4.  **Limpeza de Estado:**
    -   `session_store.wipe()` → zera chave AES da RAM.
    -   Invalida JWT atual.
    -   Atualiza `runtime_state`: todos perfis marcados `encrypted`.
    -   Move `.desktop` ativos → `.deskcrypt` + reload DE menu.
5.  **Feedback:** UI confirma "Todos os perfis criptografados. Sessão encerrada." → redireciona para login.

> ⚠️ **divergente (Fase 7/Fase 11):** a implementação de `pwm lock` /
> `POST /api/actions/lock` cifra **todos os profiles gerenciados** (não só os
> ativos), **oculta todos os launchers** e **suspende o catálogo do firefoxpwa**
> (`pwm/effective.py::lock_all`); a invalidação é o wipe da session store +
> `Set-Cookie` expirado (não "invalidar JWT" por revogação). Não existe
> `runtime_state` marcando perfis como `encrypted` — o estado vive em
> `pending_lock`. **Novo em F11-E1:** cifrar tudo no logout é *opcional*
> (`lock_on_logout`, ver `docs/Fase11.md`).

### 4.4 Reconciliação Pós-Auth (Anomaly Resolution)
Após usuário autenticar na tela de recuperação:
-   **Unmanaged Decrypted:** Opções "Importar para persona X" ou "Criptografar e arquivar".
-   **External Install:** Opções "Atribuir à persona Y" ou "Deixar unassigned".
-   **Orphan Archive:** Opções "Importar metadata" ou "Mover para backup manual".
-   **Missing Profile:** Botão "Reinstalar via CLI" (usa URL do DB).
-   Após resolver → merge normal → dashboard liberado.

### 4.5 Merge Engine e Ordenação
-   Sempre gera `config.json` e `config.complete.json` com **chaves ordenadas alfabeticamente**.
-   Mantém backup do último estado válido em `config.last_valid.json`.
-   Deduplicação via `set()` durante merge de personas ativas.
-   Modo instalação: merge ALL + decrypt ALL → ao sair, restaura `config.last_valid.json` + re-encrypt inativos.

### 4.6 Edição Bottom-Up de user.js
```python
def edit_user_js(path: Path, operations: list[dict]):
    lines = path.read_text().splitlines()
    # Ordena operações por linha decrescente para evitar desalinhamento
    for op in sorted(operations, key=lambda x: x['line'], reverse=True):
        if op['action'] == 'remove' and 0 <= op['line'] < len(lines):
            del lines[op['line']]
        elif op['action'] == 'add':
            lines.insert(op['line'], op['content'])
    path.write_text('\n'.join(lines))
```
-   Verifica existência antes de adicionar/remover (idempotente).
-   Backup automático antes de edição.
-   Rollback on error.

### 4.7 Desktop Integration Modular
-   Detecta DE via `$XDG_CURRENT_DESKTOP`.
-   KDE/GNOME/Cinnamon: rename `.desktop` ↔ `.deskcrypt` + `update-desktop-database`.
-   Fallback: move para pasta `.persona-manager-hidden/`.
-   Tudo registrado em `desktop_files` para idempotência.

---

## 5. Segurança e Credenciais

| Item | Armazenamento | Formato | Acesso |
| :--- | :--- | :--- | :--- |
| Admin Password | `.env` | Bcrypt hash | Adapter (login) |
| Master Password | **Nunca em disco** | RAM only (browser + server session) | Web Crypto → Adapter → PWM CLI |
| Salt PBKDF2 | Header arquivo `.aes` | Raw bytes (público) | Crypto module |
| SSH Key | `~/.ssh/` | OpenSSH padrão | Sistema operacional |
| Metadata | SQLite | Plain text | PWM CLI + Adapter |
| Perfis | `profiles/*.aes` | AES-256-GCM | PWM CLI (com chave derivada) |
| Chave AES Session | RAM Server | Dict + TTL | session_store.wipe() no lock/shutdown |

---

## 6. Milestones de Implementação

### Fase 1: Foundation (Semana 1-2)
-   [x] Setup `pyproject.toml`, venv, estrutura de diretórios
-   [x] Módulo `pwm/db.py` com schema e migrações
-   [x] Módulo `pwm/crypto.py` com AES-GCM + PBKDF2 verify + atomic write
-   [x] CLI básica (`pwm init`, `pwm recovery --full-scan`)
-   [x] `.env` com hash bcrypt + utilitário de geração

### Fase 2: Core Logic (Semana 3-4)
-   [x] Módulo `pwm/merge.py` com ordenação e deduplicação
-   [x] Módulo `pwm/sync.py` com reconciliação tripartite + unmanaged detection
-   [x] Módulo `pwm/profiles.py` com edição bottom-up e cache clean
-   [x] Módulo `pwm/desktop.py` com detecção DE e rename idempotente
-   [x] Módulo `pwm/session.py` com secure lock e key wiping
-   [x] Testes unitários para cada módulo (mock filesystem)

### Fase 3: Adapter + Auth (Semana 5)
-   [x] FastAPI thin adapter com rotas mapeadas para CLI
-   [x] Auth JWT + session_store com TTL e wipe
-   [x] Endpoint `/api/auth/unlock` aceitando chave derivada
-   [x] Endpoint `/api/auth/lock` com progresso SSE
-   [x] Endpoints `/api/recovery/*` para anomaly resolution

### Fase 4: UI Flux-Based (Semana 6-7)
-   [x] Vue.js 3 setup (CDN ou Vite simples)
-   [x] Web Crypto derivation em `crypto.js`
-   [x] Dashboard único com PersonaList, SiteList
-   [x] RecoveryView completa com manifesto de anomalias
-   [x] SecureLockBtn com barra de progresso
-   [x] ActionLog em tempo real via SSE
-   [x] InstallModeToggle com feedback visual

### Fase 5: Resilience + Polish (Semana 8)
-   [x] Systemd service com ExecStartPre recovery (⚠️ sem `ExecStop lock`: vira
      lock no shutdown do adapter — ver §4.2 e `docs/Fase5.md`)
-   [x] Teste de queda de energia simulada
-   [x] Teste de restauração pós-formatação
-   [x] Teste de unmanaged profile detection
-   [x] Teste de secure lock completo
-   [x] Documentação de uso e troubleshooting
-   [x] Validação final dos fluxos críticos

---

## 7. Riscos e Mitigações

| Risco | Mitigação |
| :--- | :--- |
| Perda de dados por corrupção de crypto | Magic bytes + version header + atomic write (temp → rename) |
| Senha mestra vazada por dump de memória | TTL curto + Secure Lock + nunca logar keys + wipe explícito |
| Sync incorreto após instalação externa | Full scan no boot + Recovery UI guiada + campo `source` no DB |
| DE não suportado quebrando menu | Fallback graceful para pasta hidden + log warning + módulo extensível |
| user.js corrompido por edição | Backup pré-edição + validação sintática + rollback on error + bottom-up |
| Sessão órfã após crash | Boot hook detecta + pede re-auth + nunca auto-decrypt sem chave |
| Lock falha por perfil em uso | Check lock antes de encrypt + opção --force + aviso claro na UI |

---

## 8. Critérios de Sucesso da PoC

-   ✅ Queda de energia durante decrypt → boot → UI pede senha → perfis restaurados sem perda
-   ✅ Perfil deletado manualmente → sync detecta → botão reinstalar funciona → persona mantida
-   ✅ Novo site instalado via CLI externa → aparece como unassigned na UI → atribuível
-   ✅ Unmanaged decrypted profile detectado no boot → UI oferece import/isolate → após auth → resolvido
-   ✅ Secure Lock: todos perfis criptografados + chave wiped da RAM + UI redireciona para login
-   ✅ 75+ perfis editados em batch via user.js sem erro de linha
-   ✅ Menu KDE atualizado corretamente ao toggle persona e no secure lock
-   ✅ Master password nunca aparece em logs, disco ou network inspector
-   ✅ Código modular: cada módulo testável isoladamente
-   ✅ Config.json sempre ordenado para diff manual

---

Plano executado: Fases 1–5 implementadas (milestones acima) e Fases 6–12
documentadas em `docs/Fase6.md` … `docs/Fase12.md`. A Fase 11 fecha as lacunas
avaliadas na PoC (serialização de lock, verificação de manifesto, `lock_on_logout`
e ocultação de presença); a Fase 12 fecha a integração seamless de sites
instalados pelo firefoxpwa com o manager desligado.
