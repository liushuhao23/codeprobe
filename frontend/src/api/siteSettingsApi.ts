/** 用户端公开站点配置读取接口（无需登录）。 */

export interface PublicSiteSettings {
  siteName: string
  updatedAt: string | null
}

/** 读取后台配置的公开网页项目名称，禁用缓存确保改名后即时生效。 */
export async function fetchPublicSiteSettings(signal?: AbortSignal): Promise<PublicSiteSettings> {
  const response = await fetch('/api/v1/site/settings', {
    method: 'GET',
    cache: 'no-store',
    credentials: 'same-origin',
    signal,
  })
  if (!response.ok) {
    throw new Error('暂时无法读取站点配置。')
  }
  const data = (await response.json()) as Partial<PublicSiteSettings>
  const siteName = typeof data.siteName === 'string' ? data.siteName.trim() : ''
  if (!siteName) {
    throw new Error('站点名称为空。')
  }
  return {
    siteName,
    updatedAt: typeof data.updatedAt === 'string' ? data.updatedAt : null,
  }
}
