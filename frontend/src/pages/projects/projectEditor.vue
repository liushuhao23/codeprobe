<script setup lang="ts">
import { ElAlert, ElButton, ElDialog, ElForm, ElFormItem, ElInput } from 'element-plus'
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import {
  ProjectParseError, ProjectSaveRejected, projectBatchLimit, recognizeProject, saveProjectBatch,
  type ProjectSaveInput,
} from '../../api/projectApi'
import type { ResumeCandidate } from '../../api/resumeApi'
import { projectFields, validateProjectFields, type ProjectField, type ProjectFieldErrors } from './projectForm'
import ProjectResumeImport from './projectResumeImport.vue'

const props = defineProps<{ canRecognize: boolean; startWithResume?: boolean }>()
const emit = defineEmits<{ back: []; saved: [count: number] }>()

interface ProjectDraft extends ProjectSaveInput {
  sourceText: string
  fromResume?: boolean
  reviewFields?: ProjectField[]
  reviewConfirmed?: boolean
}

const drafts = ref<ProjectDraft[]>([])
const activeIndex = ref(0)
const activeDraft = computed(() => drafts.value[activeIndex.value])
const completedCount = computed(() => drafts.value.filter(draft => !Object.keys(validateProjectFields(draft)).length).length)
const sourceInput = ref<InstanceType<typeof ElInput>>()
const editorTitle = ref<HTMLElement>()
const fieldErrors = ref<ProjectFieldErrors>({})
const formNotice = ref('')
const isSavePending = ref(false)
const recognitionStatus = ref('')
const isRecognizing = ref(false)
const isReturnDialogOpen = ref(false)
const resumeEntry = ref<'intro' | 'editor' | null>(props.startWithResume && props.canRecognize ? 'intro' : null)
const resumeName = ref('前端简历')
const hasResumeImports = computed(() => drafts.value.some(draft => draft.fromResume))
const resumeCapacity = computed(() => projectBatchLimit - drafts.value.filter(hasDraftContent).length)
const reviewLabels = computed(() => projectFields
  .filter(field => activeDraft.value.reviewFields?.includes(field.key))
  .map(field => field.label))
let recognition: AbortController | undefined

/** 创建仅保存在当前页面内的空表单。 */
function createDraft(): ProjectDraft {
  return { sourceText: '', projectName: '', projectDescription: '', techStack: '', workContent: '', workResults: '' }
}

drafts.value.push(createDraft())

/** 仅检查用户可填写的内容，不把草稿来源当成已填写内容。 */
function hasDraftContent(draft: ProjectDraft) {
  return Boolean(draft.sourceText.trim() || projectFields.some(field => draft[field.key].trim()))
}

function openResume() {
  cancelRecognition()
  resumeEntry.value = 'editor'
}

async function closeResume() {
  resumeEntry.value = null
  await nextTick()
  editorTitle.value?.focus()
}

/** 顶部返回回到打开上传的页面，手动填写则始终打开表单。 */
function backFromResume() {
  if (resumeEntry.value === 'intro') emit('back')
  else void closeResume()
}

/** 保留非空草稿，去掉占位空表单，进入第一份导入草稿。 */
async function importResumeProjects(projects: ResumeCandidate[]) {
  if (!projects.length || projects.length > resumeCapacity.value) return
  const imports: ProjectDraft[] = projects.map(project => ({
    sourceText: '',
    fromResume: true,
    reviewFields: project.reviewFields,
    projectName: project.projectName,
    projectDescription: project.projectDescription ?? '',
    techStack: project.techStack.join('、'),
    workContent: project.workContent ?? '',
    workResults: project.workResults ?? '',
  }))
  const existing = drafts.value.filter(hasDraftContent)
  drafts.value = [...existing, ...imports]
  changeDraft(existing.length)
  await closeResume()
}

/** 放弃旧的识别结果，不影响已经手填的字段。 */
function cancelRecognition() {
  recognition?.abort()
  recognition = undefined
  isRecognizing.value = false
  recognitionStatus.value = ''
}

/** 切换草稿索引，已填写的项目及当前半填内容均保留。 */
function changeDraft(index: number) {
  cancelRecognition()
  activeIndex.value = index
  fieldErrors.value = {}
  formNotice.value = ''
}

