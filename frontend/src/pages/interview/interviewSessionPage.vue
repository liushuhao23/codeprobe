<script setup lang="ts">
import { ElAlert, ElButton, ElDialog } from 'element-plus'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import type { PointsAccountView } from '../../api/pointsApi'
import {
  createIdempotencyKey, fetchSessionDetail, fetchSessionTurns, rewindSession, SessionApiError,
  startSessionStream, submitSessionActionStream,
  type SeniorityBand, type SessionTurnItem, type SessionView,
} from '../../api/sessionApi'
import PointsDrawer from '../../components/pointsDrawer.vue'
import SiteFooter from '../../components/siteFooter.vue'
import '../projects/projectWorkspace.css'

const props = defineProps<{ projectId?: string; sessionId?: string }>()
const route = useRoute()
const router = useRouter()
const pointsAccount = ref<PointsAccountView | null>(null)

/** 三档前端经验深度选项。 */
const seniorityOptions: { value: SeniorityBand; label: string }[] = [
  { value: 'mid_2_5', label: '2–5 年' },
  { value: 'senior_5_10', label: '5–10 年' },
  { value: 'staff_10_plus', label: '10 年+' },
]

/** 追问意图标签的中文映射。 */
const intentLabels: Record<string, string> = {
  main: '主问题',
  deepen: '深入追问',
  clarify: '细节澄清',
  downgrade: '基础核实',
  stretch: '进阶探顶',
}

/** 结束原因的中文说明映射。 */
const stopReasonLabels: Record<string, string> = {
  natural: '已完成本场全部核心考察主题',
  userFinished: '你已提前结束本场深度诊断',
  maxQuestions: '已达到本场最大提问轮次上限',
  budgetExhausted: '已达到本场模型调用上限并自动收口',
}

const session = ref<SessionView | null>(null)
const turns = ref<SessionTurnItem[]>([])
const selectedBand = ref<SeniorityBand>('mid_2_5')
const answerText = ref('')
const isHistoryOpen = ref(false)
const isFinishDialogOpen = ref(false)
const isLoading = ref(false)
const isStreaming = ref(false)
const isRewinding = ref(false)
const streamStageText = ref('')
const streamingQuestionText = ref('')
const errorMessage = ref('')
const needsLogin = ref(false)
let activeController: AbortController | undefined

interface SessionReportState {
  sessionId: string
  isHistoryOpen: boolean
  pageScrollTop: number
}

const isCompleted = computed(() => session.value?.status === 'completed')
const completedTurns = computed(() => turns.value.filter(item => item.answerStatus !== 'pending'))
const activeTopicId = computed(() => session.value?.pendingQuestion?.topicId ?? null)
const displayedQuestionText = computed(() => {
  if (isStreaming.value && streamingQuestionText.value) return streamingQuestionText.value
  return session.value?.pendingQuestion?.text ?? ''
})
const canSubmitAnswer = computed(() => (
  Boolean(session.value?.pendingQuestion && answerText.value.trim() && !isLoading.value && !isStreaming.value && !isRewinding.value)
))
const canRewind = computed(() => (
  Boolean(session.value && !isCompleted.value && completedTurns.value.length > 0 && !isLoading.value && !isStreaming.value && !isRewinding.value)
))

/** 根据当前会话与题号构造本地草稿缓存键，防止误刷新丢失正在输入的回答。 */
function draftStorageKey(sessionId: string, questionId: string): string {
  return `codeprobe:draft:${sessionId}:${questionId}`
}

/** 从浏览器本地存储恢复当前题目的未发送草稿。 */
function restoreAnswerDraft(currentSession: SessionView | null) {
  if (!currentSession?.pendingQuestion) {
    answerText.value = ''
    return
  }
  try {
    const saved = window.localStorage.getItem(
      draftStorageKey(currentSession.sessionId, currentSession.pendingQuestion.questionId),
    )
    answerText.value = saved ?? ''
  } catch {
    answerText.value = ''
  }
}

