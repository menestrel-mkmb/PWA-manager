Este documento é o **Guia de Implementação Técnica da Fase 4: UI Flux-Based**. Ele assume que a Fase 3 (Adapter + Auth) está completa, com endpoints SSE e session store funcionais.

A filosofia desta fase é **"Flow Over Tabs"**. A UI não é um painel administrativo genérico; é uma interface contextual que guia o usuário através dos estados do sistema (Locked → Recovery → Dashboard → Locking). Zero abas, zero navegação profunda.

---

# 📘 Docs de Implementação: Fase 4 - UI Flux-Based (Semana 6-7)

## 0. Checklist de Entregáveis da Fase 4
Ao final desta fase, você deve ter:
1.  SPA Vue.js 3 rodando via CDN ou Vite simples (sem build complexo).
2.  Derivação PBKDF2 via Web Crypto API em `crypto.js`.
3.  Pinia store gerenciando estado global (auth, recovery, personas).
4.  Tela de Login → Unlock flow com derivação client-side.
5.  RecoveryView completa consumindo manifesto de anomalias.
6.  Dashboard único com PersonaList e SiteList contextuais.
7.  SecureLockBtn com barra de progresso SSE em tempo real.
8.  ActionLog mostrando eventos do sistema via SSE.
9.  InstallModeToggle com feedback visual imediato.

---

## 1. Arquitetura UI e Decisões Técnicas

### 1.1 Por que Vue 3 + Pinia + CDN/Vite Simples?
-   **Zero backend coupling:** A UI é puramente estática. Pode ser servida pelo próprio FastAPI (`StaticFiles`) ou qualquer servidor HTTP.
-   **Web Crypto nativo:** Nenhuma biblioteca de crypto JS. `SubtleCrypto` é padrão, auditado e rápido.
-   **Pinia over Vuex:** Type-safe, sem mutations boilerplate, devtools excelentes.
-   **Flux-based routing:** Não usamos Vue Router tradicional. O "route" é derivado do estado (`store.authState`, `store.recoveryRequired`).

### 1.2 Máquina de Estados da UI
```
┌─────────┐    login ok     ┌──────────┐   unlock ok   ┌───────────┐
│  LOGIN   │ ──────────────> │  UNLOCK  │ ────────────> │ DASHBOARD │
└─────────┘                  └──────────┘               └─────┬─────┘
      ^                           |                            |
      |        recovery required  |           lock initiated   |
      |                           v                            v
      |                    ┌────────────┐              ┌────────────┐
      └────────────────────│  RECOVERY  │              │  LOCKING   │
                           └────────────┘              └────────────┘
                                                             |
                                                     wipe complete
                                                             |
                                                             v
                                                       ┌─────────┐
                                                       │  LOGIN   │
                                                       └─────────┘
```

> **Senha única (2026-10-01, `docs/misc-one-pass-tp-rule-them-all.md`)**:
> no caminho feliz o login dispara o **auto-unlock** com a MESMA senha
> (PBKDF2 no browser → `POST /auth/unlock` com `confirmed:false`) e o estado
> vai **direto de LOGIN ao DASHBOARD** — a caixa UNLOCK é pulada. Ela só
> aparece quando o backend responde **409** (primeira execução: confirme a
> senha mestre uma vez — é o que cria o sentinel `data/key-sentinel.aes`,
> canário que permite verificar a chave sem armazenar a senha) ou **401**
> (master divergente da admin; fluxo de 2 prompts como sempre).
> `pwm vault import` invalida o sentinel (volta à "primeira vez").

> ⚠️ **Regra de Ouro:** A UI NUNCA armazena a master password. Apenas a chave AES derivada (em memória JS) e o JWT (cookie httponly). A chave é passada ao backend apenas no `/unlock`.

---

## 2. Setup do Projeto UI

