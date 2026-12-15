import type { ProjectSaveInput } from './projectApi'

export interface ResumeCandidate extends Omit<ProjectSaveInput, 'projectDescription' | 'techStack' | 'workContent' | 'workResults'> {
  projectDescription: string | null
  techStack: string[]
  workContent: string | null
  workResults: string | null
  titlePage: number
  reviewFields: (keyof ProjectSaveInput)[]
}

export interface ResumeResult {
  status: 'recognized' | 'partial' | 'noProject'
  projects: ResumeCandidate[]
  unreadablePages: number[]
  ocrTimedOutPages: number[]
  layoutReviewPages: number[]
  unassigned: { page: number; text: string }[]
}

export class ResumeImportError extends Error {
  constructor(readonly code: string, message: string, readonly requestId?: string) {
    super(message)
  }
}

/** 拦截不完整的成功响应，避免组件按有效结果渲染。 */
function isResumeResult(value: unknown): value is ResumeResult {
  if (!value || typeof value !== 'object') return false
  const result = value as Partial<ResumeResult>
  return (result.status === 'recognized' || result.status === 'partial' || result.status === 'noProject')
    && [result.unreadablePages, result.ocrTimedOutPages, result.layoutReviewPages]
      .every(pages => Array.isArray(pages) && pages.every(Number.isInteger))
    && Array.isArray(result.projects) && result.projects.every(project => project
      && typeof project.projectName === 'string'
      && [project.projectDescription, project.workContent, project.workResults].every(field => field === null || typeof field === 'string')
      && Array.isArray(project.techStack) && project.techStack.every(term => typeof term === 'string')
      && Number.isInteger(project.titlePage)
      && Array.isArray(project.reviewFields) && project.reviewFields.every(field =>
        ['projectDescription', 'techStack', 'workContent', 'workResults'].includes(field)))
    && Array.isArray(result.unassigned) && result.unassigned.every(fragment =>
      fragment && Number.isInteger(fragment.page) && typeof fragment.text === 'string')
}

/** 发送 PDF 原始字节；上传完成事件用于区分传输文件和等待识别。 */
export function recognizeResume(file: File, signal: AbortSignal, onUploaded: () => void): Promise<ResumeResult> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException('上传已取消。', 'AbortError'))
      return
    }
    const request = new XMLHttpRequest()
    const abort = () => request.abort()
    request.open('POST', '/api/v1/projects/resume/parse')
    request.setRequestHeader('Content-Type', 'application/pdf')
    request.setRequestHeader('X-Resume-Processing-Consent', '1')
    request.responseType = 'json'
    request.timeout = 180_000
    request.upload.addEventListener('load', onUploaded)
    request.addEventListener('loadend', () => signal.removeEventListener('abort', abort))
    request.addEventListener('abort', () => reject(new DOMException('上传已取消。', 'AbortError')))
    request.addEventListener('timeout', () => reject(new ResumeImportError('RESUME_CLIENT_TIMEOUT', '等待响应超时，请重试。')))
    request.addEventListener('error', () => reject(new ResumeImportError('RESUME_NETWORK_ERROR', '无法连接识别服务，请检查网络后重试。')))
    request.addEventListener('load', () => {
      const body = request.response
      if (request.status === 200 && isResumeResult(body)) {
        resolve(body)
      } else {
        reject(new ResumeImportError(
          typeof body?.code === 'string' ? body.code : 'RESUME_PARSE_UNAVAILABLE',
          typeof body?.message === 'string' ? body.message : '简历识别暂不可用，请稍后重试。',
          typeof body?.requestId === 'string' ? body.requestId : undefined,
        ))
      }
    })
    signal.addEventListener('abort', abort, { once: true })
    request.send(file)
  })
}