/** 清理已提交或已跳过题目的本地草稿。 */
function clearAnswerDraft(sessionId: string, questionId: string) {
  try {
    window.localStorage.removeItem(draftStorageKey(sessionId, questionId))
  } catch {
    // 浏览器禁用本地存储时静默忽略。
  }
}

watch(answerText, (value) => {
  const current = session.value
  if (!current?.pendingQuestion) return
  try {
    const key = draftStorageKey(current.sessionId, current.pendingQuestion.questionId)
    if (value) window.localStorage.setItem(key, value)
    else window.localStorage.removeItem(key)
  } catch {
    // 存储受限时忽略。
  }
})

/** 获取左侧脉络主题卡片的状态徽标。 */
function getTopicBadge(topicId: string, status: string): { label: string; cls: string } {
  if (status === 'completed') return { label: '已收口', cls: 'badgeGreen' }
  if (status === 'skipped') return { label: '已跳过', cls: 'badgeNeutral' }
  if (activeTopicId.value === topicId) return { label: '深挖中', cls: 'badgeBlue' }
  return { label: '待展开', cls: 'badgeNeutral' }
}

/** 取消当前进行中的流式或只读请求。 */
function abortActiveRequest() {
  activeController?.abort()
  activeController = undefined
}

/** 拉取本场会话历史问答列表，用于顶部折叠回看与结束态汇总。 */
async function refreshTurns(sessionId: string, signal: AbortSignal) {
  try {
    turns.value = await fetchSessionTurns(sessionId, signal)
  } catch {
    // 历史拉取失败不阻塞当前待答题作答。
  }
}

/** 启动新会话或自动恢复项目进行中会话（SSE 流式接收首题）。 */
async function loadOrStartByProject(projectId: string, options?: { forceNew?: boolean }) {
  const forceNew = options?.forceNew ?? false
  abortActiveRequest()
  const controller = new AbortController()
  activeController = controller
  isLoading.value = true
  isStreaming.value = true
  errorMessage.value = ''
  needsLogin.value = false
  streamStageText.value = '正在准备项目深度诊断…'
  streamingQuestionText.value = ''
  try {
    const view = await startSessionStream(
      {
        projectId,
        seniorityBand: selectedBand.value,
        idempotencyKey: createIdempotencyKey('start'),
        forceNew,
      },
      {
        onStage: (_stage, message) => { streamStageText.value = message },
        onDelta: (chunk) => { streamingQuestionText.value += chunk },
      },
      controller.signal,
    )
    if (controller.signal.aborted) return
    session.value = view
    selectedBand.value = view.seniorityBand
    restoreAnswerDraft(view)
    await refreshTurns(view.sessionId, controller.signal)
    if (route.name !== 'sessionDetail' || route.params.sessionId !== view.sessionId) {
      await router.replace({ name: 'sessionDetail', params: { sessionId: view.sessionId } })
    }
  } catch (error) {
    if (controller.signal.aborted) return
    needsLogin.value = error instanceof SessionApiError && error.status === 401
    errorMessage.value = error instanceof SessionApiError ? error.message : '暂时无法启动深度诊断，请重试。'
  } finally {
    if (activeController === controller) {
      isLoading.value = false
      isStreaming.value = false
      streamStageText.value = ''
      streamingQuestionText.value = ''
    }
  }
}

/** 通过 sessionId 只读恢复会话进度（刷新页面零重复调用模型）。 */
async function loadExistingSession(sessionId: string) {
  abortActiveRequest()
  const controller = new AbortController()
  activeController = controller
  isLoading.value = true
  errorMessage.value = ''
  needsLogin.value = false
  try {
    const view = await fetchSessionDetail(sessionId, controller.signal)
    if (controller.signal.aborted) return
    session.value = view
    selectedBand.value = view.seniorityBand
    restoreAnswerDraft(view)
    await refreshTurns(view.sessionId, controller.signal)
  } catch (error) {
    if (controller.signal.aborted) return
    needsLogin.value = error instanceof SessionApiError && error.status === 401
    errorMessage.value = error instanceof SessionApiError ? error.message : '暂时无法读取诊断会话，请重试。'
  } finally {
    if (activeController === controller) isLoading.value = false
  }
}

