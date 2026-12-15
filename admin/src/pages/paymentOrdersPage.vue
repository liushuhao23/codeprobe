<script setup lang="ts">
import {
  ElButton,
  ElDialog,
  ElForm,
  ElFormItem,
  ElInput,
  ElInputNumber,
  ElMessage,
  ElOption,
  ElPagination,
  ElRadio,
  ElRadioGroup,
  ElSelect,
  ElSwitch,
  ElTable,
  ElTableColumn,
  ElTag,
} from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import {
  AdminApiError,
  adminPaymentsApi,
  type AdminPaymentOrderItem,
  type AdminPaymentRefundRecord,
  type AdminPaymentSwitchView,
} from '../api/adminApi'

const loading = ref(false)
const switchLoading = ref(false)
const paymentSwitch = ref<AdminPaymentSwitchView | null>(null)
const switchDialogVisible = ref(false)
const switchSubmitting = ref(false)
const pendingSwitchValue = ref(false)
const switchReason = ref('')
const editMinCustomPoints = ref(10)
const minPointsReason = ref('')
const minPointsSubmitting = ref(false)
const editMinCustomYuan = computed(() => (Math.max(1, editMinCustomPoints.value) / 10).toFixed(2))
const items = ref<AdminPaymentOrderItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const statusFilter = ref('')
const keyword = ref('')
const queryingOrderNo = ref('')
const queryingRefundNo = ref('')

const refundDialogVisible = ref(false)
const refundSubmitting = ref(false)
const activeOrderItem = ref<AdminPaymentOrderItem | null>(null)
const refundForm = reactive({
  refundReason: '',
  outRequestNo: '',
})

const reconcileDialogVisible = ref(false)
const reconcileSubmitting = ref(false)
const activeReconcileOrderNo = ref('')
const activeReconcileRefund = ref<AdminPaymentRefundRecord | null>(null)
const reconcileForm = reactive<{ resolution: 'confirmSuccess' | 'confirmFailed'; reason: string }>({
  resolution: 'confirmSuccess',
  reason: '',
})

const statusOptions = [
  { label: '全部状态', value: '' },
  { label: '待支付', value: 'PENDING_PAYMENT' },
  { label: '已支付', value: 'PAID' },
  { label: '部分退款', value: 'PARTIAL_REFUNDED' },
  { label: '全额退款', value: 'REFUNDED' },
  { label: '已关闭', value: 'CLOSED' },
]

const statusMeta: Record<string, { label: string; type: 'info' | 'success' | 'warning' | 'danger' }> = {
  PENDING_PAYMENT: { label: '待支付', type: 'warning' },
  PAID: { label: '已支付', type: 'success' },
  PARTIAL_REFUNDED: { label: '部分退款', type: 'warning' },
  REFUNDED: { label: '已全额退款', type: 'info' },
  CLOSED: { label: '已关闭', type: 'info' },
}

const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
})

function formatTime(value: string | null): string {
  if (!value) return '-'
  return dateFormat.format(new Date(value)).replace(/\//g, '-')
}

const refundStatusMeta: Record<string, { label: string; type: 'info' | 'success' | 'warning' | 'danger' }> = {
  PROCESSING: { label: '处理中', type: 'warning' },
  TIMEOUT_PENDING: { label: '超期未决', type: 'warning' },
  REFUND_SUCCESS: { label: '退款成功', type: 'success' },
  FAILED: { label: '退款失败（已退分）', type: 'info' },
  RECONCILE_REQUIRED: { label: '账务冲突待核对', type: 'danger' },
}

function getRefundStatusInfo(status: string) {
  return refundStatusMeta[status] || { label: status, type: 'info' as const }
}

function getStatusInfo(status: string) {
  return statusMeta[status] || { label: status, type: 'info' as const }
}

/** 分页加载充值订单与关联用户、退款明细。 */
async function loadOrders() {
  loading.value = true
  try {
    const res = await adminPaymentsApi.listOrders({
      status: statusFilter.value || undefined,
      keyword: keyword.value || undefined,
      page: page.value,
      pageSize: pageSize.value,
    })
    items.value = res.orders
    total.value = res.total
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '加载充值订单失败。')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  page.value = 1
  void loadOrders()
}

/** 管理员主动向支付宝查单并触发幂等补账。 */
async function handleQueryOrder(outTradeNo: string) {
  queryingOrderNo.value = outTradeNo
  try {
    const res = await adminPaymentsApi.queryOrder(outTradeNo)
    ElMessage.success(`查单完成：当前状态 ${getStatusInfo(res.order.status).label}${res.pointsCredited ? '（已入账）' : ''}`)
    await loadOrders()
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '同步查单失败。')
  } finally {
    queryingOrderNo.value = ''
  }
}

