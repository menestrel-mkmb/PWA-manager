<script setup lang="ts">
import { defineProps, defineEmits } from 'vue'
import type { Persona, AppItem } from '../types'

const props = defineProps<{ persona: Persona, allApps: AppItem[] }>()
const emit = defineEmits(['log'])

const saveChanges = () => emit('log', `Saving changes for ${props.persona.name}...`)
</script>

<template>
  <div class="card h-100">
    <div class="card-header d-flex justify-content-between align-items-center">
      <h5 class="mb-0">{{ persona.name }} Apps</h5>
      <button class="btn btn-sm btn-primary" @click="saveChanges">Save & Merge</button>
    </div>
    <div class="card-body">
      <div v-for="app in allApps" :key="app.id" class="form-check mb-2">
        <input class="form-check-input" type="checkbox" :id="app.id" :value="app.id" v-model="persona.app_ids">
        <label class="form-check-label" :for="app.id">
          {{ app.name }} <small class="text-muted">({{ app.url }})</small>
        </label>
      </div>
    </div>
  </div>
</template>