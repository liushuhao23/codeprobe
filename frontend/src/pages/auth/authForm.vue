<script setup lang="ts">
import { ElAlert, ElButton, ElForm, ElFormItem, ElInput } from 'element-plus'
import { computed, shallowRef } from 'vue'
import { submitCredentials, type PublicUser } from '../../api/authApi'

const props = defineProps<{ mode: 'login' | 'register'; initialUsername: string }>()
const emit = defineEmits<{ signedIn: [user: PublicUser]; registered: [username: string]; toggleMode: [] }>()
const username = shallowRef(props.initialUsername)
const password = shallowRef('')
const confirmPassword = shallowRef('')
const isPasswordVisible = shallowRef(false)
const isSubmitting = shallowRef(false)
const errorMessage = shallowRef('')
const isRegistering = computed(() => props.mode === 'register')

/** 校验表单，提交单次请求，将成功结果交给页面更新登录状态。 */
async function submitForm() {
  if (isSubmitting.value) return
  errorMessage.value = ''
  const value = username.value.trim()
  if (!/^[A-Za-z0-9_]{3,32}$/.test(value)) {
    errorMessage.value = '用户名须为 3～32 位英文字母、数字或下划线。'
    return
  }
  const length = Array.from(password.value).length
  if (length < (isRegistering.value ? 8 : 1) || length > 128) {
    errorMessage.value = isRegistering.value ? '密码须为 8～128 个字符。' : '请输入有效的密码。'
    return
  }
  if (isRegistering.value && password.value !== confirmPassword.value) {
    errorMessage.value = '两次输入的密码不一致。'
    return
  }
  isSubmitting.value = true
  try {
    const user = await submitCredentials(props.mode, { username: value, password: password.value })
    password.value = ''
    if (isRegistering.value) emit('registered', user.username)
    else emit('signedIn', user)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '认证服务暂时不可用，请稍后重试。'
  } finally {
    isSubmitting.value = false
  }
}
</script>

<template>
  <ElForm class="authForm" label-position="top" :disabled="isSubmitting" @submit.prevent="submitForm">
    <ElFormItem for="authUsername">
      <template #label>用户名 <span class="requiredMark" aria-hidden="true">*</span></template>
      <ElInput
        id="authUsername"
        v-model="username"
        name="username"
        autocomplete="username"
        placeholder="请输入你的用户名"
        aria-required="true"
      >
        <template #prefix>
          <svg class="formIcon" viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="12" cy="8" r="3.5" />
            <path d="M5 21v-3a7 7 0 0 1 14 0v3" />
          </svg>
        </template>
      </ElInput>
    </ElFormItem>
    <ElFormItem for="authPassword">
      <template #label>密码 <span class="requiredMark" aria-hidden="true">*</span></template>
      <ElInput
        id="authPassword"
        v-model="password"
        name="password"
        :type="isPasswordVisible ? 'text' : 'password'"
        :autocomplete="isRegistering ? 'new-password' : 'current-password'"
        placeholder="请输入你的密码"
        aria-required="true"
      >
        <template #prefix>
          <svg class="formIcon" viewBox="0 0 24 24" aria-hidden="true">
            <rect x="5" y="10" width="14" height="11" rx="2" />
            <path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3" />
          </svg>
        </template>
        <template #suffix>
          <ElButton
            text
            class="visibilityButton"
            :aria-label="isPasswordVisible ? '隐藏密码' : '显示密码'"
            :aria-pressed="isPasswordVisible"
            aria-controls="authPassword"
            @click="isPasswordVisible = !isPasswordVisible"
          >
            <svg class="formIcon" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z" />
              <circle cx="12" cy="12" r="3" />
              <path v-if="isPasswordVisible" d="M3 3l18 18" />
            </svg>
          </ElButton>
        </template>
      </ElInput>
    </ElFormItem>
    <ElFormItem v-if="isRegistering" for="authConfirmPassword">
      <template #label>确认密码 <span class="requiredMark" aria-hidden="true">*</span></template>
      <ElInput
        id="authConfirmPassword"
        v-model="confirmPassword"
        type="password"
        autocomplete="new-password"
        placeholder="请再次输入密码"
        aria-required="true"
      />
    </ElFormItem>

    <p class="formHint">
      <svg class="formIcon" viewBox="0 0 24 24" aria-hidden="true">
        <path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6Z" />
        <path d="m8 12 3 3 5-6" />
      </svg>
      {{ isRegistering ? '请设置至少 8 个字符的密码' : '请使用你的用户名和密码登录' }}
    </p>
    <ElAlert v-if="errorMessage" :title="errorMessage" type="error" :closable="false" show-icon />
    <ElButton class="primaryAction" type="primary" native-type="submit" :loading="isSubmitting">
      {{ isRegistering ? '注册' : '登录' }}
      <svg class="formIcon" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M4 12h15m-6-6 6 6-6 6" />
      </svg>
    </ElButton>

    <p class="formSeparator">{{ isRegistering ? '已有账号？' : '还没有账号？' }}</p>
    <ElButton class="secondaryAction" @click="emit('toggleMode')">
      {{ isRegistering ? '返回登录' : '注册新账号' }}
    </ElButton>
  </ElForm>
