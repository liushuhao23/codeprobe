<script setup lang="ts">
import { ElButton } from 'element-plus'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import {
  PaymentApiError,
  queryAlipayOrder,
  type PaymentOrderView,
} from '../../api/paymentApi'
import SiteFooter from '../../components/siteFooter.vue'
import '../projects/projectWorkspace.css'

const route = useRoute()
const router = useRouter()

const outTradeNo = computed(() => {
  const raw = route.query.out_trade_no ?? route.query.outTradeNo
  return typeof raw === 'string' ? raw.trim() : ''
})

const order = ref<PaymentOrderView | null>(null)
const businessState = ref<'INIT' | 'PENDING_PAYMENT' | 'PAID' | 'REFUNDED' | 'CLOSED' | 'UNKNOWN'>('INIT')
const isChecking = ref(false)
const errorMessage = ref('')
const needsLogin = ref(false)
const pollAttempts = ref(0)
const maxPollAttempts = 6
let pollTimer: number | null = null
let activeController: AbortController | undefined

function stopPolling() {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}

/** 严格以服务端主动向支付宝网关查单的结果为准，绝不采信回跳 URL 参数。 */
async function syncOrderStatus(isAutoPoll = false) {
  if (!outTradeNo.value) {
    businessState.value = 'UNKNOWN'
    errorMessage.value = '未检测到商户订单号，如刚完成支付请回到「我的积分」查看余额或刷新。'
    return
  }
  activeController?.abort()
  const controller = new AbortController()
  activeController = controller
  isChecking.value = true
  errorMessage.value = ''
  needsLogin.value = false

  try {
    const res = await queryAlipayOrder(outTradeNo.value, controller.signal)
    if (controller.signal.aborted) return
    order.value = res.order
    if (res.order.status === 'REFUNDED' || res.order.status === 'PARTIAL_REFUNDED') {
      businessState.value = 'REFUNDED'
      stopPolling()
      return
    }
    if (res.order.status === 'PAID') {
      businessState.value = 'PAID'
      stopPolling()
      return
    }
    if (res.order.status === 'CLOSED' || res.businessState === 'CLOSED') {
      businessState.value = 'CLOSED'
      stopPolling()
      return
    }
    businessState.value = 'PENDING_PAYMENT'
    if (isAutoPoll && pollAttempts.value < maxPollAttempts) {
      pollAttempts.value += 1
      pollTimer = window.setTimeout(() => {
        void syncOrderStatus(true)
      }, 2000)
    }
  } catch (error) {
    if (controller.signal.aborted) return
    if (error instanceof PaymentApiError) {
      needsLogin.value = error.status === 401
      errorMessage.value = error.message
    } else {
      errorMessage.value = '查询支付结果失败，请稍后点击重新查询。'
    }
  } finally {
    if (activeController === controller) isChecking.value = false
  }
}

function handleReturnTarget() {
  const path = order.value?.returnPath
  if (path && path.startsWith('/') && !path.startsWith('//')) {
    void router.push(path)
    return
  }
  void router.push({ name: 'projectList' })
}

onMounted(() => {
  void syncOrderStatus(true)
})

onUnmounted(() => {
  stopPolling()
  activeController?.abort()
})
</script>

