<script setup lang="ts">
import { ElAlert, ElButton, ElForm, ElFormItem, ElInput, ElMessageBox } from 'element-plus'
import 'element-plus/es/components/message-box/style/css'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, RouterLink, useRouter } from 'vue-router'
import {
  fetchProjectDetail, ProjectWorkspaceError, updateProject, type ProjectDetail, type ProjectSaveInput,
} from '../../api/projectApi'
import SiteBrand from '../../components/siteBrand.vue'
import SiteFooter from '../../components/siteFooter.vue'
import { projectFields, validateProjectFields, type ProjectFieldErrors } from './projectForm'
import './projectWorkspace.css'

const props = defineProps<{ projectId: string }>()
const router = useRouter()
const detail = ref<ProjectDetail | null>(null)
const draft = ref<ProjectSaveInput | null>(null)
const formErrors = ref<ProjectFieldErrors>({})
const errorMessage = ref('')
const loadState = ref<'loading' | 'ready' | 'missing' | 'login' | 'error'>('loading')
const hasConflict = ref(false)
const isLoading = ref(false)
const isSaving = ref(false)
let readRequest: AbortController | undefined
const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
})

const changes = computed<Partial<ProjectSaveInput>>(() => {
  const result: Partial<ProjectSaveInput> = {}
  if (!draft.value || !detail.value) return result
  for (const { key } of projectFields) {
    const value = draft.value[key].trim()
    if (value !== (detail.value[key] ?? '')) result[key] = value
  }
  return result
})
const isDirty = computed(() => Object.keys(changes.value).length > 0)

/** 读取最新项目；只有成功响应才替换表单，读取失败保留已有输入。 */
async function loadDetail() {
  readRequest?.abort()
  const controller = new AbortController()
  readRequest = controller
  isLoading.value = true
  errorMessage.value = ''
  try {
    const result = await fetchProjectDetail(props.projectId, controller.signal)
    if (controller.signal.aborted) return
    detail.value = result
    draft.value = {
      projectName: result.projectName, projectDescription: result.projectDescription, techStack: result.techStack ?? '',
      workContent: result.workContent, workResults: result.workResults,
    }
    formErrors.value = {}
    hasConflict.value = false
    loadState.value = 'ready'
  } catch (error) {
    if (controller.signal.aborted) return
    const status = error instanceof ProjectWorkspaceError ? error.status : 0
    if (draft.value) {
      errorMessage.value = status === 401 ? '请在新标签页登录后回到本页重试。'
        : '暂时无法读取最新内容，当前修改仍保留。'
    } else {
      loadState.value = status === 404 ? 'missing' : status === 401 ? 'login' : 'error'
    }
  } finally {
    if (readRequest === controller) isLoading.value = false
  }
}

/** 询问是否允许覆盖或丢弃当前未保存的修改。 */
async function confirmDiscard(action: string): Promise<boolean> {
  try {
    await ElMessageBox.confirm('当前填写内容尚未保存。确认后，本次修改将丢失。', '放弃未保存的修改？', {
      confirmButtonText: action, cancelButtonText: '继续编辑', type: 'warning',
      closeOnClickModal: false, autofocus: false,
    })
    return true
  } catch {
    return false
  }
}

/** 冲突时只在用户确认后再读取，避免覆盖仍希望保留的修改。 */
async function reloadLatest() {
  if (isLoading.value || isSaving.value) return
  if (!isDirty.value || await confirmDiscard('放弃修改并读取')) await loadDetail()
}

