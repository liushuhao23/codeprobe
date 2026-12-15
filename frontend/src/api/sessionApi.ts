/** 深度诊断会话前端接口与 SSE 流式接收封装（不包含内部 Token 统计）。 */

import type { ReportUnlockAck, ReportUnlockQuote } from './pointsApi'

export type SeniorityBand = 'mid_2_5' | 'senior_5_10' | 'staff_10_plus'

export interface SessionTopicSummary {
  topicId: string
  criterionId: string
  criterionName: string
  claimText: string
  status: 'open' | 'completed' | 'skipped' | string
  depth: number
  coveredAngles: string[]
  openGaps: string[]
}

export interface PendingQuestionView {
  questionId: string
  turnNumber: number
  topicId: string
  topicName: string
  criterionId: string
  intent: 'main' | 'deepen' | 'clarify' | 'downgrade' | 'stretch' | string
  targetAngle: string
  effectiveBand: SeniorityBand
  text: string
}

export interface SessionView {
  sessionId: string
  projectId: string
  projectName: string
  projectRevision: number
  seniorityBand: SeniorityBand
  status: 'preparing' | 'awaitingAnswer' | 'processing' | 'completed' | 'failed' | string
  version: number
  currentTurnNumber: number
  maxQuestions: number
  stopReason: string | null
  topicSummaryNote: string | null
  topics: SessionTopicSummary[]
  pendingQuestion: PendingQuestionView | null
  draftAnswerText?: string | null
  createdAt: string
  updatedAt: string
  completedAt: string | null
}

export interface SessionTurnItem {
  turnId: string
  turnNumber: number
  questionId: string
  topicId: string
  criterionId: string
  questionIntent: string
  questionText: string
  answerStatus: 'pending' | 'answered' | 'skipped' | 'cancelled' | string
  answerText: string | null
  evaluation: {
    status?: string
    rationale?: string
    evidenceQuote?: string | null
    gap?: string | null
    missingReason?: string | null
  } | null
  createdAt: string
  answeredAt: string | null
}

export interface SessionStreamCallbacks {
  onStage?: (stage: string, message: string) => void
  onDelta?: (chunk: string) => void
}

export class SessionApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message)
  }
}

/** 生成用于幂等防双击的客户端请求键。 */
export function createIdempotencyKey(prefix: string): string {
  const random = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
  return `${prefix}-${random}`
}

/** 逐块解析标准 text/event-stream 数据帧，按事件类型实时触发回调并返回最终会话快照。 */
async function consumeSessionSse(
  response: Response,
  callbacks: SessionStreamCallbacks,
): Promise<SessionView> {
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new SessionApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'SESSION_UNAVAILABLE',
      typeof body?.message === 'string' ? body.message : '诊断服务暂时不可用，请稍后重试。',
    )
  }
  const reader = response.body?.getReader()
  if (!reader) {
    throw new SessionApiError(503, 'SESSION_STREAM_UNSUPPORTED', '当前浏览器不支持流式响应读取。')
  }

  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  let finalSession: SessionView | null = null

  /** 处理单个完整 SSE 事件块（由空行分隔）。 */
  const handleFrame = (rawFrame: string) => {
    const lines = rawFrame.split(/\r?\n/)
    let eventName = 'message'
    const dataLines: string[] = []
    for (const line of lines) {
      if (line.startsWith('event:')) eventName = line.slice(6).trim()
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
    }
    if (!dataLines.length) return
    const payload = JSON.parse(dataLines.join('\n'))
    if (eventName === 'stage') {
      callbacks.onStage?.(String(payload.stage ?? ''), String(payload.message ?? ''))
    } else if (eventName === 'delta') {
      if (typeof payload.text === 'string') callbacks.onDelta?.(payload.text)
    } else if (eventName === 'error') {
      throw new SessionApiError(
        503,
        String(payload.code ?? 'SESSION_UNAVAILABLE'),
        String(payload.message ?? '处理诊断请求失败，请稍后重试。'),
      )
    } else if (eventName === 'done' && payload.session) {
      finalSession = payload.session as SessionView
    }
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let boundary = buffer.indexOf('\n\n')
      while (boundary !== -1) {
        const frame = buffer.slice(0, boundary).trim()
        buffer = buffer.slice(boundary + 2)
        if (frame) handleFrame(frame)
        boundary = buffer.indexOf('\n\n')
      }
    }
    buffer += decoder.decode()
    if (buffer.trim()) handleFrame(buffer.trim())
  } finally {
    reader.releaseLock()
  }

  if (!finalSession) {
    throw new SessionApiError(503, 'SESSION_STREAM_INCOMPLETE', '流式响应意外中断，请刷新页面恢复当前进度。')
  }
  return finalSession
}

