<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Persona, AppItem } from '../types'

const props = defineProps<{
  persona?: Persona
  allApps: AppItem[]
  currentMode: 'runtime' | 'edit' | 'install'
  sortedAppsForEdit?: AppItem[]
  runtimeAppList?: (AppItem & { isUnique?: boolean; appearsInCount?: number })[]
}>()

const emit = defineEmits(['log', 'save', 'save-apps'])

// Local copy of app_ids for editing (prevents mutating prop directly)
const localAppIds = ref<string[]>(props.persona?.app_ids || [])

// Watch for persona changes and update localAppIds accordingly
// This ensures that when the persona is updated after a save, localAppIds stays in sync
watch(() => props.persona?.app_ids, (newAppIds) => {
  if (newAppIds) {
    localAppIds.value = [...newAppIds]
  }
}, { deep: true })

// Also watch for mode changes to ensure we have fresh data when entering edit mode
watch(() => props.currentMode, (newMode) => {
  if (newMode === 'edit' && props.persona) {
    // Force refresh from current persona state when entering edit mode
    localAppIds.value = [...props.persona.app_ids]
  }
})

const cleanUrl = (url: string) => {
  try {
    const u = new URL(url)
    return u.hostname.replace(/^www\./, '')
  } catch { return url }
}

const displayName = (app: AppItem) => app.name || cleanUrl(app.url)

const runtimeApps = computed(() => {
  if (!props.persona) return []
  const ids = new Set(props.persona.app_ids)
  return props.allApps.filter(a => ids.has(a.id))
})

const handleSave = async () => {
  if (!props.persona) return
  // Emit save event with the local app_ids to parent component
  emit('save-apps', props.persona.id, localAppIds.value)
  emit('save')
}
</script>

<template>
  <!-- The root div fills the explicit height set by DashboardView -->
  <div class="h-100 d-flex flex-column" style="min-height: 0;">
    
    <div class="card-header bg-white d-flex justify-content-between align-items-center" style="flex-shrink: 0;">
      <h5 class="mb-0">
        {{ persona?.name }}
        <span v-if="currentMode === 'edit'" class="badge bg-warning text-dark ms-2">EDITING</span>
        <span v-else-if="!persona?.enabled && currentMode === 'runtime'" class="badge bg-secondary ms-2">INACTIVE</span>
      </h5>
      <button
        v-if="currentMode === 'edit'"
        class="btn btn-sm btn-success"
        @click="handleSave"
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
            v-model="localAppIds"
          />
          <label class="form-check-label d-flex justify-content-between w-100" :for="'edit-' + app.id">
            <span>{{ displayName(app) }}</span>
            <small class="text-muted">{{ cleanUrl(app.url) }}</small>
          </label>
        </div>
      </template>

      <!-- RUNTIME MODE -->
      <template v-else-if="persona">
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