/** 展示第一份有问题的表单，并把焦点移到首个错误字段。 */
async function showErrors(index: number, errors: ProjectFieldErrors) {
  if (index !== activeIndex.value) changeDraft(index)
  fieldErrors.value = errors
  formNotice.value = '请补齐或修正标记的字段后再继续。'
  const first = projectFields.find(field => errors[field.key])
  await nextTick()
  if (first) document.getElementById(first.key)?.focus()
}

/** 普通校验通过后，仍需明确核对识别不确定的字段才能继续或保存。 */
async function checkDraft(index: number) {
  const draft = drafts.value[index]
  const errors = validateProjectFields(draft)
  if (Object.keys(errors).length) {
    await showErrors(index, errors)
    return false
  }
  if (draft.reviewFields?.length && !draft.reviewConfirmed) {
    if (index !== activeIndex.value) changeDraft(index)
    formNotice.value = '请先核对并确认此项目的待确认字段。'
    await nextTick()
    document.getElementById('resumeReviewConfirmation')?.focus()
    return false
  }
  return true
}

/** 修改字段时清除对应错误；改动待核对字段后需重新确认。 */
function handleFieldEdit(field: ProjectField) {
  delete fieldErrors.value[field]
  if (activeDraft.value.reviewFields?.includes(field)) activeDraft.value.reviewConfirmed = false
}

/** 检查全部草稿，包括未识别的原文；有内容时必须确认才能返回。 */
function handleBack() {
  if (isSavePending.value) return
  if (drafts.value.some(hasDraftContent)) {
    isReturnDialogOpen.value = true
    return
  }
  emit('back')
}

/** 返回上一份草稿；不要求先补齐当前这份。 */
async function handlePrevious() {
  if (isSavePending.value || activeIndex.value === 0) return
  changeDraft(activeIndex.value - 1)
  await nextTick()
  editorTitle.value?.focus()
}

/** 当前表单通过校验后向前；已经填过的下一份直接复用。 */
async function handleNext() {
  if (isSavePending.value) return
  if (!await checkDraft(activeIndex.value)) return
  const nextIndex = activeIndex.value + 1
  if (nextIndex === drafts.value.length) {
    if (drafts.value.length >= projectBatchLimit) {
      formNotice.value = `一次最多保存 ${projectBatchLimit} 个项目，请先保存本批。`
      return
    }
    drafts.value.push(createDraft())
  }
  changeDraft(nextIndex)
  await nextTick()
  sourceInput.value?.focus()
}

/** 校验整批草稿，提交已确认字段；失败时保留原文和全部草稿。 */
async function handleFinish() {
  if (isSavePending.value) return
  for (const [index] of drafts.value.entries()) {
    if (!await checkDraft(index)) return
  }
  fieldErrors.value = {}
  formNotice.value = ''
  cancelRecognition()
  isSavePending.value = true
  try {
    const projects = drafts.value.map(draft => ({
      projectName: draft.projectName.trim(),
      projectDescription: draft.projectDescription.trim(),
      techStack: draft.techStack.trim(),
      workContent: draft.workContent.trim(),
      workResults: draft.workResults.trim(),
    }))
    const batchOptions = hasResumeImports.value
      ? { resumeName: resumeName.value.trim() || '前端简历', sourceType: 'resumeImport' as const }
      : undefined
    emit('saved', await saveProjectBatch(projects, batchOptions))
  } catch (error) {
    formNotice.value = error instanceof ProjectSaveRejected
      ? error.message
      : '无法确认是否保存成功。草稿仍保留，请先核实结果，不要重复提交。'
  } finally {
    isSavePending.value = false
  }
}

