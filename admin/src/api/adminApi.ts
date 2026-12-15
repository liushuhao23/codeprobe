/** CodeProbe 独立运营后台 API 封装（全部访问 /api/v1/admin/*）。 */

export type DiscountType = 'percent' | 'fixedOff' | 'fixedPrice'
export type AdminBucket = 'bonus' | 'purchased'

export interface PublicAdmin {
  adminId: string
  username: string
  displayName: string
}

export interface AdminUserSummary {
  userId: string
  username: string
  isActive: boolean
  projectCount: number
  sessionCount: number
  createdAt: string
}

export interface AdminUserListResult {
  items: AdminUserSummary[]
  total: number
  page: number
  pageSize: number
}

export interface AdminUserDetail {
  userId: string
  username: string
  isActive: boolean
  projectCount: number
  sessionCount: number
  completedSessionCount: number
  unlockedReportCount: number
  createdAt: string
}

export interface AdminPointAccountItem {
  userId: string
  username: string
  isActive: boolean
  totalBalance: number
  bonusBalance: number
  purchasedBalance: number
  updatedAt: string | null
}

export interface AdminPointAccountListResult {
  items: AdminPointAccountItem[]
  total: number
  page: number
  pageSize: number
}

export interface PointLedgerItem {
  ledgerId: string
  bonusDelta: number
  purchasedDelta: number
  totalDelta: number
  bonusBalanceAfter: number
  purchasedBalanceAfter: number
  totalBalanceAfter: number
  bizType: string
  refId: string | null
  campaignId: string | null
  remark: string
  createdAt: string
}

export interface PointLedgerResult {
  items: PointLedgerItem[]
  nextCursor: string | null
}

export interface AdminPointAdjustInput {
  bucket: AdminBucket
  delta: number
  reason: string
  idempotencyKey: string
  relatedOrderId?: string | null
}

export interface AdminPointAdjustResult {
  ledgerId: string
  userId: string
  bucket: AdminBucket
  delta: number
  bonusBalance: number
  purchasedBalance: number
  totalBalance: number
  idempotentReplay: boolean
}

export interface AdminPointSettingsView {
  registerBonusPoints: number
  reportBasePoints: number
  pointsPerYuan: number
  version: number
  updatedAt: string | null
}

export interface AdminSiteSettingsView {
  siteName: string
  version: number
  updatedAt: string | null
}

export interface AdminCampaignItem {
  campaignId: string
  name: string
  description: string
  discountType: DiscountType
  discountValue: number
  startsAt: string
  endsAt: string
  isEnabled: boolean
  maxUsesPerUser: number | null
  maxTotalUses: number | null
  usedCount: number
  version: number
  createdAt: string
  updatedAt: string
}

export interface AdminUsageBucket {
  key: string
  calls: number
  promptTokens: number
  completionTokens: number
  totalTokens: number
  unknownCalls: number
}

export interface AdminUsageSummary {
  startDate: string
  endDate: string
  timezone: string
  totalCalls: number
  promptTokens: number
  completionTokens: number
  totalTokens: number
  unknownCalls: number
  byDay: AdminUsageBucket[]
  byModel: AdminUsageBucket[]
  byNode: AdminUsageBucket[]
}

export interface AdminAuditLogItem {
  auditId: string
  adminId: string | null
  adminUsername: string
  action: string
  targetType: string
  targetId: string
  reason: string
  beforeValue: Record<string, unknown> | null
  afterValue: Record<string, unknown> | null
  requestId: string
  createdAt: string
}

export interface AdminAuditLogListResult {
  items: AdminAuditLogItem[]
  total: number
  page: number
  pageSize: number
}

export class AdminApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message)
  }
}

export function createAdminIdempotencyKey(prefix: string): string {
  const random = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
  return `${prefix}-${random}`
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    credentials: 'same-origin',
    ...init,
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers ?? {}),
    },
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new AdminApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'ADMIN_REQUEST_FAILED',
      typeof body?.message === 'string' ? body.message : '请求失败，请稍后重试。',
    )
  }
  if (response.status === 204) return undefined as T
  return response.json()
}

