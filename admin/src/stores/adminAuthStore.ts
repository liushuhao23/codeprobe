import { defineStore } from 'pinia'
import { ref } from 'vue'
import { adminAuthApi, type PublicAdmin } from '../api/adminApi'

export const useAdminAuthStore = defineStore('adminAuth', () => {
  const currentAdmin = ref<PublicAdmin | null>(null)
  const initialized = ref(false)

  async function loadCurrentAdmin(): Promise<PublicAdmin | null> {
    try {
      currentAdmin.value = await adminAuthApi.me()
    } catch {
      currentAdmin.value = null
    } finally {
      initialized.value = true
    }
    return currentAdmin.value
  }

  async function login(username: string, password: string): Promise<PublicAdmin> {
    const admin = await adminAuthApi.login(username, password)
    currentAdmin.value = admin
    initialized.value = true
    return admin
  }

  async function logout(): Promise<void> {
    await adminAuthApi.logout().catch(() => undefined)
    currentAdmin.value = null
    initialized.value = true
  }

  return { currentAdmin, initialized, loadCurrentAdmin, login, logout }
})
