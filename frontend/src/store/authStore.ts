import { defineStore } from 'pinia'
import { shallowRef } from 'vue'
import { fetchCurrentUser, logout, type PublicUser } from '../api/authApi'

export const useAuthStore = defineStore('auth', () => {
  const user = shallowRef<PublicUser | null>(null)
  const isLoading = shallowRef(true)
  const isSigningOut = shallowRef(false)
  const loadError = shallowRef('')
  const logoutError = shallowRef('')

  /** 保存登录接口返回的公开用户信息，不保存凭证。 */
  function setCurrentUser(currentUser: PublicUser) {
    user.value = currentUser
  }

  /** 以服务端会话为准恢复用户，区分未登录和服务故障。 */
  async function restoreUser() {
    isLoading.value = true
    loadError.value = ''
    try {
      user.value = await fetchCurrentUser()
    } catch {
      loadError.value = '无法确认登录状态，请重试。'
    } finally {
      isLoading.value = false
    }
  }

  /** 仅在服务端撤销会话成功后清空用户，并返回退出结果。 */
  async function signOut() {
    if (isSigningOut.value) return false
    isSigningOut.value = true
    logoutError.value = ''
    try {
      await logout()
      user.value = null
      return true
    } catch (error) {
      logoutError.value = error instanceof Error ? error.message : '暂时无法退出，请重试。'
      return false
    } finally {
      isSigningOut.value = false
    }
  }

  return { user, isLoading, isSigningOut, loadError, logoutError, setCurrentUser, restoreUser, signOut }
})
