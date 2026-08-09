<script setup lang="ts">
import { nextTick, watch, ref } from 'vue' // Restore these imports!
import type { LogEntry } from '../types'

const props = defineProps<{ logs: LogEntry[] }>()
const logContainer = ref<HTMLElement | null>(null)

watch(() => props.logs, () => {
  nextTick(() => {
    if (logContainer.value) {
      logContainer.value.scrollTop = logContainer.value.scrollHeight
    }
  })
}, { deep: true })
</script>

<template>
  <div class="h-100 d-flex flex-column p-2">
    <h6 class="text-white text-uppercase mb-2" style="font-size: 0.8rem;">
      <i class="bi bi-terminal me-2"></i>Logs
    </h6>
    <!-- Scrollable area fills the fixed 200px height minus header -->
    <div 
      ref="logContainer" 
      class="flex-grow-1 overflow-auto bg-black text-success font-monospace p-2 rounded" 
      style="font-size: 0.8rem; min-height: 0;"
    >
      <div v-for="(log, i) in logs" :key="i" class="mb-1">
        <span class="text-secondary">[{{ log.time }}]</span> {{ log.message }}
      </div>
    </div>
  </div>
</template>