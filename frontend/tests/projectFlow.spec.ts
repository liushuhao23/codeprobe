import { expect, test } from '@playwright/test'

const baseUrl = process.env.AUTH_TEST_URL ?? 'http://127.0.0.1:4173'
const profile = { userId: 'project-test-user', username: 'projectUser' }
test.use({ baseURL: baseUrl, channel: process.env.AUTH_TEST_BROWSER_CHANNEL || undefined })

test('已登录账号能进入录入页并打开只读基本信息', async ({ page }) => {
  await page.route('**/api/v1/me', route => route.fulfill({ json: profile }))
  await page.goto('/login')
  await expect(page).toHaveURL(new URL('/projects', baseUrl).href)
  await expect(page.getByRole('heading', { name: '从一段项目经历开始' })).toBeVisible()

  await page.getByRole('button', { name: '账号菜单：projectUser' }).click()
  await page.getByText('基本信息设置', { exact: true }).click()
  const dialog = page.getByRole('dialog', { name: '基本信息设置' })
  await expect(dialog.getByLabel('显示昵称')).toHaveValue('projectUser')
  await expect(dialog.getByLabel('显示昵称')).toHaveAttribute('readonly', '')
  await dialog.getByRole('button', { name: '关闭', exact: true }).last().click()
  await expect(dialog).not.toBeVisible()
})

test('空白表单直接返回，未保存内容可取消或确认放弃', async ({ page }) => {
  await page.route('**/api/v1/me', route => route.fulfill({ json: profile }))
  await page.goto('/projects')
  const start = page.getByRole('button', { name: '手动填写' })
  const back = page.getByRole('button', { name: '返回', exact: true })
  const confirm = page.getByRole('dialog', { name: '返回项目经历？' })

  await start.click()
  await back.click()
  await expect(start).toBeVisible()
  await expect(confirm).toHaveCount(0)
  await expect(page.getByRole('main')).toBeFocused()

  await start.click()
  const source = page.getByRole('textbox', { name: '项目原文' })
  await source.fill('尚未识别的原文')
  await back.click()
  await confirm.getByRole('button', { name: '继续填写' }).click()
  await expect(confirm).not.toBeVisible()
  await expect(source).toHaveValue('尚未识别的原文')
  await back.click()
  await confirm.getByRole('button', { name: '放弃并返回' }).click()
  await expect(start).toBeVisible()
  await start.click()
  await expect(source).toHaveValue('')
})

