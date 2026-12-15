<script setup lang="ts">
import type { ReportQuestionFinding } from '../../api/sessionApi'

defineProps<{ findings: ReportQuestionFinding[] }>()

const statusLabels: Record<ReportQuestionFinding['status'], string> = {
  supported: '有支持证据',
  partial: '部分支持',
  misconception: '有技术误解',
  unverified: '未验证',
}

function getFindingLabel(finding: ReportQuestionFinding) {
  if (finding.missingReason === 'skipped') return '未验证 · 已跳过'
  if (finding.missingReason === 'unanswered') return '未验证 · 未作答'
  return statusLabels[finding.status]
}
</script>

<template>
  <section aria-labelledby="findingsHeading">
    <div class="sectionHead">
      <h2 id="findingsHeading" class="sectionTitle">逐题证据诊断</h2>
      <span class="sectionSub">逐题查看完整回答、判断依据和支持结论的引证。</span>
    </div>

    <p v-if="!findings.length" class="sectionSub">暂无可展示的题目诊断。</p>
    <article v-for="finding in findings" :key="finding.turnId" class="workspacePanel questionCard">
      <header class="questionHead">
        <h3 class="questionTitle">第 {{ finding.turnNumber }} 题</h3>
        <span class="findingBadge" :class="finding.status">{{ getFindingLabel(finding) }}</span>
      </header>
      <p class="questionText">{{ finding.questionText }}</p>

      <div class="questionBlock">
        <h4 class="blockLabel">用户完整回答</h4>
        <details v-if="finding.answerText" class="answerDetails">
          <summary class="answerToggle">
            <span class="answerExpandLabel">展开完整回答</span>
            <span class="answerCollapseLabel">收起完整回答</span>
          </summary>
          <p class="blockBody answerText">{{ finding.answerText }}</p>
        </details>
        <p v-else class="blockBody">{{ finding.missingReason === 'skipped' ? '已跳过，未提交回答。' : '本题暂无回答记录。' }}</p>
      </div>
      <div v-if="finding.targetAngle || finding.criterionName" class="questionBlock">
        <h4 class="blockLabel">{{ finding.targetAngle ? '本题考察角度' : '所属主题' }}</h4>
        <p class="blockBody">{{ finding.targetAngle || finding.criterionName }}</p>
      </div>
      <div class="questionBlock">
        <h4 class="blockLabel">判断依据</h4>
        <p class="blockBody">{{ finding.rationale }}</p>
      </div>
      <div v-if="finding.evidenceQuote" class="quoteBox">
        <h4 class="blockLabel">回答引证</h4>
        <blockquote class="quoteText">{{ finding.evidenceQuote }}</blockquote>
      </div>
      <div v-if="finding.gap" class="questionBlock">
        <h4 class="blockLabel">
          {{ finding.gapResolvedByTurnNumber ? `当时的缺口 · 第 ${finding.gapResolvedByTurnNumber} 题已补齐` : '仍待核实' }}
        </h4>
        <p class="blockBody">{{ finding.gap }}</p>
      </div>
    </article>
  </section>
</template>

<style scoped>
.sectionHead { display: flex; align-items: baseline; flex-wrap: wrap; gap: 10px 14px; margin: 12px 0 16px; }
.sectionTitle { margin: 0; font-size: 24px; font-weight: 700; color: var(--siteText); }
.sectionSub { font-size: 14px; color: var(--siteMuted); }
.questionCard { padding: 28px; overflow-wrap: anywhere; }
.questionCard + .questionCard { margin-top: 18px; }
.questionHead { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px 16px; }
.questionTitle { margin: 0; font-size: 20px; font-weight: 700; color: var(--siteText); }
.findingBadge { padding: 6px 14px; border-radius: 999px; font-size: 13px; font-weight: 600; }
.findingBadge.supported { background: var(--tier-you-bg); color: var(--tier-you-text); }
.findingBadge.partial { background: var(--tier-mid-bg); color: var(--tier-mid-text); }
.findingBadge.misconception { background: var(--tier-poor-bg); color: var(--tier-poor-text); }
.findingBadge.unverified { background: var(--tier-none-bg); color: var(--tier-none-text); }
.questionText { margin: 14px 0 0; font-size: 16px; line-height: 1.7; color: var(--siteText); }
.questionBlock, .quoteBox { margin-top: 18px; }
.blockLabel { margin: 0 0 6px; font-size: 15px; font-weight: 700; color: var(--siteText); }
.blockBody, .quoteText { margin: 0; font-size: 15px; line-height: 1.75; color: var(--siteText); }
.answerToggle { width: fit-content; color: var(--siteAccent); font-size: 14px; font-weight: 600; cursor: pointer; }
.answerToggle:focus-visible { outline: 2px solid var(--siteAccent); outline-offset: 3px; border-radius: 2px; }
.answerCollapseLabel, .answerDetails[open] .answerExpandLabel { display: none; }
.answerDetails[open] .answerCollapseLabel { display: inline; }
.answerText { margin-top: 8px; white-space: pre-wrap; }
.quoteBox { padding: 18px 20px; border-radius: 16px; background: #fafafc; }
.quoteText { padding-left: 14px; border-left: 2px solid rgba(0, 0, 0, 0.08); }
@media (max-width: 640px) {
  .questionCard { padding: 22px 18px; }
}
</style>