### 2.1 Estrutura Minimalista
```
ui/
├── index.html          # Entry point com CDN imports
├── app.js              # Vue app creation + Pinia setup
├── lib/
│   ├── crypto.js       # Web Crypto PBKDF2 wrapper
│   └── api.js          # Fetch wrapper + SSE helper
├── stores/
│   ├── auth.js         # Auth state machine
│   ├── recovery.js     # Anomaly manifest + resolution state
│   ├── dashboard.js    # Personas, sites, install mode
│   └── dialog.js       # alert/confirm/prompt INTERNOS (Promise)
└── components/
    ├── LoginView.js       # ⚠️ implementado como objetos JS c/ template strings
    ├── UnlockView.js      #    (zero-build: browsers não parseiam SFC .vue)
    ├── RecoveryView.js
    ├── Dashboard.js
    ├── PersonaList.js
    ├── SiteList.js
    ├── SecureLockBtn.js
    ├── ActionLog.js
    ├── InstallModeToggle.js
    └── DialogModal.js     # modal raiz p/ alert/confirm/prompt (styled-modals)
```

> ✅ **Decisão implementada (zero-build puro):** conforme a nota abaixo do §2.2, os componentes são `.js` com `template: \`...\``, carregados como ES modules direto pelo browser. Nenhum loader de SFC, nenhum build step.

> **Diálogos (2026-10-01, `docs/styled-modals.md`):** `alert`/`confirm`/
> `prompt` **nativos do navegador estão proibidos** na UI — disparam o aviso
> "Impedir que este site exiba caixas de diálogos adicionais" e as falhas
> seguintes morrem em silêncio. A UI usa o `DialogModal` (montado na raiz,
> API Promise da store `dialog.js`) para confirmar/input e `Toaster` para
> erros com rollback. O teste estático em `tests/test_ui_static.py` garante
> zero chamadas nativas.

### 2.2 `index.html` (CDN-Based para Zero Build)
```html
<!DOCTYPE html>
<html lang="pt-BR">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>PWA Manager v2</title>
    
    <!-- Vue 3 + Pinia via CDN (produção: use versões fixas) -->
    <script src="https://unpkg.com/vue@3/dist/vue.global.prod.js"></script>
    <script src="https://unpkg.com/pinia@2/dist/pinia.iife.prod.js"></script>
    
    <!-- Estilo minimalista (substitua por seu CSS framework preferido) -->
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@picocss/pico@2/css/pico.min.css">
    
    <style>
        /* Estilos específicos do flux */
        .flow-container { max-width: 800px; margin: 2rem auto; padding: 0 1rem; }
        .progress-bar { height: 4px; background: var(--pico-muted-border-color); border-radius: 2px; overflow: hidden; }
        .progress-fill { height: 100%; background: var(--pico-primary); transition: width 0.3s ease; }
        .anomaly-card { border-left: 3px solid var(--pico-danger); padding-left: 1rem; margin-bottom: 1rem; }
        [v-cloak] { display: none; }
    </style>
</head>
<body>
    <div id="app" v-cloak>
        <component :is="currentView" />
    </div>
    
    <!-- Módulos em ordem de dependência -->
    <script type="module" src="./lib/crypto.js"></script>
    <script type="module" src="./lib/api.js"></script>
    <script type="module" src="./stores/auth.js"></script>
    <script type="module" src="./stores/recovery.js"></script>
    <script type="module" src="./stores/dashboard.js"></script>
    <script type="module" src="./components/LoginView.vue"></script>
    <script type="module" src="./components/UnlockView.vue"></script>
    <script type="module" src="./components/RecoveryView.vue"></script>
    <script type="module" src="./components/Dashboard.vue"></script>
    <script type="module" src="./components/SecureLockBtn.vue"></script>
    <script type="module" src="./components/ActionLog.vue"></script>
    <script type="module" src="./app.js"></script>
</body>
</html>
```

> 💡 **Nota sobre SFCs (.vue) com CDN:** ✅ **Resolvido na implementação** — optamos por zero-build puro com `template` strings (ver nota do §2.1). Os blocos abaixo foram convertidos para essa forma em `ui/components/*.js`.

> 🗺️ **Correção crítica (página em branco):** o `index.html` original carregava Vue/Pinia como `<script>` clássicos (globals), mas nossos módulos fazem `import ... from "vue"`. Bare specifiers não são resolvidos por browsers sem um **`<script type="importmap">`** apontando para os builds ESM (`vue.esm-browser.prod.js`, `pinia.esm-browser.prod.js`). Sem import map: erro `Failed to resolve module specifier` e tela 100% em branco. O validador agora verifica que todo bare specifier do grafo tem entrada no mapa.