<template>
  <div class="sitePage productTheme projectWorkspace payReturnPage">
    <main class="workspaceWidth workspaceMain payReturnMain">
      <section class="workspacePanel payReturnCard" aria-live="polite">
        <div class="payBadge" :class="`is-${businessState.toLowerCase()}`">
          <span v-if="businessState === 'PAID'">支付成功 · 积分已到账</span>
          <span v-else-if="businessState === 'REFUNDED'">订单已退款</span>
          <span v-else-if="businessState === 'CLOSED'">订单已关闭</span>
          <span v-else-if="businessState === 'PENDING_PAYMENT'">正在等待支付确认</span>
          <span v-else>支付结果核验</span>
        </div>

        <h1 class="payTitle">
          <template v-if="businessState === 'PAID'">
            已成功充值 {{ order?.pointsToGrant ?? 0 }} 积分
          </template>
          <template v-else-if="businessState === 'REFUNDED'">
            该充值订单已退款
          </template>
          <template v-else-if="businessState === 'CLOSED'">
            该充值订单已关闭，未扣款
          </template>
          <template v-else-if="isChecking">
            正在向支付宝核实付款状态…
          </template>
          <template v-else>
            暂未确认到账，请稍后刷新
          </template>
        </h1>

        <p class="payDesc">
          <template v-if="businessState === 'PAID'">
            购买积分已入账至你的账户。
          </template>
          <template v-else-if="businessState === 'REFUNDED'">
            该笔订单已完成退款（已退 ¥{{ order?.refundedAmount ?? order?.totalAmount }}），对应购买积分已按规则扣回。
          </template>
          <template v-else-if="businessState === 'PENDING_PAYMENT'">
            系统正在向支付宝服务端核验交易状态，若你刚完成付款请稍候或点击下方重新查询。
          </template>
          <template v-else>
            如你已付款，请保持登录状态并点击「重新查询结果」同步最新状态。
          </template>
        </p>

        <div v-if="errorMessage" class="payAlert" role="alert">{{ errorMessage }}</div>

        <dl v-if="outTradeNo || order" class="payDetailList">
          <div v-if="outTradeNo" class="payDetailRow">
            <dt>商户订单号</dt>
            <dd class="monoText">{{ outTradeNo }}</dd>
          </div>
          <div v-if="order?.tradeNo" class="payDetailRow">
            <dt>支付宝交易号</dt>
            <dd class="monoText">{{ order.tradeNo }}</dd>
          </div>
          <div v-if="order" class="payDetailRow">
            <dt>实付金额</dt>
            <dd>¥{{ order.totalAmount }}</dd>
          </div>
          <div v-if="order" class="payDetailRow">
            <dt>充值积分</dt>
            <dd>{{ order.pointsToGrant }} 积分</dd>
          </div>
        </dl>

        <div class="payActions">
          <ElButton
            v-if="businessState === 'PAID' || businessState === 'REFUNDED'"
            class="workspacePrimary"
            @click="handleReturnTarget"
          >
            返回原页面
          </ElButton>

          <template v-else>
            <ElButton
              v-if="needsLogin"
              class="workspacePrimary"
              :tag="RouterLink"
              :to="{ name: 'auth' }"
            >
              去登录并核验
            </ElButton>

            <ElButton
              v-else-if="outTradeNo"
              class="workspacePrimary"
              :loading="isChecking"
              @click="syncOrderStatus(false)"
            >
              {{ isChecking ? '正在查单…' : '重新查询结果' }}
            </ElButton>

            <ElButton class="secondaryAction" @click="handleReturnTarget">
              返回原页面
            </ElButton>
          </template>
        </div>
      </section>
    </main>
    <SiteFooter />
  </div>
</template>

<style scoped>
.payReturnMain {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px 16px;
}
.payReturnCard {
  width: 100%;
  max-width: 520px;
  padding: 32px 28px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.payBadge {
  align-self: flex-start;
  padding: 4px 12px;
  border-radius: 999px;
  font-size: 12.5px;
  font-weight: 600;
  background: #eff6ff;
  color: #2563eb;
}
.payBadge.is-paid {
  background: #ecfdf5;
  color: #059669;
}
.payBadge.is-refunded {
  background: #fef2f2;
  color: #dc2626;
}
.payBadge.is-closed {
  background: #f1f5f9;
  color: #475569;
}
.payTitle {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
  color: #0f172a;
}
.payDesc {
  margin: 0;
  font-size: 14px;
  line-height: 1.65;
  color: #64748b;
}
.payAlert {
  padding: 10px 12px;
  border-radius: 10px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  color: #b45309;
  font-size: 13px;
}
.payDetailList {
  margin: 4px 0 0;
  padding: 14px 16px;
  border-radius: 12px;
  background: #f8fafc;
  border: 1px solid rgba(15, 23, 42, 0.08);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.payDetailRow {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 13.5px;
}
.payDetailRow dt {
  color: #64748b;
}
.payDetailRow dd {
  margin: 0;
  font-weight: 600;
  color: #0f172a;
  text-align: right;
}
.monoText {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12.5px;
  word-break: break-all;
}
.payActions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 8px;
}
</style>
