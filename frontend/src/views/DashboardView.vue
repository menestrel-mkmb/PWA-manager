<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useAppStore } from '../stores/appStore'
import SidebarPersonas from '../components/SidebarPersonas.vue'
import AppChecklist from '../components/AppChecklist.vue'
import ActivityLog from '../components/ActivityLog.vue'
import CacheManager from '../components/CacheManager.vue'
import SettingsView from './SettingsView.vue'

const store = useAppStore()
const isSidebarOpen = ref(true)
const activeTab = ref('personas')
const mainContentTab = ref('dashboard')

// Layout Constants
const HEADER_HEIGHT = 56 
const LOG_HEIGHT = 200   

const cleanUrl = (url: string) => {
  try {
    const u = new URL(url)
    return u.hostname.replace(/^www\./, '')
  } catch { return url }
}

const handleSaveEdit = async () => {
  await store.exitEditMode()
}

const handleSaveApps = async (personaId: number, appIds: string[]) => {
  await store.savePersonaApps(personaId, appIds)
}

onMounted(async () => {
  await store.fetchPersonas()
  await store.fetchApps()
  await store.triggerMerge()
})
</script>

<template>
  <!-- Root: Fixed Viewport Height -->
  <div class="d-flex flex-column" style="height: 100vh; overflow: hidden;">
    
    <!-- 1. Top Navbar -->
    <nav class="navbar navbar-dark bg-dark px-3" :style="{ height: HEADER_HEIGHT + 'px', flexShrink: 0 }">
      <div class="d-flex align-items-center">
        <button class="btn btn-sm btn-outline-light me-3" @click="isSidebarOpen = !isSidebarOpen">
          <i class="bi bi-layout-sidebar"></i>
        </button>
        <span class="navbar-brand mb-0 h1">
          <i class="bi bi-grid-fill me-2"></i>PWA Manager
          <span v-if="store.currentMode === 'edit'" class="badge bg-warning text-dark ms-2">EDIT MODE</span>
          <span v-if="store.currentMode === 'install'" class="badge bg-info ms-2">INSTALL MODE</span>
        </span>
      </div>
      
      <div class="d-flex align-items-center">
        <button
          v-if="store.currentMode === 'edit'"
          class="btn btn-sm btn-outline-warning me-3"
          @click="store.exitEditMode"
        >
          <i class="bi bi-x-lg me-1"></i> Cancel Edit
        </button>
        <div class="form-check form-switch text-white">
          <input
            class="form-check-input"
            type="checkbox"
            :checked="store.currentMode === 'install'"
            :disabled="store.currentMode === 'edit'"
            @change="store.toggleInstallMode"
          />
          <label class="form-check-label fw-bold">
            {{ store.currentMode === 'install' ? 'INSTALL MODE' : 'Normal' }}
          </label>
        </div>
        <button class="btn btn-sm btn-outline-light ms-3" @click="store.logout">
          <i class="bi bi-box-arrow-right me-1"></i> Logout
        </button>
      </div>
    </nav>

    <!-- 2. Main Body (Sidebar + Content Wrapper) -->
    <div class="d-flex flex-grow-1" style="overflow: hidden;">
      
      <!-- Sidebar (Fixed 20% or 0%) -->
      <div 
        class="bg-light border-end d-flex flex-column"
        :style="{ 
          width: isSidebarOpen ? '20%' : '0%', 
          minWidth: isSidebarOpen ? '250px' : '0px',
          overflow: 'hidden',
          transition: 'width 0.3s ease, min-width 0.3s ease'
        }"
      >
        <!-- Tab Navigation -->
        <div v-if="isSidebarOpen" class="d-flex border-bottom bg-white">
          <button 
            class="flex-fill btn btn-sm py-2"
            :class="activeTab === 'personas' ? 'btn-primary' : 'btn-outline-secondary'"
            @click="activeTab = 'personas'"
          >
            <i class="bi bi-people-fill me-1"></i> Personas
          </button>
          <button 
            class="flex-fill btn btn-sm py-2"
            :class="activeTab === 'scripts' ? 'btn-primary' : 'btn-outline-secondary'"
            @click="activeTab = 'scripts'"
          >
            <i class="bi bi-wrench-adjustable me-1"></i> Scripts
          </button>
          <button 
            class="flex-fill btn btn-sm py-2"
            :class="activeTab === 'settings' ? 'btn-primary' : 'btn-outline-secondary'"
            @click="activeTab = 'settings'"
          >
            <i class="bi bi-gear-fill me-1"></i> Settings
          </button>
        </div>

        <!-- Sidebar Content Based on Active Tab -->
        <div v-if="isSidebarOpen && activeTab === 'personas'" class="flex-grow-1 overflow-auto">
          <SidebarPersonas
            :personas="store.sortedPersonas"
            :selected-id="store.selectedPersonaId"
            :current-mode="store.currentMode"
            @select="(id) => store.selectedPersonaId = id"
            @toggle="store.togglePersona"
            @edit="store.enterEditMode"
            @create="store.createPersona"
            @rename="store.renamePersona"
            @delete="store.deletePersona"
          />
        </div>
        <div v-if="isSidebarOpen && activeTab === 'scripts'" class="flex-grow-1 overflow-auto p-2">
          <div class="text-center text-muted py-3">
            <small>Use the Scripts panel in the main content area</small>
          </div>
        </div>
        <div v-if="isSidebarOpen && activeTab === 'settings'" class="flex-grow-1 overflow-auto p-2">
          <div class="text-center text-muted py-3">
            <small>Settings available in main content area</small>
          </div>
        </div>
      </div>

      <!-- Main Content Area (Remaining Width) -->
      <div class="flex-grow-1 d-flex flex-column p-3" style="background-color: #f8f9fa; overflow: hidden;">
        
        <!-- Settings Tab -->
        <div v-if="activeTab === 'settings'" class="h-100" style="overflow: auto;">
          <SettingsView />
        </div>

        <!-- Cache Manager Tab -->
        <div v-else-if="activeTab === 'scripts'" class="h-100" style="overflow: auto;">
          <CacheManager />
        </div>

        <!-- Personas/App Checklist Tab -->
        <div v-else class="card border-0 shadow-sm" 
          :style="{ 
            height: `calc(100vh - ${HEADER_HEIGHT}px - ${LOG_HEIGHT}px - 24px)`,
            display: 'flex',
            flexDirection: 'column',
            minHeight: 0
          }"
        >
          <AppChecklist
            v-if="store.currentMode === 'edit' && store.editingPersona"
            :persona="store.editingPersona"
            :all-apps="store.allApps"
            :current-mode="store.currentMode"
            :sorted-apps-for-edit="store.sortedAppsForEdit"
            @save="handleSaveEdit"
            @save-apps="handleSaveApps"
            @log="store.addLog"
          />
          <AppChecklist
            v-else-if="store.selectedPersona"
            :persona="store.selectedPersona"
            :all-apps="store.allApps"
            :current-mode="store.currentMode"
            @log="store.addLog"
          />
          <div v-else class="h-100 d-flex flex-column" style="min-height: 0;">
            <div class="card-header bg-white" style="flex-shrink: 0;">
              <h5 class="mb-0">
                <i class="bi bi-house-door-fill me-2"></i>All Active Sites
                <span class="badge bg-primary ms-2">{{ store.runtimeAppList.length }} sites</span>
              </h5>
            </div>
            <div class="flex-grow-1 overflow-auto p-3" style="min-height: 0;">
              <div
                v-for="app in store.runtimeAppList"
                :key="app.id"
                class="d-flex justify-content-between align-items-center py-2 border-bottom"
                :class="{ 'fw-bold': (app.appearsInCount || 0) === 1 }"
              >
                <div>
                  <i 
                    class="bi me-2" 
                    :class="(app.appearsInCount || 0) === 1 ? 'bi-star-fill text-warning' : 'bi-check-circle-fill text-success'"
                  ></i>
                  {{ app.name || app.url }}
                  <small v-if="(app.appearsInCount || 0) > 1" class="text-muted ms-2">
                    (in {{ app.appearsInCount }} personas)
                  </small>
                </div>
                <small class="text-muted">{{ cleanUrl(app.url) }}</small>
              </div>
              <div v-if="store.runtimeAppList.length === 0" class="text-center text-muted py-4">
                <i class="bi bi-info-circle display-4 d-block mb-3"></i>
                No personas enabled. Enable one or more personas to see active sites.
              </div>
            </div>
          </div>
        </div>

        <!-- Log Panel (Fixed Height at Bottom) -->
        <div 
          class="mt-3 border rounded bg-dark" 
          :style="{ height: LOG_HEIGHT + 'px', flexShrink: 0 }"
        >
          <ActivityLog :logs="store.logs" />
        </div>

      </div>
    </div>
  </div>
</template>

<style scoped>
/* Ensure smooth transitions */
.transition-width {
  transition: width 0.3s ease, min-width 0.3s ease;
}
</style>