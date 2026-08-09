import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { Persona, AppItem, LogEntry } from '../types'

export const useAppStore = defineStore('app', () => {
  // --- State ---
  const personas = ref<Persona[]>([])
  const allApps = ref<AppItem[]>([])
  const logs = ref<LogEntry[]>([])
  
  // 3-Mode State Machine
  const currentMode = ref<'runtime' | 'edit' | 'install'>('runtime')
  const editingPersonaId = ref<number | null>(null)
  const selectedPersonaId = ref<number | null>(null)
  
  // Backup for install mode restoration
  const preInstallPersonaState = ref<Persona[]>([])

  // --- Computed ---
  const selectedPersona = computed(() =>
    personas.value.find(p => p.id === selectedPersonaId.value)
  )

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
        selectedPersonaId.value = newPersona.id // Auto-select new persona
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
        await triggerMerge() // Update config.json to remove its apps
      }
    } catch { addLog('Network error deleting persona') }
  }

  const editingPersona = computed(() =>
    personas.value.find(p => p.id === editingPersonaId.value)
  )

  // Apps sorted for Edit Mode: selected A-Z top, unselected A-Z bottom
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

  // --- Actions ---
  const addLog = (message: string) => {
    const now = new Date().toLocaleTimeString()
    logs.value.push({ time: now, message })
  }

  const fetchPersonas = async () => {
    try {
      const res = await fetch('/api/personas')
      if (res.ok) personas.value = await res.json()
    } catch { addLog('Error fetching personas') }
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

  const toggleInstallMode = async () => {
    if (currentMode.value === 'edit') {
      addLog('Exit edit mode before entering installation mode.')
      return
    }

    if (currentMode.value !== 'install') {
      // ENTER install mode: backup state, enable all
      preInstallPersonaState.value = JSON.parse(JSON.stringify(personas.value))
      personas.value.forEach(p => p.enabled = true)
      currentMode.value = 'install'
      addLog('Entered INSTALLATION MODE. All personas temporarily enabled.')
    } else {
      // EXIT install mode: restore state
      personas.value = JSON.parse(JSON.stringify(preInstallPersonaState.value))
      preInstallPersonaState.value = []
      currentMode.value = 'runtime'
      addLog('Exited installation mode. Previous state restored.')
    }
    await triggerMerge()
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
      // 1. Tell the backend to update the enabled status
      const res = await fetch(`/api/personas/${persona.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: newState })
      })
      
      if (res.ok) {
        // 2. Update local UI
        persona.enabled = newState
        addLog(`Persona '${persona.name}' ${newState ? 'ENABLED' : 'DISABLED'}.`)
        
        // 3. Trigger merge to rebuild config.json
        await triggerMerge()
      } else {
        addLog('Failed to toggle persona on backend.')
      }
    } catch {
      addLog('Network error toggling persona.')
    }
  }

  return {
    // State
    personas, allApps, logs,
    currentMode, editingPersonaId, selectedPersonaId,
    
    // Computed
    selectedPersona, editingPersona, sortedAppsForEdit,
    
    // Actions
    addLog, fetchPersonas, fetchApps, triggerMerge,
    enterEditMode, exitEditMode, toggleInstallMode, togglePersona,
    createPersona, renamePersona, deletePersona
  }
})