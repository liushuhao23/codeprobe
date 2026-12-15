<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { fetchRechargePackages } from '../api/paymentApi'
import {
  fetchCheckInStatus, fetchMyPointLedger, fetchMyPoints, performDailyCheckIn, PointsApiError,
  type DailyCheckInStatusView, type PointLedgerItem, type PointsAccountView,
} from '../api/pointsApi'
import DailyCheckInCard from './dailyCheckInCard.vue'
import RechargeDialog from './rechargeDialog.vue'

withDefaults(defineProps<{
  showTrigger?: boolean
}>(), {
  showTrigger: true,
})

const emit = defineEmits<{
  loaded: [account: PointsAccountView]
}>()

const route = useRoute()
const account = ref<PointsAccountView | null>(null)
const ledgerItems = ref<PointLedgerItem[]>([])
const nextCursor = ref<string | null>(null)
const isDrawerOpen = ref(false)
const isRechargeOpen = ref(false)
const isRechargeEnabled = ref(false)
const isLoadingAccount = ref(false)
const isLoadingLedger = ref(false)
const accountError = ref('')
const ledgerError = ref('')
const checkInStatus = ref<DailyCheckInStatusView | null>(null)
const isLoadingCheckIn = ref(false)
const isSubmittingCheckIn = ref(false)
const checkInError = ref('')
const checkInFeedbackText = ref('')
const checkInFeedbackTone = ref<'green' | 'amber' | 'blue'>('green')
let accountController: AbortController | undefined
let ledgerController: AbortController | undefined
let checkInController: AbortController | undefined

const bizTypeLabels: Record<string, string> = {
  registerBonus: '注册赠送',
  dailyCheckIn: '每日签到',
  recharge: '购买积分',
  rechargeRefund: '充值退款扣回',
  rechargeRefundRevert: '退款失败退回',
  reportUnlock: '解锁报告',
  reportRefund: '失败退回',
  adminAdjust: '人工调整',
}

const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
})

const displayBalance = computed(() => {
  if (account.value) return String(account.value.totalBalance)
  if (isLoadingAccount.value) return '…'
  return '--'
})

const hasPendingCheckIn = computed(() => {
  return Boolean(checkInStatus.value?.enabled && !checkInStatus.value.signedToday)
})

