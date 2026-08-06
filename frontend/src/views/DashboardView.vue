<script setup lang="ts">
import { ref, computed } from 'vue'
import type { Persona, AppItem, LogEntry } from '../types'
import SidebarPersonas from '../components/SidebarPersonas.vue'
import AppChecklist from '../components/AppChecklist.vue'
import ActivityLog from '../components/ActivityLog.vue'

// --- Mock Data (Will be replaced by API calls in Phase 3) ---
const personas = ref<Persona[]>([
  { id: 1, name: 'Work', enabled: true, app_ids: ['app1'] },
  { id: 2, name: 'Personal', enabled: false, app_ids: ['app2'] }
])

const allApps = ref<AppItem[]>([
  { id: 'app1', name: 'Slack', url: 'https://slack.com' },
  { id: 'app2', name: 'YouTube', url: 'https://youtube.com' },
  { id: 'app3', name: 'GitHub', url: 'https://github.com' }
])

const logs = ref<LogEntry[]>([])
const selectedPersonaId = ref<number | null>(1)
const isInstallMode = ref(false)

// --- Computed ---
const selectedPersona = computed(() => 
  personas.value.find(p => p.id === selectedPersonaId.value)
)

// --- Methods ---
const addLog = (message: string) => {
  const now = new Date().toLocaleTimeString()
  logs.value.push({ time: now, message })
}

const toggleMode = () => {
  addLog(`Switched to ${isInstallMode.value ? 'INSTALLATION' : 'NORMAL'} mode.`)
}
</script>

<template>
  <div class="d-flex flex-column vh-100">
    <!-- Top Navbar -->
    <nav class="navbar navbar-dark bg-dark px-3">
      <span class="navbar-brand mb-0 h1"><i class="bi bi-grid-fill me-2"></i>PWA Manager</span>
      <div class="form-check form-switch text-white">
        <input class="form-check-input" type="checkbox" v-model="isInstallMode" @change="toggleMode">
        <label class="form-check-label fw-bold">{{ isInstallMode ? 'INSTALL MODE' : 'Normal' }}</label>
      </div>
    </nav>

    <!-- Main Content Grid -->
    <div class="container-fluid flex-grow-1 overflow-hidden">
      <div class="row h-100">
        
        <!-- Left: Personas -->
        <div class="col-md-3 border-end bg-light p-0 overflow-auto">
          <SidebarPersonas 
            :personas="personas" 
            :selected-id="selectedPersonaId" 
            @select="(id) => selectedPersonaId = id"
            @log="addLog"
          />
        </div>

        <!-- Center: App Checklist -->
        <div class="col-md-6 p-4 overflow-auto">
          <AppChecklist 
            v-if="selectedPersona" 
            :persona="selectedPersona" 
            :all-apps="allApps" 
            @log="addLog"
          />
          <div v-else class="text-center text-muted mt-5">Select a persona to manage apps</div>
        </div>

        <!-- Right: Activity Log -->
        <div class="col-md-3 border-start bg-dark p-3">
          <ActivityLog :logs="logs" />
        </div>

      </div>
    </div>
  </div>
</template>