/** 校验表单，通过修订号提交改动；冲突或失败不丢弃表单。 */
async function handleSave() {
  if (!draft.value || !detail.value || !isDirty.value || isSaving.value || isLoading.value || hasConflict.value) return
  formErrors.value = validateProjectFields(draft.value)
  errorMessage.value = ''
  const invalidField = projectFields.find(field => formErrors.value[field.key])
  if (invalidField) {
    errorMessage.value = '请补齐或修正标记的字段后再保存。'
    await nextTick()
    document.getElementById(invalidField.key)?.focus()
    return
  }
  const changesToSave = changes.value
  isSaving.value = true
  try {
    await updateProject(props.projectId, detail.value.revision, changesToSave)
    detail.value = { ...detail.value, ...changesToSave }
  } catch (error) {
    const status = error instanceof ProjectWorkspaceError ? error.status : 0
    if (status === 409) hasConflict.value = true
    else if (status === 401) errorMessage.value = '请在新标签页登录后回到本页重试，当前修改仍保留。'
    else if (status === 404) errorMessage.value = '找不到这个项目，当前修改仍保留。'
    else errorMessage.value = '暂时无法确认修改是否保存，当前输入仍保留。'
    return
  } finally {
    isSaving.value = false
  }
  await router.push({ name: 'projectList', state: { projectNotice: '修改已保存。' } })
}

/** 页面内离开或切换项目时保护当前输入。 */
function allowNavigation() {
  if (isSaving.value) return false
  return isDirty.value ? confirmDiscard('放弃并返回') : true
}

/** 浏览器刷新或关闭时也提醒未保存状态。 */
function warnBeforeUnload(event: BeforeUnloadEvent) {
  if (!isDirty.value && !isSaving.value) return
  event.preventDefault()
  event.returnValue = true
}

onBeforeRouteLeave(allowNavigation)
onBeforeRouteUpdate((to, from) => to.params.projectId === from.params.projectId || allowNavigation())
watch(() => props.projectId, () => {
  draft.value = null
  detail.value = null
  hasConflict.value = false
  loadState.value = 'loading'
  void loadDetail()
}, { immediate: true })
onMounted(() => window.addEventListener('beforeunload', warnBeforeUnload))
onUnmounted(() => {
  readRequest?.abort()
  window.removeEventListener('beforeunload', warnBeforeUnload)
})
</script>

<template>
  <div class="sitePage productTheme projectWorkspace projectEditPage">
    <a class="workspaceSkip" href="#projectEditMain">跳至主要内容</a>
    <header class="workspaceHeader">
      <div class="workspaceWidth editHeader">
        <div class="editNav">
          <SiteBrand />
          <RouterLink class="backLink" :to="{ name: 'projectList' }">← 返回简历与项目</RouterLink>
        </div>
        <h1>编辑项目经历</h1>
        <p v-if="detail" class="editMeta">最近修改：<time :datetime="detail.updatedAt">{{ dateFormat.format(new Date(detail.updatedAt)) }}</time></p>
      </div>
    </header>

    <main id="projectEditMain" class="workspaceWidth workspaceMain" tabindex="-1">
      <p v-if="loadState === 'loading'" class="workspaceState" role="status">正在读取项目…</p>
      <section v-else-if="loadState === 'missing'" class="workspaceState workspacePanel">
        <h2>找不到这个项目</h2>
        <p>项目可能已不存在，或者当前账号无权查看。</p>
        <ElButton class="workspacePrimary" :tag="RouterLink" :to="{ name: 'projectList' }">返回简历与项目</ElButton>
      </section>
      <section v-else-if="loadState !== 'ready'" class="workspaceState workspacePanel">
        <p role="alert">{{ loadState === 'login' ? '请登录后查看项目。' : '暂时无法读取项目，请重试。' }}</p>
        <ElButton v-if="loadState === 'login'" :tag="RouterLink" :to="{ name: 'auth' }">去登录</ElButton>
        <ElButton v-else :loading="isLoading" @click="loadDetail">重试</ElButton>
      </section>

      <template v-else-if="draft">
        <div v-if="hasConflict" class="conflictBanner" role="alert">
          <div>
            <strong>项目已有新版本</strong>
            <p>当前输入会保留。重新读取前，请确认是否放弃本次修改。</p>
          </div>
          <ElButton round :loading="isLoading" @click="reloadLatest">重新读取最新内容</ElButton>
        </div>
        <ElForm class="workspacePanel editPanel" :disabled="isSaving || isLoading" label-position="top"
          require-asterisk-position="right" @submit.prevent="handleSave">
          <div class="editGrid">
            <ElFormItem v-for="field in projectFields" :key="field.key" :for="field.key" :label="field.label"
              :required="field.required" :error="formErrors[field.key]"
              :class="{ fieldWide: field.key !== 'workContent' && field.key !== 'workResults' }">
              <ElInput :id="field.key" v-model="draft[field.key]" :type="field.rows > 1 ? 'textarea' : 'text'"
                :rows="field.key === 'workContent' || field.key === 'workResults' ? 5 : field.rows"
                :maxlength="field.limit" :placeholder="field.hint" :aria-required="field.required"
                :aria-invalid="Boolean(formErrors[field.key])" @update:model-value="delete formErrors[field.key]" />
            </ElFormItem>
          </div>
          <ElAlert v-if="errorMessage" class="editError" :title="errorMessage" type="error" :closable="false" show-icon />
          <footer class="editFooter">
            <ElButton native-type="submit" class="workspacePrimary" :disabled="!isDirty || hasConflict" :loading="isSaving">
              {{ isSaving ? '保存中…' : '保存修改' }}
            </ElButton>
          </footer>
        </ElForm>
      </template>
    </main>
    <SiteFooter />
  </div>