/** 邀请已登录用户主动识别，只把最新结果填入此草稿的空白字段。 */
async function handleRecognize() {
  const draft = activeDraft.value
  const source = draft.sourceText.trim()
  if (!source || isRecognizing.value || isSavePending.value) return
  if (!props.canRecognize) {
    recognitionStatus.value = '请先登录后使用智能识别。'
    return
  }
  const controller = new AbortController()
  recognition = controller
  isRecognizing.value = true
  recognitionStatus.value = '正在识别项目内容…'
  try {
    const result = await recognizeProject(source, controller.signal)
    if (recognition !== controller || activeDraft.value !== draft) return
    if (result.status !== 'recognized') {
      recognitionStatus.value = result.status === 'multipleProjects'
        ? '发现多个项目，请一次粘贴一个项目。'
        : '没有识别出项目内容，请补充或调整内容后重试。'
      return
    }

    const candidates: Record<ProjectField, string | null> = {
      projectName: result.projectName,
      projectDescription: result.projectDescription,
      techStack: result.techStack.join('、'),
      workContent: result.workContent,
      workResults: result.workResults,
    }
    let filledCount = 0
    for (const field of projectFields) {
      const value = candidates[field.key]
      if (!value?.trim() || value.length > field.limit || draft[field.key].trim()) continue
      draft[field.key] = value
      if (draft.reviewFields?.includes(field.key)) draft.reviewConfirmed = false
      delete fieldErrors.value[field.key]
      filledCount++
    }
    recognitionStatus.value = filledCount
      ? `已填入 ${filledCount} 项，请核对并补齐空白字段。`
      : '没有可自动填入的空白字段，已有内容不会覆盖。'
  } catch (error) {
    if (recognition !== controller) return
    const code = error instanceof ProjectParseError ? error.code : ''
    if (code === 'PROJECT_PARSE_TIMEOUT' || (error instanceof DOMException && error.name === 'TimeoutError')) {
      recognitionStatus.value = '项目识别超时，当前内容没有改变，请稍后重试。'
    } else if (code === 'AUTH_REQUIRED') {
      recognitionStatus.value = '登录已失效，请重新登录后使用识别。'
    } else {
      recognitionStatus.value = '项目识别暂不可用，请稍后重试。'
    }
  } finally {
    if (recognition === controller) {
      recognition = undefined
      isRecognizing.value = false
    }
  }
}

onMounted(() => sourceInput.value?.focus())
onUnmounted(cancelRecognition)
</script>

