/** 用户端积分账户、不可变流水查询与报告解锁接口封装。 */

export type DiscountType = 'percent' | 'fixedOff' | 'fixedPrice'
export type EntitlementSource = 'pointsUnlock' | 'legacyMigration'
export type LedgerBizType =
  | 'registerBonus'
  | 'dailyCheckIn'
  | 'recharge'
  | 'rechargeRefund'
  | 'rechargeRefundRevert'
  | 'reportUnlock'
  | 'reportRefund'
  | 'adminAdjust'
  | string

export interface PointsAccountView {
  totalBalance: number
  bonusBalance: number
  purchasedBalance: number
  reportBasePoints: number
  pointsPerYuan: number
  settingsVersion: number
}

export interface PointLedgerItem {
  ledgerId: string
  bonusDelta: number
  purchasedDelta: number
  totalDelta: number
  bonusBalanceAfter: number
  purchasedBalanceAfter: number
  totalBalanceAfter: number
  bizType: LedgerBizType
  refId: string | null
  campaignId: string | null
  remark: string
  createdAt: string
}

export interface PointLedgerResult {
  items: PointLedgerItem[]
  nextCursor: string | null
}

export interface ReportUnlockQuote {
  quoteToken: string
  expiresAt: string
  settingsVersion: number
  basePoints: number
  discountPoints: number
  paidPoints: number
  campaignId: string | null
  campaignName: string | null
  campaignDescription: string | null
  campaignVersion: number | null
  discountType: DiscountType | null
  discountValue: number | null
  totalBalance: number
  bonusBalance: number
  purchasedBalance: number
  canAfford: boolean
  shortfallPoints: number
}

export interface ReportUnlockAck {
  status: 'generating' | 'ready'
  operationId: string | null
  entitlementSource: EntitlementSource
  paidPoints: number
  remainingBalance: number
  bonusBalance: number
  purchasedBalance: number
}

export interface CheckInDayNode {
  day: number
  points: number
  status: 'done' | 'today' | 'future'
  isGrand: boolean
}

export interface DailyCheckInStatusView {
  enabled: boolean
  todayDate: string
  signedToday: boolean
  streakDays: number
  cycleDay: number
  todayPoints: number
  weekTotalPoints: number
  basePoints: number
  day7Points: number
  bonusCap: number
  currentBonusBalance: number
  isBonusCapped: boolean
  todayCapped: boolean
  days: CheckInDayNode[]
}

export interface DailyCheckInActionResult {
  alreadySignedToday: boolean
  pointsGranted: number
  capped: boolean
  bonusBalance: number
  purchasedBalance: number
  totalBalance: number
  status: DailyCheckInStatusView
}

export interface PointsErrorExtra {
  quote?: ReportUnlockQuote
  shortfallPoints?: number
  refundedPoints?: number
  operationId?: string
}

export class PointsApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly extra: PointsErrorExtra = {},
  ) {
    super(message)
  }
}

/** 读取当前用户的积分总余额、赠送/购买明细与基准定价配置。 */
export async function fetchMyPoints(signal?: AbortSignal): Promise<PointsAccountView> {
  const response = await fetch('/api/v1/points/me', {
    credentials: 'same-origin',
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new PointsApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'POINTS_UNAVAILABLE',
      typeof body?.message === 'string' ? body.message : '暂时无法获取积分余额，请稍后重试。',
    )
  }
  return response.json()
}

/** 按游标分页读取当前用户的不可变积分变动流水。 */
export async function fetchMyPointLedger(
  params?: { limit?: number; cursor?: string | null },
  signal?: AbortSignal,
): Promise<PointLedgerResult> {
  const query = new URLSearchParams()
  if (params?.limit) query.set('limit', String(params.limit))
  if (params?.cursor) query.set('cursor', params.cursor)
  const suffix = query.toString() ? `?${query}` : ''
  const response = await fetch(`/api/v1/points/ledger${suffix}`, {
    credentials: 'same-origin',
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new PointsApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'POINTS_LEDGER_UNAVAILABLE',
      typeof body?.message === 'string' ? body.message : '暂时无法加载积分流水明细。',
    )
  }
  return response.json()
}

/** 确认报价后解锁诊断报告（或发起旧版免费报告生成），返回 202 生成任务或 200 就绪态。 */
export async function unlockSessionReport(
  sessionId: string,
  params: { idempotencyKey: string; quoteToken?: string | null },
  signal?: AbortSignal,
): Promise<ReportUnlockAck> {
  const response = await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}/report/unlock`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      idempotencyKey: params.idempotencyKey,
      quoteToken: params.quoteToken ?? null,
    }),
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new PointsApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'REPORT_UNLOCK_FAILED',
      typeof body?.message === 'string' ? body.message : '解锁报告失败，请稍后重试。',
      {
        quote: body?.quote as ReportUnlockQuote | undefined,
        shortfallPoints: typeof body?.shortfallPoints === 'number' ? body.shortfallPoints : undefined,
        refundedPoints: typeof body?.refundedPoints === 'number' ? body.refundedPoints : undefined,
        operationId: typeof body?.operationId === 'string' ? body.operationId : undefined,
      },
    )
  }
  return response.json()
}

/** 查询当前登录用户的每日签到状态、7 天进度与赠送积分封顶提示。 */
export async function fetchCheckInStatus(signal?: AbortSignal): Promise<DailyCheckInStatusView> {
  const response = await fetch('/api/v1/points/checkin/status', {
    credentials: 'same-origin',
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new PointsApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'CHECKIN_STATUS_UNAVAILABLE',
      typeof body?.message === 'string' ? body.message : '暂时无法获取签到状态，请稍后重试。',
    )
  }
  return response.json()
}

/** 执行今日签到（同日幂等，不重复发放积分）。 */
export async function performDailyCheckIn(signal?: AbortSignal): Promise<DailyCheckInActionResult> {
  const response = await fetch('/api/v1/points/checkin', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    signal,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new PointsApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'CHECKIN_FAILED',
      typeof body?.message === 'string' ? body.message : '签到失败，请稍后重试。',
    )
  }
  return response.json()
}