/** 统一以 SSE 流式提交回答、跳过本题或提前结束。 */
async function executeAction(action: 'answer' | 'skip' | 'finish') {
  const current = session.value
  if (!current || isStreaming.value || isLoading.value) return
  if (action === 'answer' && !answerText.value.trim()) return

  const submittedQuestionId = current.pendingQuestion?.questionId
  const submittedText = answerText.value.trim()
  abortActiveRequest()
  const controller = new AbortController()
  activeController = controller
  isStreaming.value = true
  errorMessage.value = ''
  isFinishDialogOpen.value = false
  streamStageText.value = action === 'answer'
    ? '正在分析你的回答要点…'
    : (action === 'skip' ? '正在切换下一主题…' : '正在收口本场诊断…')
  streamingQuestionText.value = ''

  try {
    const updated = await submitSessionActionStream(
      current.sessionId,
      {
        action,
        expectedVersion: current.version,
        idempotencyKey: createIdempotencyKey(action),
        questionId: action === 'finish' ? undefined : submittedQuestionId,
        answerText: action === 'answer' ? submittedText : undefined,
      },
      {
        onStage: (_stage, message) => { streamStageText.value = message },
        onDelta: (chunk) => { streamingQuestionText.value += chunk },
      },
      controller.signal,
    )
    if (controller.signal.aborted) return
    if (submittedQuestionId) clearAnswerDraft(current.sessionId, submittedQuestionId)
    session.value = updated
    restoreAnswerDraft(updated)
    await refreshTurns(updated.sessionId, controller.signal)
  } catch (error) {
    if (controller.signal.aborted) return
    needsLogin.value = error instanceof SessionApiError && error.status === 401
    errorMessage.value = error instanceof SessionApiError ? error.message : '提交失败，你的回答仍保留，请重试。'
  } finally {
    if (activeController === controller) {
      isStreaming.value = false
      streamStageText.value = ''
      streamingQuestionText.value = ''
    }
  }
}

/** 返回上一题重新编辑：回溯到上一题并自动把原回答回填到输入框。 */
async function handleRewind() {
  const current = session.value
  if (!current || !canRewind.value) return
  const discardedQuestionId = current.pendingQuestion?.questionId
  abortActiveRequest()
  const controller = new AbortController()
  activeController = controller
  isRewinding.value = true
  errorMessage.value = ''
  try {
    const updated = await rewindSession(
      current.sessionId,
      {
        expectedVersion: current.version,
        idempotencyKey: createIdempotencyKey('rewind'),
      },
      controller.signal,
    )
    if (controller.signal.aborted) return
    if (discardedQuestionId) clearAnswerDraft(current.sessionId, discardedQuestionId)
    session.value = updated
    // 优先回填服务端带回的上一题原回答，方便用户直接补充修改。
    answerText.value = updated.draftAnswerText ?? ''
    await refreshTurns(updated.sessionId, controller.signal)
  } catch (error) {
    if (controller.signal.aborted) return
    needsLogin.value = error instanceof SessionApiError && error.status === 401
    errorMessage.value = error instanceof SessionApiError ? error.message : '返回上一题失败，请重试。'
  } finally {
    if (activeController === controller) isRewinding.value = false
  }
}

/** 一旦已提交第 1 题（或本场已结束），锁定当前工作年限档位，避免误点丢失进度或混用考察标准。 */
const isBandLocked = computed(() => (
  isCompleted.value || completedTurns.value.length > 0 || (session.value?.currentTurnNumber ?? 0) > 1
))

/** 切换经验档位时为当前项目重新开启一场对应深度的诊断（仅第 1 题提交前允许）。 */
function handleBandSwitch(band: SeniorityBand) {
  if (band === selectedBand.value || isStreaming.value || isLoading.value || isBandLocked.value) return
  selectedBand.value = band
  const targetProjectId = session.value?.projectId || props.projectId
  if (targetProjectId) void loadOrStartByProject(targetProjectId, { forceNew: true })
}

