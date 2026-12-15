<script setup lang="ts">
import { ElDialog } from 'element-plus'
import { computed, ref, watch } from 'vue'
import {
  createRechargeIdempotencyKey,
  createRechargeOrder,
  fetchRechargePackages,
  PaymentApiError,
  type RechargePackageView,
  type RechargePackagesResponse,
} from '../api/paymentApi'

const props = withDefaults(defineProps<{
  modelValue: boolean
  returnPath?: string | null
  currentBalance?: number | null
}>(), {
  returnPath: null,
  currentBalance: null,
})

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
}>()

const config = ref<RechargePackagesResponse | null>(null)
const selectedCode = ref('')
const customPointsInput = ref('20')
const activeIdempotencyKey = ref('')
const isLoading = ref(false)
const isSubmitting = ref(false)
const errorMessage = ref('')

const dialogVisible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const isCustomMode = computed(() => selectedCode.value === 'custom')
const minCustomPoints = computed(() => config.value?.minCustomPoints ?? 10)
const maxCustomPoints = computed(() => config.value?.maxCustomPoints ?? 100000)
const pointsPerYuan = computed(() => config.value?.pointsPerYuan ?? 10)
const minCustomAmountYuan = computed(() => (minCustomPoints.value / pointsPerYuan.value).toFixed(2))

const selectedPackage = computed<RechargePackageView | null>(() => (
  config.value?.packages.find(item => item.packageCode === selectedCode.value) ?? null
))

/** 校验自定义积分：必须为 ≥ 服务端配置最低值的纯正整数，严禁小数。 */
const customValidation = computed<{ valid: boolean; points: number | null; amountYuan: string; error: string }>(() => {
  const raw = customPointsInput.value.trim()
  if (!raw) {
    return { valid: false, points: null, amountYuan: '0.00', error: `请输入要充值的积分数量（最小 ${minCustomPoints.value} 积分）。` }
  }
  if (!/^\d+$/.test(raw)) {
    return { valid: false, points: null, amountYuan: '0.00', error: '仅支持输入整数，不能包含小数点或符号。' }
  }
  const points = Number(raw)
  if (!Number.isSafeInteger(points) || points < minCustomPoints.value) {
    return {
      valid: false,
      points: null,
      amountYuan: '0.00',
      error: `单笔最少充值 ${minCustomPoints.value} 积分（¥${minCustomAmountYuan.value}）。`,
    }
  }
  if (points > maxCustomPoints.value) {
    return { valid: false, points: null, amountYuan: '0.00', error: `单笔最多充值 ${maxCustomPoints.value} 积分。` }
  }
  return { valid: true, points, amountYuan: (points / pointsPerYuan.value).toFixed(2), error: '' }
})

const canSubmit = computed(() => {
  if (!config.value?.enabled || isSubmitting.value || isLoading.value) return false
  if (isCustomMode.value) return customValidation.value.valid
  return selectedPackage.value !== null
})

const submitButtonText = computed(() => {
  if (isSubmitting.value) return '正在跳转支付宝收银台…'
  if (isCustomMode.value) {
    if (!customValidation.value.valid || customValidation.value.points === null) {
      return '请输入合法的整数积分'
    }
    return `支付宝支付 ¥${customValidation.value.amountYuan}（得 ${customValidation.value.points} 积分）`
  }
  if (!selectedPackage.value) return '请选择充值档位'
  return `支付宝支付 ¥${selectedPackage.value.amountYuan}（得 ${selectedPackage.value.points} 积分）`
})

/** 加载服务端锁定的充值档位并初始化默认选中项与幂等键。 */
async function loadPackages() {
  isLoading.value = true
  errorMessage.value = ''
  try {
    const data = await fetchRechargePackages()
    config.value = data
    const defaultPkg = data.packages.find(item => item.recommended) ?? data.packages[0]
    if (defaultPkg) {
      selectedCode.value = defaultPkg.packageCode
      activeIdempotencyKey.value = createRechargeIdempotencyKey(defaultPkg.packageCode)
    }
  } catch (error) {
    errorMessage.value = error instanceof PaymentApiError ? error.message : '暂时无法加载充值档位，请稍后重试。'
  } finally {
    isLoading.value = false
  }
}

/** 切换档位或切至自定义时刷新幂等键，避免同键跨档位冲突；同一选择失败重试则复用原键防重复建单。 */
function handleSelectPackage(packageCode: string) {
  if (isSubmitting.value || packageCode === selectedCode.value) return
  selectedCode.value = packageCode
  activeIdempotencyKey.value = createRechargeIdempotencyKey(packageCode)
  errorMessage.value = ''
}

