<script setup lang="ts">
import { defineProps, defineEmits } from 'vue'
import type { Persona } from '../types'

const props = defineProps<{ personas: Persona[], selectedId: number | null }>()
const emit = defineEmits(['select', 'log'])

const selectPersona = (id: number) => emit('select', id)
const toggleStatus = (p: Persona) => emit('log', `Toggled ${p.name} to ${p.enabled ? 'ON' : 'OFF'}`)
</script>

<template>
  <div class="p-3">
    <h6 class="text-uppercase text-muted">Personas</h6>
    <div v-for="p in personas" :key="p.id" 
         class="list-group-item list-group-item-action d-flex justify-content-between align-items-center mb-2 rounded"
         :class="{ 'active': selectedId === p.id }"
         @click="selectPersona(p.id)">
      <div>
        <input class="form-check-input me-2" type="checkbox" v-model="p.enabled" @click.stop @change="toggleStatus(p)">
        {{ p.name }}
      </div>
      <i class="bi bi-chevron-right"></i>
    </div>
  </div>
</template>