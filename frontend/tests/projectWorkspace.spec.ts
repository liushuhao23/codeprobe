import { expect, test } from '@playwright/test'

test.use({ baseURL: process.env.AUTH_TEST_URL ?? 'http://127.0.0.1:4173', channel: process.env.AUTH_TEST_BROWSER_CHANNEL || undefined })

const detail = {
  projectId: 'project-one', projectName: '订单管理平台', projectDescription: '集中管理订单', techStack: null,
  workContent: '开发检索', workResults: '系统上线', revision: 1,
  createdAt: '2026-11-25T06:00:00Z', updatedAt: '2026-11-26T06:00:00Z',
}

test('项目列表可继续加载，空状态直达录入表单，返回时保留放弃确认', async ({ page }) => {
  let isEmpty = false
  await page.route('**/api/v1/me', route => route.fulfill({ json: { userId: 'project-test-user', username: 'projectUser' } }))
  await page.route('**/api/v1/projects?*', route => {
    const cursor = new URL(route.request().url()).searchParams.get('cursor')
    return route.fulfill({ json: isEmpty ? { projects: [], nextCursor: null } : cursor
      ? { projects: [{ ...detail, projectId: 'project-two', projectName: '报表工具' }], nextCursor: null }
      : { projects: [detail], nextCursor: 'next|page' } })
  })
  await page.goto('/projects/list')
  await expect(page.getByRole('link', { name: detail.projectName, exact: true })).toBeVisible()
  await page.getByRole('button', { name: '加载更多' }).click()
  await expect(page.getByRole('link', { name: '报表工具', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '加载更多' })).toHaveCount(0)
  await page.setViewportSize({ width: 320, height: 700 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
  isEmpty = true
  await page.reload()
  await expect(page.getByRole('heading', { name: '还没有项目经历' })).toBeVisible()
  await page.getByRole('link', { name: '录入第一个项目' }).click()
  await expect(page).toHaveURL(/\/projects\/new$/)
  await page.reload()
  await expect(page.getByRole('heading', { name: '填写项目经历 第 1 个项目' })).toBeVisible()
  const name = page.getByLabel(/项目名称/)
  const back = page.getByRole('button', { name: '返回', exact: true })
  await name.fill('尚未保存的项目')
  await back.click()
  const confirm = page.getByRole('dialog', { name: '返回项目经历？' })
  await confirm.getByRole('button', { name: '继续填写' }).click()
  await expect(name).toHaveValue('尚未保存的项目')
  await back.click()
  await confirm.getByRole('button', { name: '放弃并返回' }).click()
  await expect(page).toHaveURL(/\/projects\/list$/)
  await expect(page.getByRole('heading', { name: '还没有项目经历' })).toBeVisible()
})

test('保存冲突保留修改，确认重读后按最新修订号只更新改动字段', async ({ page }) => {
  let live = { ...detail }
  const edits: unknown[] = []
  await page.route('**/api/v1/projects?*', route => route.fulfill({ json: { projects: [live], nextCursor: null } }))
  await page.route('**/api/v1/projects/project-one', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: live })
    const body = route.request().postDataJSON()
    edits.push(body)
    if (edits.length === 1) {
      live = { ...live, revision: 2, projectName: '另一处已保存' }
      return route.fulfill({ status: 409, json: { code: 'PROJECT_REVISION_CONFLICT' } })
    }
    live = { ...live, revision: 3, projectName: body.projectName }
    return route.fulfill({ json: { projectId: live.projectId, revision: live.revision } })
  })
  await page.goto('/projects/list')
  await page.getByRole('link', { name: detail.projectName, exact: true }).click()
  const name = page.getByLabel('项目名称')
  await expect(name).toHaveValue(detail.projectName)
  await name.fill('我正在编辑')
  await page.getByRole('button', { name: '保存修改' }).click()
  await expect(page.getByText('项目已有新版本')).toBeVisible()
  await expect(name).toHaveValue('我正在编辑')
  await page.getByRole('button', { name: '重新读取最新内容' }).click()
  await page.getByRole('button', { name: '继续编辑' }).click()
  await expect(name).toHaveValue('我正在编辑')
  await page.getByRole('button', { name: '重新读取最新内容' }).click()
  await page.getByRole('button', { name: '放弃修改并读取' }).click()
  await expect(name).toHaveValue('另一处已保存')
  await name.fill('确认后的新名称')
  await page.getByRole('button', { name: '保存修改' }).click()
  await expect(page.getByText('修改已保存。')).toBeVisible()
  await expect(page.getByRole('link', { name: '确认后的新名称', exact: true })).toBeVisible()
  expect(edits).toEqual([
    { expectedRevision: 1, projectName: '我正在编辑' },
    { expectedRevision: 2, projectName: '确认后的新名称' },
  ])
  await page.getByRole('link', { name: '确认后的新名称', exact: true }).click()
  await expect(page.getByLabel('个人职责')).toHaveValue(detail.workContent)
  await expect(page.getByLabel('技术栈')).toHaveValue('')
  await page.getByLabel('项目名称').fill('这次不保存')
  await page.getByRole('link', { name: /返回我的项目/ }).click()
  await page.getByRole('button', { name: '放弃并返回' }).click()
  await expect(page.getByRole('link', { name: '确认后的新名称', exact: true })).toBeVisible()
})

test('编辑页找不到项目时可返回列表', async ({ page }) => {
  await page.route('**/api/v1/projects/missing', route => route.fulfill({ status: 404 }))
  await page.goto('/projects/missing/edit')
  await expect(page.getByRole('heading', { name: '找不到这个项目' })).toBeVisible()
})

test('编辑页宽屏铺开并合并页头，窄屏自然换行', async ({ page }) => {
  await page.route('**/api/v1/projects/project-one', route => route.fulfill({ json: detail }))
  await page.setViewportSize({ width: 1800, height: 900 })
  await page.goto('/projects/project-one/edit')
  const name = page.getByLabel('项目名称')
  await expect(name).toHaveValue(detail.projectName)
  const pageWidth = await page.evaluate(() => document.documentElement.clientWidth)
  const main = (await page.getByRole('main').boundingBox())!
  const form = (await page.locator('.editPanel').boundingBox())!
  const header = (await page.locator('.editHeader').boundingBox())!
  expect(main.x).toBe(24)
  expect(main.width).toBe(pageWidth - 48)
  expect(form.width).toBe(main.width)
  expect(header.x).toBe(main.x)
  expect(header.width).toBe(main.width)

  const back = (await page.getByRole('link', { name: /返回我的项目/ }).boundingBox())!
  const heading = (await page.getByRole('heading', { name: '编辑项目经历' }).boundingBox())!
  const date = (await page.locator('.editMeta').boundingBox())!
  const centerY = ({ y, height }: { y: number; height: number }) => y + height / 2
  expect(centerY(back)).toBeCloseTo(centerY(heading), 0)
  expect(centerY(date)).toBeCloseTo(centerY(heading), 0)
  expect(back.x).toBeLessThan(heading.x)
  expect(heading.x).toBeLessThan(date.x)

  await page.setViewportSize({ width: 320, height: 700 })
  const narrowHeading = (await page.getByRole('heading', { name: '编辑项目经历' }).boundingBox())!
  const narrowDate = (await page.locator('.editMeta').boundingBox())!
  expect(narrowHeading.y + narrowHeading.height).toBeLessThan(narrowDate.y)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
})