/** 输入自定义积分时只允许纯数字并刷新幂等键，彻底阻止小数输入。 */
function handleCustomInput(event: Event) {
  const inputEl = event.target as HTMLInputElement
  const digitsOnly = inputEl.value.replace(/\D/g, '')
  customPointsInput.value = digitsOnly
  if (inputEl.value !== digitsOnly) {
    inputEl.value = digitsOnly
  }
  if (selectedCode.value !== 'custom') {
    selectedCode.value = 'custom'
  }
  activeIdempotencyKey.value = createRechargeIdempotencyKey('custom')
  errorMessage.value = ''
}

/** 仅允许站内相对路径作为支付完成后的返回目标。 */
function resolveSafeReturnPath(): string | null {
  if (!props.returnPath) return null
  const trimmed = props.returnPath.trim()
  if (!trimmed.startsWith('/') || trimmed.startsWith('//')) return null
  return trimmed
}

/** 提交充值订单并在 DOM 中自动提交支付宝收银台表单（严禁直接赋值 window.location.href）。 */
async function handleSubmitRecharge() {
  if (!canSubmit.value || !config.value?.enabled) return
  const targetCode = selectedCode.value
  const customPoints = isCustomMode.value ? customValidation.value.points : null
  if (isCustomMode.value && customPoints === null) return

  if (!activeIdempotencyKey.value) {
    activeIdempotencyKey.value = createRechargeIdempotencyKey(targetCode)
  }

  isSubmitting.value = true
  errorMessage.value = ''
  try {
    const response = await createRechargeOrder({
      packageCode: targetCode,
      customPoints,
      idempotencyKey: activeIdempotencyKey.value,
      returnPath: resolveSafeReturnPath(),
    })
    if (!response.paymentHtml) {
      throw new Error('未收到支付宝支付表单，请稍后重试。')
    }
    const container = document.createElement('div')
    container.style.position = 'fixed'
    container.style.inset = '0'
    container.style.zIndex = '9999'
    container.style.background = '#ffffff'
    container.style.display = 'flex'
    container.style.alignItems = 'center'
    container.style.justifyContent = 'center'
    container.innerHTML = response.paymentHtml
    document.body.appendChild(container)

    const alipayForm = container.querySelector('form')
    if (!alipayForm) {
      container.remove()
      throw new Error('支付表单解析失败，请刷新后重试。')
    }
    alipayForm.submit()
  } catch (error) {
    isSubmitting.value = false
    if (error instanceof PaymentApiError) {
      if (error.code === 'ORDER_ALREADY_PAID' || error.code === 'ORDER_CLOSED' || error.code === 'IDEMPOTENCY_KEY_CONFLICT') {
        activeIdempotencyKey.value = createRechargeIdempotencyKey(targetCode)
      }
      errorMessage.value = error.message
    } else {
      errorMessage.value = error instanceof Error ? error.message : '发起支付失败，请稍后重试。'
    }
  }
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      void loadPackages()
    } else {
      errorMessage.value = ''
      isSubmitting.value = false
    }
  },
)
</script>

<template>
  <ElDialog
    v-model="dialogVisible"
    title="充值积分"
    width="480px"
    align-center
    append-to-body
    :close-on-click-modal="!isSubmitting"
    :close-on-press-escape="!isSubmitting"
  >
    <div class="rechargeBody">
      <div class="rechargeMeta">
        <span>充值比例：<strong>1 元 = {{ pointsPerYuan }} 积分</strong>（计入购买积分，永久有效）</span>
        <span v-if="currentBalance !== null" class="rechargeBalance">当前可用 {{ currentBalance }} 积分</span>
      </div>

      <div v-if="config?.env === 'sandbox'" class="sandboxBadge">
        当前为支付宝沙箱测试环境，请使用沙箱买家账号完成付款体验。
      </div>

      <div v-if="errorMessage" class="rechargeError" role="alert">{{ errorMessage }}</div>

      <div v-if="isLoading" class="rechargeLoading">正在加载充值档位…</div>

      <div v-else-if="config && !config.enabled" class="rechargeDisabled">
        在线充值暂未开放，请稍后再试。
      </div>

      <template v-else-if="config">
        <div class="packageGrid" role="radiogroup" aria-label="选择充值档位">
          <button
            v-for="pkg in config.packages"
            :key="pkg.packageCode"
            type="button"
            class="packageCard"
            :class="{ isSelected: pkg.packageCode === selectedCode }"
            :disabled="isSubmitting"
            @click="handleSelectPackage(pkg.packageCode)"
          >
            <span v-if="pkg.recommended" class="pkgTag">推荐</span>
            <strong class="pkgPoints">{{ pkg.points }} <small>积分</small></strong>
            <span class="pkgPrice">¥{{ pkg.amountYuan }}</span>
            <span class="pkgLabel">{{ pkg.label }}</span>
          </button>
        </div>

        <div
          class="customCard"
          :class="{ isSelected: isCustomMode }"
          @click="handleSelectPackage('custom')"
        >
          <div class="customHead">
            <span class="customTitle">自定义充值</span>
            <span v-if="isCustomMode && customValidation.valid" class="customYuan">
              实付 ¥{{ customValidation.amountYuan }}
            </span>
          </div>
          <div class="customInputRow">
            <input
              :value="customPointsInput"
              type="text"
              inputmode="numeric"
              class="customInput"
              :placeholder="`输入整数积分（最少 ${minCustomPoints} 积分）`"
              :disabled="isSubmitting"
              aria-label="自定义充值积分数量"
              @focus="handleSelectPackage('custom')"
              @input="handleCustomInput"
            />
            <span class="customUnit">积分</span>
          </div>
          <p v-if="isCustomMode && customValidation.error" class="customError" role="alert">
            {{ customValidation.error }}
          </p>
          <p v-else class="customHint">
            最少 {{ minCustomPoints }} 积分（¥{{ minCustomAmountYuan }}），仅支持整数积分，不含小数
          </p>
        </div>
      </template>

      <div class="rechargeFoot">
        <p class="rechargeNote">
          将跳转至支付宝网页收银台付款；付款后自动返回本页并由服务端实时核验到账，重复点击不会重复建单。
        </p>
        <button
          type="button"
          class="rechargeSubmitBtn"
          :disabled="!canSubmit"
          @click="handleSubmitRecharge"
        >
          {{ submitButtonText }}
        </button>
      </div>
    </div>
  </ElDialog>