<template>
  <ProjectResumeImport
    v-if="resumeEntry"
    :capacity="resumeCapacity"
    :can-recognize="canRecognize"
    @back="backFromResume"
    @manual="closeResume"
    @select="importResumeProjects"
  />
  <section v-else class="editorPanel" aria-labelledby="projectEditorTitle">
    <header class="editorHeader">
      <div class="editorHeading">
        <ElButton link class="editorBack" :disabled="isSavePending" @click="handleBack"><span aria-hidden="true">←</span> 返回</ElButton>
        <h1 id="projectEditorTitle" ref="editorTitle" tabindex="-1">
          填写项目经历 <span class="editorStep">第 {{ activeIndex + 1 }} 个项目</span>
        </h1>
      </div>
      <div class="editorActions">
        <span v-if="activeDraft.fromResume" class="resumeBadge">从简历导入 · 尚未保存</span>
        <ElButton v-if="canRecognize" :disabled="isSavePending || resumeCapacity <= 0" @click="openResume">从简历导入</ElButton>
        <p class="editorCount">本次已填 {{ completedCount }} 个</p>
      </div>
    </header>
    <ElForm :disabled="isSavePending" label-position="top" require-asterisk-position="right" @submit.prevent>
      <div v-if="hasResumeImports" class="resumeGroupBar">
        <div class="resumeGroupCopy">
          <label for="resumeGroupName">简历版本名称 <span class="sectionTag">选填</span></label>
          <p class="sectionHelp">保存后将作为独立简历版本归档，便于与后续改版区分，也可在「简历与项目」随时重命名。</p>
        </div>
        <ElInput
          id="resumeGroupName"
          v-model="resumeName"
          :maxlength="120"
          placeholder="例如：春招前端简历（默认：前端简历）"
          class="resumeGroupInput"
        />
      </div>
      <div class="editorBody">
        <section class="editorSection importSection" aria-labelledby="projectImportTitle">
          <p class="sectionIndex" aria-hidden="true">01</p>
          <h2 id="projectImportTitle">粘贴项目详情 <span class="sectionTag">选填</span></h2>
          <p id="projectImportHelp" class="sectionHelp">一次粘贴一个项目。点击识别会将文本发给识别服务，请先去掉敏感信息。</p>
          <ElInput
            ref="sourceInput"
            v-model="activeDraft.sourceText"
            type="textarea"
            :rows="4"
            :maxlength="6000"
            aria-label="项目原文"
            aria-describedby="projectImportHelp"
            placeholder="将项目经历整段粘贴到这里…"
            @update:model-value="cancelRecognition"
          />
          <div class="recognitionActions">
            <ElButton
              :disabled="!activeDraft.sourceText.trim() || isRecognizing"
              :loading="isRecognizing"
              @click="handleRecognize"
            >识别</ElButton>
            <p role="status">{{ recognitionStatus }}</p>
          </div>
        </section>
        <section class="editorSection" aria-labelledby="projectFieldsTitle">
          <p class="sectionIndex" aria-hidden="true">02</p>
          <h2 id="projectFieldsTitle">项目基本信息</h2>
          <p class="sectionHelp">除技术栈外均为必填。识别结果可以修改。</p>
          <div class="editorFields">
            <ElFormItem
              v-for="field in projectFields"
              :key="field.key"
              :class="{ fieldWide: field.key !== 'workContent' && field.key !== 'workResults' }"
              :for="field.key"
              :label="field.label"
              :required="field.required"
              :error="fieldErrors[field.key]"
            >
              <ElInput
                :id="field.key"
                v-model="activeDraft[field.key]"
                :type="field.rows > 1 ? 'textarea' : 'text'"
                :rows="field.rows"
                :maxlength="field.limit"
                :placeholder="field.hint"
                :aria-required="field.required"
                :aria-invalid="Boolean(fieldErrors[field.key])"
                @update:model-value="handleFieldEdit(field.key)"
              />
            </ElFormItem>
          </div>
          <label v-if="reviewLabels.length" class="resumeReview">
            <input id="resumeReviewConfirmation" v-model="activeDraft.reviewConfirmed" type="checkbox" :disabled="isSavePending">
            我已核对待确认字段：{{ reviewLabels.join('、') }}
          </label>
        </section>
      </div>
      <footer class="editorFooter">
        <ElAlert
          v-if="formNotice"
          :title="formNotice"
          type="error"
          :closable="false"
          show-icon
        />
        <div class="editorActions">
          <ElButton v-if="activeIndex > 0" @click="handlePrevious">上一步</ElButton>
          <ElButton @click="handleNext">继续填写下一个项目</ElButton>
          <ElButton type="primary" class="projectPrimary" :loading="isSavePending" @click="handleFinish">
            {{ isSavePending ? '保存中…' : activeDraft.fromResume ? '确认并保存' : '完成填写并保存' }}
          </ElButton>
        </div>
      </footer>
    </ElForm>
    <ElDialog
      v-model="isReturnDialogOpen"
      title="返回项目经历？"
      width="min(420px, calc(100% - 32px))"
      :close-on-click-modal="false"
    >
      <p class="returnNotice">本次填写的项目还未保存，返回后将丢失。你可以继续填写，或放弃并返回。</p>
      <template #footer>
        <div class="editorActions">
          <ElButton @click="isReturnDialogOpen = false">继续填写</ElButton>
          <ElButton type="danger" @click="emit('back')">放弃并返回</ElButton>
        </div>
      </template>
    </ElDialog>
  </section>
</template>

<style scoped>
.resumeBadge { border-radius: 999px; padding: 6px 12px; color: var(--siteAccentHover); background: var(--siteSoftHover); font-size: 13px; }
.resumeReview { display: flex; gap: 8px; align-items: baseline; margin-top: 16px; font-size: 14px; color: var(--siteText); }
.editorHeader, .recognitionActions, .editorActions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.editorHeader {
  justify-content: space-between;
  gap: 12px;
  padding: 0 6px 20px;
}
.editorHeading, .editorHeader h1 {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.editorHeader h1 { margin: 0; font-size: 28px; line-height: 1.2; letter-spacing: -.02em; }
.editorStep { color: var(--siteMuted); font-size: 14px; font-weight: 400; letter-spacing: normal; }
.editorBack.el-button {
  margin: 0;
  padding: 0 12px 0 0;
  border-radius: 0;
  color: var(--siteMuted);
}
.editorBack.el-button :deep(span) { gap: 4px; }
.editorBack.el-button:hover { color: var(--siteAccentHover); }
.editorCount {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  padding: 8px 16px;
  border-radius: 999px;
  background: white;
  box-shadow: 0 1px 2px #1d1d1f0d;
  color: var(--siteMuted);
  font-size: 13px;
}
.returnNotice { margin: 0; }
.editorCount::before {
  content: "";
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--siteAccent);
  box-shadow: 0 0 0 3px #0071e326;
}