/** 以 SSE 流式发起或自动恢复项目深度诊断，实时接收阶段提示与首题增量文本。 */
export async function startSessionStream(
  params: {
    projectId: string
    seniorityBand: SeniorityBand
    idempotencyKey: string
    forceNew?: boolean
  },
  callbacks: SessionStreamCallbacks,
  signal: AbortSignal,
): Promise<SessionView> {
  const response = await fetch('/api/v1/sessions/stream', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(params),
    signal,
  })
  return consumeSessionSse(response, callbacks)
}

/** 以 SSE 流式提交回答、跳过本题或提前结束，实时接收分析进度与下一题增量文本。 */
export async function submitSessionActionStream(
  sessionId: string,
  params: {
    action: 'answer' | 'skip' | 'finish'
    expectedVersion: number
    idempotencyKey: string
    questionId?: string
    answerText?: string
  },
  callbacks: SessionStreamCallbacks,
  signal: AbortSignal,
): Promise<SessionView> {
  const response = await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}/actions/stream`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(params),
    signal,
  })
  return consumeSessionSse(response, callbacks)
}

/** 只读读取当前会话快照，用于直接进入 /sessions/:sessionId 时的刷新恢复。 */
export async function fetchSessionDetail(sessionId: string, signal: AbortSignal): Promise<SessionView> {
  const response = await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}`, {
    credentials: 'same-origin',
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new SessionApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'SESSION_NOT_FOUND',
      typeof body?.message === 'string' ? body.message : '诊断会话不存在或无法读取。',
    )
  }
  return response.json()
}

/** 返回上一题重新编辑：撤销当前未答新题并回溯会话至上一题，同时带回原回答草稿。 */
export async function rewindSession(
  sessionId: string,
  params: { expectedVersion: number; idempotencyKey: string },
  signal: AbortSignal,
): Promise<SessionView> {
  const response = await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}/rewind`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new SessionApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'REWIND_FAILED',
      typeof body?.message === 'string' ? body.message : '暂时无法返回上一题，请重试。',
    )
  }
  return response.json()
}

/** 读取本场会话已记录的全部历史问答，供前端折叠回顾。 */
export async function fetchSessionTurns(sessionId: string, signal: AbortSignal): Promise<SessionTurnItem[]> {
  const response = await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}/turns`, {
    credentials: 'same-origin',
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new SessionApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'SESSION_NOT_FOUND',
      typeof body?.message === 'string' ? body.message : '无法读取问答历史。',
    )
  }
  const body = await response.json()
  return Array.isArray(body?.turns) ? body.turns : []
}

export type ReportGrade = 'excellent' | 'good' | 'fair' | 'poor' | 'unverified'
export type ReportMode = 'full' | 'fallback' | 'insufficient'
export type CoverageStatus = 'adequate' | 'partial' | 'insufficient'
export type ActionPriority = 'high' | 'medium' | 'consolidate'

export interface ReportEvidenceItem {
  turnId: string
  turnNumber: number
  quote: string
  startOffset: number
  endOffset: number
}

export interface ReportAdviceDetail {
  gapDetail: string
  actionStep: string
  verifyMethod: string
}

export interface ReportFindingItem {
  topicId: string
  criterionId: string
  criterionName: string
  claimText: string
  status: 'supported' | 'partial' | 'misconception' | 'unverified'
  grade: ReportGrade
  rationale: string
  evidence: ReportEvidenceItem[]
  missingReason: string | null
  openGaps: string[]
  suggestion: string
  adviceDetail: ReportAdviceDetail
}

export interface ReportActionPlanItem {
  priority: ActionPriority
  title: string
  description: string
}

export interface ReportQuestionFinding {
  turnId: string
  turnNumber: number
  questionText: string
  answerText: string | null
  criterionName: string | null
  targetAngle: string | null
  status: ReportFindingItem['status']
  rationale: string
  evidenceQuote: string | null
  gap: string | null
  gapResolvedByTurnNumber: number | null
  missingReason: 'skipped' | 'unanswered' | 'insufficientEvidence' | null
}

