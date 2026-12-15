<script setup lang="ts">
import { ElAlert, ElButton, ElForm, ElFormItem, ElInput } from 'element-plus'
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { AdminApiError } from '../api/adminApi'
import { useAdminAuthStore } from '../stores/adminAuthStore'

const router = useRouter()
const auth = useAdminAuthStore()

const username = ref('')
const password = ref('')
const isSubmitting = ref(false)
const errorMessage = ref('')

async function handleSubmit() {
  if (!username.value.trim() || password.value.length < 8) {
    errorMessage.value = '请输入管理员用户名和至少 8 位密码。'
    return
  }
  isSubmitting.value = true
  errorMessage.value = ''
  try {
    await auth.login(username.value.trim(), password.value)
    await router.replace({ name: 'userManagement' })
  } catch (error) {
    errorMessage.value = error instanceof AdminApiError ? error.message : '登录失败，请检查账号或后端连接。'
  } finally {
    isSubmitting.value = false
  }
}
</script>

<template>
  <div class="loginPage">
    <div class="loginCard">
      <div class="loginHead">
        <span class="loginBadge">CP</span>
        <h1>CodeProbe 运营后台</h1>
        <p>独立管理员身份入口，普通用户账号无权访问</p>
      </div>

      <ElAlert v-if="errorMessage" :title="errorMessage" type="error" :closable="false" show-icon class="loginAlert" />

      <ElForm label-position="top" @submit.prevent="handleSubmit">
        <ElFormItem label="管理员用户名">
          <ElInput v-model="username" placeholder="请输入管理员用户名" autocomplete="username" />
        </ElFormItem>
        <ElFormItem label="密码">
          <ElInput
            v-model="password"
            type="password"
            show-password
            placeholder="请输入管理员密码"
            autocomplete="current-password"
          />
        </ElFormItem>
        <ElButton type="primary" native-type="submit" :loading="isSubmitting" class="loginSubmit">
          {{ isSubmitting ? '登录中…' : '登录运营后台' }}
        </ElButton>
      </ElForm>
    </div>
  </div>
</template>

<style scoped>
.loginPage {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: linear-gradient(135deg, #f1f5f9 0%, #e2e8f0 100%);
}
.loginCard {
  width: min(400px, 100%);
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 16px;
  padding: 28px;
  box-shadow: 0 12px 32px -12px rgba(15, 23, 42, 0.16);
}
.loginHead { text-align: center; margin-bottom: 22px; }
.loginBadge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  border-radius: 12px;
  background: #2563eb;
  color: #ffffff;
  font-weight: 700;
  font-size: 16px;
  margin-bottom: 12px;
}
.loginHead h1 { margin: 0; font-size: 20px; color: #0f172a; }
.loginHead p { margin: 6px 0 0; font-size: 13px; color: #64748b; }
.loginAlert { margin-bottom: 16px; }
.loginSubmit { width: 100%; height: 40px; margin-top: 6px; }
</style>