function formatTime(value: string): string {
  return dateFormat.format(new Date(value)).replace(/\//g, '-')
}

function getBizLabel(bizType: string): string {
  return bizTypeLabels[bizType] || '积分变动'
}

function formatAmount(delta: number): string {
  if (delta > 0) return `+${delta}`
  if (delta < 0) return `−${Math.abs(delta)}`
  return '0'
}

function formatBucketLabel(item: PointLedgerItem): string {
  const parts: string[] = []
  if (item.bonusDelta !== 0) parts.push('赠送积分')
  if (item.purchasedDelta !== 0) parts.push('购买积分')
  return parts.length ? parts.join(' + ') : '积分账户'
}

/** 刷新当前用户积分余额并通知父页面同步最新计价配置。 */
async function refreshBalance() {
  accountController?.abort()
  const controller = new AbortController()
  accountController = controller
  isLoadingAccount.value = true
  accountError.value = ''
  try {
    const data = await fetchMyPoints(controller.signal)
    if (controller.signal.aborted) return
    account.value = data
    emit('loaded', data)
  } catch (error) {
    if (controller.signal.aborted) return
    if (error instanceof PointsApiError && error.status === 401) {
      account.value = null
      return
    }
    accountError.value = error instanceof PointsApiError ? error.message : '暂时无法获取积分余额。'
  } finally {
    if (accountController === controller) isLoadingAccount.value = false
  }
}

/** 加载积分流水明细（支持首次加载与游标追加）。 */
async function loadLedger(append = false) {
  ledgerController?.abort()
  const controller = new AbortController()
  ledgerController = controller
  isLoadingLedger.value = true
  ledgerError.value = ''
  try {
    const result = await fetchMyPointLedger(
      { limit: 20, cursor: append ? nextCursor.value : null },
      controller.signal,
    )
    if (controller.signal.aborted) return
    ledgerItems.value = append ? [...ledgerItems.value, ...result.items] : result.items
    nextCursor.value = result.nextCursor
  } catch (error) {
    if (controller.signal.aborted) return
    ledgerError.value = error instanceof PointsApiError ? error.message : '暂时无法加载积分流水。'
  } finally {
    if (ledgerController === controller) isLoadingLedger.value = false
  }
}

/** 检查当前站点是否开放支付宝在线充值。 */
async function checkRechargeAvailability() {
  try {
    const config = await fetchRechargePackages()
    isRechargeEnabled.value = config.enabled
  } catch {
    isRechargeEnabled.value = false
  }
}

/** 查询当前用户的每日签到状态与 7 天连签进度。 */
async function loadCheckInStatus() {
  checkInController?.abort()
  const controller = new AbortController()
  checkInController = controller
  isLoadingCheckIn.value = true
  checkInError.value = ''
  try {
    const status = await fetchCheckInStatus(controller.signal)
    if (controller.signal.aborted) return
    checkInStatus.value = status
  } catch (error) {
    if (controller.signal.aborted) return
    if (error instanceof PointsApiError && error.status === 401) {
      checkInStatus.value = null
      return
    }
    checkInError.value = error instanceof PointsApiError ? error.message : '暂时无法加载签到状态。'
  } finally {
    if (checkInController === controller) isLoadingCheckIn.value = false
  }
}

/** 触发今日签到并同步刷新账户余额与积分流水。 */
async function handleDailyCheckIn() {
  if (isSubmittingCheckIn.value) return
  isSubmittingCheckIn.value = true
  checkInError.value = ''
  checkInFeedbackText.value = ''
  try {
    const result = await performDailyCheckIn()
    checkInStatus.value = result.status
    if (result.alreadySignedToday) {
      checkInFeedbackTone.value = 'blue'
      checkInFeedbackText.value = '今天已经完成过签到，明日再来继续连签。'
    } else if (result.capped) {
      checkInFeedbackTone.value = 'amber'
      checkInFeedbackText.value = `已完成今日连签打卡（已连签 ${result.status.streakDays} 天）；因赠送积分已达 ${result.status.bonusCap} 积分上限，本次未再发分。`
    } else {
      checkInFeedbackTone.value = 'green'
      checkInFeedbackText.value = `签到成功，已到账 +${result.pointsGranted} 赠送积分（已连签 ${result.status.streakDays} 天）。`
    }
    void refreshBalance()
    void loadLedger(false)
  } catch (error) {
    checkInError.value = error instanceof PointsApiError ? error.message : '签到失败，请稍后重试。'
    void loadCheckInStatus()
  } finally {
    isSubmittingCheckIn.value = false
  }
}

function openDrawer() {
  isDrawerOpen.value = true
  checkInFeedbackText.value = ''
  void refreshBalance()
  void loadCheckInStatus()
  void loadLedger(false)
  void checkRechargeAvailability()
}

function openRecharge() {
  isDrawerOpen.value = false
  isRechargeOpen.value = true
}

function closeDrawer() {
  isDrawerOpen.value = false
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && isDrawerOpen.value) closeDrawer()
}

watch(isDrawerOpen, (open) => {
  document.body.style.overflow = open ? 'hidden' : ''
})

defineExpose({ refreshBalance, openDrawer, openRecharge })

onMounted(() => {
  void refreshBalance()
  void loadCheckInStatus()
  void checkRechargeAvailability()
  window.addEventListener('keydown', handleKeydown)
})
onUnmounted(() => {
  accountController?.abort()
  ledgerController?.abort()
  checkInController?.abort()
  window.removeEventListener('keydown', handleKeydown)
  document.body.style.overflow = ''
})
</script>

