<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { ElAlert, ElButton } from 'element-plus'
import { recognizeResume, ResumeImportError, type ResumeCandidate, type ResumeResult } from '../../api/resumeApi'
import ResumeImportResults from './resumeImportResults.vue'

const props = defineProps<{ canRecognize: boolean; capacity: number }>()
const emit = defineEmits<{ back: []; manual: []; select: [projects: ResumeCandidate[]] }>()

const fileInput = ref<HTMLInputElement>()
const uploadTitle = ref<HTMLHeadingElement>()
const waitTitle = ref<HTMLHeadingElement>()
const result = shallowRef<ResumeResult>()
const file = shallowRef<File>()
const consent = ref(false)
const isDragOver = ref(false)
const stage = ref<'idle' | 'uploading' | 'recognizing'>('idle')
const notice = ref('')
const failure = shallowRef<ResumeImportError>()
let pending: AbortController | undefined

const fileSize = computed(() => file.value ? `${(file.value.size / 1024).toFixed(1)} KiB` : '')
const canSubmit = computed(() => Boolean(props.canRecognize && file.value && consent.value && stage.value === 'idle'))
const failureTitle = computed(() => {
  const code = failure.value?.code
  if (code === 'RESUME_MODEL_TIMEOUT') return 'AI 识别超时'
  if (code === 'RESUME_PDF_TIMEOUT') return 'PDF 读取超时'
  if (code === 'RESUME_CLIENT_TIMEOUT') return '等待识别响应超时'
  return '暂未完成识别'
})

/** 更换文件时重新确认数据处理说明；未通过校验的文件不会发送。 */
function selectFile(files: FileList | null) {
  if (!files?.length || stage.value !== 'idle') return
  file.value = undefined
  consent.value = false
  failure.value = undefined
  const candidate = files[0]
  if (files.length !== 1) notice.value = '一次只能选择一份 PDF。'
  else if (!/\.pdf$/i.test(candidate.name)) notice.value = '请选择 PDF 文件。'
  else if (!candidate.size || candidate.size > 5 * 1024 * 1024) notice.value = '请选择非空且不超过 5 MiB 的 PDF。'
  else {
    file.value = candidate
    notice.value = ''
  }
}

function handleFileChange(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  selectFile(input.files)
  input.value = ''
}

function handleDrop(event: DragEvent) {
  isDragOver.value = false
  selectFile(event.dataTransfer?.files ?? null)
}

/** 在上传完成时切换等待提示，失败只保留当前文件和错误，不自动重试。 */
async function handleRecognize() {
  const selected = file.value
  if (!selected || !canSubmit.value) return
  const controller = new AbortController()
  pending = controller
  notice.value = ''
  failure.value = undefined
  stage.value = 'uploading'
  void nextTick(() => waitTitle.value?.focus())
  try {
    const response = await recognizeResume(selected, controller.signal, () => {
      if (pending === controller) stage.value = 'recognizing'
    })
    if (controller.signal.aborted) return
    result.value = response
    stage.value = 'idle'
    await nextTick()
    document.getElementById(result.value.projects.length || result.value.unassigned.length || result.value.status === 'partial'
      ? 'resumeResultsTitle' : 'resumeEmptyTitle')?.focus()
  } catch (error) {
    if (controller.signal.aborted) return
    failure.value = error instanceof ResumeImportError
      ? error
      : new ResumeImportError('RESUME_PARSE_UNAVAILABLE', '简历识别暂不可用，可稍后重试。')
  } finally {
    if (pending === controller) {
      pending = undefined
      stage.value = 'idle'
      if (failure.value) {
        await nextTick()
        uploadTitle.value?.focus()
      }
    }
  }
}

/** 放弃本次识别结果和文件，不影响填写表单的草稿。 */
async function resetUpload() {
  result.value = undefined
  file.value = undefined
  consent.value = false
  failure.value = undefined
  notice.value = ''
  await nextTick()
  uploadTitle.value?.focus()
}

onMounted(() => uploadTitle.value?.focus())
onUnmounted(() => pending?.abort())
</script>