</template>

<style scoped>
.rechargeBody {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.rechargeMeta {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 6px;
  font-size: 13px;
  color: #475569;
}
.rechargeMeta strong { color: #0f172a; }
.rechargeBalance { color: #2563eb; font-weight: 500; }
.sandboxBadge {
  padding: 9px 12px;
  border-radius: 10px;
  background: #eff6ff;
  border: 1px solid rgba(37, 99, 235, 0.2);
  color: #1d4ed8;
  font-size: 12.5px;
  line-height: 1.5;
}
.rechargeError {
  padding: 10px 12px;
  border-radius: 10px;
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #b91c1c;
  font-size: 13px;
}
.rechargeLoading,
.rechargeDisabled {
  padding: 24px 12px;
  text-align: center;
  color: #64748b;
  font-size: 13.5px;
}
.packageGrid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.packageCard {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  padding: 14px 16px;
  border: 1.5px solid rgba(15, 23, 42, 0.12);
  border-radius: 12px;
  background: #ffffff;
  cursor: pointer;
  text-align: left;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background-color 0.15s ease;
}
.packageCard:hover:not(:disabled) {
  border-color: #93c5fd;
  background: #f8fafc;
}
.packageCard.isSelected {
  border-color: #2563eb;
  background: #eff6ff;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}
.pkgTag {
  position: absolute;
  top: 10px;
  right: 10px;
  padding: 2px 7px;
  border-radius: 999px;
  background: #2563eb;
  color: #ffffff;
  font-size: 11px;
  font-weight: 600;
}
.pkgPoints {
  font-size: 22px;
  font-weight: 700;
  color: #0f172a;
  line-height: 1.2;
}
.pkgPoints small {
  font-size: 13px;
  font-weight: 500;
  color: #475569;
}
.pkgPrice {
  font-size: 15px;
  font-weight: 600;
  color: #1677ff;
}
.pkgLabel {
  font-size: 12px;
  color: #64748b;
}
.customCard {
  padding: 13px 15px;
  border: 1.5px solid rgba(15, 23, 42, 0.12);
  border-radius: 12px;
  background: #ffffff;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background-color 0.15s ease;
}
.customCard.isSelected {
  border-color: #2563eb;
  background: #f8fbff;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}
.customHead {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.customTitle {
  font-size: 13.5px;
  font-weight: 600;
  color: #0f172a;
}
.customYuan {
  font-size: 14px;
  font-weight: 600;
  color: #1677ff;
}
.customInputRow {
  display: flex;
  align-items: center;
  gap: 8px;
}
.customInput {
  flex: 1;
  min-width: 0;
  padding: 8px 11px;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  font-size: 15px;
  font-weight: 600;
  color: #0f172a;
  background: #ffffff;
  outline: none;
}
.customInput:focus {
  border-color: #2563eb;
}
.customUnit {
  font-size: 13.5px;
  font-weight: 500;
  color: #475569;
}
.customHint {
  margin: 0;
  font-size: 12px;
  color: #64748b;
}
.customError {
  margin: 0;
  font-size: 12px;
  color: #dc2626;
}
.rechargeFoot {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 4px;
}
.rechargeNote {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: #64748b;
}
.rechargeSubmitBtn {
  width: 100%;
  padding: 12px 16px;
  border: none;
  border-radius: 10px;
  background: #1677ff;
  color: #ffffff;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.16s ease;
}
.rechargeSubmitBtn:hover:not(:disabled) {
  background: #0958d9;
}
.rechargeSubmitBtn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}
</style>
