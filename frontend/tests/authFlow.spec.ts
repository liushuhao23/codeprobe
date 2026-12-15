import { expect, test } from '@playwright/test'

const baseUrl = process.env.AUTH_TEST_URL ?? 'http://127.0.0.1:4173'
test.use({ baseURL: baseUrl, channel: process.env.AUTH_TEST_BROWSER_CHANNEL || undefined })

test('公开首页可查看功能，并从两个入口进入登录页', async ({ page }) => {
  const authRequests: string[] = []
  page.on('request', (request) => {
    const { pathname } = new URL(request.url())
    if (pathname.startsWith('/api/v1/')) authRequests.push(pathname)
  })
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toContainText('经得起深入追问。')
  await expect(page.getByRole('heading', { name: '手动录入' })).toBeVisible()
  await expect(page.getByText('AI 深度问答尚未开放')).toBeVisible()
  await page.goto('/#features')
  await expect(page.getByRole('region', { name: '从经历出发，向项目深处。' })).toBeInViewport()
  await page.goto('/')
  await page.getByRole('link', { name: '功能介绍' }).click()
  await expect(page).toHaveURL(new URL('/#features', baseUrl).href)
  await expect(page.getByRole('region', { name: '从经历出发，向项目深处。' })).toBeInViewport()
  await expect.poll(() => authRequests.length).toBeGreaterThan(0)
  expect([...new Set(authRequests)].sort()).toEqual(['/api/v1/me', '/api/v1/site/settings'])

  await page.getByRole('link', { name: '开始使用' }).click()
  await expect(page).toHaveURL(new URL('/login', baseUrl).href)
  await expect(page.getByRole('button', { name: '登录', exact: true })).toBeVisible()
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0)
  await page.getByRole('link', { name: '项问首页' }).click()
  await expect(page).toHaveURL(new URL('/', baseUrl).href)
  await page.getByRole('navigation').getByRole('link', { name: '登录', exact: true }).click()
  await expect(page).toHaveURL(new URL('/login', baseUrl).href)
})

for (const linkName of ['功能介绍', '了解功能']) {
  test(`${linkName}保留锚点，并按系统偏好选择滚动方式`, async ({ page }) => {
    for (const reducedMotion of ['no-preference', 'reduce'] as const) {
      await page.emulateMedia({ reducedMotion })
      await page.goto('/?source=test')
      const scrollBehavior = page.waitForEvent('console', {
        predicate: message => message.text().startsWith('首页滚动：'),
      })
      await page.evaluate(() => {
        const scrollTo = window.scrollTo.bind(window)
        window.scrollTo = (options?: ScrollToOptions) => {
          console.info(`首页滚动：${options?.behavior ?? 'auto'}，起点：${window.scrollY}`)
          scrollTo(options)
        }
      })
      const featureLink = page.getByRole('link', { name: linkName, exact: true })
      if (reducedMotion === 'reduce') {
        await featureLink.focus()
        await page.keyboard.press('Enter')
      } else {
        // 在同一浏览器任务中触发链接默认行为，捕获路由滚动前的原生锚点跳转。
        await featureLink.evaluate(link => (link as HTMLAnchorElement).click())
      }
      const expectedBehavior = reducedMotion === 'reduce' ? 'auto' : 'smooth'
      expect((await scrollBehavior).text()).toBe(`首页滚动：${expectedBehavior}，起点：0`)
      await expect(page).toHaveURL(new URL('/?source=test#features', baseUrl).href)
      const features = page.getByRole('region', { name: '从经历出发，向项目深处。' })
      await expect(features).toBeFocused()
      await expect(features).toBeInViewport()
    }
  })
}

