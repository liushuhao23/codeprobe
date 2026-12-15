import { expect, test, type Page } from '@playwright/test'

test.use({
  baseURL: process.env.AUTH_TEST_URL ?? 'http://127.0.0.1:4173',
  channel: process.env.AUTH_TEST_BROWSER_CHANNEL || undefined,
})

const resumePath = '**/api/v1/projects/resume/parse'
const pdf = Buffer.from('%PDF-1.7\n合成简历样本')
const baseResult = { unreadablePages: [], ocrTimedOutPages: [], layoutReviewPages: [], unassigned: [] }
const candidate = {
  projectName: '星桥平台', projectDescription: '用于工单协作', techStack: [], workContent: '开发筛选入口',
  workResults: null, titlePage: 1, reviewFields: ['workResults'],
}

async function openUpload(page: Page) {
  await page.route('**/api/v1/me', route => route.fulfill({ json: { userId: 'resume-test', username: 'tester' } }))
  await page.goto('/projects/new')
  await page.getByRole('button', { name: '从简历导入' }).click()
  await expect(page.getByRole('heading', { name: '上传简历' })).toBeFocused()
}

async function selectPdf(page: Page) {
  await page.getByLabel('选择 PDF 简历').setInputFiles({ name: '合成简历.pdf', mimeType: 'application/pdf', buffer: pdf })
  const start = page.getByRole('button', { name: '开始识别' })
  await expect(start).toBeDisabled()
  await page.getByRole('checkbox', { name: /我同意/ }).check()
  await start.click()
}

test('录入介绍页直接打开上传，返回可回介绍页或进入手填表单', async ({ page }) => {
  let uploads = 0
  await page.route(resumePath, route => {
    uploads++
    return route.abort()
  })
  await page.route('**/api/v1/me', route => route.fulfill({ json: { userId: 'resume-test', username: 'tester' } }))
  await page.goto('/projects')
  const importButton = page.getByRole('button', { name: '从简历导入' })
  await importButton.click()
  await expect(page.getByRole('heading', { name: '上传简历' })).toBeFocused()
  await expect(page.getByRole('textbox', { name: '项目原文' })).toHaveCount(0)
  await page.getByRole('button', { name: '返回录入' }).click()
  await expect(page.getByRole('heading', { name: '从一段项目经历开始' })).toBeVisible()
  await importButton.click()
  await page.getByRole('button', { name: '返回手动填写' }).click()
  await expect(page.getByRole('textbox', { name: '项目原文' })).toBeVisible()
  await importButton.click()
  await page.getByRole('button', { name: '返回录入' }).click()
  await expect(page.getByRole('textbox', { name: '项目原文' })).toBeVisible()
  expect(uploads).toBe(0)
})

test('上传原始 PDF，勾选候选后复用表单，只保存最终字段', async ({ page }) => {
  const writes: unknown[] = []
  let releaseResponse = () => {}
  const waiting = new Promise<void>(resolve => { releaseResponse = resolve })
  await page.route(resumePath, async route => {
    const request = route.request()
    expect(request.method()).toBe('POST')
    expect(request.headers()['content-type']).toBe('application/pdf')
    expect(request.headers()['x-resume-processing-consent']).toBe('1')
    expect(request.postDataBuffer()).toEqual(pdf)
    await waiting
    return route.fulfill({ json: {
      ...baseResult, status: 'partial', projects: [candidate, { ...candidate, projectName: '星桥平台管理端' }],
      unassigned: [{ page: 2, text: '等待核对的项目成果' }],
    } })
  })
  await page.route('**/api/v1/projects/batch', route => {
    writes.push(route.request().postDataJSON())
    return route.fulfill({ status: 201, json: { projects: [{ projectId: 'project-one', revision: 1 }] } })
  })
  await page.route('**/api/v1/projects?*', route => route.fulfill({ json: { projects: [], nextCursor: null } }))
  await page.route('**/api/v1/me', route => route.fulfill({ json: { userId: 'resume-test', username: 'tester' } }))
  await page.goto('/projects')
  await page.getByRole('button', { name: '从简历导入' }).click()
  await selectPdf(page)
  // 浏览器拦截会挂起网络发送，先确认请求未完成时有明确等待状态。
  await expect(page.getByRole('heading', { name: /正在上传|正在识别项目经历/ })).toBeVisible()
  releaseResponse()
  await expect(page.getByRole('heading', { name: '识别出候选项目' })).toBeFocused()
  const first = page.getByRole('checkbox', { name: '选择 星桥平台', exact: true })
  const second = page.getByRole('checkbox', { name: '选择 星桥平台管理端' })
  await page.getByRole('button', { name: '星桥平台管理端' }).click()
  await expect(second).not.toBeChecked()
  await expect(page.getByRole('region', { name: '项目字段预览' })).toContainText('星桥平台管理端')
  await expect(page.getByRole('region', { name: '待核对片段' })).toContainText('第 2 页')
  await first.check()
  await page.getByRole('button', { name: /导入已选项目/ }).click()
  expect(writes).toEqual([])
  await expect(page.getByLabel(/项目名称/)).toHaveValue('星桥平台')
  const workResults = page.getByRole('textbox', { name: /项目成果/ })
  await expect(workResults).toHaveValue('')
  await workResults.fill('补充实际成果')
  await page.getByLabel(/项目名称/).fill('核对后的星桥平台')
  await page.getByRole('button', { name: '确认并保存' }).click()
  expect(writes).toEqual([])
  await expect(page.getByRole('checkbox', { name: '我已核对待确认字段：项目成果' })).toBeFocused()
  await page.getByRole('checkbox', { name: '我已核对待确认字段：项目成果' }).check()
  await page.getByRole('button', { name: '确认并保存' }).click()
  await expect(page.getByText('已保存 1 个项目。')).toBeVisible()
  expect(writes).toEqual([{ projects: [{
    projectName: '核对后的星桥平台', projectDescription: '用于工单协作', techStack: '',
    workContent: '开发筛选入口', workResults: '补充实际成果',
  }] }])
})

