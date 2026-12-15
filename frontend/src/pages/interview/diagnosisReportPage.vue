<script setup lang="ts">
import { ElAlert, ElButton } from 'element-plus'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { fetchRechargePackages } from '../../api/paymentApi'
import {
  PointsApiError, unlockSessionReport, type ReportUnlockQuote,
} from '../../api/pointsApi'
import {
  createIdempotencyKey, fetchSessionReport, retrySessionReport, SessionApiError,
  type ActionPriority, type DiagnosisReportView, type ReportGrade, type ReportStatusResponse,
  type SeniorityBand,
} from '../../api/sessionApi'
import PointsDrawer from '../../components/pointsDrawer.vue'
import SiteFooter from '../../components/siteFooter.vue'
import ReportQuestionFindings from './reportQuestionFindings.vue'
import '../projects/projectWorkspace.css'

const props = defineProps<{ sessionId?: string }>()
const route = useRoute()
const router = useRouter()

const reportState = ref<ReportStatusResponse | null>(null)
const isLoading = ref(false)
const isUnlocking = ref(false)
const isRetrying = ref(false)
const isUpgradingFallback = ref(false)
const errorMessage = ref('')
const quoteNotice = ref('')
const needsLogin = ref(false)
const isRechargeEnabled = ref(false)
const pointsDrawerRef = ref<InstanceType<typeof PointsDrawer> | null>(null)
let activeController: AbortController | undefined
let pollTimer: number | null = null

const bandLabels: Record<SeniorityBand, string> = {
  mid_2_5: '2–5 年',
  senior_5_10: '5–10 年',
  staff_10_plus: '10 年+',
}

const gradeMeta: Record<ReportGrade, { char: string; label: string; cls: string }> = {
  excellent: { char: '优', label: '表现扎实', cls: 'tierYou' },
  good: { char: '良', label: '整体良好', cls: 'tierLiang' },
  fair: { char: '中', label: '尚待补齐', cls: 'tierMid' },
  poor: { char: '差', label: '存在偏差', cls: 'tierPoor' },
  unverified: { char: '未验证', label: '覆盖不足', cls: 'tierNone' },
}

const ladderTiers: { key: ReportGrade; label: string; cls: string }[] = [
  { key: 'poor', label: '差', cls: 'tierPoor' },
  { key: 'fair', label: '中', cls: 'tierMid' },
  { key: 'good', label: '良', cls: 'tierLiang' },
  { key: 'excellent', label: '优', cls: 'tierYou' },
]

const coverageMeta: Record<string, { label: string; cls: string }> = {
  adequate: { label: '全部覆盖', cls: 'badgeGood' },
  partial: { label: '部分覆盖', cls: 'badgePartial' },
  insufficient: { label: '覆盖不足', cls: 'badgeNeutral' },
}

const priorityMeta: Record<ActionPriority, { label: string; cls: string }> = {
  high: { label: '高优先级', cls: 'prioHigh' },
  medium: { label: '中优先级', cls: 'prioMid' },
  consolidate: { label: '巩固建议', cls: 'prioSolid' },
}

const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hour12: false,
})

const currentSessionId = computed(() => (
  props.sessionId || (typeof route.params.sessionId === 'string' ? route.params.sessionId : '')
))

const reportSource = computed(() => {
  if (route.name !== 'sessionReport') return null
  const back = router.options.history.state.back
  if (typeof back !== 'string' || !back.startsWith('/') || back.startsWith('//')) return null
  const previous = router.resolve(back)
  if (previous.name === 'projectList') return previous.name
  if (previous.name === 'sessionDetail' && previous.params.sessionId === currentSessionId.value) return previous.name
  return null
})
const returnLabel = computed(() => reportSource.value === 'sessionDetail' ? '返回诊断会话' : '返回简历与项目')

/** 有可识别来源时回到同一历史条目，否则使用站内安全默认入口。 */
function returnFromReport() {
  if (reportSource.value) router.back()
  else void router.push({ name: 'projectList' })
}

/** 从 7 态响应中安全提取报告正文（仅 ready 与 insufficientCoverage 包含 report）。 */
const report = computed<DiagnosisReportView | null>(() => reportState.value?.report ?? null)
const preview = computed(() => reportState.value?.preview ?? null)
const activeQuote = computed<ReportUnlockQuote | null>(() => reportState.value?.quote ?? null)
const accessStatus = computed(() => reportState.value?.status ?? null)

const headerProjectName = computed(() => (
  report.value?.projectSnapshot.projectName || preview.value?.projectName || '深度诊断证据报告'
))

const headerBand = computed<SeniorityBand | null>(() => (
  report.value?.seniorityBand || preview.value?.seniorityBand || null
))

const overallGradeInfo = computed(() => (
  gradeMeta[report.value?.summary.overallGrade || 'unverified']
))

const coverageInfo = computed(() => (
  coverageMeta[report.value?.coverageStatus || 'partial'] || coverageMeta.partial
))