test('宽屏首页保留宽卡和对齐，示例展示三轮连续问答', async ({ page }) => {
  for (const width of [1440, 1920]) {
    await page.setViewportSize({ width, height: 900 })
    await page.goto('/')
    const heading = page.getByRole('heading', { level: 1 })
    const actions = page.getByRole('link', { name: '了解功能' })
    const preview = page.getByRole('figure', { name: '项问 · AI 深度问答示例' })
    const hero = page.getByRole('region', { name: /让每一段项目经历/ })
    const features = page.getByRole('region', { name: '从经历出发，向项目深处。' })
    await expect(heading).toBeInViewport()
    await expect(heading).toHaveCSS('text-align', 'center')
    await expect(actions.locator('..')).toHaveCSS('justify-content', 'center')
    await expect(preview).toBeVisible()
    const titleBox = (await heading.boundingBox())!
    const previewBox = (await preview.boundingBox())!
    const actionsBox = (await actions.boundingBox())!
    expect(previewBox.y).toBeGreaterThan(actionsBox.y + actionsBox.height)
    expect(titleBox.x + titleBox.width / 2).toBeCloseTo(width / 2)
    expect(previewBox.x + previewBox.width / 2).toBeCloseTo(width / 2)
    expect(titleBox.height).toBeCloseTo(await heading.evaluate(node => parseFloat(getComputedStyle(node).lineHeight)), 0)
    expect(previewBox.width).toBeCloseTo(1120)
    const messages = preview.getByRole('listitem')
    await expect(messages).toHaveCount(6)
    const topics = ['为什么选轮询', '怎么避免重复请求', '你会改用 WebSocket']
    for (const [index, topic] of topics.entries()) {
      const questionMessage = messages.nth(index * 2)
      const answerMessage = messages.nth(index * 2 + 1)
      await expect(questionMessage).toContainText('AI 提问')
      await expect(questionMessage).toContainText(topic)
      await expect(answerMessage).toContainText('我的回答')
      await expect(answerMessage.locator('.previewMessage')).not.toBeEmpty()
      const question = (await questionMessage.boundingBox())!
      const answer = (await answerMessage.boundingBox())!
      expect(answer.y - question.y - question.height).toBeGreaterThanOrEqual(20)
      expect(answer.x).toBeGreaterThan(question.x)
    }
    const heroBox = (await hero.boundingBox())!
    const featuresBox = (await features.boundingBox())!
    const headerBox = (await page.getByRole('banner').boundingBox())!
    const footerBox = (await page.getByRole('contentinfo').boundingBox())!
    for (const box of [headerBox, featuresBox, footerBox]) {
      expect(box.x).toBeCloseTo(heroBox.x)
      expect(box.width).toBeCloseTo(heroBox.width)
    }
    expect(featuresBox.y).toBeGreaterThan(heroBox.y + heroBox.height)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
  }
})

test('窄屏首页无横向溢出，尊重减少动态效果设置', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/')
  await expect(page.getByRole('link', { name: '开始使用' })).toBeVisible()
  const preview = page.getByRole('figure', { name: '项问 · AI 深度问答示例' })
  const heroActions = (await page.getByRole('link', { name: '开始使用' }).boundingBox())!
  const previewBox = (await preview.boundingBox())!
  expect(previewBox.y).toBeGreaterThan(heroActions.y + heroActions.height)
  const messages = preview.getByRole('listitem')
  await expect(messages).toHaveCount(6)
  await expect(messages.last()).toContainText('断线重连和状态补查')
  let previousBottom = previewBox.y
  for (const item of await messages.all()) {
    const message = (await item.boundingBox())!
    expect(message.y).toBeGreaterThan(previousBottom)
    expect(message.x).toBeGreaterThan(previewBox.x)
    expect(message.x + message.width).toBeLessThan(previewBox.x + previewBox.width)
    previousBottom = message.y + message.height
    expect(previousBottom).toBeLessThan(previewBox.y + previewBox.height)
  }
  // 检查正文，而不把刻意延伸出卡片的装饰背景算作溢出。
  const hasTextOverflow = await preview.locator('.previewMessage').evaluateAll(nodes =>
    nodes.some(node => node.scrollWidth > node.clientWidth || node.scrollHeight > node.clientHeight),
  )
  expect(hasTextOverflow).toBe(false)
  const previewDot = preview.locator('.previewDot').first()
  await expect(previewDot).toHaveCSS('animation-name', 'none')
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await expect(previewDot).not.toHaveCSS('animation-name', 'none')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
})

