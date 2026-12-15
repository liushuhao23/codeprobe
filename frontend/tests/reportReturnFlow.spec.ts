import { expect, test } from '@playwright/test'

test.use({
  baseURL: process.env.AUTH_TEST_URL ?? 'http://127.0.0.1:4173',
  channel: process.env.AUTH_TEST_BROWSER_CHANNEL || undefined,
})

const timestamp = '2026-12-07T06:00:00Z'
const reportUrl = '/sessions/report-demo/report'

test.beforeEach(async ({ page }) => {
  await page.route('**/api/v1/me', route => route.fulfill({ json: { userId: 'test-user', username: 'tester' } }))
  await page.route('**/api/v1/sessions/report-demo/report', route => route.fulfill({
    json: { sessionId: 'report-demo', status: 'generating' },
  }))
})

test('从报告返回恢复所选简历、搜索筛选、展开项和实际滚动位置', async ({ page }) => {
  await page.setViewportSize({ width: 1360, height: 720 })
  const projects = Array.from({ length: 24 }, (_, index) => ({
    projectId: `project-${index}`, projectName: `订单项目 ${index}`,
    techStack: 'Vue', updatedAt: timestamp, claimStatus: 'ready',
  }))
  const resumes = Array.from({ length: 13 }, (_, index) => ({
    resumeId: `resume-${index}`, resumeName: index === 12 ? '目标简历' : `其他简历 ${index}`,
    sourceType: 'resumeImport', createdAt: timestamp, updatedAt: timestamp, projects: index === 12 ? projects : [],
  }))
  let readCount = 0
  let releaseRead = () => {}
  const delayedRead = new Promise<void>(resolve => { releaseRead = resolve })
  await page.route('**/api/v1/resumes', async route => {
    if (++readCount === 2) await delayedRead
    await route.fulfill({ json: {
      resumes, manualProjects: [], summary: { totalProjects: projects.length, inProgressSessions: 0, reportCount: 25 },
    } })
  })
  const sessions = projects.map(project => ({
    ...project, sessionId: project.projectId === 'project-17' ? 'report-demo' : `session-${project.projectId}`,
    status: 'completed', hasReport: true, seniorityBand: 'mid_2_5', answeredTurnCount: 1,
    createdAt: timestamp, completedAt: timestamp,
  }))
  sessions.push({ ...sessions[17], sessionId: 'second-report-demo' })
  await page.route('**/api/v1/sessions', route => route.fulfill({ json: { sessions } }))

  await page.goto('/projects/list')
  const group = page.getByRole('button', { name: /目标简历/ })
  await group.click()
  const search = page.getByRole('searchbox', { name: '搜索项目' })
  await search.fill('订单')
  const filter = page.getByRole('group', { name: '状态筛选' }).getByRole('button', { name: '已出报告' })
  await filter.click()
  await page.getByRole('button', { name: '报告 (2)', exact: true }).click()
  const list = page.getByRole('region', { name: '订单项目 17 历史诊断报告列表' })
  const link = list.locator(`a[href="${reportUrl}"]`)
  await link.scrollIntoViewIfNeeded()
  const main = page.getByRole('main')
  const sidebar = page.getByRole('complementary', { name: '简历与项目导航' })
  const mainTop = await main.evaluate(el => el.scrollTop)
  const sidebarTop = await sidebar.evaluate(el => el.scrollTop)
  expect(mainTop).toBeGreaterThan(0)
  expect(sidebarTop).toBeGreaterThan(0)

  await link.click()
  await expect(page).toHaveURL(reportUrl)
  await page.getByRole('button', { name: /返回简历与项目/ }).click()
  await expect(page).toHaveURL('/projects/list')
  releaseRead()
  await expect(group).toHaveAttribute('aria-pressed', 'true')
  await expect(search).toHaveValue('订单')
  await expect(filter).toHaveClass(/isActive/)
  await expect(list).toBeVisible()
  await expect.poll(() => main.evaluate(el => el.scrollTop)).toBe(mainTop)
  await expect.poll(() => sidebar.evaluate(el => el.scrollTop)).toBe(sidebarTop)
})

test('从已结束会话打开报告时返回同一会话并恢复问答展开状态', async ({ page }) => {
  await page.route('**/api/v1/sessions/report-demo', route => route.fulfill({ json: {
    sessionId: 'report-demo', projectId: 'project-demo', projectName: '订单项目', projectRevision: 1,
    seniorityBand: 'mid_2_5', status: 'completed', version: 3, currentTurnNumber: 1, maxQuestions: 8,
    stopReason: 'natural', topicSummaryNote: null, topics: [], pendingQuestion: null,
  } }))
  await page.route('**/api/v1/sessions/report-demo/turns', route => route.fulfill({ json: {
    turns: [{ turnId: 'turn-demo', turnNumber: 1, questionText: '怎么取消旧请求？',
      answerStatus: 'answered', answerText: '开始新请求前取消。' }],
  } }))
  await page.goto('/sessions/report-demo')
  const historyButton = page.getByRole('button', { name: /历史问答记录/ })
  await historyButton.click()
  await expect(page.getByText('开始新请求前取消。')).toBeVisible()
  await page.getByRole('link', { name: /前往解锁.*查看报告/ }).click()
  await expect(page).toHaveURL(reportUrl)
  await page.getByRole('button', { name: /返回诊断会话/ }).click()
  await expect(page).toHaveURL('/sessions/report-demo')
  await expect(historyButton).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByText('开始新请求前取消。')).toBeVisible()
})

test('直接进入报告时返回站内项目列表', async ({ page }) => {
  await page.route('**/api/v1/resumes', route => route.fulfill({ json: {
    resumes: [], manualProjects: [], summary: { totalProjects: 0, inProgressSessions: 0, reportCount: 0 },
  } }))
  await page.route('**/api/v1/sessions', route => route.fulfill({ json: { sessions: [] } }))
  await page.goto(reportUrl)
  await page.getByRole('button', { name: /返回简历与项目/ }).click()
  await expect(page).toHaveURL('/projects/list')
})