/** 重试当前页面加载。 */
function handleRetry() {
  if (props.sessionId) void loadExistingSession(props.sessionId)
  else if (props.projectId) void loadOrStartByProject(props.projectId)
}

/** 报告返回时只恢复会话展示状态，不改变答题进度。 */
function saveReportReturnState() {
  if (!session.value) return
  const sessionReportState: SessionReportState = {
    sessionId: session.value.sessionId,
    isHistoryOpen: isHistoryOpen.value,
    pageScrollTop: window.scrollY,
  }
  window.history.replaceState({ ...window.history.state, sessionReportState }, '')
}

async function restoreSessionFromReport(sessionId: string, saved?: SessionReportState) {
  if (saved?.sessionId === sessionId) isHistoryOpen.value = saved.isHistoryOpen
  await loadExistingSession(sessionId)
  const controller = activeController
  if (saved?.sessionId !== sessionId || session.value?.sessionId !== sessionId || errorMessage.value) return
  await nextTick()
  if (controller && !controller.signal.aborted && controller === activeController) {
    window.scrollTo({ top: saved.pageScrollTop, behavior: 'instant' })
  }
}

onMounted(() => {
  if (props.sessionId) void restoreSessionFromReport(props.sessionId, window.history.state?.sessionReportState)
  else if (props.projectId) void loadOrStartByProject(props.projectId)
})
onUnmounted(abortActiveRequest)
</script>

