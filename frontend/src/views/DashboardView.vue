<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useAppStore } from '../stores/appStore'
import SidebarPersonas from '../components/SidebarPersonas.vue'
import AppChecklist from '../components/AppChecklist.vue'
import ActivityLog from '../components/ActivityLog.vue'

const store = useAppStore()

onMounted(async () => {
  await store.fetchPersonas()
  await store.fetchApps()
  await store.triggerMerge() // Initial merge on load
})
</script>

<template>
  <div class="d-flex flex-column vh-100">
    <!-- Top Navbar -->
    <nav class="navbar navbar-dark bg-dark px-3">
      <span class="navbar-brand mb-0 h1">
        <i class="bi bi-grid-fill me-2"></i>PWA Manager
        <span v-if="store.currentMode === 'edit'" class="badge bg-warning text-dark ms-2">EDIT MODE</span>
        <span v-if="store.currentMode === 'install'" class="badge bg-info ms-2">INSTALL MODE</span>
      </span>
      <div class="d-flex align-items-center">
        <!-- Exit Edit Mode button -->
        <button
          v-if="store.currentMode === 'edit'"
          class="btn btn-sm btn-outline-warning me-3"
          @click="store.exitEditMode"
        >
          <i class="bi bi-x-lg me-1"></i> Cancel Edit
        </button>

        <!-- Install Mode Toggle (disabled during edit) -->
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
      </div>
    </nav>

    <!-- Main Content Grid -->
    <div class="container-fluid flex-grow-1 overflow-hidden">
      <div class="row h-100">
        <!-- Left: Personas -->
        <div class="col-md-3 border-end bg-light p-0 d-flex flex-column">
          <SidebarPersonas
            :personas="store.personas"
            :selected-id="store.selectedPersonaId"
            :current-mode="store.currentMode"
            @select="(id) => store.selectedPersonaId = id"
            @toggle="store.togglePersona"
            @edit="store.enterEditMode"
          />
        </div>

        <!-- Center: App Checklist -->
        <div class="col-md-6 p-4 d-flex flex-column">
          <div class="flex-grow-1 overflow-auto">
            <AppChecklist
              v-if="store.currentMode === 'edit' && store.editingPersona"
              :persona="store.editingPersona"
              :all-apps="store.allApps"
              :current-mode="store.currentMode"
              :sorted-apps-for-edit="store.sortedAppsForEdit"
              @save="store.exitEditMode"
              @log="store.addLog"
            />
            <AppChecklist
              v-else-if="store.selectedPersona"
              :persona="store.selectedPersona"
              :all-apps="store.allApps"
              :current-mode="store.currentMode"
              @log="store.addLog"
            />
            <div v-else class="text-center text-muted mt-5">
              <i class="bi bi-arrow-left-circle display-4 d-block mb-3"></i>
              Select a persona to view its apps
            </div>
          </div>
        </div>

        <!-- Right: Activity Log -->
        <div class="col-md-3 border-start bg-dark p-3 d-flex flex-column">
          <ActivityLog :logs="store.logs" />
        </div>
      </div>
    </div>
  </div>
</template>