<template>
  <section class="resumeImport" aria-label="从简历导入">
    <ElButton link class="returnLink" @click="emit('back')">← 返回项目列表</ElButton>

    <div v-if="stage !== 'idle'" class="importCard waitCard" role="status">
      <span class="spinner" aria-hidden="true"></span>
      <h2 ref="waitTitle" tabindex="-1">{{ stage === 'uploading' ? '正在上传' : '正在识别项目经历' }}</h2>
      <p>{{ stage === 'uploading' ? '正在发送选中的 PDF…' : '正在读取简历并识别项目，内容较多时可能需要 1～3 分钟，请耐心稍候。' }}</p>
    </div>

    <ResumeImportResults
      v-else-if="result && (result.projects.length || result.unassigned.length || result.status === 'partial')"
      :result="result"
      :capacity="capacity"
      @reupload="resetUpload"
      @back="emit('manual')"
      @select="emit('select', $event)"
    />

    <div v-else-if="result" class="importCard waitCard">
      <h2 id="resumeEmptyTitle" tabindex="-1">未找到项目</h2>
      <p>未找到可导入的项目经历，请更换一份清晰的 PDF 简历重试。</p>
      <div class="importActions">
        <ElButton type="primary" class="projectPrimary" @click="resetUpload">重新上传</ElButton>
      </div>
    </div>

    <div v-else class="importCard">
      <p class="sectionIndex" aria-hidden="true">01</p>
      <h2 ref="uploadTitle" tabindex="-1">上传简历</h2>
      <p>上传一份 PDF 简历，系统会提取其中的项目经历，生成待你确认的草稿。</p>
      <input ref="fileInput" type="file" accept=".pdf,application/pdf" aria-label="选择 PDF 简历" hidden @change="handleFileChange" />
      <button
        type="button"
        class="dropzone"
        :class="{ dragOver: isDragOver }"
        @click="fileInput?.click()"
        @dragover.prevent="isDragOver = true"
        @dragleave.prevent="isDragOver = false"
        @drop.prevent="handleDrop"
      >
        <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
          <path d="M12 15V3m0 0L8 7m4-4 4 4M5 15v3a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-3"/>
        </svg>
        <span>拖拽 PDF 到这里，或 <strong>点击选择文件</strong></span>
        <small>仅支持 PDF，单个文件不超过 5 MiB、8 页</small>
      </button>
      <div v-if="file" class="fileCard">
        <div class="fileMeta"><strong>{{ file.name }}</strong><small>{{ fileSize }}</small></div>
        <div class="importActions">
          <ElButton link @click="fileInput?.click()">更换</ElButton>
          <ElButton link @click="resetUpload">移除</ElButton>
        </div>
      </div>
      <div class="timeoutTip">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
          <circle cx="12" cy="12" r="9" />
          <path d="M12 8v4l2.5 1.5" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <span>简历内容较多时，识别耗时可能偏长或偶发超时；如未一次成功，无需重新选择文件，直接点击「重试识别」即可再次尝试。</span>
      </div>
      <ElAlert v-if="notice" :title="notice" type="error" :closable="false" show-icon />
      <ElAlert v-if="failure" :title="failureTitle" type="error" :closable="false" show-icon>
        {{ failure.message }}<span v-if="failure.requestId">（请求编号：{{ failure.requestId }}）</span>
      </ElAlert>
      <p v-if="!canRecognize" role="status">请先登录后使用简历识别。</p>
      <label class="consent">
        <input v-model="consent" type="checkbox" />
        <span>我同意：本服务不保存原 PDF，必要的项目片段会发送给模型服务用于识别。请先移除不愿提供的个人信息或公司内部信息。</span>
      </label>
      <div class="importActions">
        <ElButton class="projectPrimary" type="primary" :disabled="!canSubmit" @click="handleRecognize">{{ failure ? '重试识别' : '开始识别' }}</ElButton>
      </div>
    </div>
  </section>
</template>

<style scoped>
.resumeImport { width: 100%; }
.returnLink { margin-bottom: 12px; }
.importCard { box-sizing: border-box; width: min(100%, 860px); margin: 0 auto; padding: clamp(20px, 3vw, 36px); border-radius: 22px; background: #fff; box-shadow: var(--projectShadow); }
.importCard h2, .importCard p { margin: 0; }
.importCard h2 { font-size: 26px; }
.importCard h2 + p { color: var(--siteMuted); margin-top: 8px; }
.sectionIndex { color: var(--siteAccentHover); font-size: 13px; font-weight: 600; }
.dropzone { box-sizing: border-box; width: 100%; display: grid; gap: 10px; justify-items: center; place-content: center; min-height: 164px; margin: 20px 0 12px; padding: 16px; border: 1px dashed var(--siteLine); border-radius: 16px; background: var(--siteSurface); color: var(--siteText); cursor: pointer; font: inherit; }
.dropzone:is(:hover, :focus-visible), .dropzone.dragOver { border-color: var(--siteAccent); background: var(--siteSoftHover); }
.dropzone svg, .dropzone strong { color: var(--siteAccentHover); }
.dropzone small, .fileMeta small { color: var(--siteMuted); }
.fileCard, .importActions, .consent { display: flex; align-items: center; gap: 12px; }
.fileCard { justify-content: space-between; background: var(--siteSurface); border: 1px solid var(--siteLine); border-radius: 12px; padding: 8px 14px; }
.timeoutTip { display: flex; align-items: flex-start; gap: 8px; margin-top: 12px; padding: 10px 14px; border-radius: 12px; background: var(--siteSoftHover); color: var(--siteAccentHover); font-size: 13px; line-height: 1.55; }
.timeoutTip svg { flex-shrink: 0; margin-top: 2px; }
.fileMeta { display: grid; min-width: 0; overflow-wrap: anywhere; }
.importActions { flex-wrap: wrap; }
.consent { align-items: start; margin: 16px 0; color: var(--siteMuted); font-size: 14px; }
.consent input { margin-top: 5px; accent-color: var(--siteAccent); }
.importCard :deep(.el-alert) { margin-top: 10px; overflow-wrap: anywhere; }
.waitCard { text-align: center; min-height: 270px; align-content: center; }
.waitCard .importActions { justify-content: center; margin-top: 18px; }
.spinner { display: inline-block; border: 3px solid var(--siteSoftHover); border-top-color: var(--siteAccent); width: 38px; height: 38px; border-radius: 50%; margin-bottom: 12px; }
@media (prefers-reduced-motion: no-preference) { .spinner { animation: resumeSpin .9s linear infinite; } }
@keyframes resumeSpin { to { transform: rotate(360deg); } }
</style>