<template>
  <div class="sitePage productTheme projectWorkspace diagnosisPage">
    <a class="workspaceSkip" href="#diagnosisMain">跳至主要内容</a>

    <header class="workspaceHeader topbar">
      <div class="workspaceWidth topbarInner">
        <div class="topbarLeft">
          <RouterLink class="backLink" :to="{ name: 'projectList' }">← 返回简历与项目</RouterLink>
          <span class="topbarDivider" aria-hidden="true"></span>
          <h1 class="projectTitle">{{ session?.projectName || '项目深度诊断' }}</h1>
          <div
            class="bandSwitch"
            role="group"
            aria-label="选择考察经验档位"
            :title="isBandLocked ? '本场已开始作答，工作年限档位已锁定' : '在提交第 1 题前可切换考察工作年限'"
          >
            <button
              v-for="option in seniorityOptions"
              :key="option.value"
              type="button"
              class="bandBtn"
              :class="{ isActive: selectedBand === option.value }"
              :disabled="isLoading || isStreaming || isBandLocked"
              @click="handleBandSwitch(option.value)"
            >
              {{ option.label }}
            </button>
          </div>
        </div>
        <div class="topbarRight">
          <PointsDrawer @loaded="pointsAccount = $event" />
          <span v-if="session" class="progressPill">
            第 <b>{{ session.currentTurnNumber }}</b> / {{ session.maxQuestions }} 题
          </span>
          <ElButton
            v-if="session && !isCompleted"
            round
            size="small"
            :disabled="isStreaming || isLoading"
            @click="isFinishDialogOpen = true"
          >
            提前结束
          </ElButton>
        </div>
      </div>
    </header>

    <main id="diagnosisMain" class="workspaceWidth workspaceMain" tabindex="-1">
      <div v-if="errorMessage" class="workspacePanel stateCard">
        <ElAlert :title="errorMessage" type="error" :closable="false" show-icon />
        <div class="stateActions">
          <ElButton v-if="needsLogin" class="workspacePrimary" :tag="RouterLink" :to="{ name: 'auth' }">去登录</ElButton>
          <ElButton v-else @click="handleRetry">重试</ElButton>
          <ElButton link :tag="RouterLink" :to="{ name: 'projectList' }">返回简历与项目</ElButton>
        </div>
      </div>

      <div v-else-if="isLoading && !session" class="workspacePanel stateCard" role="status">
        <span class="streamSpinner" aria-hidden="true"></span>
        <h2>正在开启深度诊断</h2>
        <p class="stageHint">{{ streamStageText || '正在准备本场考察主题与首道问题…' }}</p>
        <p v-if="streamingQuestionText" class="streamingPreview">{{ streamingQuestionText }}<span class="streamCursor"></span></p>
      </div>

      <div v-else-if="session" class="diagnosisLayout">
        <!-- 左侧：本场深挖脉络（不含任何 Token 账单信息） -->
        <aside class="workspacePanel outlinePanel" aria-label="本场深挖脉络">
          <header class="outlineHeader">
            <h2>本场深挖脉络</h2>
            <p>按项目核心技术声明逐层追问</p>
          </header>
          <ol class="topicList">
            <li
              v-for="topic in session.topics"
              :key="topic.topicId"
              class="topicCard"
              :class="{ isCurrent: activeTopicId === topic.topicId && !isCompleted }"
            >
              <div class="topicCardHead">
                <strong>{{ topic.criterionName }}</strong>
                <span class="statusBadge" :class="getTopicBadge(topic.topicId, topic.status).cls">
                  {{ getTopicBadge(topic.topicId, topic.status).label }}
                </span>
              </div>
              <p class="topicClaim">{{ topic.claimText }}</p>
            </li>
          </ol>
        </aside>

        <!-- 右侧：沉浸式单题对话或结束态 -->
        <section class="dialogueColumn" aria-label="深度诊断对话区">
          <!-- 历史问答折叠区 -->
          <div v-if="completedTurns.length" class="workspacePanel historyPanel">
            <button
              type="button"
              class="historyToggle"
              :aria-expanded="isHistoryOpen"
              @click="isHistoryOpen = !isHistoryOpen"
            >
              <span>历史问答记录（已完成 {{ completedTurns.length }} 轮）</span>
              <span class="toggleText">{{ isHistoryOpen ? '收起' : '展开查看' }}</span>
            </button>
            <ol v-if="isHistoryOpen" class="historyList">
              <li v-for="turn in completedTurns" :key="turn.turnId" class="historyItem">
                <div class="historyItemHead">
                  <span class="turnTag">第 {{ turn.turnNumber }} 题</span>
                  <span v-if="turn.answerStatus === 'skipped'" class="statusBadge badgeNeutral">已跳过</span>
                  <span v-else-if="turn.answerStatus === 'answered'" class="statusBadge badgeNeutral">已作答</span>
                </div>
                <p class="historyQuestion">{{ turn.questionText }}</p>
                <p v-if="turn.answerText" class="historyAnswer">{{ turn.answerText }}</p>
              </li>
            </ol>
          </div>

          <!-- 已结束态卡片 -->
          <article v-if="isCompleted" class="workspacePanel completedCard" aria-labelledby="completedTitle">
            <span class="statusBadge badgeGreen">本场深度诊断已结束</span>
            <h2 id="completedTitle">{{ stopReasonLabels[session.stopReason || 'natural'] || '本场深度诊断已收口' }}</h2>
            <p class="completedSub">
              共完成 {{ completedTurns.length }} 轮问答，覆盖 {{ session.topics.length }} 个技术主题。问答过程不扣积分，前往报告页可按最新报价解锁完整证据评级、逐题回答引证与改进路线（基准原价 {{ pointsAccount?.reportBasePoints ?? 10 }} 积分，支持限时优惠，交付失败自动原路退分）。
            </p>
            <div class="completedActions">
              <ElButton
                class="workspacePrimary"
                :tag="RouterLink"
                :to="{ name: 'sessionReport', params: { sessionId: session.sessionId } }"
                @click="saveReportReturnState"
              >
                前往解锁 / 查看报告
              </ElButton>
              <ElButton
                class="secondaryAction"
                @click="loadOrStartByProject(session.projectId, { forceNew: true })"
              >
                再来一场深度诊断
              </ElButton>
              <ElButton class="secondaryAction" :tag="RouterLink" :to="{ name: 'projectList' }">
                返回简历与项目
              </ElButton>
            </div>
          </article>

          <!-- 当前待答题主卡片 + 作答区 -->
          <template v-else>
            <article class="workspacePanel questionCard" aria-live="polite">
              <div class="questionMeta">
                <span class="topicPill">{{ session.pendingQuestion?.topicName || '当前主题' }}</span>
                <span class="intentPill">
                  {{ intentLabels[session.pendingQuestion?.intent || 'main'] || '深度追问' }}
                </span>
                <span class="turnLabel">第 {{ session.pendingQuestion?.turnNumber || session.currentTurnNumber }} 题</span>
              </div>

              <div v-if="isStreaming && !streamingQuestionText" class="streamingStatus" role="status">
                <span class="streamSpinner smallSpinner" aria-hidden="true"></span>
                <span>{{ streamStageText || '正在生成下一道追问…' }}</span>
              </div>
              <p v-else class="questionText">
                {{ displayedQuestionText }}<span v-if="isStreaming" class="streamCursor"></span>
              </p>
            </article>

            <section class="workspacePanel answerCard" aria-label="作答区域">
              <textarea
                v-model="answerText"
                class="answerTextarea"
                rows="6"
                maxlength="6000"
                :disabled="isStreaming || isLoading || isRewinding"
                placeholder="结合你在项目中的真实做法、代码结构、方案取舍或排查过程作答…（输入内容自动暂存，刷新不丢失）"
              ></textarea>
              <div class="answerFooter">
                <div class="answerSecondaryActions">
                  <button
                    v-if="completedTurns.length > 0"
                    type="button"
                    class="rewindBtn"
                    :disabled="!canRewind"
                    @click="handleRewind"
                  >
                    {{ isRewinding ? '正在返回上一题…' : '← 返回上一题修改' }}
                  </button>
                  <button
                    type="button"
                    class="skipBtn"
                    :disabled="isStreaming || isLoading || isRewinding"
                    @click="executeAction('skip')"
                  >
                    这题没印象，跳过本题
                  </button>
                </div>
                <div class="answerSubmitGroup">
                  <span class="charCount">{{ answerText.length }} / 6000</span>
                  <ElButton
                    class="workspacePrimary"
                    :disabled="!canSubmitAnswer"
                    :loading="isStreaming"
                    @click="executeAction('answer')"
                  >
                    {{ isStreaming ? '分析中…' : '提交回答' }}
                  </ElButton>
                </div>
              </div>
            </section>
          </template>
        </section>
      </div>

      <!-- 提前结束二次确认弹窗 -->
      <ElDialog
        v-model="isFinishDialogOpen"
        title="提前结束本场诊断"
        width="min(420px, calc(100vw - 32px))"
        :close-on-click-modal="!isStreaming"
      >
        <p class="dialogText">当前未作答的题目不会计为错误，系统会保留你已提交的全部回答并收口本场诊断。确认现在结束吗？</p>
        <template #footer>
          <ElButton :disabled="isStreaming" @click="isFinishDialogOpen = false">继续作答</ElButton>
          <ElButton type="primary" :loading="isStreaming" @click="executeAction('finish')">确认结束</ElButton>
        </template>
      </ElDialog>
    </main>
    <SiteFooter />
  </div>