const formattedTime = computed(() => (
  report.value?.updatedAt ? dateFormat.format(new Date(report.value.updatedAt)).replace(/\//g, '-') : ''
))

/** 判断当前报价是否为 0 积分免费解锁。 */
const isFreeUnlock = computed(() => activeQuote.value?.paidPoints === 0)

/** 计算报告解锁主按钮文案：0 积分时统一展示「免费解锁」。 */
const unlockButtonLabel = computed(() => {
  const quote = activeQuote.value
  if (!quote) return '确认解锁报告'
  if (isUnlocking.value) return '正在确认解锁…'
  if (isFreeUnlock.value) return '免费解锁'
  return `确认消耗 ${quote.paidPoints} 积分解锁报告`
})

function abortActive() {
  activeController?.abort()
  activeController = undefined
}

function stopPolling() {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}

function schedulePolling(sessionId: string) {
  stopPolling()
  pollTimer = window.setTimeout(() => {
    void pollReportStatus(sessionId)
  }, 2000)
}

/** 后台静默轮询 7 态报告接口：生成完成或失败退分后自动停止轮询并刷新积分余额。 */
async function pollReportStatus(sessionId: string) {
  if (!sessionId || currentSessionId.value !== sessionId) return
  try {
    const latest = await fetchSessionReport(sessionId)
    if (currentSessionId.value !== sessionId) return
    reportState.value = latest
    if (latest.status === 'generating') {
      schedulePolling(sessionId)
      return
    }
    if (isUpgradingFallback.value && latest.status === 'ready' && latest.report?.reportMode === 'fallback') {
      // 简版升级仍在后台推进，继续短轮询（最多依赖页面存活周期）
      schedulePolling(sessionId)
      return
    }
    isUpgradingFallback.value = false
    stopPolling()
    void pointsDrawerRef.value?.refreshBalance()
  } catch {
    schedulePolling(sessionId)
  }
}

/** 严格只读加载本场 7 态报告状态（不扣积分、不占活动名额）。 */
async function loadReport(sessionId: string) {
  if (!sessionId) {
    errorMessage.value = '缺少有效的诊断会话标识。'
    return
  }
  abortActive()
  stopPolling()
  const controller = new AbortController()
  activeController = controller
  isLoading.value = true
  errorMessage.value = ''
  quoteNotice.value = ''
  needsLogin.value = false
  try {
    const statusData = await fetchSessionReport(sessionId, controller.signal)
    if (controller.signal.aborted) return
    reportState.value = statusData
    if (statusData.status === 'generating') {
      schedulePolling(sessionId)
    }
  } catch (error) {
    if (controller.signal.aborted) return
    needsLogin.value = error instanceof SessionApiError && error.status === 401
    errorMessage.value = error instanceof SessionApiError ? error.message : '暂时无法加载诊断报告，请重试。'
  } finally {
    if (activeController === controller) isLoading.value = false
  }
}

/** 确认当前报价并解锁报告，或免费触发旧版免费权益生成；若遇 409 QUOTE_CHANGED 自动刷新报价但不自动扣分。 */
async function handleUnlockReport(isLegacyFree = false) {
  const sid = currentSessionId.value
  if (!sid || isUnlocking.value) return
  if (!isLegacyFree && !activeQuote.value) return

  isUnlocking.value = true
  quoteNotice.value = ''
  errorMessage.value = ''
  try {
    const ack = await unlockSessionReport(sid, {
      idempotencyKey: createIdempotencyKey(isLegacyFree ? 'legacy-report' : 'report-unlock'),
      quoteToken: isLegacyFree ? null : activeQuote.value?.quoteToken ?? null,
    })
    void pointsDrawerRef.value?.refreshBalance()
    if (ack.status === 'ready') {
      await loadReport(sid)
      return
    }
    reportState.value = reportState.value
      ? { ...reportState.value, status: 'generating', operationId: ack.operationId }
      : null
    schedulePolling(sid)
  } catch (error) {
    if (error instanceof PointsApiError) {
      if (error.extra.quote && reportState.value) {
        reportState.value = { ...reportState.value, quote: error.extra.quote }
      }
      if (error.code === 'QUOTE_CHANGED' || error.code === 'INSUFFICIENT_POINTS' || error.code === 'REPORT_DELIVERY_FAILED') {
        quoteNotice.value = error.message
        void pointsDrawerRef.value?.refreshBalance()
        return
      }
      errorMessage.value = error.message
    } else {
      errorMessage.value = '解锁报告请求失败，请稍后重试。'
    }
  } finally {
    isUnlocking.value = false
  }
}

/** 降级简版报告免费重试升级为 AI 深度汇总（携带幂等键，升级期间简版报告仍可正常阅读）。 */
async function handleRetrySynthesis() {
  const sid = currentSessionId.value
  if (!sid || isRetrying.value) return
  isRetrying.value = true
  quoteNotice.value = ''
  try {
    const ack = await retrySessionReport(sid, {
      idempotencyKey: createIdempotencyKey('report-retry'),
      operationId: reportState.value?.operationId ?? null,
    })
    if (ack.status === 'ready') {
      await loadReport(sid)
      return
    }
    isUpgradingFallback.value = true
    schedulePolling(sid)
  } catch (error) {
    quoteNotice.value = error instanceof SessionApiError ? error.message : '重新汇总报告失败，请稍后重试。'
  } finally {
    isRetrying.value = false
  }
}

/** 动态查询后台在线支付开关，控制本页充值入口显隐。 */
async function loadRechargeSwitch() {
  try {
    const res = await fetchRechargePackages()
    isRechargeEnabled.value = res.enabled
  } catch {
    isRechargeEnabled.value = false
  }
}

onMounted(() => {
  void loadReport(currentSessionId.value)
  void loadRechargeSwitch()
})
watch(currentSessionId, (nextId, prevId) => {
  if (nextId && nextId !== prevId) void loadReport(nextId)
})
onUnmounted(() => {
  abortActive()
  stopPolling()
})
</script>

<template>
  <div class="sitePage productTheme projectWorkspace reportPage">
    <a class="workspaceSkip" href="#reportMain">跳至主要内容</a>

    <header class="workspaceHeader reportTopbar">
      <div class="workspaceWidth topbarInner">
        <div class="topbarLeft">
          <button type="button" class="backLink" @click="returnFromReport">← {{ returnLabel }}</button>
          <span class="topbarDivider" aria-hidden="true"></span>
          <h1 class="projectTitle">{{ headerProjectName }}</h1>
          <span v-if="headerBand" class="bandChip">{{ bandLabels[headerBand] || '2–5 年' }}</span>
          <time v-if="formattedTime" class="genTime" :datetime="report?.updatedAt">{{ formattedTime }}</time>
        </div>
        <div class="topbarRight">
          <PointsDrawer ref="pointsDrawerRef" />
          <ElButton
            v-if="report && report.reportMode === 'fallback'"
            class="secondaryAction"
            :loading="isRetrying || isUpgradingFallback"
            @click="handleRetrySynthesis"
          >
            {{ isUpgradingFallback ? '深度汇总升级中…' : (isRetrying ? '提交中…' : '重新生成深度汇总') }}
          </ElButton>
          <ElButton
            v-if="report || preview"
            class="workspacePrimary"
            :tag="RouterLink"
            :to="{ name: 'projectDiagnose', params: { projectId: report?.projectId || preview?.projectId } }"
          >
            再来一场深度诊断
          </ElButton>
        </div>
      </div>
    </header>

    <main id="reportMain" class="workspaceWidth workspaceMain reportMain" tabindex="-1">
      <!-- 错误态 -->
      <div v-if="errorMessage" class="workspacePanel stateCard">
        <ElAlert :title="errorMessage" type="error" :closable="false" show-icon />
        <div class="stateActions">
          <ElButton v-if="needsLogin" class="workspacePrimary" :tag="RouterLink" :to="{ name: 'auth' }">去登录</ElButton>
          <ElButton v-else class="workspacePrimary" @click="loadReport(currentSessionId)">重试加载</ElButton>
          <ElButton class="secondaryAction" @click="returnFromReport">{{ returnLabel }}</ElButton>
        </div>
      </div>

      <!-- 初始加载中 -->
      <div v-else-if="isLoading && !reportState" class="workspacePanel stateCard" role="status">
        <span class="reportSpinner" aria-hidden="true"></span>
        <h2>正在读取报告状态</h2>
        <p class="stageHint">正在确认本场诊断进度与报告权益，不会消耗积分…</p>
      </div>

      <!-- 状态 1：notCompleted（诊断尚未结束） -->
      <div v-else-if="accessStatus === 'notCompleted'" class="workspacePanel stateCard">
        <h2>本场深度诊断尚未结束</h2>
        <p class="stageHint">
          当前已完成 {{ preview?.answeredCount ?? 0 }} 轮有效作答，结束本场诊断后即可解锁查看完整证据诊断报告。
        </p>
        <div class="stateActions">
          <ElButton
            class="workspacePrimary"
            :tag="RouterLink"
            :to="{ name: 'interviewSession', params: { sessionId: currentSessionId } }"
          >
            继续当前诊断
          </ElButton>
          <ElButton class="secondaryAction" @click="returnFromReport">{{ returnLabel }}</ElButton>
        </div>
      </div>

      <!-- 状态 2 & 3：locked（未解锁） / deliveryFailed（上次交付失败已退分） -->
      <section
        v-else-if="accessStatus === 'locked' || accessStatus === 'deliveryFailed'"
        class="odUnlockShell"
        aria-labelledby="unlockHeading"
      >
        <div class="odPageHead">
          <p class="odKicker">Depth Report</p>
          <h2 id="unlockHeading" class="odHeading">{{ preview?.projectName || '深度诊断报告解锁' }}</h2>
          <p class="odLede">完成本场作答后，可解锁覆盖各技术主题的四档实证诊断、本场回答引证与优先级提升路线；解锁后永久免费回看。</p>
        </div>

        <div class="odFlowGrid">
          <div class="odColMain">
            <div v-if="accessStatus === 'deliveryFailed'" class="odBanner isAmber" role="status">
              <svg class="odBannerIcon" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M12 8v5M12 17v.01" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
                <path d="M10.3 4.2L3.6 16a2 2 0 0 0 1.7 3h13.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
              </svg>
              <span>
                {{ (reportState?.refundedPoints ?? 0) > 0
                  ? `上次报告未能交付，已自动原路退回 ${reportState?.refundedPoints} 积分至你的账户，可按右侧最新报价重新解锁。`
                  : '上次报告未能交付，未扣除你的积分，可重新发起解锁。' }}
              </span>
            </div>

            <div v-if="quoteNotice" class="odBanner isAmber" role="alert">
              <svg class="odBannerIcon" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M12 8v5M12 17v.01" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
                <path d="M10.3 4.2L3.6 16a2 2 0 0 0 1.7 3h13.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
              </svg>
              <span>{{ quoteNotice }}</span>
            </div>

            <div class="odStatsBar">
              <div class="odStatItem">
                <strong class="odStatNum">{{ preview?.answeredCount ?? 0 }} 轮</strong>
                <span class="odStatLabel">有效作答</span>
              </div>
              <div class="odStatItem">
                <strong class="odStatNum">{{ preview?.skippedCount ?? 0 }} 轮</strong>
                <span class="odStatLabel">跳过</span>
              </div>
              <div class="odStatItem">
                <strong class="odStatNum">{{ preview?.topics.length ?? 0 }} 个</strong>
                <span class="odStatLabel">覆盖技术主题</span>
              </div>
            </div>

            <div class="odSectionCard">
              <div class="odSectionHead">
                <h3>受限主题预览</h3>
                <span class="odSectionHint">
                  {{ activeQuote && !activeQuote.canAfford ? '积分不足，暂不可解锁' : '解锁后可见完整诊断' }}
                </span>
              </div>
              <ul v-if="preview?.topics.length" class="odTopicList">
                <li v-for="topic in preview.topics" :key="topic.topicId" class="odTopicRow">
                  <span class="odTopicIcon" aria-hidden="true">
                    <svg viewBox="0 0 24 24">
                      <rect x="5.5" y="10.5" width="13" height="9" rx="2" fill="none" stroke="currentColor" stroke-width="1.6" />
                      <path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
                    </svg>
                  </span>
                  <div class="odTopicBody">
                    <div class="odTopicTitle">{{ topic.criterionName }}</div>
                    <div class="odTopicScope">{{ topic.claimText }}</div>
                  </div>
                  <span class="odTopicPill">受限</span>
                </li>
              </ul>
            </div>
          </div>

          <aside v-if="activeQuote" class="odColSide">
            <div class="odOfferCard">
              <div class="odOfferHead">
                <div class="odPriceLine">
                  <span v-if="activeQuote.discountPoints > 0" class="odPriceStrike">
                    原价 <s>{{ activeQuote.basePoints }} 积分</s>
                  </span>
                  <span v-else class="odPriceStrike">原价 {{ activeQuote.basePoints }} 积分</span>
                  <span v-if="activeQuote.campaignName" class="odTag isBlue">{{ activeQuote.campaignName }}</span>
                  <span v-if="activeQuote.discountPoints > 0" class="odTag isGreen">立减 {{ activeQuote.discountPoints }} 积分</span>
                </div>
                <div class="odPayRow">
                  <template v-if="isFreeUnlock">
                    <strong class="odPayNum isFree">免费解锁</strong>
                  </template>
                  <template v-else>
                    <span class="odPayLabel">实付</span>
                    <div class="odPayAmount">
                      <strong class="odPayNum">{{ activeQuote.paidPoints }}</strong>
                      <span class="odPayUnit">积分</span>
                    </div>
                  </template>
                </div>
                <p v-if="activeQuote.campaignDescription" class="odCampaignDesc">{{ activeQuote.campaignDescription }}</p>
              </div>

              <div class="odOfferBalance">
                当前可用 <strong>{{ activeQuote.totalBalance }}</strong> 积分（赠送 {{ activeQuote.bonusBalance }} · 购买 {{ activeQuote.purchasedBalance }}，<span class="odDim">优先消耗购买</span>）
              </div>

              <div v-if="!activeQuote.canAfford" class="odInsufficient">
                <svg class="odWarnIcon" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M12 8v5M12 17v.01" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
                  <path d="M10.3 4.2L3.6 16a2 2 0 0 0 1.7 3h13.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
                </svg>
                <div class="odInsufficientBody">
                  <span>
                    当前积分不足，还差 <strong>{{ activeQuote.shortfallPoints }} 积分</strong><template v-if="isRechargeEnabled">（1 元 = 10 积分）</template>
                  </span>
                  <button
                    v-if="isRechargeEnabled"
                    type="button"
                    class="odRechargeInlineBtn"
                    @click="pointsDrawerRef?.openRecharge()"
                  >
                    立即支付宝充值
                  </button>
                </div>
              </div>

              <button
                type="button"
                class="odCtaBtn isPrimary"
                :disabled="!activeQuote.canAfford || isUnlocking"
                @click="handleUnlockReport(false)"
              >
                {{ unlockButtonLabel }}
              </button>

              <div class="odGuarantee">
                <svg class="odCheckIcon" viewBox="0 0 24 24" aria-hidden="true">
                  <circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" stroke-width="1.6" />
                  <path d="M8.5 12.2l2.4 2.4 4.6-4.9" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
                <span>失败自动按原路全额退分</span>
              </div>
            </div>
          </aside>
        </div>
      </section>

      <!-- 状态 4：legacyReadyToGenerate（上线前历史完成会话，免费生成） -->
      <section v-else-if="accessStatus === 'legacyReadyToGenerate'" class="odUnlockShell">
        <div class="odPageHead">
          <p class="odKicker">Depth Report</p>
          <h2 class="odHeading">{{ preview?.projectName || '深度诊断报告' }}</h2>
          <p class="odLede">该场诊断完成于积分规则上线前，已为你保留永久免费生成与回看权益。</p>
        </div>
        <div class="odFlowGrid">
          <div class="odColMain">
            <div class="odStatsBar">
              <div class="odStatItem">
                <strong class="odStatNum">{{ preview?.answeredCount ?? 0 }} 轮</strong>
                <span class="odStatLabel">有效作答</span>
              </div>
              <div class="odStatItem">
                <strong class="odStatNum">{{ preview?.skippedCount ?? 0 }} 轮</strong>
                <span class="odStatLabel">跳过</span>
              </div>
              <div class="odStatItem">
                <strong class="odStatNum">{{ preview?.topics.length ?? 0 }} 个</strong>
                <span class="odStatLabel">覆盖技术主题</span>
              </div>
            </div>
          </div>
          <aside class="odColSide">
            <div class="odOfferCard">
              <div class="odFreeNote">
                <svg class="odCheckIcon" viewBox="0 0 24 24" aria-hidden="true">
                  <circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" stroke-width="1.6" />
                  <path d="M8.5 12.2l2.4 2.4 4.6-4.9" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
                <span>历史免费权益已生效，本次生成不扣减任何积分。</span>
              </div>
              <button
                type="button"
                class="odCtaBtn isGreen"
                :disabled="isUnlocking"
                @click="handleUnlockReport(true)"
              >
                {{ isUnlocking ? '正在发起生成…' : '免费解锁' }}
              </button>
            </div>
          </aside>
        </div>
      </section>

      <!-- 状态 5：generating（后台异步生成中，2 秒自动轮询） -->
      <section v-else-if="accessStatus === 'generating'" class="odUnlockShell" role="status">
        <div class="odStatsBar">
          <div class="odStatItem">
            <strong class="odStatNum">{{ preview?.answeredCount ?? 0 }} 轮</strong>
            <span class="odStatLabel">有效作答</span>
          </div>
          <div class="odStatItem">
            <strong class="odStatNum">{{ preview?.skippedCount ?? 0 }} 轮</strong>
            <span class="odStatLabel">跳过</span>
          </div>
          <div class="odStatItem">
            <strong class="odStatNum">{{ preview?.topics.length ?? 0 }} 个</strong>
            <span class="odStatLabel">覆盖技术主题</span>
          </div>
        </div>
        <div class="odGeneratingCard">
          <span class="odSpinner" aria-hidden="true"></span>
          <h3>正在生成深度诊断报告</h3>
          <p class="odGenCopy">正在核对本场回答引证与四档实证评级，约需 10–30 秒，完成后页面将自动展示。</p>
          <div class="odProgressTrack" aria-hidden="true"><div class="odProgressBar"></div></div>
          <p class="odGenMuted">失败将自动按原路全额退分，无需手动操作</p>
        </div>
      </section>

      <!-- 状态 6 & 7：ready / insufficientCoverage（报告正文） -->
      <div v-else-if="report" class="reportFlow">
        <ElAlert
          v-if="accessStatus === 'insufficientCoverage'"
          title="本场诊断无有效作答，已为你免费展示覆盖不足说明，未扣减任何积分。"
          type="info"
          :closable="false"
          show-icon
        />
        <ElAlert
          v-if="isUpgradingFallback"
          title="正在后台为你升级为完整深度文字汇总，升级完成前下方简版报告仍可正常阅读，且不会再次扣减积分。"
          type="info"
          :closable="false"
          show-icon
        />
        <ElAlert
          v-if="quoteNotice"
          :title="quoteNotice"
          type="warning"
          :closable="false"
          show-icon
        />
        <!-- 1. Hero 总览主卡片 -->
        <section class="workspacePanel heroCard" aria-labelledby="reportHeadline">
          <!-- 综合评级模块（优 / 良 / 中 / 差 / 未验证） -->
          <div class="ratingModule">
            <div class="ratingBadgeLg" :class="overallGradeInfo.cls">
              <span class="ratingBadgeLabel">综合评级</span>
              <span class="ratingBadgeValue" :class="{ isCompact: overallGradeInfo.char.length > 1 }">
                {{ overallGradeInfo.char }}
              </span>
              <span class="ratingBadgeCaption">{{ overallGradeInfo.label }}</span>
            </div>
            <div class="ratingSide">
              <div class="ratingLadder" role="list" aria-label="四档证据评级阶梯">
                <span
                  v-for="tier in ladderTiers"
                  :key="tier.key"
                  role="listitem"
                  class="ladderStep"
                  :class="[tier.cls, { isCurrent: report.summary.overallGrade === tier.key }]"
                >
                  {{ tier.label }}
                  <span v-if="report.summary.overallGrade === tier.key" class="currentTag">当前</span>
                </span>
              </div>
              <p class="ratingNote">
                {{ report.summary.gradeReason || '综合评级基于本场已核对的回答证据与主题覆盖度综合判定，不采用主观百分制打分。' }}
              </p>
            </div>
          </div>

          <div class="heroTop">
            <span class="statusBadge" :class="coverageInfo.cls">
              <span class="badgeDot" aria-hidden="true"></span>
              {{ coverageInfo.label }}
            </span>
            <span v-if="report.reportMode === 'fallback'" class="statusBadge badgeNeutral">
              简版证据报告
            </span>
          </div>

          <h2 id="reportHeadline" class="heroTitle">{{ report.summary.headline }}</h2>
          <p class="heroSummary">{{ report.summary.overallSummary }}</p>
          <p v-if="report.summary.coverageNote" class="coverageNote">{{ report.summary.coverageNote }}</p>

          <!-- 轻量统计胶囊（不含任何百分制或 Token 统计） -->
          <div class="statRow">
            <span class="statCapsule">有效作答 {{ report.projectSnapshot.answeredCount }} 轮</span>
            <span v-if="report.projectSnapshot.skippedCount > 0" class="statCapsule">
              跳过 {{ report.projectSnapshot.skippedCount }} 轮
            </span>
            <span class="statCapsule">覆盖 {{ report.findings.length }} 个技术主题</span>
            <span v-if="report.projectSnapshot.techStack" class="statCapsule">
              {{ report.projectSnapshot.techStack }}
            </span>
          </div>

          <!-- 两栏：已核实优势 / 待补齐缺口 -->
          <div v-if="report.summary.strengths.length || report.summary.riskGaps.length" class="summaryGrid">
            <div class="sumCol sumColGood">
              <h3 class="sumColTitle">已核实优势</h3>
              <ul v-if="report.summary.strengths.length" class="sumList">
                <li v-for="(item, idx) in report.summary.strengths" :key="`str-${idx}`">{{ item }}</li>
              </ul>
              <p v-else class="sumEmpty">本场暂未沉淀充分实证的优势项，建议补充细节后再测。</p>
            </div>
            <div class="sumCol sumColPartial">
              <h3 class="sumColTitle">待补齐缺口</h3>
              <ul v-if="report.summary.riskGaps.length" class="sumList">
                <li v-for="(item, idx) in report.summary.riskGaps" :key="`gap-${idx}`">{{ item }}</li>
              </ul>
              <p v-else class="sumEmpty">本场覆盖维度未发现明显短板。</p>
            </div>
          </div>

          <!-- 带优先级的下一步针对性提升路线 -->
          <div v-if="report.summary.actionPlan.length" class="routeSection">
            <h3 class="routeTitle">下一步针对性提升路线</h3>
            <div class="routeGrid">
              <article
                v-for="(step, idx) in report.summary.actionPlan"
                :key="`plan-${idx}`"
                class="routeCard"
              >
                <span class="prioTag" :class="priorityMeta[step.priority]?.cls || 'prioMid'">
                  {{ priorityMeta[step.priority]?.label || '建议改进' }}
                </span>
                <h4 class="routeCardTitle">{{ step.title }}</h4>
                <p class="routeCardDesc">{{ step.description }}</p>
              </article>
            </div>
          </div>
        </section>

        <ReportQuestionFindings :findings="report.questionFindings ?? []" />
      </div>
    </main>
    <SiteFooter />
  </div>
</template>

<style scoped>
.reportPage {
  --tier-you-text: #1d7a3f;
  --tier-you-bg: #e9f6ee;
  --tier-you-accent: #34c759;

  --tier-liang-text: #0062c4;
  --tier-liang-bg: #e9f2fd;
  --tier-liang-accent: #0071e3;

  --tier-mid-text: #8f5b00;
  --tier-mid-bg: #fdf3e1;
  --tier-mid-accent: #f5a623;

  --tier-poor-text: #b02a2a;
  --tier-poor-bg: #fdeceb;
  --tier-poor-accent: #ff3b30;

  --tier-none-text: #515154;
  --tier-none-bg: #f0f0f2;
}

.reportTopbar {
  background: rgba(245, 245, 247, 0.8);
  border-bottom: 1px solid rgba(0, 0, 0, 0.08);
}
.topbarInner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 16px;
  min-height: 64px;
  padding-block: 10px;
}
.topbarLeft, .topbarRight { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; min-width: 0; }
.topbarRight :deep(.el-button + .el-button) { margin-left: 0; }
.backLink { padding: 0; border: 0; background: none; cursor: pointer; color: var(--siteAccent); font: inherit; font-size: 14px; font-weight: 500; white-space: nowrap; }
.backLink:hover { text-decoration: underline; }
.topbarDivider { width: 1px; height: 18px; background: rgba(0, 0, 0, 0.1); }
.projectTitle { margin: 0; font-size: 15px; font-weight: 600; color: var(--siteText); }
.bandChip {
  font-size: 12px; font-weight: 500; color: var(--siteMuted);
  background: #ececf0; border-radius: 999px; padding: 3px 11px; white-space: nowrap;
}
.genTime { font-size: 12px; color: var(--siteMuted); font-variant-numeric: tabular-nums; white-space: nowrap; }