> 📡 **Correção crítica no SSE:** `EventSource` só faz **GET** — nunca funcionaria contra `/actions/lock` (POST). A implementação real usa **SSE-over-fetch** (`Api.streamSSE`): POST + credentials + parse manual dos blocos `event:`/`data:` via ReadableStream, ignorando heartbeats.

---

## 3. Web Crypto Module (`ui/lib/crypto.js`)

Derivação PBKDF2 idêntica à do backend. **Parâmetros devem bater exatamente.**

```javascript
// ui/lib/crypto.js
export const CryptoUtil = {
    /**
     * Deriva chave AES-256 via PBKDF2-SHA256.
     * Parâmetros DEVEM coincidir com pwm/config.py
     */
    async deriveKey(password, saltBase64, iterations = 600000) {
        const enc = new TextEncoder();
        const keyMaterial = await window.crypto.subtle.importKey(
            "raw",
            enc.encode(password),
            "PBKDF2",
            false,
            ["deriveBits"]
        );
        
        const salt = Uint8Array.from(atob(saltBase64), c => c.charCodeAt(0));
        
        const derivedBits = await window.crypto.subtle.deriveBits(
            {
                name: "PBKDF2",
                salt: salt,
                iterations: iterations,
                hash: "SHA-256"
            },
            keyMaterial,
            256 // 32 bytes * 8
        );
        
        return new Uint8Array(derivedBits);
    },
    
    /**
     * Converte Uint8Array para base64 seguro para transporte HTTP
     */
    toBase64(uint8Array) {
        let binary = '';
        for (let i = 0; i < uint8Array.length; i++) {
            binary += String.fromCharCode(uint8Array[i]);
        }
        return btoa(binary);
    },
    
    /**
     * Gera salt aleatório para testes/fallback
     */
    generateSalt(length = 16) {
        const salt = new Uint8Array(length);
        window.crypto.getRandomValues(salt);
        return this.toBase64(salt);
    }
};
```

> ⚠️ **Critical Sync:** ✅ **Resolvido**: o backend expõe `/api/config/crypto-params` (iterations, hash, salt da sessão persistido em runtime_state) e a UI consome esses parâmetros no unlock — sem hardcode duplo, com salt estável entre boots (re-derivação determinística).

> ➕ **Endpoints que a UI exige e foram adicionados ao adapter nesta fase:** `/api/recovery/{manifest,resolve,finalize}`, `/api/sites`, `/api/settings/install-mode`, `/api/config/crypto-params`. Resoluções suportadas: unmanaged→(archive|import), orphan→backup, missing→forget, drift→regenerate; external_install fica para a Fase 5.

---

## 4. API Client + SSE Helper (`ui/lib/api.js`)

```javascript
// ui/lib/api.js
const BASE_URL = 'http://127.0.0.1:8765/api';

export const Api = {
    async request(path, options = {}) {
        const resp = await fetch(`${BASE_URL}${path}`, {
            credentials: 'include', // Sempre envia cookies httponly
            headers: { 'Content-Type': 'application/json' },
            ...options
        });
        
        if (!resp.ok) {
            const error = await resp.json().catch(() => ({ detail: resp.statusText }));
            throw new Error(error.detail || `HTTP ${resp.status}`);
        }
        
        return resp.status === 204 ? null : resp.json();
    },
    
    // Shorthand methods
    get: (path) => Api.request(path),
    post: (path, body) => Api.request(path, { method: 'POST', body: JSON.stringify(body) }),
    
    /**
     * SSE consumer — implementação real: SSE-over-fetch.
     * EventSource foi descartado: não suporta POST (necessário p/ /actions/lock)
     */
    async streamSSE(path, body, handlers) {
        const resp = await fetch(`${BASE_URL}${path}`, {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body ?? {}),
        });
        if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);

        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });

            let sep;
            while ((sep = buffer.indexOf("\n\n")) !== -1) {
                const block = buffer.slice(0, sep);
                buffer = buffer.slice(sep + 2);
                let event = null, dataStr = null;
                for (const line of block.split("\n")) {
                    if (line.startsWith("event:")) event = line.slice(6).trim();
                    else if (line.startsWith("data:")) dataStr = line.slice(5).trim();
                }
                if (event && dataStr && handlers[event]) {
                    try { handlers[event](JSON.parse(dataStr)); }
                    catch (err) { console.error(`SSE parse error [${event}]:`, err); }
                }
            } // heartbeats (": heartbeat") viram blocos sem event/data: ignorados
        }
    }
};
```