</template>

<style scoped>
.topbar {
  background: rgba(245, 245, 247, 0.78);
  border-bottom: 1px solid rgba(0, 0, 0, 0.06);
}
.topbarInner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 16px;
  min-height: 68px;
  padding-block: 10px;
}
.topbarLeft, .topbarRight { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; min-width: 0; }
.backLink { color: var(--siteMuted); font-size: 14px; font-weight: 500; text-decoration: none; white-space: nowrap; }
.backLink:hover { color: var(--siteText); }
.topbarDivider { width: 1px; height: 18px; background: var(--siteLine); }
.projectTitle { margin: 0; font-size: 16px; font-weight: 600; color: var(--siteText); }

.bandSwitch { display: inline-flex; padding: 3px; border-radius: 999px; background: rgba(0, 0, 0, 0.06); gap: 2px; }
.bandBtn {
  border: 0; background: transparent; cursor: pointer; padding: 6px 12px; border-radius: 999px;
  font-size: 13px; color: var(--siteMuted); transition: background-color .15s ease, color .15s ease;
}
.bandBtn:hover:not(:disabled) { color: var(--siteText); }
.bandBtn.isActive { background: #fff; color: var(--siteText); font-weight: 600; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.14); }
.bandBtn:disabled { opacity: .6; cursor: not-allowed; }

.progressPill {
  padding: 7px 14px; border-radius: 999px; background: rgba(0, 0, 0, 0.055);
  color: var(--siteMuted); font-size: 13px; white-space: nowrap;
}
.progressPill b { color: var(--siteText); font-weight: 600; }

.stateCard { max-width: 680px; margin: 36px auto 0; padding: 32px 28px; text-align: center; }
.stateCard h2 { margin: 12px 0 8px; font-size: 22px; }
.stageHint { margin: 0; color: var(--siteMuted); font-size: 15px; }
.streamingPreview { margin: 18px 0 0; text-align: left; font-size: 16px; line-height: 1.7; color: var(--siteText); }
.stateActions { display: flex; align-items: center; justify-content: center; flex-wrap: wrap; gap: 12px; margin-top: 18px; }
.stateActions :deep(.el-button) { text-decoration: none; }

.diagnosisLayout {
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  gap: 22px;
  align-items: start;
}
.outlinePanel { padding: 20px; position: sticky; top: 88px; }
.outlineHeader h2 { margin: 0; font-size: 17px; }
.outlineHeader p { margin: 4px 0 0; color: var(--siteMuted); font-size: 13px; }
.topicList { list-style: none; margin: 16px 0 0; padding: 0; display: grid; gap: 12px; }
.topicCard {
  padding: 14px; border-radius: 16px; border: 1px solid var(--siteLine);
  background: #fff; transition: border-color .15s ease, box-shadow .15s ease;
}
.topicCard.isCurrent { border-color: var(--siteAccent); box-shadow: 0 0 0 3px rgba(0, 113, 227, 0.1); }
.topicCardHead { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.topicCardHead strong { font-size: 14px; color: var(--siteText); }
.topicClaim { margin: 8px 0 0; font-size: 13px; color: var(--siteMuted); line-height: 1.55; }
.topicTags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.angleChip { font-size: 12px; padding: 2px 8px; border-radius: 8px; }
.coveredChip { background: #e7f6ec; color: #1f7a3d; }
.gapChip { background: #fff7e6; color: #935200; }

.statusBadge {
  display: inline-flex; align-items: center; padding: 3px 10px; border-radius: 999px;
  font-size: 12px; font-weight: 600; white-space: nowrap;
}
.badgeGreen { background: #e7f6ec; color: #1f7a3d; }
.badgeAmber { background: #fff7e6; color: #935200; }
.badgeRed { background: #fff1f0; color: #cf1322; }
.badgeBlue { background: #eaf2fd; color: #0062c4; }
.badgeNeutral { background: rgba(0, 0, 0, 0.06); color: var(--siteMuted); }

.dialogueColumn { display: grid; gap: 16px; min-width: 0; }
.historyPanel { padding: 14px 20px; }
.historyToggle {
  width: 100%; display: flex; align-items: center; justify-content: space-between;
  border: 0; background: none; padding: 4px 0; cursor: pointer; color: var(--siteText);
  font-size: 14px; font-weight: 600;
}
.toggleText { color: var(--siteAccentHover); font-weight: 500; font-size: 13px; }
.historyList { list-style: none; margin: 14px 0 0; padding: 14px 0 0; border-top: 1px solid var(--siteLine); display: grid; gap: 14px; }
.historyItem { display: grid; gap: 6px; }
.historyItem + .historyItem { padding-top: 14px; border-top: 1px dashed var(--siteLine); }
.historyItemHead { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.turnTag { font-size: 12px; color: var(--siteMuted); font-weight: 600; }
.historyQuestion { margin: 0; font-size: 14px; font-weight: 600; color: var(--siteText); }
.historyAnswer { margin: 0; padding: 10px 12px; border-radius: 12px; background: var(--siteSurface); font-size: 14px; color: var(--siteText); white-space: pre-wrap; }
.historyRationale { margin: 0; font-size: 13px; color: var(--siteMuted); }

.summaryBanner {
  padding: 12px 16px; border-radius: 14px; background: #eaf2fd; color: #0062c4;
  font-size: 14px; line-height: 1.55;
}

.questionCard { padding: 24px 26px; }
.questionMeta { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.topicPill { padding: 4px 12px; border-radius: 999px; background: #eaf2fd; color: #0062c4; font-size: 13px; font-weight: 600; }
.intentPill { padding: 4px 10px; border-radius: 999px; background: rgba(0, 0, 0, 0.055); color: var(--siteMuted); font-size: 12px; font-weight: 500; }
.turnLabel { margin-left: auto; font-size: 13px; color: var(--siteMuted); }
.questionText { margin: 0; font-size: 18px; line-height: 1.7; color: var(--siteText); white-space: pre-wrap; }

.streamingStatus { display: flex; align-items: center; gap: 10px; color: var(--siteMuted); font-size: 15px; padding: 10px 0; }
.streamSpinner {
  display: inline-block; width: 32px; height: 32px; border-radius: 50%;
  border: 3px solid #eaf2fd; border-top-color: var(--siteAccent);
  animation: spin .85s linear infinite;
}
.smallSpinner { width: 18px; height: 18px; border-width: 2px; }
.streamCursor {
  display: inline-block; width: 2px; height: 1.1em; margin-left: 3px;
  vertical-align: text-bottom; background: var(--siteAccent);
  animation: blink 1s steps(1) infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }
@keyframes blink { 50% { opacity: 0; } }

.answerCard { padding: 20px 22px; display: grid; gap: 14px; }
.answerTextarea {
  width: 100%; box-sizing: border-box; resize: vertical; min-height: 148px;
  padding: 14px 16px; border: 1px solid var(--siteLine); border-radius: 16px;
  background: var(--siteSurface); color: var(--siteText); font: inherit; font-size: 15px; line-height: 1.65;
}
.answerTextarea:focus { outline: none; border-color: var(--siteAccent); background: #fff; }
.answerFooter { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.answerSecondaryActions { display: flex; align-items: center; flex-wrap: wrap; gap: 16px; }
.rewindBtn {
  border: 0; background: none; padding: 6px 4px; color: var(--siteAccent);
  font: inherit; font-size: 14px; font-weight: 500; cursor: pointer;
}
.rewindBtn:hover:not(:disabled) { text-decoration: underline; }
.rewindBtn:disabled { opacity: .5; cursor: not-allowed; }
.skipBtn {
  border: 0; background: none; padding: 6px 4px; color: var(--siteMuted);
  font: inherit; font-size: 14px; cursor: pointer;
}
.skipBtn:hover:not(:disabled) { color: var(--siteText); text-decoration: underline; }
.skipBtn:disabled { opacity: .5; cursor: not-allowed; }
.answerSubmitGroup { display: flex; align-items: center; gap: 14px; }
.charCount { font-size: 13px; color: var(--siteMuted); font-variant-numeric: tabular-nums; }

.completedCard { padding: 30px 28px; display: grid; gap: 12px; justify-items: start; }
.completedCard h2 { margin: 4px 0 0; font-size: 22px; }
.completedSub { margin: 0; color: var(--siteMuted); line-height: 1.65; }
.completedActions { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin-top: 8px; }
.completedActions :deep(.el-button + .el-button),
.stateActions :deep(.el-button + .el-button) { margin-left: 0; }
.secondaryAction.el-button {
  min-height: 46px;
  padding-inline: 22px;
  border-radius: 999px;
  text-decoration: none;
  font-weight: 500;
}
.dialogText { margin: 0; line-height: 1.65; color: var(--siteText); }

@media (max-width: 960px) {
  .diagnosisLayout { grid-template-columns: minmax(0, 1fr); }
  .outlinePanel { position: static; }
  .questionText { font-size: 17px; }
}
</style>