test('首页确认会话期间不显示登录入口，确认后直接进入项目页', async ({ page }) => {
  let finishCheck = () => {}
  const pendingCheck = new Promise<void>(resolve => { finishCheck = resolve })
  await page.route('**/api/v1/me', async route => {
    await pendingCheck
    await route.fulfill({ json: { userId: 'home-test-user', username: 'homeUser' } })
  })

  await page.goto('/')
  await expect(page.getByRole('link', { name: '登录', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '开始使用' })).toBeDisabled()
  finishCheck()

  await expect(page.getByRole('link', { name: '进入项目' })).toHaveAttribute('href', '/projects')
  await page.getByRole('link', { name: '开始使用' }).click()
  await expect(page).toHaveURL(new URL('/projects', baseUrl).href)
})

test('直接访问和刷新 M0 验证页均不查询登录会话', async ({ page }) => {
  const authRequests: string[] = []
  page.on('request', (request) => {
    const { pathname } = new URL(request.url())
    if (pathname.startsWith('/api/v1/')) authRequests.push(pathname)
  })
  await page.goto('/m0?source=test')
  await expect(page.getByRole('heading', { name: 'CodeProbe M0 验证' })).toBeVisible()
  await expect(page.getByText('后端连接正常')).toBeVisible()
  await page.reload()
  await expect(page.getByText('后端连接正常')).toBeVisible()
  expect(authRequests).toEqual([])
})

test('未知路径保持原地址并显示账号页', async ({ page }) => {
  for (const path of ['/other?source=test', '/m0/', '/M0']) {
    await page.goto(path)
    await expect(page.getByRole('button', { name: '登录', exact: true })).toBeVisible()
    await expect(page).toHaveURL(new URL(path, baseUrl).href)
  }
})

test('退出失败保留当前用户，成功重试后回到登录表单', async ({ page }) => {
  let isSignedIn = true
  await page.route('**/api/v1/me', (route) =>
    isSignedIn
      ? route.fulfill({ json: { userId: 'test-user', username: 'testUser' } })
      : route.fulfill({ status: 401 }),
  )
  let attempts = 0
  await page.route('**/api/v1/auth/logout', (route) => {
    attempts += 1
    if (attempts === 1) return route.fulfill({ status: 503, json: { message: '暂时无法退出，请重试。' } })
    isSignedIn = false
    return route.fulfill({ status: 204 })
  })
  await page.goto('/login')
  await expect(page).toHaveURL(new URL('/projects', baseUrl).href)
  const accountMenu = page.getByRole('button', { name: '账号菜单：testUser' })
  const logoutButton = page.getByRole('menuitem', { name: '退出登录' })
  await accountMenu.click()
  await logoutButton.click()
  await expect(page.getByRole('alert')).toHaveText('暂时无法退出，请重试。')
  await expect(accountMenu).toBeVisible()
  await expect(page).toHaveURL(new URL('/projects', baseUrl).href)
  await accountMenu.click()
  await logoutButton.click()
  await expect(page).toHaveURL(new URL('/login', baseUrl).href)
  await expect(page.getByRole('button', { name: '登录', exact: true })).toBeVisible()
  expect(attempts).toBe(2)
})

test('窄屏登录布局可用，密码显隐支持键盘操作', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 })
  await page.goto('/login')
  await expect(page.getByRole('heading', { name: '登录项问' })).toBeVisible()
  await expect(page.getByText('手动录入项目，让 AI 从你的经历出发，', { exact: false })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)

  const password = page.getByLabel(/^密码\s*\*?$/)
  await password.fill('只用于显隐的测试输入')
  const showPassword = page.getByRole('button', { name: '显示密码' })
  await showPassword.focus()
  await page.keyboard.press('Space')
  await expect(password).toHaveAttribute('type', 'text')
  await page.getByRole('button', { name: '隐藏密码' }).press('Space')
  await expect(password).toHaveAttribute('type', 'password')
})