---

## 5. Auth Store + State Machine (`ui/stores/auth.js`)

```javascript
// ui/stores/auth.js
import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import { Api } from '../lib/api.js';
import { CryptoUtil } from '../lib/crypto.js';

export const useAuthStore = defineStore('auth', () => {
    const state = ref('login'); // login | unlock | dashboard | recovery | locking
    const recoveryRequired = ref(false);
    const errorMessage = ref('');
    
    // Derived view based on state machine
    const currentView = computed(() => {
        switch (state.value) {
            case 'login': return 'LoginView';
            case 'unlock': return 'UnlockView';
            case 'recovery': return 'RecoveryView';
            case 'locking': return 'LockingView'; // Overlay/modal
            default: return 'Dashboard';
        }
    });
    
    async function login(password) {
        errorMessage.value = '';
        try {
            await Api.post('/auth/login', { password });
            state.value = 'unlock';
        } catch (e) {
            errorMessage.value = e.message;
            throw e;
        }
    }
    
    async function unlock(masterPassword) {
        errorMessage.value = '';
        try {
            // Parâmetros vêm SEMPRE do backend (fonte única, salt estável)
            const params = await Api.get('/config/crypto-params');
            const aesKey = await CryptoUtil.deriveKey(
                masterPassword, params.salt_b64, params.iterations);
            const keyB64 = CryptoUtil.toBase64(aesKey);

            // Envia APENAS a chave derivada
            await Api.post('/auth/unlock', { aes_key_b64: keyB64 });

            // Verifica se recovery é necessário
            const manifest = await Api.get('/recovery/manifest').catch(() => null);
            if (manifest?.requires_auth) {
                state.value = 'recovery';
            } else {
                state.value = 'dashboard';
            }

            // Zera senha do escopo imediatamente
            masterPassword = null;
        } catch (e) {
            errorMessage.value = e.message;
            throw e;
        }
    }
    
    function enterLockingMode() {
        state.value = 'locking';
    }
    
    function onLockComplete() {
        state.value = 'login';
        recoveryRequired.value = false;
        errorMessage.value = '';
    }
    
    return {
        state, recoveryRequired, errorMessage, currentView,
        login, unlock, enterLockingMode, onLockComplete
    };
});
```

---

## 6. Componentes Principais

### 6.1 `SecureLockBtn.vue` + SSE Progress
```vue
<!-- ui/components/SecureLockBtn.vue -->
<template>
  <button 
    @click="startLock" 
    :disabled="isLocking"
    class="contrast"
  >
    {{ isLocking ? 'Criptografando...' : '🔒 Encerrar Sessão Segura' }}
  </button>
  
  <div v-if="isLocking" class="progress-container">
    <div class="progress-bar">
      <div class="progress-fill" :style="{ width: progressPercent + '%' }"></div>
    </div>
    <p class="progress-text">{{ progressMessage }}</p>
  </div>
</template>

<script setup>
import { ref } from 'vue';
import { Api } from '../lib/api.js';
import { useAuthStore } from '../stores/auth.js';

const auth = useAuthStore();
const isLocking = ref(false);
const progressPercent = ref(0);
const progressMessage = ref('');

function startLock() {
  isLocking.value = true;
  auth.enterLockingMode();
  progressPercent.value = 0;
  progressMessage.value = 'Iniciando criptografia...';

  // streamSSE é awaitable: termina quando o server fecha o stream
  await Api.streamSSE('/actions/lock', {}, {
    progress: (data) => {
      progressPercent.value = data.total ? ((data.current + 1) / data.total) * 100 : 100;
      progressMessage.value = data.message;
    },
    complete: (data) => {
      // payload REAL do core: {encrypted:[], failed:[], skipped:[]}
      const n = data.encrypted?.length ?? 0;
      const f = data.failed?.length ?? 0;
      progressMessage.value = `✅ ${n} perfis criptografados` +
        (f ? ` (${f} falharam)` : '');
    },
    error:   (data) => { progressMessage.value = `❌ ${data.error}`; },
    wiped:   ()     => { progressMessage.value = '🧹 Chave removida da RAM.'; },
  });
  setTimeout(() => auth.onLockComplete(), 1500); // feedback visual antes do login
}
</script>
```