/** 生成唯一退款单号（内部用于防重复退款，不暴露为可编辑表单项）。 */
function generateRefundRequestNo(): string {
  const randomSuffix = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID().replace(/-/g, '').slice(0, 10).toUpperCase()
    : Date.now().toString(36).toUpperCase()
  return `RFADM${randomSuffix}`
}

/** 打开全额退款弹窗，在内部自动生成退款单号（充多少退多少，金额不可修改）。 */
function openRefundDialog(row: AdminPaymentOrderItem) {
  activeOrderItem.value = row
  refundForm.refundReason = '用户申请退款'
  refundForm.outRequestNo = generateRefundRequestNo()
  refundDialogVisible.value = true
}

/** 提交整笔全额退款请求：后端锁死全额金额、校验并预扣购买积分后调用支付宝退款，失败自动冲正。 */
async function handleSubmitRefund() {
  const target = activeOrderItem.value
  if (!target) return
  if (refundForm.refundReason.trim().length < 2) {
    ElMessage.warning('请填写退款原因（至少 2 个字）。')
    return
  }
  refundSubmitting.value = true
  try {
    const res = await adminPaymentsApi.refundOrder(target.order.outTradeNo, {
      refundAmount: target.order.totalAmount,
      outRequestNo: refundForm.outRequestNo.trim() || undefined,
      refundReason: refundForm.refundReason.trim(),
    })
    if (res.status === 'REFUND_SUCCESS') {
      ElMessage.success(`退款成功：已退 ¥${res.refundAmount}，扣回 ${res.pointsDeducted} 购买积分。`)
    } else if (res.status === 'FAILED') {
      ElMessage.error(`支付宝拒绝退款（${res.subMsg || res.subCode || '未知原因'}），预扣积分已自动退回。`)
    } else {
      ElMessage.warning(`退款处理中（退款单号 ${res.outRequestNo}），请稍后点击「查状态」确认最终结果。`)
    }
    refundDialogVisible.value = false
    await loadOrders()
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '发起退款失败。')
  } finally {
    refundSubmitting.value = false
  }
}

/** 管理员查询在途或超期未决退款状态并同步最终结果。 */
async function handleQueryRefund(outTradeNo: string, outRequestNo: string) {
  queryingRefundNo.value = outRequestNo
  try {
    const res = await adminPaymentsApi.queryRefund(outTradeNo, outRequestNo)
    ElMessage.info(`退款单 ${outRequestNo} 状态：${getRefundStatusInfo(res.refundStatus).label}`)
    await loadOrders()
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '查询退款状态失败。')
  } finally {
    queryingRefundNo.value = ''
  }
}

/** 打开人工核对结单弹窗（用于超期未决或账务冲突退款单收口）。 */
function openReconcileDialog(outTradeNo: string, refund: AdminPaymentRefundRecord) {
  activeReconcileOrderNo.value = outTradeNo
  activeReconcileRefund.value = refund
  reconcileForm.resolution = refund.status === 'RECONCILE_REQUIRED' ? 'confirmSuccess' : 'confirmFailed'
  reconcileForm.reason = ''
  reconcileDialogVisible.value = true
}

/** 提交人工核对结单并记录审计日志。 */
async function handleSubmitReconcile() {
  const targetRefund = activeReconcileRefund.value
  if (!targetRefund || !activeReconcileOrderNo.value) return
  if (reconcileForm.reason.trim().length < 2) {
    ElMessage.warning('请填写核对说明（至少 2 个字），将记入运营审计日志。')
    return
  }
  reconcileSubmitting.value = true
  try {
    const res = await adminPaymentsApi.reconcileRefund(
      activeReconcileOrderNo.value,
      targetRefund.outRequestNo,
      {
        resolution: reconcileForm.resolution,
        reason: reconcileForm.reason.trim(),
      },
    )
    ElMessage.success(res.note || `人工核对结单成功：${getRefundStatusInfo(res.refundStatus).label}`)
    reconcileDialogVisible.value = false
    await loadOrders()
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '人工核对结单失败。')
  } finally {
    reconcileSubmitting.value = false
  }
}

