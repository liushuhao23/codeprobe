<script setup lang="ts">
import { ElAlert, ElButton, ElForm, ElFormItem, ElInput, ElMessage, ElTag } from 'element-plus'
import { computed, onMounted, shallowRef } from 'vue'
import { AdminApiError, adminSiteApi, type AdminSiteSettingsView } from '../api/adminApi'

const currentSettings = shallowRef<AdminSiteSettingsView | null>(null)
const draftSiteName = shallowRef('')
const changeReason = shallowRef('')
const isLoading = shallowRef(false)
const isSaving = shallowRef(false)
const loadError = shallowRef('')
const saveError = shallowRef('')

const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
})

const trimmedSiteName = computed(() => draftSiteName.value.trim())
const trimmedReason = computed(() => changeReason.value.trim())
const previewName = computed(() => trimmedSiteName.value || currentSettings.value?.siteName || '项问')
const hasChanged = computed(() => (
  Boolean(currentSettings.value) && trimmedSiteName.value !== currentSettings.value?.siteName
))
const canSubmit = computed(() => (
  Boolean(currentSettings.value)
  && hasChanged.value
  && trimmedSiteName.value.length >= 1
  && trimmedSiteName.value.length <= 32
  && trimmedReason.value.length >= 2
  && !isLoading.value
  && !isSaving.value
))

/** 格式化配置最近更新时间。 */
function formatTime(value: string | null | undefined): string {
  if (!value) return '尚未修改（使用默认值）'
  return dateFormat.format(new Date(value)).replace(/\//g, '-')
}

/** 读取后台站点配置并回填编辑表单。 */
async function loadSettings() {
  isLoading.value = true
  loadError.value = ''
  saveError.value = ''
  try {
    const data = await adminSiteApi.getSettings()
    currentSettings.value = data
    draftSiteName.value = data.siteName
  } catch (error) {
    loadError.value = error instanceof AdminApiError ? error.message : '读取站点配置失败，请稍后重试。'
  } finally {
    isLoading.value = false
  }
}

/** 提交新的网页项目名称；遇到乐观锁版本冲突时自动刷新最新配置。 */
async function handleSave() {
  if (!currentSettings.value || !canSubmit.value) return
  isSaving.value = true
  saveError.value = ''
  try {
    const updated = await adminSiteApi.updateSettings({
      expectedVersion: currentSettings.value.version,
      siteName: trimmedSiteName.value,
      reason: trimmedReason.value,
    })
    currentSettings.value = updated
    draftSiteName.value = updated.siteName
    changeReason.value = ''
    ElMessage.success(`网页项目名称已更新为「${updated.siteName}」，用户端刷新即可生效`)
  } catch (error) {
    if (error instanceof AdminApiError) {
      saveError.value = error.message
      if (error.status === 409) {
        await loadSettings()
      }
    } else {
      saveError.value = '保存站点配置失败，请稍后重试。'
    }
  } finally {
    isSaving.value = false
  }
}

onMounted(() => {
  void loadSettings()
})
</script>

<template>
  <div>
    <div class="adminPageHeader">
      <div>
        <h1 class="adminPageTitle">站点设置</h1>
        <p class="adminPageSub">修改用户端展示的网页项目名称，保存后用户端实时生效并写入操作审计日志</p>
      </div>
      <ElButton :loading="isLoading" @click="loadSettings">刷新配置</ElButton>
    </div>

    <ElAlert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon class="noticeBlock" />

    <div class="settingsGrid">
      <section class="adminCard">
        <div class="cardHeading">
          <h2 class="cardTitle">网页项目名称</h2>
          <ElTag v-if="currentSettings" size="small" effect="plain" class="numTabular">
            版本 v{{ currentSettings.version }}
          </ElTag>
        </div>

        <p v-if="currentSettings" class="metaLine">
          当前生效名称：<strong>{{ currentSettings.siteName }}</strong>
          <span class="metaDivider">·</span>
          最近更新：<span class="numTabular">{{ formatTime(currentSettings.updatedAt) }}</span>
        </p>

        <ElAlert v-if="saveError" :title="saveError" type="error" :closable="false" show-icon class="noticeBlock" />

        <ElForm label-position="top" @submit.prevent="handleSave">
          <ElFormItem label="项目名称（1～32 字）" required>
            <ElInput
              v-model="draftSiteName"
              maxlength="32"
              show-word-limit
              :disabled="isLoading || isSaving"
              placeholder="例如：项问"
            />
          </ElFormItem>

          <ElFormItem label="修改原因（写入审计日志，2～240 字）" required>
            <ElInput
              v-model="changeReason"
              type="textarea"
              :rows="3"
              maxlength="240"
              show-word-limit
              :disabled="isLoading || isSaving"
              placeholder="请填写本次修改项目名称的原因"
            />
          </ElFormItem>

          <div class="formActions">
            <ElButton
              type="primary"
              native-type="submit"
              :loading="isSaving"
              :disabled="!canSubmit"
            >
              保存修改
            </ElButton>
          </div>
        </ElForm>
      </section>

      <section class="adminCard">
        <div class="cardHeading">
          <h2 class="cardTitle">用户端展示预览</h2>
        </div>
        <p class="previewHint">以下文案会在保存后随用户端刷新或切回页面自动更新：</p>
        <dl class="previewList">
          <div class="previewRow">
            <dt class="previewLabel">浏览器标签标题</dt>
            <dd class="previewValue">{{ previewName }}</dd>
          </div>
          <div class="previewRow">
            <dt class="previewLabel">顶部导航品牌</dt>
            <dd class="previewValue">{{ previewName }} / AI 项目深度问答</dd>
          </div>
          <div class="previewRow">
            <dt class="previewLabel">首页与登录页标题</dt>
            <dd class="previewValue">登录{{ previewName }} · {{ previewName }}是一款围绕项目经历的 AI 问答工具</dd>
          </div>
          <div class="previewRow">
            <dt class="previewLabel">页面底部文案</dt>
            <dd class="previewValue">{{ previewName }} · 让项目经历经得起追问</dd>
          </div>
        </dl>
      </section>
    </div>
  </div>
</template>

<style scoped>
.noticeBlock {
  margin-bottom: 16px;
}

.settingsGrid {
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}

.cardHeading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.cardTitle {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--adminText);
}

.metaLine {
  margin: 0 0 18px;
  font-size: 13px;
  color: var(--adminMuted);
}

.metaLine strong {
  color: var(--adminText);
}

.metaDivider {
  margin: 0 8px;
}

.formActions {
  display: flex;
  justify-content: flex-end;
  margin-top: 8px;
}

.previewHint {
  margin: 0 0 14px;
  font-size: 13px;
  color: var(--adminMuted);
}

.previewList {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.previewRow {
  padding: 12px 14px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid var(--adminBorder);
}

.previewLabel {
  font-size: 12px;
  color: var(--adminMuted);
  margin-bottom: 4px;
}

.previewValue {
  margin: 0;
  font-size: 14px;
  font-weight: 500;
  color: var(--adminText);
  word-break: break-word;
}

@media (max-width: 960px) {
  .settingsGrid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