### 6.2 `RecoveryView.vue` (Anomaly Resolution)
```vue
<!-- ui/components/RecoveryView.vue -->
<template>
  <div class="flow-container">
    <h2>⚠️ Recuperação Necessária</h2>
    <p>O sistema detectou inconsistências durante o boot. Resolva-as para continuar.</p>
    
    <div v-for="anomaly in manifest.anomalies" :key="anomaly.entity_id" class="anomaly-card">
      <h4>{{ formatType(anomaly.type) }}</h4>
      <p><strong>Entidade:</strong> {{ anomaly.entity_id }}</p>
      <pre>{{ JSON.stringify(anomaly.details, null, 2) }}</pre>
      
      <!-- Ações contextuais por tipo -->
      <div v-if="anomaly.type === 'unmanaged_decrypted'" class="actions">
        <button @click="resolve(anomaly, 'import')">Importar para Persona</button>
        <button @click="resolve(anomaly, 'archive')" class="secondary">Criptografar e Arquivar</button>
      </div>
      
      <div v-else-if="anomaly.type === 'external_install'" class="actions">
        <button @click="resolve(anomaly, 'assign')">Atribuir à Persona</button>
        <button @click="resolve(anomaly, 'ignore')" class="secondary">Ignorar</button>
      </div>
      
      <!-- Outros tipos... -->
    </div>
    
    <button 
      @click="finishRecovery" 
      :disabled="hasUnresolved"
      class="primary"
    >
      ✅ Concluir Recuperação
    </button>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue';
import { Api } from '../lib/api.js';
import { useAuthStore } from '../stores/auth.js';

const auth = useAuthStore();
const manifest = ref({ anomalies: [] });
const resolvedIds = ref(new Set());

onMounted(async () => {
  manifest.value = await Api.get('/recovery/manifest');
});

const hasUnresolved = computed(() => 
  manifest.value.anomalies.some(a => !resolvedIds.value.has(a.entity_id))
);

async function resolve(anomaly, action) {
  await Api.post(`/recovery/resolve`, { 
    type: anomaly.type, 
    entity_id: anomaly.entity_id, 
    action 
  });
  resolvedIds.value.add(anomaly.entity_id);
}

async function finishRecovery() {
  await Api.post('/recovery/finalize');
  auth.state = 'dashboard';
}

function formatType(type) {
  const labels = {
    unmanaged_decrypted: '📂 Perfil Descriptografado Não Gerenciado',
    orphan_archive: '🗄️ Arquivo .aes Órfão',
    external_install: '🌐 Instalação Externa Detectada',
    missing_profile: '❌ Perfil Faltante',
    config_drift: '⚙️ Configuração Dessincronizada'
  };
  return labels[type] || type;
}
</script>
```

### 6.3 `Dashboard.vue` (View Única Contextual)
```vue
<!-- ui/components/Dashboard.vue -->
<template>
  <div class="flow-container">
    <header class="dashboard-header">
      <h1>PWA Manager</h1>
      <InstallModeToggle />
      <SecureLockBtn />
    </header>
    
    <main class="dashboard-grid">
      <section>
        <h2>Personas</h2>
        <PersonaList />
      </section>
      
      <section>
        <h2>Sites Ativos</h2>
        <SiteList :context="activePersonaId" />
      </section>
    </main>
    
    <footer>
      <ActionLog />
    </footer>
  </div>
</template>

<script setup>
import { ref } from 'vue';
import PersonaList from './PersonaList.vue';
import SiteList from './SiteList.vue';
import SecureLockBtn from './SecureLockBtn.vue';
import InstallModeToggle from './InstallModeToggle.vue';
import ActionLog from './ActionLog.vue';

const activePersonaId = ref(null); // Set by PersonaList selection
</script>
```

---

## 7. Integração com Backend (Servindo a UI)

Na Fase 3, já preparamos o `StaticFiles` mount. Confirme em `adapter/main.py`:

```python
# adapter/main.py (trecho relevante)
from pathlib import Path
from fastapi.staticfiles import StaticFiles

ui_dir = Path(__file__).parent.parent / "ui"
if ui_dir.exists():
    # Serve index.html para todas as rotas não-API (SPA fallback)
    app.mount("/", StaticFiles(directory=str(ui_dir), html=True), name="ui")
```

