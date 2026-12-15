/** 用户端支付宝在线充值、订单查询与关单接口封装。 */

export interface RechargePackageView {
  packageCode: string
  label: string
  amountYuan: string
  points: number
  recommended: boolean
}

export interface RechargePackagesResponse {
  enabled: boolean
  env: string
  pointsPerYuan: number
  minCustomPoints: number
  maxCustomPoints: number
  customPointsStep: number
  packages: RechargePackageView[]
}

export interface PaymentOrderView {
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
  returnUrl: string | null
  returnPath: string | null
  grantedLedgerId: string | null
  creditedAt: string | null
  paidAt: string | null
  closedAt: string | null
  createdAt: string
}

export interface CreateRechargeOrderResponse {
  order: PaymentOrderView
  paymentHtml: string
}

export interface QueryAlipayOrderResponse {
  order: PaymentOrderView
  businessState: string
  alipayTradeStatus: string | null
  tradeNo: string | null
  totalAmount: string | null
  pointsCredited: boolean
  subCode?: string | null
  subMsg?: string | null
}

export interface CloseAlipayOrderResponse {
  order: PaymentOrderView
  closed: boolean
  subCode?: string | null
  subMsg?: string | null
}

export class PaymentApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

async function parseJsonSafe(response: Response): Promise<Record<string, unknown> | null> {
  try {
    return (await response.json()) as Record<string, unknown>
  } catch {
    return null
  }
}

/** 生成下单幂等键，防止连点或重试产生重复待支付订单。 */
export function createRechargeIdempotencyKey(packageCode: string): string {
  const randomPart = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID().replace(/-/g, '').slice(0, 16)
    : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`
  return `recharge-${packageCode}-${randomPart}`
}

/** 查询当前在线充值开放状态、充值比例与服务端锁定的充值档位列表。 */
export async function fetchRechargePackages(signal?: AbortSignal): Promise<RechargePackagesResponse> {
  const response = await fetch('/api/v1/payments/alipay/packages', {
    method: 'GET',
    credentials: 'include',
    signal,
  })
  if (!response.ok) {
    const body = await parseJsonSafe(response)
    throw new PaymentApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'PAYMENT_UNAVAILABLE',
      typeof body?.message === 'string' ? body.message : '暂时无法获取充值档位，请稍后重试。',
    )
  }
  return (await response.json()) as RechargePackagesResponse
}

/** 创建或幂等复用本人充值订单，返回可自动提交的支付宝收银台 HTML 表单。 */
export async function createRechargeOrder(
  params: {
    packageCode: string
    customPoints?: number | null
    idempotencyKey: string
    returnPath?: string | null
  },
  signal?: AbortSignal,
): Promise<CreateRechargeOrderResponse> {
  const payload: Record<string, unknown> = {
    packageCode: params.packageCode,
    idempotencyKey: params.idempotencyKey,
    returnPath: params.returnPath ?? null,
  }
  if (params.packageCode === 'custom') {
    payload.customPoints = params.customPoints
  }
  const response = await fetch('/api/v1/payments/alipay/orders', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  })
  if (!response.ok) {
    const body = await parseJsonSafe(response)
    throw new PaymentApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'ORDER_CREATE_FAILED',
      typeof body?.message === 'string' ? body.message : '创建充值订单失败，请稍后重试。',
    )
  }
  return (await response.json()) as CreateRechargeOrderResponse
}

/** 查询当前登录用户本人的最近充值订单列表。 */
export async function fetchMyRechargeOrders(limit = 10, signal?: AbortSignal): Promise<PaymentOrderView[]> {
  const response = await fetch(`/api/v1/payments/alipay/orders?limit=${limit}`, {
    method: 'GET',
    credentials: 'include',
    signal,
  })
  if (!response.ok) {
    const body = await parseJsonSafe(response)
    throw new PaymentApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'ORDER_LIST_FAILED',
      typeof body?.message === 'string' ? body.message : '暂时无法加载充值记录。',
    )
  }
  const data = (await response.json()) as { orders: PaymentOrderView[] }
  return data.orders
}

/** 主动向支付宝查单并幂等同步本人订单状态与购买积分入账。 */
export async function queryAlipayOrder(outTradeNo: string, signal?: AbortSignal): Promise<QueryAlipayOrderResponse> {
  const response = await fetch(`/api/v1/payments/alipay/orders/${encodeURIComponent(outTradeNo)}/query`, {
    method: 'POST',
    credentials: 'include',
    signal,
  })
  if (!response.ok) {
    const body = await parseJsonSafe(response)
    throw new PaymentApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'ORDER_QUERY_FAILED',
      typeof body?.message === 'string' ? body.message : '暂时无法确认支付结果，请稍后重试。',
    )
  }
  return (await response.json()) as QueryAlipayOrderResponse
}

/** 关闭当前登录用户本人的未支付订单。 */
export async function closeAlipayOrder(outTradeNo: string, signal?: AbortSignal): Promise<CloseAlipayOrderResponse> {
  const response = await fetch(`/api/v1/payments/alipay/orders/${encodeURIComponent(outTradeNo)}/close`, {
    method: 'POST',
    credentials: 'include',
    signal,
  })
  if (!response.ok) {
    const body = await parseJsonSafe(response)
    throw new PaymentApiError(
      response.status,
      typeof body?.code === 'string' ? body.code : 'ORDER_CLOSE_FAILED',
      typeof body?.message === 'string' ? body.message : '关闭未支付订单失败，请稍后重试。',
    )
  }
  return (await response.json()) as CloseAlipayOrderResponse
}
