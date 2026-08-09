<script setup lang="ts">
import { computed } from 'vue' // Ensure this is imported!
import type { Persona, AppItem } from '../types'

const props = defineProps<{
  persona: Persona
  allApps: AppItem[]
  currentMode: 'runtime' | 'edit' | 'install'
  sortedAppsForEdit?: AppItem[]
}>()

const emit = defineEmits(['log', 'save'])

const cleanUrl = (url: string) => {
  try {
    const u = new URL(url)
    return u.hostname.replace(/^www\./, '')
  } catch { return url }
}

const displayName = (app: AppItem) => app.name || cleanUrl(app.url)

const runtimeApps = computed(() => {
  const ids = new Set(props.persona.app_ids)
  return props.allApps.filter(a => ids.has(a.id))
})
</script>

<template>
  <!-- The root div fills the explicit height set by DashboardView -->
  <div class="h-100 d-flex flex-column" style="min-height: 0;">
    
    <div class="card-header bg-white d-flex justify-content-between align-items-center" style="flex-shrink: 0;">
      <h5 class="mb-0">
        {{ persona.name }}
        <span v-if="currentMode === 'edit'" class="badge bg-warning text-dark ms-2">EDITING</span>
        <span v-else-if="!persona.enabled && currentMode === 'runtime'" class="badge bg-secondary ms-2">INACTIVE</span>
      </h5>
      <button
        v-if="currentMode === 'edit'"
        class="btn btn-sm btn-success"
        @click="emit('save')"
      >
        <i class="bi bi-check-lg me-1"></i> Save & Exit
      </button>
    </div>

    <!-- This div takes all remaining space and scrolls -->
    <div class="flex-grow-1 overflow-auto p-3" style="min-height: 0;">
      
      <!-- EDIT MODE -->
      <template v-if="currentMode === 'edit' && sortedAppsForEdit">
        <div v-for="app in sortedAppsForEdit" :key="app.id" class="form-check mb-2">
          <input
            class="form-check-input"
            type="checkbox"
            :id="'edit-' + app.id"
            :value="app.id"
            v-model="persona.app_ids"
          />
          <label class="form-check-label d-flex justify-content-between w-100" :for="'edit-' + app.id">
            <span>{{ displayName(app) }}</span>
            <small class="text-muted">{{ cleanUrl(app.url) }}</small>
          </label>
        </div>
      </template>

      <!-- RUNTIME MODE -->
      <template v-else>
        <div
          v-for="app in runtimeApps"
          :key="app.id"
          class="d-flex justify-content-between align-items-center py-2 border-bottom"
          :class="{ 'opacity-50': !persona.enabled && currentMode === 'runtime' }"
        >
          <div>
            <i class="bi bi-check-circle-fill text-success me-2"></i>
            <strong>{{ displayName(app) }}</strong>
          </div>
          <small class="text-muted">{{ cleanUrl(app.url) }}</small>
        </div>
        <div v-if="runtimeApps.length === 0" class="text-center text-muted py-4">
          No apps assigned to this persona.
        </div>
      </template>

    </div>
  </div>
</template>