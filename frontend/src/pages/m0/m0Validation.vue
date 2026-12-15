<script setup lang="ts">
import { ElAlert, ElButton } from 'element-plus'
import { onMounted, ref } from 'vue'
import SiteFooter from '../../components/siteFooter.vue'

const isLoading = ref(false)
const isReady = ref(false)

async function checkBackend() {
  isLoading.value = true
  try {
    const response = await fetch('/api/m0/health', { signal: AbortSignal.timeout(5000) })
    isReady.value = response.ok && (await response.json()).ready === true
  } catch {
    isReady.value = false
  } finally {
    isLoading.value = false
  }
}

onMounted(checkBackend)
</script>

<template>
  <div class="m0Page">
    <main class="m0Main">
      <h1>CodeProbe M0 验证</h1>
      <ElAlert
        :title="isLoading ? '正在检查后端' : isReady ? '后端连接正常' : '暂时无法连接后端'"
        :type="isLoading ? 'info' : isReady ? 'success' : 'warning'"
        :closable="false"
        show-icon
      />
      <ElButton :loading="isLoading" @click="checkBackend">重新检查</ElButton>
    </main>
    <SiteFooter />
  </div>
</template>

<style scoped>
.m0Page {
  min-height: 100svh;
  display: flex;
  flex-direction: column;
}

.m0Main {
  box-sizing: border-box;
  width: 100%;
  max-width: 40rem;
  margin: 4rem auto;
  padding: 0 1rem;
}

.el-button {
  margin-top: 1rem;
}
</style>