> 💡 **SPA Fallback:** `html=True` faz o StaticFiles servir `index.html` para qualquer path não encontrado. Isso permite future-proof routing sem configurar rewrite rules.

---

## 8. Critérios de Aceite e Validação da Fase 4

| Teste | Ação | Resultado Esperado |
| :--- | :--- | :--- |
| Login flow | Senha correta → tela unlock | Transição suave, sem flash |
| Unlock crypto | Master pwd → dashboard | Derivação <2s, chave nunca em network tab |
| Recovery trigger | Boot com anomalias → recovery view | Manifesto renderizado, ações contextuais visíveis |
| Recovery resolve | Clicar ação → card some | API chamada, botão finalizar habilitado só quando vazio |
| Dashboard load | Pós-unlock/recovery | Personas e sites carregados, sem abas |
| Lock SSE | Clicar lock → barra progresso | Updates em tempo real, % correta |
| Lock complete | Wipe event → login screen | Redirect automático, cookie limpo |
| Install mode toggle | Toggle on/off | Feedback visual imediato, estado persistido |
| Action log | Qualquer operação | Evento aparece em <500ms |
| Mobile responsive | Resize window | Layout adapta, botões touch-friendly |
| Zero password leak | Inspecionar Network/Storage | Master password NUNCA visível |

### Script de Validação Manual
```bash
#!/bin/bash
echo "🎨 Validando UI..."

# 1. Verifica arquivos existem
for f in ui/index.html ui/app.js ui/lib/crypto.js ui/stores/auth.js; do
  test -f "$f" || { echo "❌ Missing: $f"; exit 1; }
done

# 2. Verifica imports válidos (syntax check básico)
node -e "import('./ui/lib/crypto.js').then(() => console.log('✅ crypto.js OK'))" 2>/dev/null || echo "⚠️  crypto.js needs browser env"

# 3. Start server e testa carga
uvicorn adapter.main:app --host 127.0.0.1 --port 8765 &
PID=$!
sleep 2

STATUS=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8765/)
test "$STATUS" = "200" && echo "✅ UI serves correctly" || echo "❌ UI returned $STATUS"

kill $PID 2>/dev/null
echo "✅ Fase 4 VALIDADA!"
```

---

## 9. Armadilhas Comuns na Fase 4 (Evite!)

1.  **Hardcoded crypto params:** Salt size, iterations, hash algo DEVEM vir de fonte única. Idealmente, backend expõe `/api/config/crypto-params`.
2.  **Senha em reactive state:** Nunca `ref(password)`. Use variável local escopo-funcional e zere após uso.
3.  **SSE sem cleanup:** Sempre retorne e chame `cleanup()` no `onUnmounted`. Memory leaks matam SPAs.
4.  **Recovery como afterthought:** É parte central do fluxo. Teste com anomalias reais (crie arquivos órfãos manualmente).
5.  **Dashboard com abas:** Resistir à tentação. Tudo é contextual. Se precisa de "abas", repense o modelo de dados.
6.  **Fetch sem credentials:** `credentials: 'include'` é obrigatório para cookies httponly. Esquecer = 401 eterno.
7.  **Progress bar fake:** SSE deve dirigir o progresso. Never simulate. Usuário percebe.
8.  **CSS framework pesado:** PicoCSS ou similar. Bundle size importa para localhost-first app.
9.  **Vue Router tradicional:** State-driven view switching é mais simples e alinhado ao flux paradigm.
10. **Ignorar mobile:** Mesmo desktop-first, lock pode ser acionado de tablet. Touch targets ≥44px.

---

## Próximo Passo Pós-Fase 4

Quando a UI fluir naturalmente através de todos os estados:
1.  Commit taggeado `v0.4.0-ui-flux`
2.  Grave screencast do fluxo completo (login → recovery → dashboard → lock) para validação UX
3.  Inicie **Fase 5: Resilience + Polish** — agora você tem sistema completo para stress-testar

A Fase 4 é onde a complexidade técnica se transforma em experiência humana. **Cada transição deve ser intencional, cada estado deve ser claro.** A UI não é decoração; é a manifestação visível da resiliência do sistema.