export const adminAuthApi = {
  login: (username: string, password: string) =>
    requestJson<PublicAdmin>('/api/v1/admin/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  logout: () => requestJson<void>('/api/v1/admin/auth/logout', { method: 'POST' }),
  me: () => requestJson<PublicAdmin>('/api/v1/admin/me'),
}

export const adminUsersApi = {
  list: (params: { keyword?: string; isActive?: boolean | null; page?: number; pageSize?: number }) => {
    const query = new URLSearchParams()
    if (params.keyword?.trim()) query.set('keyword', params.keyword.trim())
    if (params.isActive !== null && params.isActive !== undefined) query.set('isActive', String(params.isActive))
    if (params.page) query.set('page', String(params.page))
    if (params.pageSize) query.set('pageSize', String(params.pageSize))
    return requestJson<AdminUserListResult>(`/api/v1/admin/users?${query}`)
  },
  detail: (userId: string) => requestJson<AdminUserDetail>(`/api/v1/admin/users/${encodeURIComponent(userId)}`),
  updateStatus: (userId: string, isActive: boolean, reason: string) =>
    requestJson<AdminUserDetail>(`/api/v1/admin/users/${encodeURIComponent(userId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ isActive, reason }),
    }),
}

export const adminPointsApi = {
  listAccounts: (params: { keyword?: string; page?: number; pageSize?: number }) => {
    const query = new URLSearchParams()
    if (params.keyword?.trim()) query.set('keyword', params.keyword.trim())
    if (params.page) query.set('page', String(params.page))
    if (params.pageSize) query.set('pageSize', String(params.pageSize))
    return requestJson<AdminPointAccountListResult>(`/api/v1/admin/points/accounts?${query}`)
  },
  userLedger: (userId: string, cursor?: string | null) => {
    const query = new URLSearchParams({ limit: '20' })
    if (cursor) query.set('cursor', cursor)
    return requestJson<PointLedgerResult>(`/api/v1/admin/users/${encodeURIComponent(userId)}/points/ledger?${query}`)
  },
  adjust: (userId: string, payload: AdminPointAdjustInput) =>
    requestJson<AdminPointAdjustResult>(`/api/v1/admin/users/${encodeURIComponent(userId)}/points/adjustments`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getSettings: () => requestJson<AdminPointSettingsView>('/api/v1/admin/points/settings'),
  updateSettings: (payload: {
    expectedVersion: number
    registerBonusPoints: number
    reportBasePoints: number
    reason: string
  }) =>
    requestJson<AdminPointSettingsView>('/api/v1/admin/points/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  getCheckInSettings: () =>
    requestJson<AdminCheckInSettingsView>('/api/v1/admin/points/checkin-settings'),
  updateCheckInSettings: (payload: {
    checkInEnabled: boolean
    checkInBasePoints: number
    checkInDay7Points: number
    checkInBonusCap: number
    reason: string
  }) =>
    requestJson<AdminCheckInSettingsView>('/api/v1/admin/points/checkin-settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  listCampaigns: () => requestJson<{ items: AdminCampaignItem[] }>('/api/v1/admin/campaigns'),
  createCampaign: (payload: {
    name: string
    description: string
    discountType: DiscountType
    discountValue: number
    startsAt: string
    endsAt: string
    isEnabled: boolean
    maxUsesPerUser: number | null
    maxTotalUses: number | null
    reason: string
  }) =>
    requestJson<AdminCampaignItem>('/api/v1/admin/campaigns', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateCampaign: (
    campaignId: string,
    payload: {
      expectedVersion: number
      name?: string
      description?: string
      discountType?: DiscountType
      discountValue?: number
      startsAt?: string
      endsAt?: string
      isEnabled?: boolean
      maxUsesPerUser?: number | null
      clearMaxUsesPerUser?: boolean
      maxTotalUses?: number | null
      clearMaxTotalUses?: boolean
      reason: string
    },
  ) =>
    requestJson<AdminCampaignItem>(`/api/v1/admin/campaigns/${encodeURIComponent(campaignId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
}

export interface AdminCheckInSettingsView {
  checkInEnabled: boolean
  checkInBasePoints: number
  checkInDay7Points: number
  checkInBonusCap: number
  weekTotalPoints: number
  updatedAt: string
}

export interface AdminPaymentRefundRecord {
  refundId: string
  outRequestNo: string
  refundAmount: string
  pointsDeducted: number
  refundReason: string | null
  status: string
  fundChange: string | null
  deductLedgerId: string | null
  revertLedgerId: string | null
  createdAt: string
  updatedAt: string
}

export interface AdminPaymentOrderView {
  orderId: string
  outTradeNo: string
  userId: string | null
  packageCode: string | null
  pointsToGrant: number
  subject: string
  totalAmount: string
  refundedAmount: string
  status: string
  alipayTradeStatus: string | null
  tradeNo: string | null
  grantedLedgerId: string | null
  creditedAt: string | null
  paidAt: string | null
  closedAt: string | null
  createdAt: string
}

export interface AdminPaymentOrderItem {
  order: AdminPaymentOrderView
  username: string | null
  userPurchasedBalance: number | null
  refundableAmount: string
  hasProcessingRefund: boolean
  refunds: AdminPaymentRefundRecord[]
}

export interface AdminPaymentOrderListResult {
  orders: AdminPaymentOrderItem[]
  total: number
  page: number
  pageSize: number
}

export interface AdminPaymentQueryResult {
  order: AdminPaymentOrderView
  businessState: string
  alipayTradeStatus: string | null
  tradeNo: string | null
  totalAmount: string | null
  pointsCredited: boolean
  subCode?: string | null
  subMsg?: string | null
}

export interface AdminPaymentRefundResult {
  outTradeNo: string
  outRequestNo: string
  refundAmount: string
  pointsDeducted: number
  status: string
  fundChange: string | null
  needRefundQuery: boolean
  subCode?: string | null
  subMsg?: string | null
}

export interface AdminPaymentRefundQueryResult {
  outTradeNo: string
  outRequestNo: string
  refundStatus: string
  refundAmount: string | null
  totalAmount: string | null
  pointsDeducted: number
  subCode?: string | null
  subMsg?: string | null
}

export interface AdminReconcileRefundResult {
  outTradeNo: string
  outRequestNo: string
  refundStatus: string
  orderStatus: string
  pointsReverted: number
  note: string
}

export interface AdminPaymentSwitchView {
  switchEnabled: boolean
  envConfigured: boolean
  effectiveEnabled: boolean
  env: string
  minCustomPoints: number
  updatedAt: string | null
}

export const adminPaymentsApi = {
  getSwitch: () => requestJson<AdminPaymentSwitchView>('/api/v1/admin/payments/switch'),
  updateSwitch: (payload: { enabled?: boolean; minCustomPoints?: number; reason: string }) =>
    requestJson<AdminPaymentSwitchView>('/api/v1/admin/payments/switch', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  listOrders: (params: { status?: string; keyword?: string; page?: number; pageSize?: number }) => {
    const query = new URLSearchParams()
    if (params.status?.trim()) query.set('status', params.status.trim())
    if (params.keyword?.trim()) query.set('keyword', params.keyword.trim())
    if (params.page) query.set('page', String(params.page))
    if (params.pageSize) query.set('pageSize', String(params.pageSize))
    return requestJson<AdminPaymentOrderListResult>(`/api/v1/admin/payments/orders?${query}`)
  },
  queryOrder: (outTradeNo: string) =>
    requestJson<AdminPaymentQueryResult>(`/api/v1/admin/payments/orders/${encodeURIComponent(outTradeNo)}/query`, {
      method: 'POST',
    }),
  refundOrder: (outTradeNo: string, payload: { refundAmount: string; outRequestNo?: string; refundReason: string }) =>
    requestJson<AdminPaymentRefundResult>(`/api/v1/admin/payments/orders/${encodeURIComponent(outTradeNo)}/refund`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  queryRefund: (outTradeNo: string, outRequestNo: string) =>
    requestJson<AdminPaymentRefundQueryResult>(
      `/api/v1/admin/payments/orders/${encodeURIComponent(outTradeNo)}/refunds/${encodeURIComponent(outRequestNo)}/query`,
      { method: 'POST' },
    ),
  reconcileRefund: (
    outTradeNo: string,
    outRequestNo: string,
    payload: { resolution: 'confirmSuccess' | 'confirmFailed'; reason: string },
  ) =>
    requestJson<AdminReconcileRefundResult>(
      `/api/v1/admin/payments/orders/${encodeURIComponent(outTradeNo)}/refunds/${encodeURIComponent(outRequestNo)}/reconcile`,
      { method: 'POST', body: JSON.stringify(payload) },
    ),
}

export const adminMonitorApi = {
  usage: (params: { startDate?: string; endDate?: string }) => {
    const query = new URLSearchParams()
    if (params.startDate) query.set('startDate', params.startDate)
    if (params.endDate) query.set('endDate', params.endDate)
    const suffix = query.toString() ? `?${query}` : ''
    return requestJson<AdminUsageSummary>(`/api/v1/admin/usage${suffix}`)
  },
  auditLogs: (params: { action?: string; page?: number; pageSize?: number }) => {
    const query = new URLSearchParams()
    if (params.action?.trim()) query.set('action', params.action.trim())
    if (params.page) query.set('page', String(params.page))
    if (params.pageSize) query.set('pageSize', String(params.pageSize))
    return requestJson<AdminAuditLogListResult>(`/api/v1/admin/audit-logs?${query}`)
  },
}

export const adminSiteApi = {
  getSettings: () => requestJson<AdminSiteSettingsView>('/api/v1/admin/site/settings'),
  updateSettings: (payload: { expectedVersion: number; siteName: string; reason: string }) =>
    requestJson<AdminSiteSettingsView>('/api/v1/admin/site/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
}
