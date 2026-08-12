import { defineStore } from 'pinia'
import { ref, computed, watch } from 'vue' // Add watch
import type { Persona, AppItem, AppItemExtended, LogEntry } from '../types'

// Storage Keys
const STORAGE_KEY_PERSONAS = 'pwa_manager_personas'
const STORAGE_KEY_AUTH = 'pwa_manager_auth'

export const useAppStore = defineStore('app', () => {
  // --- State ---
  const personas = ref<Persona[]>([])
  const allApps = ref<AppItem[]>([])
  const logs = ref<LogEntry[]>([])
  
  // Auth State
  const isLoggedIn = ref(false)

  // 3-Mode State Machine
  const currentMode = ref<'runtime' | 'edit' | 'install'>('runtime')
  const editingPersonaId = ref<number | null>(null)
  const selectedPersonaId = ref<number | null>(null)
  const preInstallPersonaState = ref<Persona[]>([])

  // --- Computed ---
  const sortedPersonas = computed(() => {
    return [...personas.value].sort((a, b) => a.name.localeCompare(b.name))
  })

  const selectedPersona = computed(() =>
    personas.value.find(p => p.id === selectedPersonaId.value)
  )

  const editingPersona = computed(() =>
    personas.value.find(p => p.id === editingPersonaId.value)
  )

  const sortedAppsForEdit = computed(() => {
    if (!editingPersona.value) return []
    const selectedIds = new Set(editingPersona.value.app_ids)
    
    const selected = allApps.value
      .filter(a => selectedIds.has(a.id))
      .sort((a, b) => (a.name || '').localeCompare(b.name || ''))
    
    const unselected = allApps.value
      .filter(a => !selectedIds.has(a.id))
      .sort((a, b) => (a.name || '').localeCompare(b.name || ''))
    
    return [...selected, ...unselected]
  })

  const runtimeAppList = computed((): AppItemExtended[] => {
    if (selectedPersona.value) {
      const selectedIds = new Set(selectedPersona.value.app_ids)
      return allApps.value
        .filter(a => selectedIds.has(a.id))
        .sort((a, b) => (a.name || '').localeCompare(b.name || ''))
    } else {
      const enabledPersonas = personas.value.filter(p => p.enabled)
      const enabledPersonaIds = new Set(enabledPersonas.map(p => p.id))
      
      // Count how many enabled personas each app appears in
      const appCounts = new Map<number, number>()
      enabledPersonas.forEach(p => {
        p.app_ids.forEach(id => {
          const numId = Number(id)
          appCounts.set(numId, (appCounts.get(numId) || 0) + 1)
        })
      })
      
      return allApps.value
        .filter(a => {
          const numId = Number(a.id)
          // Include app if it's in any enabled persona
          return appCounts.has(numId)
        })
        .map(a => ({
          ...a,
          isUnique: (appCounts.get(Number(a.id)) || 0) === 1,
          appearsInCount: appCounts.get(Number(a.id)) || 0
        }))
        .sort((a, b) => (a.name || '').localeCompare(b.name || ''))
    }
  })

  // --- Actions ---
  const addLog = (message: string) => {
    const now = new Date().toLocaleTimeString()
    logs.value.push({ time: now, message })
  }

  // --- Persistence Logic ---
  const savePersonasToStorage = () => {
    localStorage.setItem(STORAGE_KEY_PERSONAS, JSON.stringify(personas.value))
  }

  const loadPersonasFromStorage = (): Persona[] | null => {
    const stored = localStorage.getItem(STORAGE_KEY_PERSONAS)
    return stored ? JSON.parse(stored) : null
  }

  // Watch for changes and auto-save
  watch(personas, () => {
    savePersonasToStorage()
  }, { deep: true })

  // Reconcile saved personas with live backend apps
  const reconcilePersonas = (savedPersonas: Persona[], liveApps: AppItem[]) => {
    const liveAppIds = new Set(liveApps.map(a => a.id))
    let hasChanges = false

    const reconciled = savedPersonas.map(p => {
      // Filter out app_ids that no longer exist in the complete config
      const validAppIds = p.app_ids.filter(id => {
        if (liveAppIds.has(id)) return true
        addLog(`⚠️ Pruned orphaned app '${id}' from persona '${p.name}' (no longer installed).`)
        hasChanges = true
        return false
      })
      return { ...p, app_ids: validAppIds }
    })

    if (hasChanges) {
      addLog('Persona configuration updated to match current installations.')
    }
    return reconciled
  }

  const fetchPersonas = async () => {
    try {
      // 1. Always fetch the live app list first to know what's valid
      await fetchApps()

      // 2. Try to load from LocalStorage
      const saved = loadPersonasFromStorage()
      
      if (saved && saved.length > 0) {
        // Reconcile and load
        personas.value = reconcilePersonas(saved, allApps.value)
        addLog('Loaded personas from local storage.')
      } else {
        // Fallback: Fetch from backend (which currently returns hardcoded Work/Personal)
        const res = await fetch('/api/personas')
        if (res.ok) {
          personas.value = await res.json()
          addLog('Initialized default personas from backend.')
        }
      }
    } catch { 
      addLog('Error fetching personas') 
    }
  }

  const fetchApps = async () => {
    try {
      const res = await fetch('/api/apps/complete')
      if (res.ok) allApps.value = await res.json()
    } catch { addLog('Error fetching apps') }
  }

  const triggerMerge = async () => {
    try {
      const res = await fetch('/api/merge', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ is_install_mode: currentMode.value === 'install' })
      })
      if (res.ok) {
        const data = await res.json()
        addLog(data.message)
      }
    } catch { addLog('Merge failed') }
  }

  // --- Auth Logic ---
  const login = async (password: string) => {
    try {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password })
      })
      if (res.ok) {
        isLoggedIn.value = true
        localStorage.setItem(STORAGE_KEY_AUTH, 'true')
        return true
      }
      return false
    } catch {
      return false
    }
  }

  const logout = () => {
    isLoggedIn.value = false
    localStorage.removeItem(STORAGE_KEY_AUTH)
  }

  const checkAuth = () => {
    if (localStorage.getItem(STORAGE_KEY_AUTH) === 'true') {
      isLoggedIn.value = true
    }
  }

  // --- Mode Transitions ---
  const enterEditMode = (personaId: number) => {
    const persona = personas.value.find(p => p.id === personaId)
    if (!persona || persona.enabled) {
      addLog(`Cannot edit enabled persona '${persona?.name}'. Disable it first.`)
      return
    }
    currentMode.value = 'edit'
    editingPersonaId.value = personaId
    selectedPersonaId.value = personaId
    addLog(`Editing persona '${persona.name}'...`)
  }

  const exitEditMode = async () => {
    currentMode.value = 'runtime'
    editingPersonaId.value = null
    addLog('Exited edit mode. Returning to runtime view.')
    await triggerMerge()
  }

  const savePersonaApps = async (personaId: number, appIds: string[]) => {
    try {
      const res = await fetch(`/api/personas/${personaId}/apps`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ app_ids: appIds })
      })
      
      if (res.ok) {
        addLog(`Saved ${appIds.length} apps to persona.`)
        
        // Update local state immediately to reflect changes without full reload
        const personaIndex = personas.value.findIndex(p => p.id === personaId)
        if (personaIndex !== -1) {
          personas.value[personaIndex] = {
            ...personas.value[personaIndex],
            app_ids: appIds
          }
        }
        
        // Trigger merge to apply changes
        await triggerMerge()
        
        return true
      } else {
        const err = await res.json()
        addLog(`Failed to save apps: ${err.detail}`)
        return false
      }
    } catch (e) {
      addLog('Network error saving persona apps')
      return false
    }
  }

  const toggleInstallMode = async () => {
    if (currentMode.value === 'edit') {
      addLog('Exit edit mode before entering installation mode.')
      return
    }

    if (currentMode.value !== 'install') {
      // Enter install mode via backend API
      try {
        const res = await fetch('/api/install-mode/enter', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' }
        })
        
        if (res.ok) {
          const data = await res.json()
          addLog(data.message || 'Entered INSTALLATION MODE.')
          currentMode.value = 'install'
          // Fetch updated personas to reflect enabled state
          await fetchPersonas()
        } else {
          const err = await res.json()
          addLog(`Failed to enter install mode: ${err.detail}`)
        }
      } catch (e) {
        addLog('Network error entering install mode')
      }
    } else {
      // Exit install mode via backend API
      try {
        const res = await fetch('/api/install-mode/exit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' }
        })
        
        if (res.ok) {
          const data = await res.json()
          addLog(data.message || 'Exited installation mode.')
          currentMode.value = 'runtime'
          // Fetch updated personas to reflect restored state
          await fetchPersonas()
        } else {
          const err = await res.json()
          addLog(`Failed to exit install mode: ${err.detail}`)
        }
      } catch (e) {
        addLog('Network error exiting install mode')
      }
    }
  }

  const togglePersona = async (persona: Persona) => {
    if (currentMode.value === 'install') {
      addLog('Cannot toggle personas during installation mode.')
      return
    }
    if (currentMode.value === 'edit') {
      addLog('Exit edit mode before toggling personas.')
      return
    }

    const newState = !persona.enabled
    try {
      const res = await fetch(`/api/personas/${persona.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: newState })
      })
      
      if (res.ok) {
        persona.enabled = newState
        addLog(`Persona '${persona.name}' ${newState ? 'ENABLED' : 'DISABLED'}.`)
        await triggerMerge()
      } else {
        addLog('Failed to toggle persona on backend.')
      }
    } catch {
      addLog('Network error toggling persona.')
    }
  }

  // --- CRUD Actions (Already implemented, just ensuring they are here) ---
  const createPersona = async (name: string) => {
    try {
      const res = await fetch('/api/personas', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name })
      })
      if (res.ok) {
        const newPersona = await res.json()
        personas.value.push(newPersona)
        addLog(`Created persona '${name}'.`)
        selectedPersonaId.value = newPersona.id
      } else {
        const err = await res.json()
        addLog(`Failed to create persona: ${err.detail}`)
      }
    } catch { addLog('Network error creating persona') }
  }

  const renamePersona = async (id: number, newName: string) => {
    try {
      const res = await fetch(`/api/personas/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: newName })
      })
      if (res.ok) {
        const p = personas.value.find(x => x.id === id)
        if (p) p.name = newName
        addLog(`Renamed persona to '${newName}'.`)
      }
    } catch { addLog('Network error renaming persona') }
  }

  const deletePersona = async (id: number) => {
    const p = personas.value.find(x => x.id === id)
    if (!confirm(`Delete persona '${p?.name}'? This cannot be undone.`)) return

    try {
      const res = await fetch(`/api/personas/${id}`, { method: 'DELETE' })
      if (res.ok) {
        personas.value = personas.value.filter(x => x.id !== id)
        if (selectedPersonaId.value === id) selectedPersonaId.value = null
        addLog(`Deleted persona '${p?.name}'.`)
        await triggerMerge()
      }
    } catch { addLog('Network error deleting persona') }
  }

  return {
    // State
    personas, allApps, logs, isLoggedIn,
    currentMode, editingPersonaId, selectedPersonaId,
    
    // Computed
    selectedPersona, editingPersona, sortedAppsForEdit, sortedPersonas, runtimeAppList,
    
    // Actions
    addLog, fetchPersonas, fetchApps, triggerMerge,
    login, logout, checkAuth,
    enterEditMode, exitEditMode, toggleInstallMode, togglePersona,
    createPersona, renamePersona, deletePersona, savePersonaApps
  }
})