<template>
  <button
    v-if="showTrigger"
    type="button"
    class="pointsCapsule"
    :class="{ hasCheckIn: hasPendingCheckIn }"
    :aria-expanded="isDrawerOpen"
    aria-haspopup="dialog"
    :aria-label="hasPendingCheckIn ? '查看我的积分并领取每日签到奖励' : '查看我的积分与明细'"
    @click="openDrawer"
  >
    <svg class="capsuleGem" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 4l1.8 4.2L18 10l-4.2 1.8L12 16l-1.8-4.2L6 10l4.2-1.8z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
    </svg>
    <span class="capsuleNum">{{ displayBalance }}</span>
    <span class="capsuleUnit">积分</span>
    <span v-if="hasPendingCheckIn" class="capsuleBadge">
      <span class="pulseDot" aria-hidden="true"></span>
      <span>可签到</span>
    </span>
    <svg class="capsuleCaret" :class="{ isOpen: isDrawerOpen }" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M6 9l6 6 6-6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
    </svg>
  </button>

  <Teleport to="body">
    <Transition name="pointsScrimFade">
      <div
        v-if="isDrawerOpen"
        class="pointsScrim"
        aria-hidden="true"
        @click="closeDrawer"
      ></div>
    </Transition>

    <Transition name="pointsDrawerSlide">
      <aside
        v-if="isDrawerOpen"
        class="pointsDrawerPanel"
        role="dialog"
        aria-modal="true"
        aria-label="我的积分"
      >
        <div class="drawerHead">
          <h2>我的积分</h2>
          <button type="button" class="drawerCloseBtn" aria-label="关闭" @click="closeDrawer">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
            </svg>
          </button>
        </div>

        <div class="drawerBody">
          <div v-if="accountError" class="drawerAlert isError" role="alert">{{ accountError }}</div>

          <section v-if="account" class="assetCard">
            <div class="assetHead">
              <svg class="assetGem" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M12 4l1.8 4.2L18 10l-4.2 1.8L12 16l-1.8-4.2L6 10l4.2-1.8z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
              </svg>
              <span>资产总览</span>
            </div>

            <div class="assetTotal">
              <strong class="assetBigNum">
                {{ account.totalBalance }}<span class="assetUnit">积分</span>
              </strong>
              <span class="assetSubLabel">可用总积分</span>
            </div>

            <div class="assetBuckets">
              <div class="bucketCol isGift">
                <strong class="bucketNum">{{ account.bonusBalance }}</strong>
                <span class="bucketLabel">赠送积分</span>
              </div>
              <div class="bucketCol isBuy">
                <strong class="bucketNum">{{ account.purchasedBalance }}</strong>
                <span class="bucketLabel">购买积分</span>
              </div>
            </div>

            <div class="assetNote">
              <span class="assetDot" aria-hidden="true"></span>
              <span>优先消耗购买积分</span>
            </div>
<!-- 
            <p class="assetRule">
              每份深度报告基准原价 {{ account.reportBasePoints }} 积分，失败自动按原路全额退分。
            </p> -->

            <div v-if="isRechargeEnabled" class="assetTip">
              <div class="assetTipText">
                <svg class="tipGem" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M12 4l1.8 4.2L18 10l-4.2 1.8L12 16l-1.8-4.2L6 10l4.2-1.8z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
                </svg>
                <span>1 元 = {{ account.pointsPerYuan }} 积分 · 支持支付宝即时到账</span>
              </div>
              <button
                type="button"
                class="drawerRechargeBtn"
                @click="openRecharge"
              >
                充值积分
              </button>
            </div>
          </section>

          <DailyCheckInCard
            v-if="account"
            :status="checkInStatus"
            :loading="isLoadingCheckIn"
            :submitting="isSubmittingCheckIn"
            :error-message="checkInError"
            :feedback-text="checkInFeedbackText"
            :feedback-tone="checkInFeedbackTone"
            @check-in="handleDailyCheckIn"
          />

          <section class="ledgerSection">
            <div class="ledgerTopRow">
              <div>
                <h3 class="ledgerTitle">积分变动明细</h3>
                <p class="ledgerHint">按时间倒序，明细不可变更</p>
              </div>
              <button
                type="button"
                class="ledgerRefreshBtn"
                :disabled="isLoadingLedger"
                @click="loadLedger(false)"
              >
                {{ isLoadingLedger ? '刷新中…' : '刷新' }}
              </button>
            </div>

            <div v-if="ledgerError" class="drawerAlert isError" role="alert">{{ ledgerError }}</div>

            <div v-if="!isLoadingLedger && ledgerItems.length === 0 && !ledgerError" class="ledgerEmpty">
              暂无积分变动记录。
            </div>

            <ul v-else class="ledgerList">
              <li v-for="item in ledgerItems" :key="item.ledgerId" class="ledgerEntry">
                <span
                  class="entryIcon"
                  :class="item.totalDelta >= 0 ? 'isPlus' : 'isMinus'"
                  aria-hidden="true"
                >
                  <svg v-if="item.totalDelta >= 0" viewBox="0 0 24 24">
                    <path d="M12 5v14M5 12h14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
                  </svg>
                  <svg v-else viewBox="0 0 24 24">
                    <path d="M5 12h14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
                  </svg>
                </span>
                <div class="entryMain">
                  <div class="entryTop">
                    <span class="entryLabel">{{ getBizLabel(item.bizType) }}</span>
                    <span
                      class="entryAmount"
                      :class="item.totalDelta >= 0 ? 'isPlus' : 'isMinus'"
                    >
                      {{ formatAmount(item.totalDelta) }}
                    </span>
                  </div>
                  <div class="entryMeta">{{ formatTime(item.createdAt) }} · {{ formatBucketLabel(item) }}</div>
                  <div v-if="item.remark" class="entryNote">{{ item.remark }}</div>
                  <div class="entryBal">
                    变动后余额 {{ item.totalBalanceAfter }}（赠送 {{ item.bonusBalanceAfter }} · 购买 {{ item.purchasedBalanceAfter }}）
                  </div>
                </div>
              </li>
            </ul>

            <button
              v-if="nextCursor"
              type="button"
              class="loadMoreBtn"
              :disabled="isLoadingLedger"
              @click="loadLedger(true)"
            >
              {{ isLoadingLedger ? '加载中…' : '加载更多' }}
            </button>
          </section>
        </div>
      </aside>
    </Transition>
  </Teleport>

  <RechargeDialog
    v-model="isRechargeOpen"
    :return-path="route.fullPath"
    :current-balance="account?.totalBalance ?? null"
  />