.secondaryAction.el-button {
  min-height: 46px; padding-inline: 20px; border-radius: 999px; text-decoration: none; font-weight: 500;
}

.reportMain { padding-bottom: 64px; }
.reportFlow { display: grid; gap: 24px; }

.stateCard { max-width: 680px; margin: 36px auto 0; padding: 34px 28px; text-align: center; }
.stateCard h2 { margin: 14px 0 8px; font-size: 22px; }
.stageHint { margin: 0; color: var(--siteMuted); font-size: 15px; }
.stateActions { display: flex; align-items: center; justify-content: center; flex-wrap: wrap; gap: 12px; margin-top: 20px; }
.stateActions :deep(.el-button + .el-button) { margin-left: 0; }
.reportSpinner {
  display: inline-block; width: 32px; height: 32px; border-radius: 50%;
  border: 3px solid #e9f2fd; border-top-color: var(--siteAccent);
  animation: spin .85s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }

/* Hero Card */
.heroCard { padding: 32px 32px 28px; }
.ratingModule {
  display: flex; align-items: stretch; gap: 24px; margin-bottom: 22px; padding: 22px 24px;
  border-radius: 16px; background: rgba(255, 255, 255, 0.65); border: 1px solid rgba(0, 0, 0, 0.08);
}
.ratingBadgeLg {
  flex: none; display: flex; flex-direction: column; align-items: center; justify-content: center;
  min-width: 124px; padding: 16px 18px; border-radius: 16px; gap: 2px; border: 1px solid transparent;
}
.ratingBadgeLabel { font-size: 12px; font-weight: 600; letter-spacing: 0.06em; opacity: 0.78; }
.ratingBadgeValue { font-size: 42px; font-weight: 700; line-height: 1.15; }
.ratingBadgeValue.isCompact { font-size: 26px; padding-block: 6px; }
.ratingBadgeCaption { font-size: 12px; font-weight: 500; opacity: 0.85; }