test('模型超时可重试，部分结果无候选时能返回保留的手填草稿', async ({ page }) => {
  let attempts = 0
  await page.route(resumePath, route => {
    attempts++
    return attempts === 1
      ? route.fulfill({ status: 504, json: { code: 'RESUME_MODEL_TIMEOUT', message: 'AI 识别超时，未保存任何内容。' } })
      : route.fulfill({ json: { ...baseResult, status: 'partial', projects: [], unassigned: [{ page: 3, text: '扫描片段' }] } })
  })
  await openUpload(page)
  await page.getByRole('button', { name: '返回手动填写' }).click()
  await page.getByLabel(/项目名称/).fill('原有手填项目')
  await page.getByRole('button', { name: '从简历导入' }).click()
  await selectPdf(page)
  await expect(page.getByRole('alert')).toContainText('AI 识别超时')
  await page.getByRole('button', { name: '重试识别' }).click()
  await expect(page.getByRole('heading', { name: '没有可导入的候选项目' })).toBeVisible()
  await expect(page.getByRole('region', { name: '待核对片段' })).toContainText('扫描片段')
  await expect(page.getByRole('button', { name: /导入已选项目/ })).toHaveCount(0)
  await page.getByRole('button', { name: '返回手动填写' }).click()
  await expect(page.getByLabel(/项目名称/)).toHaveValue('原有手填项目')
  expect(attempts).toBe(2)
})

test('离开空白占位表单后导入，保留手填草稿且不残留空白项', async ({ page }) => {
  await page.route(resumePath, route => route.fulfill({
    json: { ...baseResult, status: 'recognized', projects: [candidate] },
  }))
  await openUpload(page)
  await page.getByRole('button', { name: '返回手动填写' }).click()
  await page.getByLabel(/项目名称/).fill('原有手填项目')
  await page.getByLabel(/项目描述/).fill('合成项目描述')
  await page.getByLabel(/个人职责/).fill('合成职责')
  await page.getByLabel(/项目成果/).fill('合成成果')
  await page.getByRole('button', { name: '继续填写下一个项目' }).click()
  await expect(page.getByRole('heading', { name: '填写项目经历 第 2 个项目' })).toBeVisible()
  await page.getByRole('button', { name: '上一步' }).click()
  await page.getByRole('button', { name: '从简历导入' }).click()
  await selectPdf(page)
  await page.getByRole('checkbox', { name: '选择 星桥平台' }).check()
  await page.getByRole('button', { name: /导入已选项目/ }).click()
  await expect(page.getByRole('heading', { name: '填写项目经历 第 2 个项目' })).toBeVisible()
  await expect(page.getByLabel(/项目名称/)).toHaveValue('星桥平台')
  await page.getByRole('button', { name: '上一步' }).click()
  await expect(page.getByLabel(/项目名称/)).toHaveValue('原有手填项目')
})

test('取消识别后旧结果不回填；无效成功响应显示可重试错误', async ({ page }) => {
  let requests = 0
  let releaseFirst = () => {}
  const first = new Promise<void>(resolve => { releaseFirst = resolve })
  await page.route(resumePath, async route => {
    requests++
    if (requests === 1) {
      await first
      return route.fulfill({ json: { ...baseResult, status: 'recognized', projects: [candidate] } }).catch(() => {})
    }
    return route.fulfill({ json: { status: 'recognized', projects: [candidate], unassigned: [] } })
  })
  await openUpload(page)
  await selectPdf(page)
  await expect.poll(() => requests).toBe(1)
  await page.getByRole('button', { name: /返回录入/ }).click()
  releaseFirst()
  await expect(page.getByLabel(/项目名称/)).toHaveValue('')
  await page.getByRole('button', { name: '从简历导入' }).click()
  await selectPdf(page)
  await expect(page.getByRole('alert')).toContainText('暂未完成识别')
  await expect(page.getByRole('heading', { name: '上传简历' })).toBeFocused()
  await expect(page.getByRole('heading', { name: '识别出候选项目' })).toHaveCount(0)
})