test('连续填写和校验不入库，确认后一次保存全部项目', async ({ page }) => {
  const writes: unknown[] = []
  let finishSave = () => {}
  const pendingSave = new Promise<void>(resolve => { finishSave = resolve })
  await page.route('**/api/v1/me', route => route.fulfill({ json: profile }))
  await page.route('**/api/v1/projects?*', route => route.fulfill({ json: {
    projects: [{ projectId: 'project-one', projectName: '第一份项目', techStack: null, updatedAt: '2026-11-26T06:00:00Z' }],
    nextCursor: null,
  } }))
  await page.route('**/api/v1/projects/batch', async route => {
    writes.push(route.request().postDataJSON())
    await pendingSave
    return route.fulfill({ status: 201, json: { projects: [
      { projectId: 'project-one', revision: 1 }, { projectId: 'project-two', revision: 1 },
    ] } })
  })

  await page.goto('/projects/list')
  await page.getByRole('link', { name: /录入新项目/ }).click()
  await expect(page).toHaveURL(new URL('/projects/new', baseUrl).href)
  const next = page.getByRole('button', { name: '继续填写下一个项目' })
  const previous = page.getByRole('button', { name: '上一步' })
  const finish = page.getByRole('button', { name: '完成填写并保存' })
  const name = page.getByLabel(/项目名称/)
  const description = page.getByLabel(/项目描述/)
  const role = page.getByLabel(/个人职责/)
  const results = page.getByLabel(/项目成果/)

  await expect(previous).toHaveCount(0)
  await page.getByRole('textbox', { name: '项目原文' }).fill('仅用于识别，不应随保存发送')
  await next.click()
  await expect(page.getByText('请填写项目名称。')).toBeVisible()
  await expect(name).toBeFocused()
  await name.fill('第一份项目')
  await description.fill('内部工具')
  await role.fill('实现查询')
  await results.fill('已经发布')
  await next.click()
  await expect(page.getByRole('heading', { name: '填写项目经历 第 2 个项目' })).toBeVisible()
  await page.getByRole('button', { name: '返回', exact: true }).click()
  const confirm = page.getByRole('dialog', { name: '返回项目经历？' })
  await confirm.getByRole('button', { name: '继续填写' }).click()
  await expect(confirm).not.toBeVisible()
  await expect(name).toHaveValue('')
  await name.fill('第二份项目')
  await previous.click()
  await expect(name).toHaveValue('第一份项目')
  await role.fill('实现查询和导出')

  await finish.click()
  await expect(page.getByRole('heading', { name: '填写项目经历 第 2 个项目' })).toBeVisible()
  await expect(name).toHaveValue('第二份项目')
  await expect(description).toBeFocused()
  expect(writes).toEqual([])
  await description.fill('报表工作台')
  await role.fill('实现报表筛选')
  await results.fill('提供了筛选入口')
  await finish.click()
  await expect(page.getByRole('button', { name: '保存中…' })).toBeDisabled()
  await expect(previous).toBeDisabled()
  await expect(name).toBeDisabled()
  await expect.poll(() => writes.length).toBe(1)
  expect(writes).toEqual([{ projects: [
    { projectName: '第一份项目', projectDescription: '内部工具', techStack: '', workContent: '实现查询和导出', workResults: '已经发布' },
    { projectName: '第二份项目', projectDescription: '报表工作台', techStack: '', workContent: '实现报表筛选', workResults: '提供了筛选入口' },
  ] }])
  finishSave()
  await expect(page.getByText('已保存 2 个项目。')).toBeVisible()
  await expect(page).toHaveURL(new URL('/projects/list', baseUrl).href)
  await expect(page.getByRole('heading', { name: '我的项目' })).toBeVisible()
  await expect(page.getByRole('link', { name: '第一份项目', exact: true })).toBeVisible()
  await page.getByRole('link', { name: /录入新项目/ }).click()
  await expect(page).toHaveURL(new URL('/projects/new', baseUrl).href)
  await expect(page.getByRole('heading', { name: '填写项目经历 第 1 个项目' })).toBeVisible()
  await expect(page.getByRole('button', { name: '手动填写' })).toHaveCount(0)
  await expect(name).toHaveValue('')
})

test('保存被拒绝或结果未知时保留草稿，不自动重试', async ({ page }) => {
  let attempts = 0
  await page.route('**/api/v1/me', route => route.fulfill({ json: profile }))
  await page.route('**/api/v1/projects/batch', route => {
    attempts++
    return attempts === 1 ? route.fulfill({ status: 401 }) : route.abort()
  })
  await page.goto('/projects')
  await page.getByRole('button', { name: '手动填写' }).click()
  const name = page.getByLabel(/项目名称/)
  await name.fill('需要保留的项目')
  await page.getByLabel(/项目描述/).fill('示例描述')
  await page.getByLabel(/个人职责/).fill('示例职责')
  await page.getByLabel(/项目成果/).fill('示例成果')
  const finish = page.getByRole('button', { name: '完成填写并保存' })
  await finish.click()
  await expect(page.getByText(/请在新标签页登录/)).toBeVisible()
  await expect(name).toHaveValue('需要保留的项目')
  await finish.click()
  await expect(page.getByText(/无法确认是否保存成功/)).toBeVisible()
  await expect(name).toHaveValue('需要保留的项目')
  expect(attempts).toBe(2)
})

