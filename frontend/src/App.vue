<script setup lang="ts">
import { ref } from 'vue'
import DashboardView from './views/DashboardView.vue'

const isLoggedIn = ref(false)
const adminPass = ref('')
const loginError = ref('')
const isLoading = ref(false)

const handleLogin = async () => {
  isLoading.value = true
  loginError.value = ''
  
  try {
    const response = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: adminPass.value })
    })

    if (response.ok) {
      isLoggedIn.value = true
      // In Phase 3, we will store the JWT token here
    } else {
      const data = await response.json()
      loginError.value = data.detail || 'Invalid password'
    }
  } catch (e) {
    loginError.value = 'Could not connect to server'
  } finally {
    isLoading.value = false
  }
}
</script>

<template>
  <div v-if="!isLoggedIn" class="container mt-5">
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