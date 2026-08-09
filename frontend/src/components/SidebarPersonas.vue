<script setup lang="ts">
import { defineProps, defineEmits } from 'vue'
import type { Persona } from '../types'

const props = defineProps<{
  personas: Persona[]
  selectedId: number | null
  currentMode: 'runtime' | 'edit' | 'install'
}>()

const emit = defineEmits(['select', 'toggle', 'edit'])

const canEdit = (p: Persona) => !p.enabled && props.currentMode === 'runtime'
const canToggle = (p: Persona) => props.currentMode === 'runtime'
</script>

<template>
  <div class="p-3 flex-grow-1 overflow-auto">
    <h6 class="text-uppercase text-muted mb-3">Personas</h6>
    <div
      v-for="p in personas"
      :key="p.id"
      class="list-group-item list-group-item-action d-flex justify-content-between align-items-center mb-2 rounded border-0"
      :class="{
        'active bg-primary text-white': selectedId === p.id,
        'opacity-50': !p.enabled && currentMode === 'runtime'
      }"
      @click="emit('select', p.id)"
    >
      <div class="d-flex align-items-center w-100">
        <!-- Toggle switch only in Runtime mode -->
        <input
          v-if="canToggle(p)"
          class="form-check-input me-2"
          type="checkbox"
          :checked="p.enabled"
          @click.stop
          @change="emit('toggle', p)"
        />
        <span class="fw-bold">{{ p.name }}</span>
      </div>

      <!-- Pen icon only for disabled personas in Runtime mode -->
      <button
        v-if="canEdit(p)"
        class="btn btn-sm btn-link text-muted p-0 ms-2"
        title="Edit persona assignments"
        @click.stop="emit('edit', p.id)"
      >
        <i class="bi bi-pencil-square"></i>
      </button>
      
      <i v-else-if="currentMode === 'runtime'" class="bi bi-chevron-right text-muted"></i>
    </div>
  </div>
</template>