.editorBody { display: grid; gap: 20px; }
.editorSection {
  min-width: 0;
  padding: clamp(18px, 2.6vw, 36px);
  border-radius: 26px;
  background: white;
  box-shadow: var(--projectShadow);
}
.importSection { background: linear-gradient(180deg, white, #f2f6fd); }
.sectionIndex {
  display: inline-block;
  margin: 0 0 12px;
  padding: 4px 10px;
  border-radius: 9px;
  background: #eaf2fd;
  color: var(--siteAccentHover);
  font: 600 12px/1.5 monospace;
}
h2 { margin: 0; font-size: 21px; line-height: 1.4; }
.sectionTag {
  display: inline-block;
  margin-left: 4px;
  padding: 2px 8px;
  border-radius: 999px;
  color: var(--siteMuted);
  background: #f1f1f4;
  font-size: 12px;
  font-weight: 500;
  vertical-align: middle;
}
.sectionHelp { margin: 8px 0 18px; color: var(--siteMuted); font-size: 14px; }
.recognitionActions { margin-top: 16px; }
.recognitionActions p { margin: 0; color: var(--siteMuted); font-size: 14px; overflow-wrap: anywhere; }
.editorFields { display: grid; gap: 18px; }
.editorFields :deep(.el-form-item) { min-width: 0; margin: 0; }
.editorFields :deep(.el-form-item__error) { position: static; width: 100%; }

.editorFooter {
  margin-top: 24px;
  padding: 14px 22px;
  border-radius: 22px;
  background: #ffffffdf;
  box-shadow: var(--projectShadow);
}
.editorFooter .el-alert { margin-bottom: 12px; }
.editorActions { justify-content: flex-end; }

.editorPanel :deep(.el-input),
.editorPanel :deep(.el-textarea) {
  --el-input-bg-color: #f1f1f4;
  --el-input-border-color: transparent;
  --el-input-focus-border-color: var(--siteAccent);
  --el-input-border-radius: 14px;
  --el-input-placeholder-color: var(--siteMuted);
  font-size: 16px;
}
.editorPanel :deep(.el-form-item__label) { color: var(--siteText); font-size: 14px; font-weight: 600; }
.editorPanel :deep(.el-input__wrapper) { min-height: 48px; padding-inline: 14px; }
.editorPanel :deep(.el-textarea__inner) { padding: 12px 14px; }
.importSection :deep(.el-textarea__inner) { min-height: 176px !important; }
.resumeGroupBar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 14px 20px; margin-bottom: 20px; padding: 16px 20px; border-radius: 18px; background: #fff; box-shadow: var(--projectShadow); }
.resumeGroupCopy { display: grid; gap: 4px; flex: 1 1 280px; }
.resumeGroupCopy label { font-size: 14px; font-weight: 600; color: var(--siteText); }
.resumeGroupCopy .sectionHelp { margin: 0; }
.resumeGroupInput { flex: 1 1 260px; max-width: 420px; }

@media (min-width: 641px) {
  .editorFields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .fieldWide { grid-column: 1 / -1; }
}
@media (min-width: 1025px) {
  .editorBody { grid-template-columns: minmax(0, .82fr) minmax(0, 1.18fr); align-items: start; gap: 24px; }
  .importSection { position: sticky; top: 24px; }
  .importSection :deep(.el-textarea__inner) { min-height: 232px !important; }
}
@media (max-width: 640px) {
  .editorHeader { padding: 4px 2px 20px; }
  .editorHeading { gap: 6px; }
  .editorHeader h1 { gap: 8px; font-size: 22px; }
  .editorBack.el-button { padding-right: 4px; }
  .editorSection { border-radius: 18px; }
  .importSection :deep(.el-textarea__inner) { min-height: 140px !important; }
  .editorFooter { padding: 14px 16px; border-radius: 18px; }
  .editorActions > .el-button { flex: 1 1 auto; }
}
</style>
