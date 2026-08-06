import { createApp } from 'vue'
import './style.css' // Keep Vite's default base styles if you want, or remove if not needed
import App from './App.vue'

// Import Bootstrap 5 CSS and JS
import 'bootstrap/dist/css/bootstrap.min.css'
import 'bootstrap/dist/js/bootstrap.bundle.min.js'
import 'bootstrap-icons/font/bootstrap-icons.css'

const app = createApp(App)
app.mount('#app')