test('识别仅回填空白字段，并单独提示 504 超时', async ({ page }) => {
  const texts: unknown[] = []
  await page.route('**/api/v1/me', route => route.fulfill({ json: profile }))
  await page.route('**/api/v1/projects/parse', route => {
    const body = route.request().postDataJSON()
    texts.push(body)
    if (body.text === '超时示例') {
      return route.fulfill({ status: 504, json: { code: 'PROJECT_PARSE_TIMEOUT' } })
    }
    return route.fulfill({ json: {
      status: 'recognized', projectName: '识别的名称', projectDescription: '识别的描述',
      techStack: ['Vue 3', 'TypeScript'], workContent: '识别的职责', workResults: '识别的成果',
    } })
  })
  await page.goto('/projects')
  await page.getByRole('button', { name: '手动填写' }).click()
  const recognize = page.getByRole('button', { name: '识别', exact: true })
  const source = page.getByRole('textbox', { name: '项目原文' })
  await expect(recognize).toBeDisabled()
  await source.fill('   ')
  await expect(recognize).toBeDisabled()
  await page.getByLabel(/项目名称/).fill('手填的名称')
  await source.fill('项目原文示例')
  await recognize.click()
  await expect(page.getByText('已填入 4 项，请核对并补齐空白字段。')).toBeVisible()
  await expect(page.getByLabel(/项目名称/)).toHaveValue('手填的名称')
  await expect(page.getByLabel(/技术栈/)).toHaveValue('Vue 3、TypeScript')
  await expect(page.getByLabel(/个人职责/)).toHaveValue('识别的职责')

  await source.fill('超时示例')
  await recognize.click()
  await expect(page.getByText('项目识别超时，填写内容没有改变。请稍后重试，或继续手动填写。')).toBeVisible()
  await expect(page.getByLabel(/项目成果/)).toHaveValue('识别的成果')
  expect(texts).toEqual([{ text: '项目原文示例' }, { text: '超时示例' }])
})

test('访客只能手填，窄屏布局没有横向溢出', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 })
  await page.route('**/api/v1/me', route => route.fulfill({ status: 401, json: { code: 'AUTH_REQUIRED' } }))
  const requests: string[] = []
  page.on('request', request => {
    if (request.url().endsWith('/api/v1/projects/parse')) requests.push(request.url())
  })
  await page.goto('/projects')
  await expect(page.getByRole('link', { name: '登录', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '从简历导入' })).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
  await page.getByRole('button', { name: '手动填写' }).click()
  await page.getByRole('textbox', { name: '项目原文' }).fill('访客项目文本')
  await page.getByRole('button', { name: '识别', exact: true }).click()
  await expect(page.getByText('请先登录后使用识别，也可以继续手动填写。')).toBeVisible()
  expect(requests).toEqual([])
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
})

test('切换到下一份表单后，迟到的识别结果不会写回任一份草稿', async ({ page }) => {
  await page.route('**/api/v1/me', route => route.fulfill({ json: profile }))
  let releaseResponse = () => {}
  const waitForNavigation = new Promise<void>(resolve => { releaseResponse = resolve })
  await page.route('**/api/v1/projects/parse', async route => {
    await waitForNavigation
    await route.fulfill({ json: {
      status: 'recognized', projectName: '迟到的项目名', projectDescription: null,
      techStack: ['不应出现的技术'], workContent: null, workResults: null,
    } }).catch(() => {})
  })

  await page.goto('/projects')
  await page.getByRole('button', { name: '手动填写' }).click()
  await page.getByLabel(/项目名称/).fill('第一份')
  await page.getByLabel(/项目描述/).fill('第一份背景')
  await page.getByLabel(/个人职责/).fill('第一份职责')
  await page.getByLabel(/项目成果/).fill('第一份成果')
  await page.getByRole('textbox', { name: '项目原文' }).fill('第一份识别原文')
  const sent = page.waitForRequest('**/api/v1/projects/parse')
  await page.getByRole('button', { name: '识别', exact: true }).click()
  await sent
  await page.getByRole('button', { name: '继续填写下一个项目' }).click()
  releaseResponse()
  await expect(page.getByRole('heading', { name: '填写项目经历 第 2 个项目' })).toBeVisible()
  await expect(page.getByLabel(/技术栈/)).toHaveValue('')
  await page.getByRole('button', { name: '上一步' }).click()
  await expect(page.getByLabel(/项目名称/)).toHaveValue('第一份')
  await expect(page.getByLabel(/技术栈/)).toHaveValue('')
})