.ratingBadgeLg.tierYou   { background: var(--tier-you-bg);   color: var(--tier-you-text);   border-color: rgba(52, 199, 89, 0.24); }
.ratingBadgeLg.tierLiang { background: var(--tier-liang-bg); color: var(--tier-liang-text); border-color: rgba(0, 113, 227, 0.22); }
.ratingBadgeLg.tierMid   { background: var(--tier-mid-bg);   color: var(--tier-mid-text);   border-color: rgba(245, 166, 35, 0.26); }
.ratingBadgeLg.tierPoor  { background: var(--tier-poor-bg);  color: var(--tier-poor-text);  border-color: rgba(255, 59, 48, 0.26); }
.ratingBadgeLg.tierNone  { background: var(--tier-none-bg);  color: var(--tier-none-text);  border-style: dashed; border-color: rgba(0, 0, 0, 0.14); }

.ratingSide { flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; justify-content: center; gap: 12px; }
.ratingLadder { display: flex; align-items: center; gap: 8px; }
.ladderStep {
  flex: 1; display: flex; align-items: center; justify-content: center; gap: 6px;
  height: 36px; border-radius: 10px; font-size: 13px; font-weight: 600;
  background: #f0f0f2; color: var(--siteMuted); border: 1.5px solid transparent;
}
.ladderStep.isCurrent.tierPoor  { background: var(--tier-poor-bg);  color: var(--tier-poor-text);  border-color: var(--tier-poor-accent); }
.ladderStep.isCurrent.tierMid   { background: var(--tier-mid-bg);   color: var(--tier-mid-text);   border-color: var(--tier-mid-accent); }
.ladderStep.isCurrent.tierLiang { background: var(--tier-liang-bg); color: var(--tier-liang-text); border-color: var(--tier-liang-accent); }
.ladderStep.isCurrent.tierYou   { background: var(--tier-you-bg);   color: var(--tier-you-text);   border-color: var(--tier-you-accent); }
.currentTag { font-size: 11px; padding: 1px 6px; border-radius: 999px; background: rgba(255, 255, 255, 0.75); }
.ratingNote { margin: 0; font-size: 13.5px; line-height: 1.6; color: var(--siteMuted); }

