<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useAppStore } from './stores/appStore'
import DashboardView from './views/DashboardView.vue'

const store = useAppStore()
const adminPass = ref('')
const loginError = ref('')
const isLoading = ref(false)

onMounted(() => {
  store.checkAuth() // Check LocalStorage on load
})

const handleLogin = async () => {
  isLoading.value = true
  loginError.value = ''
  
  const success = await store.login(adminPass.value)
  if (success) {
    adminPass.value = ''
  } else {
    loginError.value = 'Invalid password'
  }
  isLoading.value = false
}
</script>

<template>
  <div v-if="!store.isLoggedIn" class="container mt-5">
    <div class="row justify-content-center">
      <div class="col-md-4">
        <div class="card shadow">
          <div class="card-body">
            <h4 class="card-title text-center mb-4"><i class="bi bi-shield-lock me-2"></i>Admin Login</h4>
            <form @submit.prevent="handleLogin">
              <input type="password" class="form-control mb-3" v-model="adminPass" placeholder="Enter Admin Password" required>
              <button type="submit" class="btn btn-primary w-100" :disabled="isLoading">
                {{ isLoading ? 'Verifying...' : 'Login' }}
              </button>
            </form>
            <div v-if="loginError" class="alert alert-danger mt-3 py-2">{{ loginError }}</div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <DashboardView v-else />
</template>