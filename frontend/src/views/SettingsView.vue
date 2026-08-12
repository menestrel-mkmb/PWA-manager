<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useAppStore } from '../stores/appStore'

const store = useAppStore()

interface Persona {
  id: number
  name: string
  enabled: boolean
  app_ids: string[]
}

interface SiteInfo {
  id: string
  name: string
  url: string
}

const personas = ref<Persona[]>([])
const allSites = ref<SiteInfo[]>([])
const loading = ref(false)
const cacheCleanerPath = ref('')
const adminPassword = ref('')
const masterPassphrase = ref('')
const confirmPassphrase = ref('')
const statusMessage = ref('')
const statusType = ref<'success' | 'error' | 'info'>('info')

const fetchPersonas = async () => {
  try {
    const res = await fetch('/api/personas')
    if (res.ok) {
      personas.value = await res.json()
    }
  } catch (error) {
    console.error('Failed to fetch personas:', error)
  }
}

const fetchAllSites = async () => {
  try {
    const res = await fetch('/api/apps/complete')
    if (res.ok) {
      allSites.value = await res.json()
    }
  } catch (error) {
    console.error('Failed to fetch sites:', error)
  }
}

const syncSites = async () => {
  loading.value = true
  statusMessage.value = ''
  try {
    const res = await fetch('/api/sites/sync', { method: 'POST' })
    const data = await res.json()
    if (res.ok) {
      statusType.value = 'success'
      if (data.synced && data.synced.length > 0) {
        statusMessage.value = `✓ Synced ${data.count} new site(s) to config.complete.json and 'All' persona`
      } else {
        statusMessage.value = '✓ No new sites to sync'
      }
      await fetchPersonas()
      await fetchAllSites()
    } else {
      throw new Error(data.detail || 'Sync failed')
    }
  } catch (error: any) {
    statusType.value = 'error'
    statusMessage.value = `✗ Error: ${error.message}`
  } finally {
    loading.value = false
  }
}

const updateCacheCleanerPath = async () => {
  // TODO: Implement backend endpoint for this
  statusType.value = 'info'
  statusMessage.value = 'ℹ Cache cleaner path setting not yet implemented'
}

const changeAdminPassword = async () => {
  // TODO: Implement backend endpoint for this
  statusType.value = 'info'
  statusMessage.value = 'ℹ Admin password change not yet implemented'
  adminPassword.value = ''
}

const changeMasterPassphrase = async () => {
  if (masterPassphrase.value !== confirmPassphrase.value) {
    statusType.value = 'error'
    statusMessage.value = '✗ Passphrases do not match'
    return
  }
  if (masterPassphrase.value.length < 8) {
    statusType.value = 'error'
    statusMessage.value = '✗ Passphrase must be at least 8 characters'
    return
  }
  // TODO: Implement backend endpoint for this (requires re-encryption of all profiles)
  statusType.value = 'info'
  statusMessage.value = 'ℹ Master passphrase change not yet implemented - requires re-encryption'
  masterPassphrase.value = ''
  confirmPassphrase.value = ''
}

const getPersonaSiteCount = (persona: Persona) => {
  return persona.app_ids?.length || 0
}

const isAllPersona = (persona: Persona) => {
  return persona.name === 'All'
}

onMounted(async () => {
  await fetchPersonas()
  await fetchAllSites()
})
</script>

