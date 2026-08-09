import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { Persona, AppItem, LogEntry } from '../types'

export const useAppStore = defineStore('app', () => {
  // --- State ---
  const personas = ref<Persona[]>([])
  const allApps = ref<AppItem[]>([])
  const logs = ref<LogEntry[]>([])
  const selectedPersonaId = ref<number | null>(null)
  const isInstallMode = ref(false)

  // --- Actions ---
  const addLog = (message: string) => {
    const now = new Date().toLocaleTimeString()
    logs.value.push({ time: now, message })
  }

  const fetchPersonas = async () => {
    try {
      const res = await fetch('/api/personas')
      if (res.ok) personas.value = await res.json()
    } catch (e) {
      addLog('Error fetching personas')
    }
  }

  const fetchApps = async () => {
    try {
      const res = await fetch('/api/apps/complete')
      if (res.ok) {
        const data = await res.json()
        allApps.value = data
        
        // If no apps are found, it might be a first-run issue
        if (data.length === 0) {
          addLog('Warning: No apps found. Is config.complete.json missing?')
        }
      }
    } catch (e) {
      addLog('Error fetching apps')
    }
  }

  // Add this action to trigger the backend initialization
  const initCompleteConfig = async () => {
    try {
      const res = await fetch('/api/init/complete-config', { method: 'POST' })
      if (res.ok) {
        addLog('config.complete.json created! Refreshing app list...')
        await fetchApps()
      } else {
        const err = await res.json()
        addLog(`Init failed: ${err.detail}`)
      }
    } catch (e) {
      addLog('Network error during initialization')
    }
  }

  const togglePersona = async (persona: Persona) => {
    addLog(`Toggling persona ${persona.name}...`)
    try {
      const res = await fetch(`/api/personas/${persona.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: persona.enabled })
      })
      if (res.ok) {
        addLog(`Persona ${persona.name} updated successfully.`)
        // In Phase 4, we will trigger the merge here
      }
    } catch (e) {
      addLog('Failed to update persona')
      persona.enabled = !persona.enabled // Revert on failure
    }
  }
  // Inside useAppStore...

  const currentTaskId = ref<string | null>(null)
  const taskProgress = ref(0)

  const startUnlock = async (password: string) => {
    const res = await fetch('/api/auth/unlock', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password })
    })
    const data = await res.json()
    if (data.task_id) {
      currentTaskId.value = data.task_id
      pollTaskStatus(data.task_id)
    }
  }

  const pollTaskStatus = (taskId: string) => {
    const interval = setInterval(async () => {
      const res = await fetch(`/api/task/${taskId}/status`)
      const status = await res.json()
      
      taskProgress.value = status.progress || 0
      
      if (status.status === 'completed') {
        clearInterval(interval)
        addLog('Profiles decrypted successfully.')
        fetchPersonas() // Refresh UI
        currentTaskId.value = null
      } else if (status.status === 'failed') {
        clearInterval(interval)
        addLog('Decryption failed.')
      }
    }, 1000)
  }

  return { 
    personas, allApps, logs, selectedPersonaId, isInstallMode,
    addLog, fetchPersonas, fetchApps, togglePersona ,
    currentTaskId, taskProgress, startUnlock,
  }
})