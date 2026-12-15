import { expect, test } from '@playwright/test'

test.use({ baseURL: process.env.AUTH_TEST_URL ?? 'http://127.0.0.1:4173' })

test('报告标题分级清晰，完整回答默认收起且逐题独立展开', async ({ page }) => {
  const fullAnswer = '通过取消请求解决竞态。\n第二段：<b>取消失败时只提交最后一次响应。</b>'
  const fullTurnRequests: string[] = []
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/v1/sessions/report-demo/turns') fullTurnRequests.push(request.url())
  })
  await page.route('**/api/v1/me', route => route.fulfill({ json: { userId: 'test-user', username: 'tester' } }))
  let reportReads = 0
  await page.route('**/api/v1/sessions/report-demo/report', route => {
    reportReads += 1
    return route.fulfill({ json: reportReads === 1 ? { sessionId: 'report-demo', status: 'generating' } : {
      sessionId: 'report-demo', status: 'ready', preview: null, quote: null,
      report: {
        projectId: 'project-demo',
        seniorityBand: 'mid_2_5', reportMode: 'full', coverageStatus: 'partial', updatedAt: '2026-12-07T06:00:00Z',
        projectSnapshot: { projectName: '图书系统', totalTurns: 3, answeredCount: 2, skippedCount: 1 },
        findings: [],
        summary: {
          overallGrade: 'fair', headline: '部分内容已验证', overallSummary: '这是报告摘要', coverageNote: '',
          strengths: [], riskGaps: [], nextActions: [], actionPlan: [],
        },
        questionFindings: [
          {
            turnId: 'q1', turnNumber: 1, questionText: '如何取消旧请求？', status: 'partial',
            answerText: fullAnswer,
            targetAngle: '请求竞态', rationale: '说明了取消旧请求。', evidenceQuote: '通过取消请求解决竞态',
            gap: '取消时机', gapResolvedByTurnNumber: 2, missingReason: null,
          },
          {
            turnId: 'q2', turnNumber: 2, questionText: '在哪一步取消旧请求？', status: 'supported',
            answerText: '新请求开始前取消。',
            rationale: '明确了取消时机。', evidenceQuote: '新请求开始前取消',
          },
          {
            turnId: 'q3', turnNumber: 3, questionText: '如何处理取消异常？', status: 'unverified',
            answerText: null,
            rationale: '已跳过本题，不作为技术错误。', evidenceQuote: null, gap: null, missingReason: 'skipped',
          },
        ],
      },
    } })
  })
  await page.goto('/sessions/report-demo/report')
  await expect(page.getByText('正在生成深度诊断报告')).toBeVisible()
  const findings = page.getByRole('region', { name: '逐题证据诊断' })
  await expect(findings.getByRole('heading', { level: 3 })).toHaveText(['第 1 题', '第 2 题', '第 3 题'])
  const firstQuestion = findings.getByRole('article').filter({ has: page.getByRole('heading', { name: '第 1 题', level: 3, exact: true }) })
  const secondQuestion = findings.getByRole('article').filter({ has: page.getByRole('heading', { name: '第 2 题', level: 3, exact: true }) })
  const skippedQuestion = findings.getByRole('article').filter({ has: page.getByRole('heading', { name: '第 3 题', level: 3, exact: true }) })
  const firstToggle = firstQuestion.locator('summary')
  const secondToggle = secondQuestion.locator('summary')
  const firstAnswer = firstQuestion.locator('.answerText')
  const secondAnswer = secondQuestion.locator('.answerText')
  await expect(findings.getByRole('heading', { name: '逐题证据诊断', level: 2 })).toHaveCSS('font-weight', '700')
  await expect(firstQuestion.getByRole('heading', { level: 3 })).toHaveCSS('font-weight', '700')
  await expect(firstQuestion.getByRole('heading', { name: '用户完整回答', level: 4 })).toBeVisible()
  await expect(firstQuestion.getByRole('heading', { name: '判断依据', level: 4 })).toHaveCSS('font-weight', '700')
  await expect(firstAnswer).toBeHidden()
  await expect(secondAnswer).toBeHidden()
  await expect(firstToggle.getByText('展开完整回答')).toBeVisible()
  await expect(firstQuestion.getByRole('blockquote')).toHaveText('通过取消请求解决竞态')
  await firstToggle.press('Enter')
  await expect(firstAnswer).toBeVisible()
  await expect(secondAnswer).toBeHidden()
  expect(await firstAnswer.textContent()).toBe(fullAnswer)
  await expect(firstAnswer).toHaveCSS('white-space', 'pre-wrap')
  await expect(firstAnswer.locator('b')).toHaveCount(0)
  await secondToggle.click()
  await expect(secondAnswer).toBeVisible()
  await expect(firstAnswer).toBeVisible()
  await firstToggle.getByText('收起完整回答').click()
  await expect(firstAnswer).toBeHidden()
  await expect(secondAnswer).toBeVisible()
  await expect(skippedQuestion.locator('summary')).toHaveCount(0)
  await expect(findings.getByText('当时的缺口 · 第 2 题已补齐')).toBeVisible()
  await expect(findings.getByText('未验证 · 已跳过')).toBeVisible()
  await expect(findings.getByText('已跳过，未提交回答。')).toBeVisible()
  await expect(page.getByText('本场完整问答记录')).toHaveCount(0)
  expect(fullTurnRequests).toEqual([])
})
