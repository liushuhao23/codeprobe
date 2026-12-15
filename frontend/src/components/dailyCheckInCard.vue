<script setup lang="ts">
import { computed } from 'vue'
import type { CheckInDayNode, DailyCheckInStatusView } from '../api/pointsApi'

const props = withDefaults(defineProps<{
  status: DailyCheckInStatusView | null
  loading?: boolean
  submitting?: boolean
  errorMessage?: string
  feedbackText?: string
  feedbackTone?: 'green' | 'amber' | 'blue'
}>(), {
  loading: false,
  submitting: false,
  errorMessage: '',
  feedbackText: '',
  feedbackTone: 'green',
})

const emit = defineEmits<{
  checkIn: []
}>()

const cardStateClass = computed(() => {
  if (!props.status) return ''
  if (!props.status.enabled) return 'isPaused'
  if (!props.status.signedToday) return 'isActiveToday'
  return ''
})

const streakBadgeText = computed(() => {
  if (!props.status) return ''
  if (!props.status.enabled) return '维护暂停'
  if (props.status.streakDays > 0) return `已连签 ${props.status.streakDays} 天`
  return '新周期待开启'
})

const streakBadgeTone = computed<'green' | 'amber' | 'neutral'>(() => {
  if (!props.status) return 'neutral'
  if (!props.status.enabled) return 'amber'
  if (props.status.streakDays > 0) return 'green'
  return 'neutral'
})

/** 计算卡片内展示的系统提示条（优先展示刚刚产生的操作反馈，其次展示暂停或封顶提示）。 */
const activeBanner = computed<{ tone: 'green' | 'amber' | 'blue'; text: string } | null>(() => {
  if (props.feedbackText) {
    return { tone: props.feedbackTone, text: props.feedbackText }
  }
  if (!props.status) return null
  if (!props.status.enabled) {
    return {
      tone: 'amber',
      text: '每日签到当前已暂停开放，已有积分与历史流水不受影响，恢复后可继续参与。',
    }
  }
  if (props.status.isBonusCapped) {
    if (props.status.signedToday) {
      return {
        tone: 'amber',
        text: `赠送积分已达 ${props.status.bonusCap} 积分封顶，今日已完成连签打卡（未再发分），消耗后将自动恢复发分。`,
      }
    }
    return {
      tone: 'amber',
      text: `当前赠送积分已达 ${props.status.bonusCap} 积分上限，本次签到仍可保住连签天数，消耗赠送积分后将恢复发分。`,
    }
  }
  return null
})

const ctaLabel = computed(() => {
  if (props.submitting) return '签到中…'
  if (!props.status) return '加载签到状态…'
  if (!props.status.enabled) return '签到活动暂停中'
  if (props.status.signedToday) return '今日已签 · 明日继续'
  if (props.status.isBonusCapped) return '今日打卡保连签（已达封顶）'
  return `立即签到，领 +${props.status.todayPoints} 积分`
})

const isCtaDisabled = computed(() => {
  if (props.loading || props.submitting || !props.status) return true
  return !props.status.enabled || props.status.signedToday
})

function getNodeClass(node: CheckInDayNode): Record<string, boolean> {
  const paused = !props.status?.enabled
  const isDone = node.status === 'done'
  const isToday = !paused && node.status === 'today'
  const isGrandFuture = node.isGrand && !isDone && !isToday && !paused
  return {
    day7: node.isGrand,
    isDone,
    isToday,
    isGrandFuture,
    isPaused: paused && !isDone,
  }
}

function getNodeLabel(node: CheckInDayNode): string {
  if (node.isGrand) return `第 ${node.day} 天 · 周末大奖`
  return `第 ${node.day} 天`
}
</script>