.heroTop { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.statusBadge {
  display: inline-flex; align-items: center; gap: 7px; height: 26px; padding: 0 12px;
  border-radius: 999px; font-size: 12.5px; font-weight: 600;
}
.badgeDot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
.badgeGood { color: var(--tier-you-text); background: var(--tier-you-bg); }
.badgePartial { color: var(--tier-mid-text); background: var(--tier-mid-bg); }
.badgeNeutral { color: var(--tier-none-text); background: var(--tier-none-bg); }

.heroTitle { margin: 0; font-size: clamp(22px, 2.5vw, 28px); font-weight: 600; line-height: 1.35; color: var(--siteText); }
.heroSummary { margin: 12px 0 0; font-size: 15.5px; line-height: 1.75; color: #515154; max-width: 76ch; }
.coverageNote {
  margin: 16px 0 0; padding: 12px 16px; border-radius: 12px; font-size: 14px; line-height: 1.6;
  background: rgba(0, 113, 227, 0.05); border: 1px solid rgba(0, 113, 227, 0.12); color: #515154;
}

.statRow { margin-top: 20px; display: flex; flex-wrap: wrap; gap: 10px; }
.statCapsule {
  display: inline-flex; align-items: center; padding: 7px 14px; border-radius: 999px;
  background: #f2f2f4; font-size: 13px; font-weight: 500; color: #515154;
}

.summaryGrid { margin-top: 24px; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.sumCol { border-radius: 16px; padding: 20px; }
.sumColGood { background: rgba(52, 199, 89, 0.07); border: 1px solid rgba(52, 199, 89, 0.16); }
.sumColPartial { background: rgba(245, 166, 35, 0.08); border: 1px solid rgba(245, 166, 35, 0.18); }
.sumColTitle { margin: 0 0 12px; font-size: 15px; font-weight: 600; color: var(--siteText); }
.sumList { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
.sumList li { position: relative; padding-left: 15px; font-size: 14px; line-height: 1.6; color: #515154; }
.sumList li::before {
  content: ""; position: absolute; left: 0; top: 8px; width: 6px; height: 6px; border-radius: 50%;
  background: currentColor; opacity: 0.55;
}
.sumColGood .sumList li::before { color: var(--tier-you-text); }
.sumColPartial .sumList li::before { color: var(--tier-mid-text); }
.sumEmpty { margin: 0; font-size: 14px; color: var(--siteMuted); }

/* Priority Action Plan */
.routeSection { margin-top: 24px; }
.routeTitle { margin: 0 0 14px; font-size: 16px; font-weight: 600; color: var(--siteText); }
.routeGrid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
.routeCard {
  display: flex; flex-direction: column; gap: 10px; padding: 18px; border-radius: 16px;
  background: rgba(255, 255, 255, 0.65); border: 1px solid rgba(0, 0, 0, 0.08);
}
.prioTag {
  align-self: flex-start; font-size: 12px; font-weight: 600; padding: 3px 10px;
  border-radius: 999px; border: 1px solid transparent;
}
.prioHigh  { color: var(--tier-poor-text);  background: var(--tier-poor-bg);  border-color: rgba(255, 59, 48, 0.28); }
.prioMid   { color: var(--tier-mid-text);   background: var(--tier-mid-bg);   border-color: rgba(245, 166, 35, 0.3); }
.prioSolid { color: var(--tier-liang-text); background: var(--tier-liang-bg); border-color: rgba(0, 113, 227, 0.24); }
.routeCardTitle { margin: 0; font-size: 15px; font-weight: 600; line-height: 1.45; color: var(--siteText); }
.routeCardDesc { margin: 0; font-size: 13.5px; line-height: 1.65; color: #515154; }

/* OpenDesign 报告解锁与 7 态视图样式 */
.odUnlockShell {
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.odPageHead { margin-bottom: 2px; }
.odKicker {
  margin: 0 0 6px;
  font-size: 12px;
  font-weight: 600;
  color: #2563eb;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.odHeading {
  margin: 0;
  font-size: 28px;
  font-weight: 600;
  line-height: 1.35;
  color: #0f172a;
}
.odLede {
  margin: 6px 0 0;
  font-size: 15px;
  line-height: 1.7;
  color: #64748b;
  max-width: 58ch;
}

.odFlowGrid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}
@media (min-width: 900px) {
  .odFlowGrid { grid-template-columns: minmax(0, 1fr) 340px; }
}
.odColMain { display: flex; flex-direction: column; gap: 18px; min-width: 0; }
.odColSide { display: flex; flex-direction: column; gap: 18px; position: sticky; top: 84px; }

.odBanner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 13px 15px;
  border-radius: 14px;
  border: 1px solid #fde68a;
  background: #fffbeb;
  color: #b45309;
  font-size: 13.5px;
  line-height: 1.6;
}
.odBannerIcon { width: 17px; height: 17px; flex: none; margin-top: 2px; color: #d97706; }

.odStatsBar {
  display: flex;
  flex-wrap: wrap;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 14px;
  background: #ffffff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
  overflow: hidden;
}
.odStatItem {
  flex: 1 1 0;
  min-width: 110px;
  padding: 14px 16px;
  display: grid;
  gap: 3px;
}
.odStatItem + .odStatItem { border-left: 1px solid rgba(15, 23, 42, 0.08); }
.odStatNum { font-size: 18px; font-weight: 600; line-height: 1.3; color: #0f172a; font-variant-numeric: tabular-nums; }
.odStatLabel { font-size: 12px; color: #64748b; }

.odSectionCard {
  background: #ffffff;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 14px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
  padding: 18px 20px;
}
.odSectionHead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 12px;
}
.odSectionHead h3 { margin: 0; font-size: 15px; font-weight: 600; color: #0f172a; }
.odSectionHint { font-size: 12px; color: #64748b; }

.odTopicList { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.odTopicRow {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 13px 2px;
  border-bottom: 1px solid rgba(15, 23, 42, 0.08);
}
.odTopicRow:last-child { border-bottom: none; }
.odTopicIcon {
  flex: none;
  width: 36px;
  height: 36px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid rgba(15, 23, 42, 0.08);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: #94a3b8;
}
.odTopicIcon svg { width: 18px; height: 18px; }
.odTopicBody { flex: 1; min-width: 0; }
.odTopicTitle { font-size: 14px; font-weight: 500; color: #0f172a; }
.odTopicScope { font-size: 12.5px; color: #64748b; line-height: 1.6; margin-top: 2px; }
.odTopicPill {
  flex: none;
  font-size: 11px;
  color: #94a3b8;
  background: #f8fafc;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 999px;
  padding: 2px 9px;
}

.odOfferCard {
  padding: 20px;
  background: #ffffff;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 14px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.odOfferHead { display: flex; flex-direction: column; gap: 10px; }
.odPriceLine { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.odPriceStrike { font-size: 13.5px; color: #64748b; font-variant-numeric: tabular-nums; }
.odPriceStrike s { color: #94a3b8; }
.odTag {
  display: inline-flex;
  align-items: center;
  font-size: 12px;
  font-weight: 500;
  border-radius: 999px;
  padding: 3px 10px;
  border: 1px solid transparent;
}
.odTag.isBlue { background: #eff6ff; color: #2563eb; border-color: rgba(37, 99, 235, 0.18); }
.odTag.isGreen { background: #ecfdf5; color: #059669; border-color: rgba(5, 150, 105, 0.18); }

.odPayRow { display: flex; align-items: baseline; gap: 8px; }
.odPayLabel { font-size: 13px; color: #64748b; }
.odPayAmount { display: flex; align-items: baseline; gap: 4px; }
.odPayNum { font-size: 34px; font-weight: 600; line-height: 1; color: #0f172a; font-variant-numeric: tabular-nums; }
.odPayNum.isFree { font-size: 28px; color: #059669; }
.odPayUnit { font-size: 14px; font-weight: 500; color: #64748b; }
.odCampaignDesc { margin: 0; font-size: 12.5px; color: #64748b; line-height: 1.5; }

.odOfferBalance {
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 10px;
  font-size: 13px;
  color: #64748b;
  line-height: 1.6;
  font-variant-numeric: tabular-nums;
}
.odOfferBalance strong { color: #0f172a; }
.odDim { color: #94a3b8; }

.odInsufficient {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 11px 12px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 10px;
  color: #b45309;
  font-size: 13px;
  line-height: 1.55;
}
.odWarnIcon { width: 16px; height: 16px; color: #d97706; flex: none; margin-top: 2px; }
.odInsufficientBody {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
}
.odRechargeInlineBtn {
  padding: 5px 12px;
  border: none;
  border-radius: 8px;
  background: #1677ff;
  color: #ffffff;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
}
.odRechargeInlineBtn:hover {
  background: #0958d9;
}

.odFreeNote {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 12px;
  background: #ecfdf5;
  border: 1px solid rgba(5, 150, 105, 0.18);
  border-radius: 10px;
  font-size: 13px;
  color: #047857;
  line-height: 1.6;
}

.odCtaBtn {
  width: 100%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 12px 16px;
  border-radius: 10px;
  font-size: 15px;
  font-weight: 600;
  border: 1px solid transparent;
  cursor: pointer;
  transition: background-color 0.16s ease, box-shadow 0.16s ease, transform 0.1s ease;
}
.odCtaBtn:active:not(:disabled) { transform: translateY(1px); }
.odCtaBtn.isPrimary { background: #2563eb; color: #ffffff; box-shadow: 0 1px 2px rgba(37, 99, 235, 0.25); }
.odCtaBtn.isPrimary:hover:not(:disabled) { background: #1d4ed8; box-shadow: 0 4px 14px -4px rgba(37, 99, 235, 0.45); }
.odCtaBtn.isPrimary:disabled { background: #cbd5e1; color: #f8fafc; box-shadow: none; cursor: not-allowed; }
.odCtaBtn.isGreen { background: #059669; color: #ffffff; box-shadow: 0 1px 2px rgba(5, 150, 105, 0.25); }
.odCtaBtn.isGreen:hover:not(:disabled) { background: #047857; }

.odGuarantee {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  font-size: 12px;
  color: #64748b;
}
.odCheckIcon { width: 15px; height: 15px; color: #059669; flex: none; }

.odGeneratingCard {
  padding: 40px 24px;
  background: #ffffff;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 14px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}
.odSpinner {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  border: 3px solid rgba(15, 23, 42, 0.08);
  border-top-color: #2563eb;
  animation: odSpin 0.9s linear infinite;
  margin-bottom: 8px;
}
@keyframes odSpin { to { transform: rotate(360deg); } }
.odGeneratingCard h3 { margin: 0; font-size: 17px; font-weight: 600; color: #0f172a; }
.odGenCopy { margin: 0; font-size: 13.5px; color: #64748b; max-width: 38ch; line-height: 1.6; }
.odProgressTrack {
  width: 100%;
  max-width: 320px;
  height: 6px;
  border-radius: 999px;
  background: #f1f5f9;
  overflow: hidden;
  margin: 10px 0 4px;
}
.odProgressBar {
  height: 100%;
  width: 40%;
  border-radius: 999px;
  background: linear-gradient(90deg, #2563eb, #60a5fa);
  animation: odProgress 2.2s ease-in-out infinite;
}
@keyframes odProgress {
  0% { transform: translateX(-100%); }
  100% { transform: translateX(320%); }
}
.odGenMuted { margin: 0; font-size: 12px; color: #94a3b8; }

@media (max-width: 900px) {
  .ratingModule { flex-direction: column; }
  .summaryGrid, .routeGrid { grid-template-columns: minmax(0, 1fr); }
  .odColSide { position: static; }
}
@media (max-width: 640px) {
  .heroCard { padding: 22px 18px; }
}
</style>