<template>
  <div class="settings-container">
    <h2 class="section-title"><i class="bi bi-gear-fill me-2"></i>Settings</h2>

    <!-- Status Message -->
    <div v-if="statusMessage" :class="`alert alert-${statusType === 'success' ? 'success' : statusType === 'error' ? 'danger' : 'info'}`" role="alert">
      {{ statusMessage }}
    </div>

    <!-- Site Synchronization -->
    <div class="card mb-4 shadow-sm">
      <div class="card-header bg-primary text-white">
        <h5 class="mb-0"><i class="bi bi-arrow-repeat me-2"></i>Site Synchronization</h5>
      </div>
      <div class="card-body">
        <p class="text-muted mb-3">
          Sync newly installed PWAs from <code>config.json</code> to <code>config.complete.json</code> and the 'All' persona.
        </p>
        <div class="row mb-3">
          <div class="col-md-6">
            <strong>Total Sites in Complete Config:</strong>
            <span class="badge bg-primary ms-2">{{ allSites.length }}</span>
          </div>
          <div class="col-md-6">
            <strong>Personas:</strong>
            <span class="badge bg-secondary ms-2">{{ personas.length }}</span>
          </div>
        </div>
        <button @click="syncSites" :disabled="loading" class="btn btn-primary">
          <i v-if="loading" class="bi bi-hourglass-split me-2"></i>
          <i v-else class="bi bi-arrow-clockwise me-2"></i>
          {{ loading ? 'Syncing...' : 'Sync New Sites' }}
        </button>
      </div>
    </div>

    <!-- Personas List -->
    <div class="card mb-4 shadow-sm">
      <div class="card-header bg-success text-white">
        <h5 class="mb-0"><i class="bi bi-people-fill me-2"></i>Personas Management</h5>
      </div>
      <div class="card-body">
        <p class="text-muted mb-3">
          View all personas and their assigned sites. The 'All' persona automatically receives all newly installed sites.
        </p>
        <div class="table-responsive">
          <table class="table table-hover">
            <thead>
              <tr>
                <th>Status</th>
                <th>Name</th>
                <th>Sites Count</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="persona in personas" :key="persona.id" :class="{ 'table-warning': isAllPersona(persona) }">
                <td>
                  <span v-if="persona.enabled" class="badge bg-success">Enabled</span>
                  <span v-else class="badge bg-secondary">Disabled</span>
                  <span v-if="isAllPersona(persona)" class="badge bg-info ms-1">System</span>
                </td>
                <td>
                  <strong>{{ persona.name }}</strong>
                </td>
                <td>
                  <span class="badge bg-primary">{{ getPersonaSiteCount(persona) }} sites</span>
                </td>
                <td>
                  <button 
                    v-if="!isAllPersona(persona)"
                    @click="store.enterEditMode(persona.id)" 
                    :disabled="persona.enabled"
                    class="btn btn-sm btn-outline-primary me-1"
                  >
                    <i class="bi bi-pencil"></i>
                  </button>
                  <span v-if="persona.enabled && !isAllPersona(persona)" class="text-muted small">Disable to edit</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- Cache Cleaner Script Path -->
    <div class="card mb-4 shadow-sm">
      <div class="card-header bg-info text-white">
        <h5 class="mb-0"><i class="bi bi-file-earmark-code me-2"></i>Cache Cleaner Script</h5>
      </div>
      <div class="card-body">
        <p class="text-muted mb-3">
          Set the path to your custom bash cache-cleaner script. This script runs before profile encryption to reduce disk usage.
        </p>
        <div class="input-group mb-3">
          <input 
            type="text" 
            class="form-control" 
            v-model="cacheCleanerPath" 
            placeholder="/path/to/clean_cache.sh"
          />
          <button @click="updateCacheCleanerPath" class="btn btn-info text-white">
            <i class="bi bi-check-lg me-1"></i> Save Path
          </button>
        </div>
        <small class="text-muted">
          Current default: <code>backend/scripts/clean_cache.sh</code>
        </small>
      </div>
    </div>

    <!-- Security Settings -->
    <div class="card mb-4 shadow-sm">
      <div class="card-header bg-danger text-white">
        <h5 class="mb-0"><i class="bi bi-shield-lock me-2"></i>Security Settings</h5>
      </div>
      <div class="card-body">
        <!-- Admin Password -->
        <div class="mb-4">
          <label class="form-label fw-bold">Change Admin Password</label>
          <p class="text-muted small">This password protects access to the web interface.</p>
          <div class="input-group">
            <input 
              type="password" 
              class="form-control" 
              v-model="adminPassword" 
              placeholder="New admin password"
            />
            <button @click="changeAdminPassword" class="btn btn-danger">
              <i class="bi bi-key me-1"></i> Change Password
            </button>
          </div>
        </div>

        <!-- Master Passphrase -->
        <div>
          <label class="form-label fw-bold">Change Master Passphrase</label>
          <p class="text-muted small">
            This passphrase encrypts all Firefox PWA profiles. 
            <strong class="text-warning">Warning:</strong> Changing this requires re-encrypting all profiles!
          </p>
          <div class="mb-2">
            <input 
              type="password" 
              class="form-control mb-2" 
              v-model="masterPassphrase" 
              placeholder="New master passphrase"
            />
            <input 
              type="password" 
              class="form-control" 
              v-model="confirmPassphrase" 
              placeholder="Confirm new master passphrase"
            />
          </div>
          <button @click="changeMasterPassphrase" class="btn btn-warning text-dark">
            <i class="bi bi-exclamation-triangle me-1"></i> Re-encrypt All Profiles
          </button>
        </div>
      </div>
    </div>

    <!-- System Information -->
    <div class="card shadow-sm">
      <div class="card-header bg-dark text-white">
        <h5 class="mb-0"><i class="bi bi-info-circle me-2"></i>System Information</h5>
      </div>
      <div class="card-body">
        <div class="row">
          <div class="col-md-6 mb-3">
            <strong>FirefoxPWA Config Directory:</strong>
            <code class="d-block mt-1">~/.local/share/firefoxpwa</code>
          </div>
          <div class="col-md-6 mb-3">
            <strong>Database:</strong>
            <code class="d-block mt-1">persona_manager.db (SQLite)</code>
          </div>
          <div class="col-md-6">
            <strong>Current Mode:</strong>
            <span :class="`badge ms-2 ${store.currentMode === 'install' ? 'bg-info' : store.currentMode === 'edit' ? 'bg-warning text-dark' : 'bg-success'}`">
              {{ store.currentMode.toUpperCase() }}
            </span>
          </div>
          <div class="col-md-6">
            <strong>Login Status:</strong>
            <span :class="`badge ms-2 ${store.isLoggedIn ? 'bg-success' : 'bg-danger'}`">
              {{ store.isLoggedIn ? 'Logged In' : 'Logged Out' }}
            </span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.settings-container {
  padding: 2rem;
  max-width: 1200px;
  margin: 0 auto;
}

.section-title {
  font-size: 1.5rem;
  font-weight: bold;
  margin-bottom: 1.5rem;
  color: #1a1a1a;
}

.card {
  border: none;
  border-radius: 8px;
}

.card-header {
  border-radius: 8px 8px 0 0 !important;
  font-weight: 600;
}

.table-warning {
  background-color: rgba(255, 193, 7, 0.1);
}

.badge {
  font-weight: 500;
}

code {
  background-color: #f8f9fa;
  padding: 0.2rem 0.4rem;
  border-radius: 4px;
  font-size: 0.9em;
}

.alert {
  border-radius: 8px;
  margin-bottom: 1.5rem;
}
</style>
