<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { onMounted, onUnmounted, watch } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import { useSiteSettingsStore } from './store/siteSettingsStore'

const route = useRoute()
const router = useRouter()
const siteSettingsStore = useSiteSettingsStore()
const { siteName } = storeToRefs(siteSettingsStore)

/** 判断当前路由是否属于不请求业务配置接口的 M0 验证页。 */
function isM0Route(): boolean {
  return route.name === 'm0' || route.path === '/m0'
}

/** 同步浏览器标签页标题，与后台配置的网页项目名称保持一致。 */
function syncDocumentTitle() {
  document.title = isM0Route() ? 'CodeProbe' : siteName.value
}

/** 从其他标签页（如运营后台）切回前台时静默刷新项目名称。 */
function handleVisibilityChange() {
  if (document.visibilityState === 'visible' && !isM0Route()) {
    void siteSettingsStore.loadSiteSettings({ force: true })
  }
}

watch([siteName, () => route.name, () => route.path], () => {
  syncDocumentTitle()
}, { immediate: true })

watch(() => route.fullPath, () => {
  if (!isM0Route()) {
    void siteSettingsStore.loadSiteSettings()
  }
})

onMounted(async () => {
  document.addEventListener('visibilitychange', handleVisibilityChange)
  await router.isReady()
  syncDocumentTitle()
  if (!isM0Route()) {
    await siteSettingsStore.loadSiteSettings()
  }
})

onUnmounted(() => {
  document.removeEventListener('visibilitychange', handleVisibilityChange)
})
</script>

<template>
  <RouterView />
</template>