export interface ReportSummaryBlock {
  overallGrade: ReportGrade
  gradeReason: string
  headline: string
  overallSummary: string
  coverageNote: string
  strengths: string[]
  riskGaps: string[]
  nextActions: string[]
  actionPlan: ReportActionPlanItem[]
}

export interface ReportProjectSnapshot {
  projectName: string
  techStack: string
  stopReason: string | null
  answeredCount: number
  skippedCount: number
  totalTurns: number
}

export interface DiagnosisReportView {
  reportId: string
  sessionId: string
  projectId: string
  resumeId: string | null
  projectRevision: number
  rubricVersion: string
  seniorityBand: SeniorityBand
  reportMode: ReportMode
  coverageStatus: CoverageStatus
  projectSnapshot: ReportProjectSnapshot
  summary: ReportSummaryBlock
  findings: ReportFindingItem[]
  questionFindings: ReportQuestionFinding[]
  createdAt: string
  updatedAt: string
}

export interface SessionListItem {
  sessionId: string
  projectId: string
  projectName: string
  seniorityBand: SeniorityBand
  status: 'preparing' | 'awaitingAnswer' | 'processing' | 'completed' | 'failed' | string
  currentTurnNumber: number
  stopReason: string | null
  answeredTurnCount?: number
  hasReport: boolean
  reportMode: ReportMode | null
  createdAt: string
  updatedAt: string
  completedAt: string | null
}

export type ReportAccessStatus =
  | 'notCompleted'
  | 'locked'
  | 'legacyReadyToGenerate'
  | 'generating'
  | 'ready'
  | 'insufficientCoverage'
  | 'deliveryFailed'

export interface ReportPreviewTopic {
  topicId: string
  criterionName: string
  claimText: string
}

export interface ReportLockedPreview {
  projectId: string
  projectName: string
  techStack: string
  seniorityBand: SeniorityBand
  answeredCount: number
  skippedCount: number
  totalTurns: number
  topics: ReportPreviewTopic[]
}

export interface ReportStatusResponse {
  sessionId: string
  status: ReportAccessStatus
  preview: ReportLockedPreview | null
  quote: ReportUnlockQuote | null
  operationId: string | null
  refundedPoints: number | null
  report: DiagnosisReportView | null
}

/** 只读读取本场报告 7 态访问状态（不触发模型调用、不扣积分、不占名额）。 */
export async function fetchSessionReport(sessionId: string, signal?: AbortSignal): Promise<ReportStatusResponse> {
  const response = await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}/report`, {
    credentials: 'same-origin',
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new SessionApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'REPORT_UNAVAILABLE',
      typeof body?.message === 'string' ? body.message : '暂时无法加载诊断报告，请稍后重试。',
    )
  }
  return response.json()
}

/** 降级简版报告或已获权益任务免费重试升级，携带幂等键并由后端异步推进。 */
export async function retrySessionReport(
  sessionId: string,
  params: { idempotencyKey: string; operationId?: string | null },
  signal?: AbortSignal,
): Promise<ReportUnlockAck> {
  const response = await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}/report/retry`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      idempotencyKey: params.idempotencyKey,
      operationId: params.operationId ?? null,
    }),
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new SessionApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'REPORT_RETRY_FAILED',
      typeof body?.message === 'string' ? body.message : '重新汇总报告失败，请稍后重试。',
    )
  }
  return response.json()
}

/** 获取当前用户的历史诊断会话列表，支持按项目或简历过滤。 */
export async function fetchUserSessions(
  params?: { projectId?: string; resumeId?: string },
  signal?: AbortSignal,
): Promise<SessionListItem[]> {
  const query = new URLSearchParams()
  if (params?.projectId) query.set('projectId', params.projectId)
  if (params?.resumeId) query.set('resumeId', params.resumeId)
  const suffix = query.toString() ? `?${query}` : ''
  const response = await fetch(`/api/v1/sessions${suffix}`, {
    credentials: 'same-origin',
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new SessionApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'SESSIONS_UNAVAILABLE',
      typeof body?.message === 'string' ? body.message : '暂时无法读取历史诊断记录。',
    )
  }
  const body = await response.json()
  return Array.isArray(body?.sessions) ? body.sessions : []
}