</template>

<style scoped>
.projectEditPage .workspaceWidth { width: calc(100% - 48px); }
.editHeader {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  min-height: 76px;
  gap: 12px 24px;
  padding-block: 8px;
}
.editNav { display: flex; align-items: center; flex-wrap: wrap; gap: 16px; }
.editNav :deep(.brandDivider), .editNav :deep(.brandSub) { display: none; }
.editNav :deep(.siteBrand) { gap: 7px; font-size: 16px; white-space: nowrap; }
.editNav :deep(svg) { width: 24px; height: 24px; }
.backLink { display: inline-flex; align-items: center; min-height: 44px; color: var(--siteMuted); font-size: 14px; text-decoration: none; }
.backLink:hover { color: var(--siteAccentHover); text-decoration: underline; }
.editHeader h1 { margin: 0; font-size: 18px; font-weight: 600; line-height: 1.2; }
.editMeta { margin: 0; color: var(--siteMuted); font-size: 13px; justify-self: end; }
.editPanel { padding: clamp(20px, 3.4vw, 40px); }
.editGrid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 22px 24px; }
.fieldWide { grid-column: 1 / -1; }
.editGrid :deep(.el-form-item) { min-width: 0; margin: 0; }
.editGrid :deep(.el-form-item__error) { position: static; }
.editGrid :deep(.el-form-item__label) { color: var(--siteText); font-weight: 600; }
.editGrid :deep(.el-input), .editGrid :deep(.el-textarea) {
  --el-input-bg-color: #f1f1f4;
  --el-input-border-color: transparent;
  --el-input-focus-border-color: var(--siteAccent);
  --el-input-border-radius: 14px;
  --el-input-placeholder-color: var(--siteMuted);
  font-size: 16px;
}
.editGrid :deep(.el-input__wrapper) { min-height: 50px; padding-inline: 14px; }
.editGrid :deep(.el-textarea__inner) { padding: 12px 14px; }
.editFooter { display: flex; justify-content: flex-end; margin-top: 26px; }
.editError { margin-top: 20px; }
.conflictBanner {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px;
  margin-bottom: 18px; padding: 16px 20px; border-radius: 18px; background: #eaf2fd;
  box-shadow: inset 0 0 0 1px #0071e329;
}
.conflictBanner strong { color: var(--siteAccentHover); }
.conflictBanner p { margin: 4px 0 0; font-size: 14px; }
.conflictBanner .el-button { min-height: 44px; }
@media (max-width: 640px) {
  .projectEditPage .workspaceWidth { width: calc(100% - 32px); }
  .editHeader { grid-template-columns: minmax(0, 1fr); gap: 6px; padding-block: 8px; }
  .editMeta { justify-self: start; }
  .editGrid { grid-template-columns: minmax(0, 1fr); gap: 16px; }
  .editFooter .workspacePrimary { width: 100%; }
}
</style>
