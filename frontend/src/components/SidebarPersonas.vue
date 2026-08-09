<script setup lang="ts">
import { ref } from 'vue' // Add ref import
import type { Persona } from '../types'

const props = defineProps<{
  personas: Persona[]
  selectedId: number | null
  currentMode: 'runtime' | 'edit' | 'install'
}>()

const emit = defineEmits(['select', 'toggle', 'edit', 'create', 'rename', 'delete'])

const newPersonaName = ref('')
const editingNameId = ref<number | null>(null)
const tempName = ref('')

const canEdit = (p: Persona) => !p.enabled && props.currentMode === 'runtime'
const canToggle = (_p: Persona) => props.currentMode === 'runtime'
const canModify = () => props.currentMode === 'runtime' // Only allow CRUD in runtime mode

const startRename = (p: Persona) => {
  editingNameId.value = p.id
  tempName.value = p.name
}

const saveRename = (p: Persona) => {
  if (tempName.value.trim() && tempName.value !== p.name) {
    emit('rename', p.id, tempName.value.trim())
  }
  editingNameId.value = null
}
</script>

<template>
  <div class="p-3 flex-grow-1 overflow-auto d-flex flex-column">
    <h6 class="text-uppercase text-muted mb-3">Personas</h6>
    
    <!-- Create New Persona (Only in Runtime Mode) -->
    <div v-if="canModify()" class="input-group input-group-sm mb-3">
      <input 
        type="text" 
        class="form-control" 
        placeholder="New Persona..." 
        v-model="newPersonaName"
        @keyup.enter="emit('create', newPersonaName); newPersonaName = ''"
      >
      <button 
        class="btn btn-outline-primary" 
        @click="emit('create', newPersonaName); newPersonaName = ''"
        :disabled="!newPersonaName.trim()"
      >
        <i class="bi bi-plus-lg"></i>
      </button>
    </div>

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
        
        <!-- Inline Rename Input -->
        <input
          v-if="editingNameId === p.id"
          class="form-control form-control-sm"
          v-model="tempName"
          @click.stop
          @keyup.enter="saveRename(p)"
          @blur="saveRename(p)"
          autofocus
        />
        <span v-else class="fw-bold">{{ p.name }}</span>
      </div>

      <!-- Actions -->
      <div class="d-flex align-items-center" v-if="canModify()">
        <!-- Rename Button -->
        <button
          v-if="editingNameId !== p.id"
          class="btn btn-sm btn-link text-muted p-0 ms-1"
          title="Rename"
          @click.stop="startRename(p)"
        >
          <i class="bi bi-input-cursor-text"></i>
        </button>

        <!-- Edit Assignments Button (Pen) -->
        <button
          v-if="canEdit(p) && editingNameId !== p.id"
          class="btn btn-sm btn-link text-muted p-0 ms-1"
          title="Edit app assignments"
          @click.stop="emit('edit', p.id)"
        >
          <i class="bi bi-pencil-square"></i>
        </button>

        <!-- Delete Button -->
        <button
          v-if="editingNameId !== p.id"
          class="btn btn-sm btn-link text-danger p-0 ms-1"
          title="Delete"
          @click.stop="emit('delete', p.id)"
        >
          <i class="bi bi-trash"></i>
        </button>
      </div>
      
      <i v-else-if="currentMode === 'runtime'" class="bi bi-chevron-right text-muted"></i>
    </div>
  </div>
</template>