/** 读取当前在线支付功能开关与环境凭据就绪状态。 */
async function loadPaymentSwitch() {
  switchLoading.value = true
  try {
    const res = await adminPaymentsApi.getSwitch()
    paymentSwitch.value = res
    editMinCustomPoints.value = res.minCustomPoints
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '加载支付开关状态失败。')
  } finally {
    switchLoading.value = false
  }
}

/** 保存自定义充值最低积分配置（实时生效并写入审计日志）。 */
async function handleSaveMinCustomPoints() {
  if (!Number.isInteger(editMinCustomPoints.value) || editMinCustomPoints.value < 1 || editMinCustomPoints.value > 100000) {
    ElMessage.warning('自定义充值最低积分必须为 1 至 100000 之间的整数。')
    return
  }
  if (minPointsReason.value.trim().length < 2) {
    ElMessage.warning('请填写调整原因（至少 2 个字，将写入审计日志）。')
    return
  }
  minPointsSubmitting.value = true
  try {
    const res = await adminPaymentsApi.updateSwitch({
      minCustomPoints: editMinCustomPoints.value,
      reason: minPointsReason.value.trim(),
    })
    paymentSwitch.value = res
    editMinCustomPoints.value = res.minCustomPoints
    minPointsReason.value = ''
    ElMessage.success(`自定义充值最低积分已更新为 ${res.minCustomPoints} 积分（¥${(res.minCustomPoints / 10).toFixed(2)}）`)
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '保存最低充值积分失败。')
  } finally {
    minPointsSubmitting.value = false
  }
}

/** 点击开关时打开二次确认弹窗，要求填写变更原因并写入审计日志。 */
function handleRequestToggleSwitch(nextEnabled: string | number | boolean) {
  pendingSwitchValue.value = Boolean(nextEnabled)
  switchReason.value = pendingSwitchValue.value ? '开放前台在线充值功能' : '暂停前台在线充值功能'
  switchDialogVisible.value = true
}

/** 提交支付开关变更（实时生效，无需重启服务）。 */
async function handleConfirmToggleSwitch() {
  if (switchReason.value.trim().length < 2) {
    ElMessage.warning('请填写变更原因（至少 2 个字）。')
    return
  }
  switchSubmitting.value = true
  try {
    paymentSwitch.value = await adminPaymentsApi.updateSwitch({
      enabled: pendingSwitchValue.value,
      reason: switchReason.value.trim(),
    })
    ElMessage.success(paymentSwitch.value.switchEnabled ? '已开启在线支付功能' : '已关闭在线支付功能')
    switchDialogVisible.value = false
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '更新支付开关失败。')
  } finally {
    switchSubmitting.value = false
  }
}

onMounted(() => {
  void loadPaymentSwitch()
  void loadOrders()
})
</script>

