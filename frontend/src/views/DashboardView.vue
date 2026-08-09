<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useAppStore } from '../stores/appStore'
import SidebarPersonas from '../components/SidebarPersonas.vue'
import AppChecklist from '../components/AppChecklist.vue'
import ActivityLog from '../components/ActivityLog.vue'

const store = useAppStore()
const isSidebarOpen = ref(true)

// Layout Constants
const HEADER_HEIGHT = 56 
const LOG_HEIGHT = 200   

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
        <SidebarPersonas
          v-if="isSidebarOpen"
          :personas="store.personas"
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

      <!-- Main Content Area (Remaining Width) -->
      <div class="flex-grow-1 d-flex flex-column p-3" style="background-color: #f8f9fa; overflow: hidden;">
        
        <!-- App Checklist Container (Explicit Height) -->
        <!-- Height = 100vh - Header - Log - Padding -->
        <div 
          class="card border-0 shadow-sm" 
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
          <div v-else class="text-center text-muted mt-5 w-100">
            <i class="bi bi-arrow-left-circle display-4 d-block mb-3"></i>
            Select a persona to view its apps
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