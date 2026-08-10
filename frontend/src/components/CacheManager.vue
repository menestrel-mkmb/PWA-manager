<template>
  <div class="cache-manager">
    <h2 class="section-title">Cache 50MB Limit Manager</h2>
    
    <div class="info-banner">
      <p>Configure Firefox profile cache limits to reduce disk usage. Applied profiles will have a 50MB cache limit.</p>
    </div>

    <!-- Main Profile List -->
    <div class="profile-section">
      <div class="section-header">
        <h3>Profiles</h3>
        <div class="actions">
          <button @click="selectAll" class="btn-secondary">Select All</button>
          <button @click="deselectAll" class="btn-secondary">Deselect All</button>
          <button @click="applyBatch" :disabled="selectedProfiles.length === 0 || loading" class="btn-primary">
            {{ loading ? 'Applying...' : 'Apply Selected' }}
          </button>
          <button @click="revertBatch" :disabled="selectedProfiles.length === 0 || loading" class="btn-warning">
            {{ loading ? 'Reverting...' : 'Revert Selected' }}
          </button>
          <button @click="whitelistBatch" :disabled="selectedProfiles.length === 0 || loading" class="btn-secondary">
            Add to Whitelist
          </button>
        </div>
      </div>

      <div class="profile-list">
        <div v-for="profile in sortedProfiles" :key="profile.id" class="profile-item">
          <input 
            type="checkbox" 
            :id="`profile-${profile.id}`"
            v-model="selectedProfiles"
            :value="profile.id"
          />
          <label :for="`profile-${profile.id}`" class="profile-name">{{ profile.name }}</label>
          <span :class="['status-badge', profile.cacheLimited ? 'status-applied' : 'status-default']">
            {{ profile.cacheLimited ? 'Applied' : 'Default' }}
          </span>
          <div class="item-actions">
            <button @click="applySingle(profile.id)" class="btn-small btn-primary">Apply</button>
            <button @click="revertSingle(profile.id)" class="btn-small btn-warning">Revert</button>
            <button @click="whitelistSingle(profile.id)" class="btn-small btn-secondary">Whitelist</button>
          </div>
        </div>
        
        <div v-if="sortedProfiles.length === 0" class="empty-state">
          <p>No profiles found</p>
        </div>
      </div>
    </div>

    <!-- Whitelist Section -->
    <div class="whitelist-section">
      <div class="section-header">
        <h3>Whitelist (Excluded from Batch Operations)</h3>
      </div>

      <div class="whitelist-list">
        <div v-for="profile in sortedWhitelist" :key="profile.id" class="whitelist-item">
          <span class="profile-name">{{ profile.name }}</span>
          <button @click="removeFromWhitelist(profile.id)" class="btn-small btn-danger">Remove</button>
        </div>
        
        <div v-if="sortedWhitelist.length === 0" class="empty-state">
          <p>No whitelisted profiles</p>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import { useAppStore } from '../stores/appStore';

const appStore = useAppStore();
const loading = ref(false);
const selectedProfiles = ref<string[]>([]);
const profiles = ref<any[]>([]);
const whitelist = ref<any[]>([]);

const sortedProfiles = computed(() => {
  return [...profiles.value].sort((a, b) => a.name.localeCompare(b.name));
});

const sortedWhitelist = computed(() => {
  return [...whitelist.value].sort((a, b) => a.name.localeCompare(b.name));
});

const fetchProfiles = async () => {
  try {
    const [profilesRes, whitelistRes] = await Promise.all([
      fetch('/api/profiles'),
      fetch('/api/cache/whitelist')
    ]);
    
    if (profilesRes.ok && whitelistRes.ok) {
      profiles.value = await profilesRes.json();
      whitelist.value = await whitelistRes.json();
    }
  } catch (error) {
    console.error('Failed to fetch profiles:', error);
  }
};

const selectAll = () => {
  selectedProfiles.value = profiles.value.map(p => p.id);
};

const deselectAll = () => {
  selectedProfiles.value = [];
};

const applyBatch = async () => {
  if (selectedProfiles.value.length === 0) return;
  
  loading.value = true;
  try {
    const response = await fetch('/api/cache/apply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile_ids: selectedProfiles.value })
    });
    
    if (response.ok) {
      await fetchProfiles();
      selectedProfiles.value = [];
    } else {
      const error = await response.json();
      alert(`Failed to apply cache limits: ${error.detail}`);
    }
  } catch (error) {
    console.error('Failed to apply cache limits:', error);
    alert('Failed to apply cache limits');
  } finally {
    loading.value = false;
  }
};

const revertBatch = async () => {
  if (selectedProfiles.value.length === 0) return;
  
  loading.value = true;
  try {
    const response = await fetch('/api/cache/revert', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile_ids: selectedProfiles.value })
    });
    
    if (response.ok) {
      await fetchProfiles();
      selectedProfiles.value = [];
    } else {
      const error = await response.json();
      alert(`Failed to revert cache limits: ${error.detail}`);
    }
  } catch (error) {
    console.error('Failed to revert cache limits:', error);
    alert('Failed to revert cache limits');
  } finally {
    loading.value = false;
  }
};

const whitelistBatch = async () => {
  if (selectedProfiles.value.length === 0) return;
  
  loading.value = true;
  try {
    const response = await fetch('/api/cache/whitelist', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile_ids: selectedProfiles.value })
    });
    
    if (response.ok) {
      await fetchProfiles();
      selectedProfiles.value = [];
    } else {
      const error = await response.json();
      alert(`Failed to add to whitelist: ${error.detail}`);
    }
  } catch (error) {
    console.error('Failed to add to whitelist:', error);
    alert('Failed to add to whitelist');
  } finally {
    loading.value = false;
  }
};

const applySingle = async (profileId: string) => {
  loading.value = true;
  try {
    const response = await fetch(`/api/cache/apply`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile_ids: [profileId] })
    });
    
    if (response.ok) {
      await fetchProfiles();
    } else {
      const error = await response.json();
      alert(`Failed to apply: ${error.detail}`);
    }
  } catch (error) {
    console.error('Failed to apply:', error);
  } finally {
    loading.value = false;
  }
};

const revertSingle = async (profileId: string) => {
  loading.value = true;
  try {
    const response = await fetch(`/api/cache/revert`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile_ids: [profileId] })
    });
    
    if (response.ok) {
      await fetchProfiles();
    } else {
      const error = await response.json();
      alert(`Failed to revert: ${error.detail}`);
    }
  } catch (error) {
    console.error('Failed to revert:', error);
  } finally {
    loading.value = false;
  }
};

const whitelistSingle = async (profileId: string) => {
  loading.value = true;
  try {
    const response = await fetch(`/api/cache/whitelist`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile_ids: [profileId] })
    });
    
    if (response.ok) {
      await fetchProfiles();
    } else {
      const error = await response.json();
      alert(`Failed to whitelist: ${error.detail}`);
    }
  } catch (error) {
    console.error('Failed to whitelist:', error);
  } finally {
    loading.value = false;
  }
};

const removeFromWhitelist = async (profileId: string) => {
  loading.value = true;
  try {
    const response = await fetch(`/api/cache/whitelist/${profileId}`, {
      method: 'DELETE'
    });
    
    if (response.ok) {
      await fetchProfiles();
    } else {
      const error = await response.json();
      alert(`Failed to remove from whitelist: ${error.detail}`);
    }
  } catch (error) {
    console.error('Failed to remove from whitelist:', error);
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