<template>
  <section class="pageCard switchCard">
    <div class="switchRow">
      <div class="switchInfo">
        <div class="switchTitleLine">
          <strong class="switchTitle">前台在线支付总开关</strong>
          <ElTag
            v-if="paymentSwitch"
            :type="paymentSwitch.effectiveEnabled ? 'success' : 'info'"
            size="small"
          >
            {{ paymentSwitch.effectiveEnabled ? '对外开放中' : '已关闭' }}
          </ElTag>
          <ElTag v-if="paymentSwitch" size="small" type="warning">
            {{ paymentSwitch.env === 'production' ? '正式环境' : '沙箱环境' }}
          </ElTag>
        </div>
        <p class="switchDesc">
          关闭后前台立即隐藏充值入口并拒绝新下单，但不影响已下单用户的查单入账、后台退款与人工核对。
        </p>
        <p v-if="paymentSwitch && !paymentSwitch.envConfigured" class="switchWarn">
          当前服务端未启用或未配置支付宝商户凭据（ALIPAY_ENABLED），即使开启开关，前台也不会开放支付。
        </p>
      </div>
      <div class="switchControl">
        <ElSwitch
          :model-value="paymentSwitch?.switchEnabled ?? false"
          :loading="switchLoading || switchSubmitting"
          active-text="开启支付"
          inactive-text="关闭支付"
          @change="handleRequestToggleSwitch"
        />
      </div>
    </div>

    <div class="minRechargeRow">
      <div class="minRechargeLabel">
        <span class="minRechargeTitle">自定义充值最低积分</span>
        <span class="switchDesc">当前生效：{{ paymentSwitch?.minCustomPoints ?? 10 }} 积分（¥{{ ((paymentSwitch?.minCustomPoints ?? 10) / 10).toFixed(2) }}），最低可设 1 积分（¥0.10）</span>
      </div>
      <div class="minRechargeControls">
        <ElInputNumber
          v-model="editMinCustomPoints"
          :min="1"
          :max="100000"
          :step="1"
          :precision="0"
          size="small"
        />
        <span class="minRechargeYuan">折合 ¥{{ editMinCustomYuan }}</span>
        <ElInput
          v-model="minPointsReason"
          size="small"
          placeholder="调整原因（必填，写入审计）"
          maxlength="200"
          style="width: 210px"
        />
        <ElButton
          type="primary"
          size="small"
          :loading="minPointsSubmitting"
          @click="handleSaveMinCustomPoints"
        >
          保存下限
        </ElButton>
      </div>
    </div>
  </section>

  <section class="pageCard">
    <div class="toolbarRow">
      <div class="toolbarFilters">
        <ElSelect v-model="statusFilter" style="width: 140px" @change="handleSearch">
          <ElOption
            v-for="opt in statusOptions"
            :key="opt.value"
            :label="opt.label"
            :value="opt.value"
          />
        </ElSelect>
        <ElInput
          v-model="keyword"
          placeholder="搜索商户单号 / 支付宝单号 / 用户名"
          clearable
          style="width: 280px"
          @keyup.enter="handleSearch"
        />
        <ElButton type="primary" @click="handleSearch">查询</ElButton>
      </div>
      <ElButton :loading="loading" @click="loadOrders">刷新列表</ElButton>
    </div>

    <ElTable :data="items" v-loading="loading" stripe border :style="{ width: '100%' }">
      <ElTableColumn label="商户订单号" min-width="210">
        <template #default="{ row }">
          <span class="monoCell">{{ row.order.outTradeNo }}</span>
        </template>
      </ElTableColumn>

      <ElTableColumn label="支付宝交易号" min-width="230">
        <template #default="{ row }">
          <span class="monoCell">{{ row.order.tradeNo || '-' }}</span>
        </template>
      </ElTableColumn>

      <ElTableColumn label="订单标题" min-width="170">
        <template #default="{ row }">
          <span>{{ row.order.subject }}</span>
        </template>
      </ElTableColumn>

      <ElTableColumn label="归属用户" min-width="150">
        <template #default="{ row }">
          <div>{{ row.username || '历史无归属订单' }}</div>
          <div v-if="row.userPurchasedBalance !== null" class="subCell">
            剩余购买积分：{{ row.userPurchasedBalance }}
          </div>
        </template>
      </ElTableColumn>

      <ElTableColumn label="金额 / 积分" min-width="150">
        <template #default="{ row }">
          <div><strong>¥{{ row.order.totalAmount }}</strong> → {{ row.order.pointsToGrant }} 分</div>
          <div class="subCell">已退：¥{{ row.order.refundedAmount }} · 可退：¥{{ row.refundableAmount }}</div>
        </template>
      </ElTableColumn>

      <ElTableColumn label="状态" width="120">
        <template #default="{ row }">
          <ElTag :type="getStatusInfo(row.order.status).type" size="small">
            {{ getStatusInfo(row.order.status).label }}
          </ElTag>
          <div v-if="row.order.grantedLedgerId" class="subCell">已入账</div>
        </template>
      </ElTableColumn>

      <ElTableColumn label="退款明细" min-width="220">
        <template #default="{ row }">
          <div v-if="!row.refunds.length" class="subCell">无退款记录</div>
          <div v-for="rf in row.refunds" :key="rf.refundId" class="refundRow">
            <div>
              <div class="refundMainLine">
                <span>¥{{ rf.refundAmount }}（-{{ rf.pointsDeducted }}分）</span>
                <ElTag :type="getRefundStatusInfo(rf.status).type" size="small">
                  {{ getRefundStatusInfo(rf.status).label }}
                </ElTag>
              </div>
              <div class="subCell monoCell">退款单号：{{ rf.outRequestNo }}</div>
            </div>
            <div class="refundActionBtns">
              <ElButton
                v-if="rf.status === 'PROCESSING' || rf.status === 'TIMEOUT_PENDING' || rf.status === 'RECONCILE_REQUIRED'"
                link
                type="primary"
                size="small"
                :loading="queryingRefundNo === rf.outRequestNo"
                @click="handleQueryRefund(row.order.outTradeNo, rf.outRequestNo)"
              >
                查状态
              </ElButton>
              <ElButton
                v-if="rf.status === 'TIMEOUT_PENDING' || rf.status === 'RECONCILE_REQUIRED'"
                link
                type="danger"
                size="small"
                @click="openReconcileDialog(row.order.outTradeNo, rf)"
              >
                人工核对
              </ElButton>
            </div>
          </div>
        </template>
      </ElTableColumn>

      <ElTableColumn label="时间" width="170">
        <template #default="{ row }">
          <div class="subCell">创建：{{ formatTime(row.order.createdAt) }}</div>
          <div v-if="row.order.paidAt" class="subCell">支付：{{ formatTime(row.order.paidAt) }}</div>
        </template>
      </ElTableColumn>

      <ElTableColumn label="操作" width="180" fixed="right">
        <template #default="{ row }">
          <div class="actionGroup">
            <ElButton
              size="small"
              :loading="queryingOrderNo === row.order.outTradeNo"
              @click="handleQueryOrder(row.order.outTradeNo)"
            >
              同步查单
            </ElButton>
            <ElButton
              v-if="row.order.status === 'PAID' && Number(row.refundableAmount) > 0"
              size="small"
              type="danger"
              plain
              :disabled="row.hasProcessingRefund"
              @click="openRefundDialog(row)"
            >
              全额退款
            </ElButton>
          </div>
        </template>
      </ElTableColumn>
    </ElTable>

    <div class="pagerRow">
      <ElPagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="total"
        layout="total, prev, pager, next"
        @current-change="loadOrders"
      />
    </div>
  </section>

  <ElDialog v-model="refundDialogVisible" title="发起整笔全额退款（含购买积分扣回）" width="480px">
    <div v-if="activeOrderItem" class="refundSummary">
      <div>订单号：<span class="monoCell">{{ activeOrderItem.order.outTradeNo }}</span></div>
      <div>归属用户：<strong>{{ activeOrderItem.username || '无' }}</strong>（剩余购买积分：{{ activeOrderItem.userPurchasedBalance ?? 0 }}）</div>
      <div>全额退款金额：<strong>¥{{ activeOrderItem.order.totalAmount }}</strong>（充多少退多少，不可修改）</div>
      <div>同步扣回购买积分：<strong>{{ activeOrderItem.order.pointsToGrant }} 积分</strong>（若支付宝拒绝将自动退回）</div>
    </div>

    <ElForm label-position="top">
      <ElFormItem label="退款原因（将记入运营审计日志）">
        <ElInput v-model="refundForm.refundReason" type="textarea" :rows="2" maxlength="200" />
      </ElFormItem>
    </ElForm>

    <template #footer>
      <ElButton :disabled="refundSubmitting" @click="refundDialogVisible = false">取消</ElButton>
      <ElButton type="danger" :loading="refundSubmitting" @click="handleSubmitRefund">确认全额退款</ElButton>
    </template>
  </ElDialog>

  <ElDialog v-model="reconcileDialogVisible" title="异常退款人工核对结单" width="500px">
    <div v-if="activeReconcileRefund" class="refundSummary">
      <div>商户订单号：<span class="monoCell">{{ activeReconcileOrderNo }}</span></div>
      <div>退款单号：<span class="monoCell">{{ activeReconcileRefund.outRequestNo }}</span></div>
      <div>退款金额：<strong>¥{{ activeReconcileRefund.refundAmount }}</strong>（对应 {{ activeReconcileRefund.pointsDeducted }} 购买积分）</div>
      <div>当前状态：<strong>{{ getRefundStatusInfo(activeReconcileRefund.status).label }}</strong></div>
    </div>

    <ElForm label-position="top">
      <ElFormItem label="请先在支付宝商家后台核实真实资金结果后选择">
        <ElRadioGroup v-model="reconcileForm.resolution">
          <ElRadio value="confirmSuccess">支付宝已退款成功（标记退款成功并结单）</ElRadio>
          <ElRadio value="confirmFailed">支付宝未退款 / 失败（标为失败，未退分则自动退回购买积分）</ElRadio>
        </ElRadioGroup>
      </ElFormItem>
      <ElFormItem label="人工核对说明（必填，记入运营审计日志）">
        <ElInput
          v-model="reconcileForm.reason"
          type="textarea"
          :rows="2"
          maxlength="200"
          placeholder="例如：已在支付宝商家后台核对流水，确认该笔退款未发起/已退回"
        />
      </ElFormItem>
    </ElForm>

    <template #footer>
      <ElButton :disabled="reconcileSubmitting" @click="reconcileDialogVisible = false">取消</ElButton>
      <ElButton type="primary" :loading="reconcileSubmitting" @click="handleSubmitReconcile">确认结单</ElButton>
    </template>
  </ElDialog>

  <ElDialog
    v-model="switchDialogVisible"
    :title="pendingSwitchValue ? '确认开启在线支付功能' : '确认关闭在线支付功能'"
    width="460px"
  >
    <p class="switchConfirmText">
      {{ pendingSwitchValue
        ? '开启后，前台积分抽屉与报告解锁页将立即显示支付宝充值入口并允许创建充值订单。'
        : '关闭后，前台将立即隐藏充值入口并拦截新充值下单；已生成的订单仍可正常查单、到账与退款。' }}
    </p>
    <ElForm label-position="top">
      <ElFormItem label="变更原因（必填，记入运营审计日志）">
        <ElInput v-model="switchReason" type="textarea" :rows="2" maxlength="200" />
      </ElFormItem>
    </ElForm>
    <template #footer>
      <ElButton :disabled="switchSubmitting" @click="switchDialogVisible = false">取消</ElButton>
      <ElButton
        :type="pendingSwitchValue ? 'primary' : 'danger'"
        :loading="switchSubmitting"
        @click="handleConfirmToggleSwitch"
      >
        {{ pendingSwitchValue ? '确认开启' : '确认关闭' }}
      </ElButton>
    </template>
  </ElDialog>