test('宽屏项目入口与填写表单铺满可用宽度', async ({ page }) => {
  await page.setViewportSize({ width: 1800, height: 900 })
  await page.route('**/api/v1/me', route => route.fulfill({ json: profile }))
  await page.goto('/projects')
  const introPanel = page.getByRole('region', { name: '从一段项目经历开始' })
  await expect(introPanel.getByRole('heading', { level: 1 })).toHaveText('从一段项目经历开始')
  await expect(introPanel.getByText('项目经历录入')).toBeVisible()
  await expect(introPanel.getByRole('button', { name: '从简历导入' })).toBeVisible()
  await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)

  const main = await page.getByRole('main').boundingBox()
  const intro = await introPanel.boundingBox()
  const headerContent = await page.locator('.headerContent').boundingBox()
  const pageWidth = await page.evaluate(() => document.documentElement.clientWidth)
  expect(main?.x).toBe(24)
  expect(main?.width).toBe(pageWidth - 48)
  expect(intro?.width).toBe(main?.width)
  expect(headerContent?.x).toBe(main?.x)
  expect(headerContent?.width).toBe(main?.width)

  for (const viewport of [{ width: 1800, height: 900 }, { width: 1366, height: 768 }]) {
    await page.setViewportSize(viewport)
    const panel = (await introPanel.boundingBox())!
    const illustration = (await introPanel.locator('.introIllustration').boundingBox())!
    const notice = introPanel.getByText(/刷新或离开后不保留/)
    await expect(notice).toBeVisible()
    expect(viewport.height - panel.y - panel.height).toBeCloseTo(32, 0)
    expect(illustration.width / panel.width).toBeGreaterThan(0.4)
    expect(illustration.width / panel.width).toBeLessThan(0.5)
    await expect(introPanel.getByRole('heading', { name: '项目经历示例' })).toBeVisible()
  }

  await page.getByRole('button', { name: '手动填写' }).click()
  const editor = page.getByRole('region', { name: '填写项目经历 第 1 个项目' })
  await expect(editor).toBeVisible()
  await expect(editor.getByRole('heading', { level: 1 })).toHaveText('填写项目经历 第 1 个项目')
  expect((await editor.boundingBox())?.width).toBe((await page.getByRole('main').boundingBox())?.width)

  const importCard = editor.getByRole('region', { name: /粘贴项目详情/ })
  const fieldsCard = editor.getByRole('region', { name: '项目基本信息' })
  const importBounds = (await importCard.boundingBox())!
  const fieldsBounds = (await fieldsCard.boundingBox())!
  expect(importBounds.x + importBounds.width).toBeLessThan(fieldsBounds.x)
  expect(importBounds.y).toBeCloseTo(fieldsBounds.y, 0)
  const role = editor.getByRole('textbox', { name: /个人职责/ })
  const results = editor.getByRole('textbox', { name: /项目成果/ })
  expect((await role.boundingBox())?.y).toBe((await results.boundingBox())?.y)
  await expect(editor.getByRole('textbox', { name: /技术栈/ })).toHaveAttribute('aria-required', 'false')

  await page.setViewportSize({ width: 320, height: 700 })
  const narrowImport = (await importCard.boundingBox())!
  const narrowFields = (await fieldsCard.boundingBox())!
  expect(narrowImport.y + narrowImport.height).toBeLessThan(narrowFields.y)
  expect((await role.boundingBox())!.y).toBeLessThan((await results.boundingBox())!.y)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
})
