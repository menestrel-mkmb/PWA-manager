<template>
  <div class="cache-manager">
    <h2 class="section-title">Cache 50MB Limit Manager</h2>
    
    <div class="info-banner">
      <p>Configure Firefox profile cache limits to reduce disk usage. Applied profiles will have a 50MB cache limit.</p>
    </div>

    <!-- Main Profile List -->
    <div class="profile-section">
      <div class="section-header">
        <h3>Profiles (All Installed Sites)</h3>
        <div class="actions">
          <button @click="selectAll" class="btn-secondary btn-sm">Select All</button>
          <button @click="deselectAll" class="btn-secondary btn-sm">Deselect All</button>
          <button @click="applyBatch" :disabled="selectedProfiles.length === 0 || loading" class="btn-primary btn-sm">
            {{ loading ? 'Applying...' : 'Apply Selected' }}
          </button>
          <button @click="revertBatch" :disabled="selectedProfiles.length === 0 || loading" class="btn-warning btn-sm">
            {{ loading ? 'Reverting...' : 'Revert Selected' }}
          </button>
          <button @click="whitelistBatch" :disabled="selectedProfiles.length === 0 || loading" class="btn-secondary btn-sm">
            Add to Whitelist
          </button>
        </div>
      </div>

      <div class="profile-list">
        <div v-if="loading" class="empty-state">Loading profiles...</div>
        <div v-else-if="sortedProfiles.length === 0" class="empty-state">No profiles found</div>
        <div v-else class="list-group">
          <div 
            v-for="profile in sortedProfiles" 
            :key="profile.app_id" 
            class="list-group-item d-flex justify-content-between align-items-center"
          >
            <div class="form-check">
              <input 
                type="checkbox" 
                class="form-check-input" 
                :id="`profile-${profile.app_id}`"
                v-model="selectedProfiles"
                :value="profile.app_id"
              />
              <label :for="`profile-${profile.app_id}`" class="form-check-label fw-bold">{{ profile.name }}</label>
              <div class="small text-muted">{{ profile.app_id }}</div>
            </div>
            <div class="d-flex align-items-center gap-2">
              <span 
                class="badge" 
                :class="profile.has_cache_limit ? 'bg-success' : 'bg-secondary'"
              >
                {{ profile.has_cache_limit ? 'Applied' : 'Default' }}
              </span>
              <button @click="applySingle(profile.app_id)" class="btn-primary btn-sm">Apply</button>
              <button @click="revertSingle(profile.app_id)" class="btn-warning btn-sm">Revert</button>
              <button @click="whitelistSingle(profile.app_id)" class="btn-secondary btn-sm">Whitelist</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Whitelist Section -->
    <div class="whitelist-section mt-4">
      <div class="section-header">
        <h3>Whitelist (Excluded from Batch Operations)</h3>
      </div>

      <div class="whitelist-list">
        <div v-if="sortedWhitelist.length === 0" class="empty-state">No whitelisted profiles</div>
        <div v-else class="list-group">
          <div 
            v-for="item in sortedWhitelist" 
            :key="item.id" 
            class="list-group-item d-flex justify-content-between align-items-center"
          >
            <span class="fw-bold">{{ item.name }}</span>
            <button @click="removeFromWhitelist(item.id)" class="btn-danger btn-sm">Remove</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';

interface Profile {
  app_id: string;
  name: string;
  has_cache_limit: boolean;
}

const loading = ref(false);
const selectedProfiles = ref<string[]>([]);
const profiles = ref<Profile[]>([]);
const whitelist = ref<string[]>([]);

const sortedProfiles = computed(() => {
  // Exclude whitelisted items and sort A-Z
  return profiles.value
    .filter(p => !whitelist.value.includes(p.app_id))
    .sort((a, b) => a.name.localeCompare(b.name));
});

