export interface PublicUser {
  userId: string
  username: string
}

export interface Credentials {
  username: string
  password: string
}

/** 发起同源认证请求，只使用浏览器管理的 Cookie。 */
async function requestAuth(path: string, method = 'GET', credentials?: Credentials) {
  return fetch(`/api/v1${path}`, {
    method,
    credentials: 'same-origin',
    headers: credentials ? { 'Content-Type': 'application/json' } : undefined,
    body: credentials ? JSON.stringify(credentials) : undefined,
    signal: AbortSignal.timeout(10_000),
  })
}

/** 将认证接口的受控消息转换成界面错误，网络异常交调用方展示。 */
async function readAuthError(response: Response): Promise<Error> {
  const body = await response.json().catch(() => null)
  return new Error(typeof body?.message === 'string' ? body.message : '认证服务暂时不可用，请稍后重试。')
}

/** 刷新时查询当前用户；未登录与服务故障分开处理。 */
export async function fetchCurrentUser(): Promise<PublicUser | null> {
  const response = await requestAuth('/me')
  if (response.status === 401) return null
  if (!response.ok) throw await readAuthError(response)
  return response.json()
}

/** 提交注册或登录表单并返回公开账号信息。 */
export async function submitCredentials(mode: 'login' | 'register', credentials: Credentials): Promise<PublicUser> {
  const response = await requestAuth(`/auth/${mode}`, 'POST', credentials)
  if (!response.ok) throw await readAuthError(response)
  return response.json()
}

/** 只有服务端确认撤销成功后才结束本地登录状态。 */
export async function logout(): Promise<void> {
  const response = await requestAuth('/auth/logout', 'POST')
  if (!response.ok) throw await readAuthError(response)
}