</template>

<style scoped>
.pointsCapsule {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 7px 12px 7px 10px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 999px;
  background: #ffffff;
  color: #0f172a;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  transition: box-shadow 0.15s ease, border-color 0.15s ease, transform 0.12s ease;
}
.pointsCapsule:hover {
  border-color: rgba(15, 23, 42, 0.16);
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
}
.pointsCapsule.hasCheckIn {
  border-color: rgba(5, 150, 105, 0.24);
  background: #ffffff;
}
.pointsCapsule.hasCheckIn:hover {
  border-color: rgba(5, 150, 105, 0.42);
  box-shadow: 0 2px 10px -4px rgba(5, 150, 105, 0.25);
}
.pointsCapsule:active { transform: translateY(1px); }
.capsuleGem { width: 17px; height: 17px; color: #2563eb; flex: none; }
.capsuleNum { font-variant-numeric: tabular-nums; }
.capsuleUnit { font-weight: 400; color: #64748b; font-size: 13px; }
.capsuleBadge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  background: #ecfdf5;
  border: 1px solid rgba(5, 150, 105, 0.24);
  color: #047857;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: 0.01em;
}
.pulseDot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #059669;
  flex: none;
  box-shadow: 0 0 0 0 rgba(5, 150, 105, 0.45);
  animation: pulseRing 2.2s ease-out infinite;
}
@keyframes pulseRing {
  0% { box-shadow: 0 0 0 0 rgba(5, 150, 105, 0.45); }
  70% { box-shadow: 0 0 0 5px rgba(5, 150, 105, 0); }
  100% { box-shadow: 0 0 0 0 rgba(5, 150, 105, 0); }
}
.capsuleCaret { width: 14px; height: 14px; color: #94a3b8; transition: transform 0.2s ease; }
.capsuleCaret.isOpen { transform: rotate(180deg); }

.pointsScrim {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.34);
  z-index: 1200;
}

.pointsDrawerPanel {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  width: min(420px, 100vw);
  background: #ffffff;
  box-shadow: 0 18px 48px -12px rgba(15, 23, 42, 0.22);
  z-index: 1210;
  display: flex;
  flex-direction: column;
  font-family: -apple-system, BlinkMacSystemFont, 'SF Pro Text', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif;
}

.pointsScrimFade-enter-active,
.pointsScrimFade-leave-active { transition: opacity 0.24s ease; }
.pointsScrimFade-enter-from,
.pointsScrimFade-leave-to { opacity: 0; }

.pointsDrawerSlide-enter-active,
.pointsDrawerSlide-leave-active { transition: transform 0.28s cubic-bezier(0.33, 0.72, 0.28, 1); }
.pointsDrawerSlide-enter-from,
.pointsDrawerSlide-leave-to { transform: translateX(100%); }