const sortedWhitelist = computed(() => {
  return whitelist.value
    .map(appId => {
      const p = profiles.value.find(x => x.app_id === appId);
      return p ? { id: p.app_id, name: p.name } : { id: appId, name: appId };
    })
    .sort((a, b) => a.name.localeCompare(b.name));
});

const fetchProfiles = async () => {
  loading.value = true;
  try {
    const [profilesRes, whitelistRes] = await Promise.all([
      fetch('/api/scripts/cache/profiles'),
      fetch('/api/scripts/cache/whitelist')
    ]);
    
    if (profilesRes.ok && whitelistRes.ok) {
      const profilesData = await profilesRes.json();
      const whitelistData = await whitelistRes.json();
      profiles.value = profilesData.profiles || [];
      whitelist.value = whitelistData.whitelist || [];
    } else {
      throw new Error('Failed to fetch');
    }
  } catch (error) {
    console.error('Failed to fetch profiles:', error);
    alert('Failed to load profiles. Ensure backend is running.');
  } finally {
    loading.value = false;
  }
};

const selectAll = () => {
  selectedProfiles.value = sortedProfiles.value.map(p => p.app_id);
};

const deselectAll = () => {
  selectedProfiles.value = [];
};

const apiCall = async (endpoint: string, method: string = 'GET', data?: any) => {
  const res = await fetch(endpoint, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: data ? JSON.stringify(data) : undefined
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Request failed');
  }
  return res.json();
};

const applyBatch = async () => {
  if (selectedProfiles.value.length === 0) return;
  
  loading.value = true;
  try {
    await apiCall('/api/scripts/cache/apply', 'POST', {
      app_ids: selectedProfiles.value
    });
    await fetchProfiles();
    selectedProfiles.value = [];
    alert(`Successfully applied cache limit to ${sortedProfiles.value.length} profiles.`);
  } catch (error: any) {
    console.error('Failed to apply cache limits:', error);
    alert(`Failed to apply cache limits: ${error.message}`);
  } finally {
    loading.value = false;
  }
};

const revertBatch = async () => {
  if (selectedProfiles.value.length === 0) return;
  
  loading.value = true;
  try {
    await apiCall('/api/scripts/cache/revert', 'POST', {
      app_ids: selectedProfiles.value
    });
    await fetchProfiles();
    selectedProfiles.value = [];
    alert(`Successfully reverted cache limit for ${sortedProfiles.value.length} profiles.`);
  } catch (error: any) {
    console.error('Failed to revert cache limits:', error);
    alert(`Failed to revert cache limits: ${error.message}`);
  } finally {
    loading.value = false;
  }
};

const whitelistBatch = async () => {
  if (selectedProfiles.value.length === 0) return;
  
  loading.value = true;
  try {
    await apiCall('/api/scripts/cache/whitelist', 'POST', {
      app_ids: selectedProfiles.value
    });
    await fetchProfiles();
    selectedProfiles.value = [];
  } catch (error: any) {
    console.error('Failed to add to whitelist:', error);
    alert(`Failed to add to whitelist: ${error.message}`);
  } finally {
    loading.value = false;
  }
};

const applySingle = async (appId: string) => {
  loading.value = true;
  try {
    await apiCall('/api/scripts/cache/apply', 'POST', {
      app_ids: [appId]
    });
    await fetchProfiles();
  } catch (error: any) {
    console.error('Failed to apply:', error);
    alert(`Failed to apply: ${error.message}`);
  } finally {
    loading.value = false;
  }
};

const revertSingle = async (appId: string) => {
  loading.value = true;
  try {
    await apiCall('/api/scripts/cache/revert', 'POST', {
      app_ids: [appId]
    });
    await fetchProfiles();
  } catch (error: any) {
    console.error('Failed to revert:', error);
    alert(`Failed to revert: ${error.message}`);
  } finally {
    loading.value = false;
  }
};