<template>
  <section class="checkInCard" :class="cardStateClass" aria-label="每日签到">
    <div class="checkInHead">
      <div class="checkInTitleWrap">
        <div class="checkInTitleRow">
          <h3 class="checkInTitle">每日签到</h3>
          <span v-if="status" class="streakTag" :class="`is-${streakBadgeTone}`">
            {{ streakBadgeText }}
          </span>
        </div>
        <p v-if="status" class="checkInSub">
          7 天循环累计可领 {{ status.weekTotalPoints }} 积分
        </p>
        <p v-else class="checkInSub">每日按北京时间 00:00 重置</p>
      </div>
    </div>

    <div v-if="errorMessage" class="checkInError" role="alert">{{ errorMessage }}</div>

    <div v-if="loading && !status" class="checkInLoading">正在加载签到进度…</div>

    <template v-else-if="status">
      <div class="checkInDays" role="list" aria-label="7 天连签进度">
        <div
          v-for="node in status.days"
          :key="node.day"
          role="listitem"
          class="dayNode"
          :class="getNodeClass(node)"
        >
          <template v-if="node.isGrand">
            <div class="day7Meta">
              <span class="dayLabel">{{ getNodeLabel(node) }}</span>
              <span class="dayReward">+{{ node.points }} 积分</span>
            </div>
            <div class="day7Right">
              <span class="dayIcon" aria-hidden="true">
                <svg v-if="node.status === 'done'" viewBox="0 0 24 24">
                  <path d="M5 13l4 4L19 7" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
                <svg v-else viewBox="0 0 24 24">
                  <path d="M12 3l2.4 5.2L20 9l-4.2 3.8 1.2 5.6L12 15.5 7 18.4l1.2-5.6L4 9l5.6-.8z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
                </svg>
              </span>
              <span v-if="node.status === 'today' && status.enabled" class="dayPill isAmber">今日大奖</span>
              <span v-else-if="node.status === 'done'" class="dayPill isGreen">已领取</span>
            </div>
          </template>

          <template v-else>
            <span class="dayLabel">{{ getNodeLabel(node) }}</span>
            <span class="dayIcon" aria-hidden="true">
              <svg v-if="node.status === 'done'" viewBox="0 0 24 24">
                <path d="M5 13l4 4L19 7" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
              <svg v-else viewBox="0 0 24 24">
                <path d="M12 4l1.8 4.2L18 10l-4.2 1.8L12 16l-1.8-4.2L6 10l4.2-1.8z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
              </svg>
            </span>
            <span class="dayReward">+{{ node.points }}</span>
          </template>
        </div>
      </div>

      <div
        v-if="activeBanner"
        class="checkInBanner"
        :class="`tone-${activeBanner.tone}`"
        role="status"
      >
        <span class="bannerDot" aria-hidden="true"></span>
        <span>{{ activeBanner.text }}</span>
      </div>

      <button
        type="button"
        class="checkInCtaBtn"
        :class="{
          isDone: status.signedToday && status.enabled,
          isPaused: !status.enabled,
          isCappedAction: status.enabled && !status.signedToday && status.isBonusCapped,
        }"
        :disabled="isCtaDisabled"
        @click="emit('checkIn')"
      >
        {{ ctaLabel }}
      </button>

      <div class="checkInFoot">
        <span>北京时间 00:00 刷新 · 断签从第 1 天重新计算</span>
        <span v-if="status.bonusCap > 0">赠送上限 {{ status.bonusCap }} 积分</span>
      </div>
    </template>
  </section>
</template>

<style scoped>
.checkInCard {
  padding: 16px;
  border-radius: 14px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  background: #ffffff;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.checkInCard.isActiveToday {
  border-color: rgba(5, 150, 105, 0.24);
}
.checkInCard.isPaused {
  border-color: #fde68a;
}