.drawerHead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 18px 20px;
  border-bottom: 1px solid rgba(15, 23, 42, 0.08);
}
.drawerHead h2 { margin: 0; font-size: 17px; font-weight: 600; color: #0f172a; }

.drawerCloseBtn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.drawerCloseBtn:hover { background: #f8fafc; color: #0f172a; }
.drawerCloseBtn svg { width: 18px; height: 18px; }

.drawerBody {
  flex: 1;
  overflow-y: auto;
  padding: 18px 20px 28px;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.drawerAlert {
  padding: 11px 13px;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.5;
}
.drawerAlert.isError {
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #b91c1c;
}

.assetCard {
  padding: 18px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 14px;
  background: #ffffff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
}
.assetHead {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  color: #64748b;
  margin-bottom: 14px;
}
.assetGem { width: 16px; height: 16px; color: #2563eb; }
.assetTotal {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 16px;
}
.assetBigNum {
  font-size: 40px;
  font-weight: 600;
  line-height: 1;
  letter-spacing: -0.01em;
  color: #0f172a;
  font-variant-numeric: tabular-nums;
}
.assetUnit {
  font-size: 15px;
  font-weight: 500;
  color: #64748b;
  margin-left: 4px;
}
.assetSubLabel { font-size: 13px; color: #64748b; }

.assetBuckets {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  padding: 14px;
  background: #f8fafc;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 10px;
}
.bucketCol { display: flex; flex-direction: column; gap: 2px; }
.bucketCol + .bucketCol { border-left: 1px solid rgba(15, 23, 42, 0.08); padding-left: 14px; }
.bucketNum { font-size: 20px; font-weight: 600; line-height: 1.25; font-variant-numeric: tabular-nums; }
.bucketCol.isGift .bucketNum { color: #059669; }
.bucketCol.isBuy .bucketNum { color: #2563eb; }
.bucketLabel { font-size: 12px; color: #64748b; }

.assetNote {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
  font-size: 12px;
  color: #64748b;
}
.assetDot { width: 6px; height: 6px; border-radius: 50%; background: #059669; flex: none; }

.assetRule {
  margin: 12px 0 0;
  padding: 11px 12px;
  background: #f8fafc;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.6;
  color: #64748b;
}

.assetTip {
  margin-top: 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: #b45309;
}
.assetTipText {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}
.drawerRechargeBtn {
  flex: none;
  padding: 6px 12px;
  border: none;
  border-radius: 8px;
  background: #1677ff;
  color: #ffffff;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
}
.drawerRechargeBtn:hover {
  background: #0958d9;
}
.tipGem { width: 14px; height: 14px; color: #d97706; flex: none; }

.ledgerSection { display: flex; flex-direction: column; }
.ledgerTopRow {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}
.ledgerTitle { margin: 0 0 3px; font-size: 15px; font-weight: 600; color: #0f172a; }
.ledgerHint { margin: 0; font-size: 12px; color: #94a3b8; }
.ledgerRefreshBtn {
  border: 0;
  background: transparent;
  color: #2563eb;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 6px;
}
.ledgerRefreshBtn:hover:not(:disabled) { background: #eff6ff; }
.ledgerRefreshBtn:disabled { color: #94a3b8; cursor: not-allowed; }

.ledgerEmpty {
  padding: 28px 0;
  text-align: center;
  font-size: 13px;
  color: #94a3b8;
}

.ledgerList {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
}
.ledgerEntry {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 14px 2px;
  border-bottom: 1px solid rgba(15, 23, 42, 0.08);
}
.ledgerEntry:last-child { border-bottom: none; }

.entryIcon {
  flex: none;
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-top: 1px;
}
.entryIcon svg { width: 16px; height: 16px; }
.entryIcon.isPlus { background: #ecfdf5; color: #059669; }
.entryIcon.isMinus { background: #eff6ff; color: #2563eb; }

.entryMain { flex: 1; min-width: 0; }
.entryTop { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.entryLabel { font-size: 14px; font-weight: 500; color: #0f172a; }
.entryAmount { font-size: 15px; font-weight: 600; font-variant-numeric: tabular-nums; white-space: nowrap; }
.entryAmount.isPlus { color: #059669; }
.entryAmount.isMinus { color: #0f172a; }

.entryMeta { font-size: 12px; color: #64748b; margin-top: 3px; }
.entryNote { font-size: 12px; color: #94a3b8; margin-top: 2px; line-height: 1.5; }
.entryBal { font-size: 12px; color: #94a3b8; margin-top: 3px; font-variant-numeric: tabular-nums; }

.loadMoreBtn {
  margin-top: 10px;
  width: 100%;
  padding: 10px;
  border: 1px dashed rgba(15, 23, 42, 0.16);
  border-radius: 10px;
  background: transparent;
  color: #64748b;
  font-size: 13px;
  cursor: pointer;
  transition: color 0.15s ease, border-color 0.15s ease, background-color 0.15s ease;
}
.loadMoreBtn:hover:not(:disabled) {
  color: #2563eb;
  border-color: #2563eb;
  background: #eff6ff;
}
.loadMoreBtn:disabled { color: #94a3b8; cursor: not-allowed; }
</style>
