<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useAppStore } from '../stores/appStore'
import SidebarPersonas from '../components/SidebarPersonas.vue'
import AppChecklist from '../components/AppChecklist.vue'
import ActivityLog from '../components/ActivityLog.vue'

const store = useAppStore()

// Fetch data when the dashboard loads
onMounted(() => {
  store.fetchPersonas()
  store.fetchApps()
})

const selectedPersona = computed(() => 
  store.personas.find(p => p.id === store.selectedPersonaId)
)

const toggleMode = () => {
  store.addLog(`Switched to ${store.isInstallMode ? 'INSTALLATION' : 'NORMAL'} mode.`)
}
</script>

<template>
  <div class="d-flex flex-column vh-100">
    <!-- Top Navbar -->
    <nav class="navbar navbar-dark bg-dark px-3">
      <span class="navbar-brand mb-0 h1"><i class="bi bi-grid-fill me-2"></i>PWA Manager</span>
      <div class="form-check form-switch text-white">
        <input class="form-check-input" type="checkbox" v-model="store.isInstallMode" @change="toggleMode">
        <label class="form-check-label fw-bold">{{ store.isInstallMode ? 'INSTALL MODE' : 'Normal' }}</label>
      </div>
    </nav>

    <!-- Main Content Grid -->
    <div class="container-fluid flex-grow-1 overflow-hidden">
      <div class="row h-100">
        
        <!-- Left: Personas -->
        <div class="col-md-3 border-end bg-light p-0 overflow-auto">
          <SidebarPersonas 
            :personas="store.personas" 
            :selected-id="store.selectedPersonaId" 
            @select="(id) => store.selectedPersonaId = id"
            @toggle="store.togglePersona"
          />
        </div>

        <!-- Center: App Checklist -->
        <div class="col-md-6 p-4 overflow-auto">
          <!-- Inside the template, perhaps near the Install Mode toggle -->
          <div v-if="store.allApps.length === 0" class="alert alert-warning m-2">
            <i class="bi bi-exclamation-triangle me-2"></i>
            No configuration found. 
            <button class="btn btn-sm btn-outline-dark ms-2" @click="store.initCompleteConfig">
              Create config.complete.json from current state
            </button>
          </div>
          <AppChecklist 
            v-if="selectedPersona" 
            :persona="selectedPersona" 
            :all-apps="store.allApps" 
            @log="store.addLog"
          />
          <div v-else class="text-center text-muted mt-5">Select a persona to manage apps</div>
        </div>

        <!-- Right: Activity Log -->
        <div class="col-md-3 border-start bg-dark p-3">
          <ActivityLog :logs="store.logs" />
        </div>

      </div>
    </div>
  </div>
</template>