const whitelistSingle = async (appId: string) => {
  loading.value = true;
  try {
    await apiCall('/api/scripts/cache/whitelist', 'POST', {
      app_ids: [appId]
    });
    await fetchProfiles();
  } catch (error: any) {
    console.error('Failed to whitelist:', error);
    alert(`Failed to whitelist: ${error.message}`);
  } finally {
    loading.value = false;
  }
};

const removeFromWhitelist = async (appId: string) => {
  loading.value = true;
  try {
    await apiCall(`/api/scripts/cache/whitelist/${appId}`, 'DELETE');
    await fetchProfiles();
  } catch (error: any) {
    console.error('Failed to remove from whitelist:', error);
    alert(`Failed to remove from whitelist: ${error.message}`);
  } finally {
    loading.value = false;
  }
};

onMounted(() => {
  fetchProfiles();
});
</script>

<style scoped>
.cache-manager {
  padding: 2rem;
  max-width: 1200px;
  margin: 0 auto;
}

.section-title {
  font-size: 1.5rem;
  font-weight: bold;
  margin-bottom: 1rem;
  color: #1a1a1a;
}

.info-banner {
  background: #e3f2fd;
  border-left: 4px solid #2196f3;
  padding: 1rem;
  margin-bottom: 2rem;
  border-radius: 4px;
}

.info-banner p {
  margin: 0;
  color: #1565c0;
}

.profile-section,
.whitelist-section {
  margin-bottom: 2rem;
  background: white;
  border-radius: 8px;
  box-shadow: 0 2px 4px rgba(0,0,0,0.1);
  padding: 1.5rem;
}

.section-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 1rem;
  flex-wrap: wrap;
  gap: 1rem;
}

.section-header h3 {
  margin: 0;
  font-size: 1.2rem;
  color: #333;
}

.actions {
  display: flex;
  gap: 0.5rem;
  flex-wrap: wrap;
}

.profile-list,
.whitelist-list {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.profile-item,
.whitelist-item {
  display: flex;
  align-items: center;
  gap: 1rem;
  padding: 0.75rem;
  border: 1px solid #e0e0e0;
  border-radius: 4px;
  transition: background-color 0.2s;
}

.profile-item:hover {
  background-color: #f5f5f5;
}

.profile-name {
  flex: 1;
  font-weight: 500;
}

.status-badge {
  padding: 0.25rem 0.75rem;
  border-radius: 12px;
  font-size: 0.85rem;
  font-weight: 500;
}

.status-applied {
  background-color: #e8f5e9;
  color: #2e7d32;
}

.status-default {
  background-color: #f5f5f5;
  color: #757575;
}

.item-actions {
  display: flex;
  gap: 0.5rem;
}

.btn-primary,
.btn-secondary,
.btn-warning,
.btn-danger,
.btn-small {
  padding: 0.5rem 1rem;
  border: none;
  border-radius: 4px;
  cursor: pointer;
  font-weight: 500;
  transition: all 0.2s;
}

.btn-primary {
  background-color: #2196f3;
  color: white;
}

.btn-primary:hover:not(:disabled) {
  background-color: #1976d2;
}

.btn-secondary {
  background-color: #e0e0e0;
  color: #333;
}

.btn-secondary:hover:not(:disabled) {
  background-color: #bdbdbd;
}

.btn-warning {
  background-color: #ff9800;
  color: white;
}

.btn-warning:hover:not(:disabled) {
  background-color: #f57c00;
}

.btn-danger {
  background-color: #f44336;
  color: white;
}

.btn-danger:hover:not(:disabled) {
  background-color: #d32f2f;
}

.btn-small {
  padding: 0.25rem 0.5rem;
  font-size: 0.85rem;
}

button:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.empty-state {
  text-align: center;
  padding: 2rem;
  color: #999;
}

input[type="checkbox"] {
  width: 18px;
  height: 18px;
  cursor: pointer;
}

label {
  cursor: pointer;
}
</style>
