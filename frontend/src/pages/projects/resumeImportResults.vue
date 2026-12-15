<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElButton } from 'element-plus'
import type { ResumeCandidate, ResumeResult } from '../../api/resumeApi'
import { projectFields } from './projectForm'

const props = defineProps<{ result: ResumeResult; capacity: number }>()
const emit = defineEmits<{ reupload: []; back: []; select: [projects: ResumeCandidate[]] }>()
const previewIndex = ref(0)
const checkedIndices = ref<number[]>([])
const preview = computed(() => props.result.projects[previewIndex.value])
const selectableCount = computed(() => Math.min(props.result.projects.length, props.capacity))
const allSelected = computed(() => selectableCount.value > 0 && checkedIndices.value.length >= selectableCount.value)
const warnings = computed(() => [
  props.result.unreadablePages.length ? `未读到文字：第 ${props.result.unreadablePages.join('、')} 页。` : '',
  props.result.ocrTimedOutPages.length ? `读取超时：第 ${props.result.ocrTimedOutPages.join('、')} 页。` : '',
  props.result.layoutReviewPages.length ? `版式待核对：第 ${props.result.layoutReviewPages.join('、')} 页。` : '',
].filter(Boolean))

/** 在本批导入上限内切换全选或清空勾选。 */
function toggleSelectAll() {
  if (allSelected.value) {
    checkedIndices.value = []
    return
  }
  checkedIndices.value = Array.from({ length: selectableCount.value }, (_, index) => index)
}

/** 保持候选的原文顺序，只提交已勾选的项目。 */
function importSelected() {
  const selected = props.result.projects.filter((_, index) => checkedIndices.value.includes(index))
  if (selected.length && selected.length <= props.capacity) emit('select', selected)
}
</script>

<template>
  <section aria-labelledby="resumeResultsTitle">
    <header class="resultsHeader">
      <h2 id="resumeResultsTitle" tabindex="-1">{{ result.projects.length ? '识别出候选项目' : '没有可导入的候选项目' }}</h2>
      <span v-if="result.projects.length" role="status">已选 {{ checkedIndices.length }} 项</span>
    </header>
    <div v-if="result.status === 'partial'" class="resultsNotice" role="status">
      <p>{{ result.projects.length ? '部分内容需要核对，可先导入已识别的项目。' : '未能完整提取项目结构，可参考下方片段重新整理后上传。' }}</p>
      <p v-for="warning in warnings" :key="warning">{{ warning }}</p>
    </div>
    <div v-if="preview" class="resultsLayout">
      <section class="resultPanel" aria-label="候选项目列表">
        <div class="panelHeading">
          <h3>候选项目</h3>
          <ElButton
            link
            type="primary"
            class="selectAllButton"
            :disabled="selectableCount === 0"
            @click="toggleSelectAll"
          >
            {{ allSelected ? '取消全选' : '全选' }}
          </ElButton>
        </div>
        <p class="panelNote">点击名称查看，勾选后才导入。</p>
        <ul class="candidateList">
          <li v-for="(candidate, index) in result.projects" :key="index" :class="{ currentCandidate: previewIndex === index }">
            <input
              v-model="checkedIndices"
              type="checkbox"
              :value="index"
              :aria-label="`选择 ${candidate.projectName}`"
              :disabled="!checkedIndices.includes(index) && checkedIndices.length >= capacity"
            />
            <button type="button" :aria-pressed="previewIndex === index" @click="previewIndex = index">
              {{ candidate.projectName }}
            </button>
            <small v-if="candidate.reviewFields.length">待确认</small>
          </li>
        </ul>
        <p class="panelNote">本批还可导入 {{ capacity }} 项。</p>
      </section>
      <section class="resultPanel" aria-label="项目字段预览">
        <h3>项目预览</h3>
        <p class="panelNote">项目标题来自第 {{ preview.titlePage }} 页。</p>
        <dl class="fieldPreview">
          <div v-for="field in projectFields" :key="field.key">
            <dt>{{ field.label }} <small v-if="preview.reviewFields.includes(field.key)">待确认</small></dt>
            <dd>{{ (field.key === 'techStack' ? preview.techStack.join('、') : preview[field.key]) || '未提取到内容' }}</dd>
          </div>
        </dl>
      </section>
    </div>
    <section v-if="result.unassigned.length" class="resultPanel fragmentPanel" aria-labelledby="resumeFragmentsTitle">
      <h3 id="resumeFragmentsTitle">待核对片段</h3>
      <p class="panelNote">下列原文未自动归入任何项目。</p>
      <ul class="fragmentList">
        <li v-for="(fragment, index) in result.unassigned" :key="index">
          <span>第 {{ fragment.page }} 页</span><p>{{ fragment.text }}</p>
        </li>
      </ul>
    </section>
    <footer class="resultFooter">
      <p class="panelNote">导入到表单，尚未保存。</p>
      <div class="resultActions">
        <ElButton @click="emit('reupload')">重新上传</ElButton>
        <ElButton v-if="result.projects.length" class="projectPrimary" type="primary" :disabled="!checkedIndices.length" @click="importSelected">
          导入已选项目（{{ checkedIndices.length }}）
        </ElButton>
      </div>
    </footer>
  </section>
</template>

<style scoped>
.resultsHeader, .resultFooter, .resultActions { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
.resultsHeader, .resultFooter { justify-content: space-between; }
.resultsHeader h2 { margin: 0; font-size: 26px; }
.resultsHeader span { padding: 6px 14px; border-radius: 999px; background: white; color: var(--siteMuted); }
.resultsNotice { padding: 12px 16px; border-radius: 14px; background: var(--siteSoftHover); color: var(--siteAccentHover); }
.resultsNotice p, h3 { margin: 0; }
.resultsLayout { display: grid; grid-template-columns: minmax(0, .9fr) minmax(0, 1.1fr); gap: 20px; align-items: start; }
.resultsNotice, .resultsLayout, .fragmentPanel, .resultFooter { margin-top: 18px; }
.resultPanel, .resultFooter { background: #fff; border-radius: 20px; padding: 20px 24px; box-shadow: var(--projectShadow); min-width: 0; }
.panelHeading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.selectAllButton { min-height: auto; padding: 4px 2px; font-size: 14px; }
.panelNote { color: var(--siteMuted); font-size: 13px; margin: 6px 0; }
.candidateList, .fragmentList { list-style: none; margin: 14px 0; padding: 0; }
.candidateList li { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 6px 10px; margin-bottom: 8px; border: 1px solid var(--siteLine); border-radius: 12px; }
.candidateList .currentCandidate { border-color: var(--siteAccent); background: var(--siteSoftHover); }
.candidateList input { accent-color: var(--siteAccent); }
.candidateList button { text-align: left; background: none; border: 0; padding: 8px 0; cursor: pointer; color: inherit; font: inherit; overflow-wrap: anywhere; }
.candidateList small, .fieldPreview small { color: #8a510e; font-size: 12px; }
.fieldPreview { margin-bottom: 0; }
.fieldPreview div + div, .fragmentList li + li { border-top: 1px solid var(--siteLine); margin-top: 10px; padding-top: 10px; }
.fieldPreview dt { font-size: 13px; font-weight: 600; }
.fieldPreview dd, .fragmentList p { margin: 4px 0 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.fragmentList span { font-size: 13px; color: var(--siteAccentHover); }
@media (max-width: 1024px) { .resultsLayout { grid-template-columns: minmax(0, 1fr); } }
</style>