.checkInHead {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}
.checkInTitleWrap {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.checkInTitleRow {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.checkInTitle {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: #0f172a;
}
.checkInSub {
  margin: 0;
  font-size: 12px;
  color: #475569;
  letter-spacing: 0.01em;
}

.streakTag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.4;
}
.streakTag.is-green {
  background: #ecfdf5;
  border: 1px solid rgba(5, 150, 105, 0.24);
  color: #047857;
}
.streakTag.is-amber {
  background: #fffbeb;
  border: 1px solid #fde68a;
  color: #b45309;
}
.streakTag.is-neutral {
  background: #f8fafc;
  border: 1px solid rgba(15, 23, 42, 0.08);
  color: #475569;
}

.checkInError {
  padding: 9px 11px;
  border-radius: 10px;
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #b91c1c;
  font-size: 12.5px;
  line-height: 1.5;
}

.checkInLoading {
  padding: 16px 0;
  text-align: center;
  font-size: 13px;
  color: #64748b;
}

/* 7 天网格：第 1 行 4 列，第 2 行前 2 列 + 第 7 天跨 2 列 */
.checkInDays {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.dayNode {
  display: grid;
  gap: 4px;
  justify-items: center;
  text-align: center;
  padding: 10px 6px;
  border-radius: 10px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  background: #f8fafc;
  color: #475569;
  transition: border-color 0.18s ease, background-color 0.18s ease, box-shadow 0.18s ease;
}

.dayNode.day7 {
  grid-column: span 2;
  grid-template-columns: 1fr auto;
  align-items: center;
  justify-items: start;
  text-align: left;
  padding: 10px 12px;
  gap: 2px 10px;
}
.day7Meta {
  display: grid;
  gap: 2px;
  min-width: 0;
}
.day7Right {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
}

.dayLabel {
  font-size: 11px;
  font-weight: 500;
  color: #475569;
  line-height: 1.3;
}
.dayIcon {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: #ffffff;
  border: 1px solid rgba(15, 23, 42, 0.08);
  color: #64748b;
}
.dayIcon svg {
  width: 14px;
  height: 14px;
}
.dayReward {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
  line-height: 1.25;
  font-variant-numeric: tabular-nums;
}

.dayPill {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.4;
}
.dayPill.isAmber {
  background: #fef3c7;
  color: #b45309;
}
.dayPill.isGreen {
  background: #d1fae5;
  color: #047857;
}

.dayNode.isDone {
  background: #ecfdf5;
  border-color: rgba(5, 150, 105, 0.24);
}
.dayNode.isDone .dayLabel,
.dayNode.isDone .dayReward {
  color: #047857;
}
.dayNode.isDone .dayIcon {
  background: #059669;
  border-color: #059669;
  color: #ffffff;
}

.dayNode.isToday {
  background: #ffffff;
  border: 1.5px solid #059669;
  box-shadow: 0 3px 10px -4px rgba(5, 150, 105, 0.28);
}
.dayNode.isToday .dayLabel {
  color: #047857;
  font-weight: 600;
}
.dayNode.isToday .dayIcon {
  background: #ecfdf5;
  border-color: rgba(5, 150, 105, 0.24);
  color: #047857;
}
.dayNode.isToday .dayReward {
  color: #047857;
}

.dayNode.day7.isGrandFuture {
  background: #fffbeb;
  border-color: #fde68a;
}
.dayNode.day7.isGrandFuture .dayLabel,
.dayNode.day7.isGrandFuture .dayReward {
  color: #b45309;
}
.dayNode.day7.isGrandFuture .dayIcon {
  background: #ffffff;
  border-color: #fde68a;
  color: #b45309;
}

.dayNode.day7.isToday {
  background: #fffbeb;
  border: 1.5px solid #d97706;
  box-shadow: 0 4px 12px -4px rgba(217, 119, 6, 0.28);
}
.dayNode.day7.isToday .dayLabel {
  color: #b45309;
  font-weight: 600;
}
.dayNode.day7.isToday .dayReward {
  color: #b45309;
  font-size: 14px;
}
.dayNode.day7.isToday .dayIcon {
  background: #d97706;
  border-color: #d97706;
  color: #ffffff;
}

.dayNode.isPaused {
  opacity: 0.62;
  background: #f8fafc;
  border-color: rgba(15, 23, 42, 0.08);
}

.checkInBanner {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid;
  font-size: 12.5px;
  line-height: 1.55;
}
.checkInBanner.tone-green {
  background: #ecfdf5;
  border-color: rgba(5, 150, 105, 0.24);
  color: #065f46;
}
.checkInBanner.tone-amber {
  background: #fffbeb;
  border-color: #fde68a;
  color: #b45309;
}
.checkInBanner.tone-blue {
  background: #eff6ff;
  border-color: rgba(37, 99, 235, 0.22);
  color: #1d4ed8;
}
.bannerDot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  flex: none;
  margin-top: 7px;
}

.checkInCtaBtn {
  width: 100%;
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid #059669;
  background: #059669;
  color: #ffffff;
  font-size: 13.5px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, opacity 0.15s ease;
}
.checkInCtaBtn:hover:not(:disabled) {
  background: #047857;
  border-color: #047857;
}
.checkInCtaBtn.isCappedAction {
  background: #d97706;
  border-color: #d97706;
}
.checkInCtaBtn.isCappedAction:hover:not(:disabled) {
  background: #b45309;
  border-color: #b45309;
}
.checkInCtaBtn.isDone,
.checkInCtaBtn.isPaused,
.checkInCtaBtn:disabled {
  background: #f1f5f9;
  border-color: rgba(15, 23, 42, 0.08);
  color: #64748b;
  cursor: not-allowed;
}

.checkInFoot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 11.5px;
  color: #64748b;
}
</style>