</template>

<style scoped>
.authForm :deep(.el-form-item) {
  margin-bottom: 24px;
}

.authForm :deep(.el-form-item__label) {
  margin-bottom: 8px;
  color: var(--siteText);
}

.requiredMark {
  color: var(--siteMuted);
  font-size: 12px;
}

.authForm :deep(.el-input) {
  --el-input-bg-color: var(--siteSurface);
  --el-input-text-color: var(--siteText);
  --el-input-border-color: var(--siteControlBorder);
  --el-input-hover-border-color: var(--siteAccent);
  --el-input-focus-border-color: var(--siteAccent);
  --el-input-placeholder-color: var(--siteMuted);
  --el-input-border-radius: var(--siteRadius);
  --el-disabled-bg-color: var(--siteDisabled);
  --el-disabled-border-color: var(--siteLine);
  --el-disabled-text-color: var(--siteMuted);
  --el-input-height: 56px;
  font-size: 16px;
}

.authForm :deep(.el-input__wrapper) {
  padding: 0 16px;
}

.authForm :deep(.el-input__prefix) { color: var(--siteMuted); }
.authForm :deep(.el-input__prefix-inner > svg) { margin-right: 12px; }
.authForm :deep(.el-input__inner::placeholder) { font-size: 14px; }

.formIcon {
  width: 20px;
  height: 20px;
  flex: none;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.5;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.visibilityButton.el-button.is-text {
  --el-button-text-color: var(--siteMuted);
  --el-fill-color-light: var(--siteSoftHover);
  width: 44px;
  height: 44px;
  margin-right: -10px;
  padding: 0;
}

.formHint, .formSeparator {
  display: flex;
  align-items: center;
  color: var(--siteMuted);
}

.formHint {
  gap: 8px;
  margin: -4px 0 24px;
  font-size: 12px;
}

.formHint .formIcon { width: 16px; height: 16px; }

.el-alert { margin-bottom: 16px; }

.primaryAction, .secondaryAction {
  width: 100%;
  border-radius: 999px;
}

.primaryAction {
  --el-button-bg-color: var(--siteAccent);
  --el-button-border-color: var(--siteAccent);
  --el-button-text-color: #fff;
  --el-button-hover-bg-color: var(--siteAccentHover);
  --el-button-hover-border-color: var(--siteAccentHover);
  --el-button-hover-text-color: #fff;
  --el-button-active-bg-color: var(--siteAccentHover);
  --el-button-active-border-color: var(--siteAccentHover);
  --el-button-disabled-bg-color: var(--siteDisabled);
  --el-button-disabled-border-color: var(--siteDisabled);
  --el-button-disabled-text-color: var(--siteMuted);
  height: 56px;
  padding-inline: 20px;
  box-shadow: var(--siteShadow);
  font-weight: 600;
}

.primaryAction :deep(span) {
  flex: 1;
  display: flex;
  justify-content: center
}

.formSeparator {
  gap: 16px;
  margin: 28px 0 20px;
  font-size: 13px;
}

.formSeparator::before, .formSeparator::after {
  content: '';
  flex: 1;
  height: 1px;
  background: var(--siteLine);
}

.secondaryAction {
  --el-button-bg-color: transparent;
  --el-button-border-color: var(--siteControlBorder);
  --el-button-text-color: var(--siteText);
  --el-button-hover-bg-color: var(--siteSoftHover);
  --el-button-hover-border-color: var(--siteAccent);
  --el-button-hover-text-color: var(--siteText);
  --el-button-active-bg-color: var(--siteSoftHover);
  --el-button-active-border-color: var(--siteAccent);
  height: 52px;
}

.primaryAction, .secondaryAction {
  transition: background .2s, border-color .2s, transform .2s ease-out;
}

@media (hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference) {
  .primaryAction:hover:not(:disabled), .secondaryAction:hover:not(:disabled) {
    transform: translateY(-2px);
  }
}

@media (prefers-reduced-motion: reduce) {
  .authForm :deep(.el-button), .authForm :deep(.el-input__wrapper) { transition: none; }
}
</style>
