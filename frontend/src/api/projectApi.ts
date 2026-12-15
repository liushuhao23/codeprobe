export interface ProjectParseResult {
  status: 'recognized' | 'noProject' | 'multipleProjects'
  projectName: string | null
  projectDescription: string | null
  techStack: string[]
  workContent: string | null
  workResults: string | null
}

export class ProjectParseError extends Error {
  constructor(readonly code: string) {
    super(code)
  }
}

export interface ProjectSaveInput {
  projectName: string
  projectDescription: string
  techStack: string
  workContent: string
  workResults: string
}

export class ProjectSaveRejected extends Error {}

export const projectBatchLimit = 50

export interface ProjectBatchOptions {
  resumeName?: string
  sourceType?: 'resumeImport' | 'manual'
}

/** 仅提交确认后的字段；只有核对到完整的创建响应才认为保存成功。 */
export async function saveProjectBatch(
  projects: ProjectSaveInput[],
  options?: ProjectBatchOptions,
): Promise<number> {
  const payload: {
    projects: ProjectSaveInput[]
    resumeName?: string
    sourceType?: 'resumeImport' | 'manual'
  } = { projects }
  if (options?.resumeName?.trim()) payload.resumeName = options.resumeName.trim()
  if (options?.sourceType) payload.sourceType = options.sourceType
  const response = await fetch('/api/v1/projects/batch', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(15_000),
  })
  if (response.status === 401) {
    throw new ProjectSaveRejected('请在新标签页登录后回到本页重试，填写内容仍保留。')
  }
  if (response.status === 403 || response.status === 422) {
    throw new ProjectSaveRejected('保存请求未通过校验，请检查当前页面地址或项目内容后重试。')
  }
  if (response.status === 201) {
    const result = await response.json()
    if (Array.isArray(result?.projects) && result.projects.length === projects.length
      && result.projects.every((item: { projectId?: unknown; revision?: unknown } | null) =>
        typeof item?.projectId === 'string' && item.projectId.length > 0 && item.revision === 1)) {
      return result.projects.length
    }
  }
  throw new Error('保存结果未知。')
}

/** 只提交本次粘贴文本，识别不保存项目。页面切换或超时可停止等待。 */
export async function recognizeProject(text: string, signal: AbortSignal): Promise<ProjectParseResult> {
  const response = await fetch('/api/v1/projects/parse', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text }),
    // 比后端的一分钟总时限多等 5 秒，以便接收明确的超时响应。
    signal: AbortSignal.any([signal, AbortSignal.timeout(65_000)]),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const fallbackCode = response.status === 504 ? 'PROJECT_PARSE_TIMEOUT' : 'PROJECT_PARSE_UNAVAILABLE'
    throw new ProjectParseError(typeof body?.code === 'string' ? body.code : fallbackCode)
  }
  return response.json()
}

export type ProjectClaimStatus = 'ready' | 'extracting' | 'empty'

export interface ProjectListItem {
  projectId: string
  projectName: string
  techStack: string | null
  updatedAt: string
  claimStatus?: ProjectClaimStatus
}

export interface ProjectDetail extends ProjectListItem, Omit<ProjectSaveInput, 'projectName' | 'techStack'> {
  createdAt: string
  revision: number
}

export interface ResumeGroup {
  resumeId: string
  resumeName: string
  sourceType: 'resumeImport' | 'manual'
  createdAt: string
  updatedAt: string
  projects: ProjectListItem[]
}

export interface ResumeWorkspaceSummary {
  totalProjects: number
  inProgressSessions: number
  reportCount: number
}

export interface ResumeWorkspaceResult {
  resumes: ResumeGroup[]
  manualProjects: ProjectListItem[]
  summary: ResumeWorkspaceSummary
}

export class ProjectWorkspaceError extends Error {
  constructor(readonly status: number) {
    super('项目请求未成功。')
  }
}

/** 获取按简历版本分组的工作台数据，以及未归属的手动项目。 */
export async function fetchResumeWorkspace(signal: AbortSignal): Promise<ResumeWorkspaceResult> {
  const response = await fetch('/api/v1/resumes', {
    signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
  })
  if (!response.ok) throw new ProjectWorkspaceError(response.status)
  return response.json()
}

/** 重命名指定的简历版本。 */
export async function renameResume(resumeId: string, resumeName: string): Promise<{
  resumeId: string
  resumeName: string
  updatedAt: string
}> {
  const response = await fetch(`/api/v1/resumes/${encodeURIComponent(resumeId)}`, {
    method: 'PATCH',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ resumeName: resumeName.trim() }),
    signal: AbortSignal.timeout(15_000),
  })
  if (!response.ok) throw new ProjectWorkspaceError(response.status)
  return response.json()
}

/** 删除指定的简历版本及其关联的全部项目。 */
export async function deleteResume(resumeId: string): Promise<void> {
  const response = await fetch(`/api/v1/resumes/${encodeURIComponent(resumeId)}`, {
    method: 'DELETE',
    credentials: 'same-origin',
    signal: AbortSignal.timeout(15_000),
  })
  if (!response.ok) throw new ProjectWorkspaceError(response.status)
}

/** 删除单个项目。 */
export async function deleteProject(projectId: string): Promise<void> {
  const response = await fetch(`/api/v1/projects/${encodeURIComponent(projectId)}`, {
    method: 'DELETE',
    credentials: 'same-origin',
    signal: AbortSignal.timeout(15_000),
  })
  if (!response.ok) throw new ProjectWorkspaceError(response.status)
}

/** 获取一页项目摘要；游标直接使用上页接口的返回值。 */
export async function fetchProjectPage(cursor: string | null, signal: AbortSignal): Promise<{
  projects: ProjectListItem[]
  nextCursor: string | null
}> {
  const query = new URLSearchParams({ limit: '20' })
  if (cursor) query.set('cursor', cursor)
  const response = await fetch(`/api/v1/projects?${query}`, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
  })
  if (!response.ok) throw new ProjectWorkspaceError(response.status)
  return response.json()
}

/** 读取一个项目的完整字段和当前修订号。 */
export async function fetchProjectDetail(projectId: string, signal: AbortSignal): Promise<ProjectDetail> {
  const response = await fetch(`/api/v1/projects/${encodeURIComponent(projectId)}`, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
  })
  if (!response.ok) throw new ProjectWorkspaceError(response.status)
  return response.json()
}

/** 只提交修改字段，交由服务端校验修订号。 */
export async function updateProject(
  projectId: string, expectedRevision: number, changes: Partial<ProjectSaveInput>,
): Promise<void> {
  const response = await fetch(`/api/v1/projects/${encodeURIComponent(projectId)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ expectedRevision, ...changes }),
    signal: AbortSignal.timeout(15_000),
  })
  if (!response.ok) throw new ProjectWorkspaceError(response.status)
}
