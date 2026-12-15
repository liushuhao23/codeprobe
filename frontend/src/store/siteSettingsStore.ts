import { defineStore } from 'pinia'
import { shallowRef } from 'vue'
import { fetchPublicSiteSettings } from '../api/siteSettingsApi'

/** 站点项目名称默认值（接口未返回或异常时平滑兜底）。 */
export const defaultSiteName = '项问'

export const useSiteSettingsStore = defineStore('siteSettings', () => {
  const siteName = shallowRef(defaultSiteName)
  const isLoaded = shallowRef(false)
  let inFlightRequest: Promise<void> | null = null

  /** 从服务端同步最新网页项目名称；支持去重并发与强制刷新。 */
  async function loadSiteSettings(options?: { force?: boolean }): Promise<void> {
    if (isLoaded.value && !options?.force) return
    if (inFlightRequest) return inFlightRequest

    inFlightRequest = (async () => {
      try {
        const result = await fetchPublicSiteSettings()
        siteName.value = result.siteName
        isLoaded.value = true
      } catch {
        // 读取失败时保留当前或默认名称，不阻塞页面主流程。
      } finally {
        inFlightRequest = null
      }
    })()

    return inFlightRequest
  }

  return { siteName, isLoaded, loadSiteSettings }
})
