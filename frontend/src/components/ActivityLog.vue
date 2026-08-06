<script setup lang="ts">
import { defineProps, nextTick, watch, ref } from 'vue'
import type { LogEntry } from '../types'

const props = defineProps<{ logs: LogEntry[] }>()
const logContainer = ref<HTMLElement | null>(null)

watch(() => props.logs, () => {
  nextTick(() => {
    if (logContainer.value) {
      logContainer.value.scrollTop = logContainer.value.scrollHeight
    }
  })
})
</script>

<template>
  <h6 class="text-white text-uppercase"><i class="bi bi-terminal me-2"></i>Logs</h6>
  <div ref="logContainer" class="bg-black text-success font-monospace small p-2 rounded h-75 overflow-auto">
    <div v-for="(log, i) in logs" :key="i" class="mb-1">
      <span class="text-secondary">[{{ log.time }}]</span> {{ log.message }}
    </div>
  </div>
</template>