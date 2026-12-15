import { createPinia } from 'pinia'
import { createApp } from 'vue'
import 'element-plus/dist/index.css'
import './styles/adminTheme.css'
import App from './app.vue'
import { router } from './router'

createApp(App).use(createPinia()).use(router).mount('#app')