</template>

<style scoped>
.pageCard {
  background: #ffffff;
  border-radius: 12px;
  padding: 20px;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.switchCard {
  margin-bottom: 16px;
  padding: 16px 20px;
}
.switchRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.switchInfo {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.switchTitleLine {
  display: flex;
  align-items: center;
  gap: 8px;
}
.switchTitle {
  font-size: 15px;
  color: #0f172a;
}
.switchDesc {
  margin: 0;
  font-size: 12.5px;
  color: #64748b;
}
.switchWarn {
  margin: 2px 0 0;
  font-size: 12.5px;
  color: #b45309;
}
.switchControl {
  flex: none;
}
.minRechargeRow {
  padding-top: 12px;
  border-top: 1px dashed #e2e8f0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.minRechargeLabel {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.minRechargeTitle {
  font-size: 13.5px;
  font-weight: 600;
  color: #0f172a;
}
.minRechargeControls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.minRechargeYuan {
  font-size: 12.5px;
  color: #475569;
  font-variant-numeric: tabular-nums;
}
.switchConfirmText {
  margin: 0 0 14px;
  font-size: 13.5px;
  line-height: 1.6;
  color: #334155;
}
.toolbarRow {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 12px;
}
.toolbarFilters {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
.monoCell {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}
.subCell {
  font-size: 12px;
  color: #64748b;
  margin-top: 2px;
}
.refundRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 12px;
  margin-bottom: 4px;
}
.refundMainLine {
  display: flex;
  align-items: center;
  gap: 6px;
}
.refundActionBtns {
  display: flex;
  align-items: center;
  gap: 4px;
}
.actionGroup {
  display: flex;
  gap: 6px;
}
.pagerRow {
  display: flex;
  justify-content: flex-end;
}
.refundSummary {
  padding: 12px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  font-size: 13px;
  line-height: 1.7;
  margin-bottom: 14px;
}
.formHint {
  font-size: 12px;
  color: #64748b;
  margin-top: 4px;
}
</style>
