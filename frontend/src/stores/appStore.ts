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
      if (res.ok) allApps.value = await res.json()
    } catch (e) {
      addLog('Error fetching apps')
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

  return { 
    personas, allApps, logs, selectedPersonaId, isInstallMode, 
    addLog, fetchPersonas, fetchApps, togglePersona 
  }
})