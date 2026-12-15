<script setup lang="ts">
import {
  ElAlert, ElButton, ElDatePicker, ElDialog, ElDrawer, ElForm, ElFormItem, ElInput,
  ElInputNumber, ElMessage, ElOption, ElPagination, ElRadioButton, ElRadioGroup, ElSelect,
  ElSwitch, ElTabPane, ElTable, ElTableColumn, ElTabs, ElTag,
} from 'element-plus'
import { computed, onMounted, ref } from 'vue'
import {
  AdminApiError, adminPointsApi, createAdminIdempotencyKey,
  type AdminBucket, type AdminCampaignItem, type AdminCheckInSettingsView,
  type AdminPointAccountItem, type AdminPointSettingsView, type DiscountType, type PointLedgerItem,
} from '../api/adminApi'

const activeTab = ref<'accounts' | 'campaigns' | 'settings' | 'checkin'>('accounts')

// ---------- Tab 1: 积分账户与人工调分 ----------
const accounts = ref<AdminPointAccountItem[]>([])
const accountTotal = ref(0)
const accountPage = ref(1)
const accountKeyword = ref('')
const accountsLoading = ref(false)

const adjustDialogOpen = ref(false)
const adjustTarget = ref<AdminPointAccountItem | null>(null)
const adjustBucket = ref<AdminBucket>('bonus')
const adjustDelta = ref(10)
const adjustOrderId = ref('')
const adjustReason = ref('')
const adjustIdempotencyKey = ref('')
const isAdjusting = ref(false)

const ledgerDrawerOpen = ref(false)
const ledgerTarget = ref<AdminPointAccountItem | null>(null)
const ledgerItems = ref<PointLedgerItem[]>([])
const ledgerNextCursor = ref<string | null>(null)
const ledgerLoading = ref(false)

// ---------- Tab 2: 优惠活动管理 ----------
const campaigns = ref<AdminCampaignItem[]>([])
const campaignsLoading = ref(false)
const campaignDialogOpen = ref(false)
const editingCampaign = ref<AdminCampaignItem | null>(null)
const campaignName = ref('')
const campaignDesc = ref('')
const campaignType = ref<DiscountType>('percent')
const campaignValue = ref(50)
const campaignWindow = ref<[Date, Date] | null>(null)
const campaignEnabled = ref(true)
const campaignPerUser = ref<number | undefined>(undefined)
const campaignMaxTotal = ref<number | undefined>(undefined)
const campaignReason = ref('')
const isSavingCampaign = ref(false)

// ---------- Tab 3: 基准定价配置 ----------
const settings = ref<AdminPointSettingsView | null>(null)
const settingsLoading = ref(false)
const editRegisterBonus = ref(100)
const editReportBase = ref(10)
const settingsReason = ref('')
const isSavingSettings = ref(false)

// ---------- Tab 4: 每日签到配置 ----------
const checkInSettings = ref<AdminCheckInSettingsView | null>(null)
const checkInLoading = ref(false)
const editCheckInEnabled = ref(true)
const editCheckInBasePoints = ref(1)
const editCheckInDay7Points = ref(4)
const editCheckInBonusCap = ref(200)
const checkInReason = ref('')
const isSavingCheckIn = ref(false)

const checkInWeekTotalPreview = computed(() => {
  return Math.max(0, editCheckInBasePoints.value) * 6 + Math.max(0, editCheckInDay7Points.value)
})

const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
})

function formatTime(value: string | null) {
  return value ? dateFormat.format(new Date(value)).replace(/\//g, '-') : '-'
}

function formatDiscount(item: AdminCampaignItem): string {
  if (item.discountType === 'percent') return item.discountValue === 0 ? '0 积分限免' : `${item.discountValue}% 折扣`
  if (item.discountType === 'fixedOff') return `立减 ${item.discountValue} 积分`
  return `一口价 ${item.discountValue} 积分`
}

async function fetchAccounts() {
  accountsLoading.value = true
  try {
    const res = await adminPointsApi.listAccounts({ keyword: accountKeyword.value, page: accountPage.value, pageSize: 20 })
    accounts.value = res.items
    accountTotal.value = res.total
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '加载积分账户失败。')
  } finally {
    accountsLoading.value = false
  }
}

function openAdjustDialog(row: AdminPointAccountItem) {
  adjustTarget.value = row
  adjustBucket.value = 'bonus'
  adjustDelta.value = 10
  adjustOrderId.value = ''
  adjustReason.value = ''
  adjustIdempotencyKey.value = createAdminIdempotencyKey('adj')
  adjustDialogOpen.value = true
}

async function submitAdjustment() {
  if (!adjustTarget.value) return
  if (adjustDelta.value === 0) {
    ElMessage.warning('调分数值不能为 0。')
    return
  }
  if (adjustReason.value.trim().length < 2) {
    ElMessage.warning('请填写调分原因。')
    return
  }
  if (adjustBucket.value === 'purchased' && !adjustOrderId.value.trim()) {
    ElMessage.warning('调整购买积分必须填写关联充值订单号。')
    return
  }
  isAdjusting.value = true
  try {
    const result = await adminPointsApi.adjust(adjustTarget.value.userId, {
      bucket: adjustBucket.value,
      delta: adjustDelta.value,
      reason: adjustReason.value.trim(),
      idempotencyKey: adjustIdempotencyKey.value,
      relatedOrderId: adjustBucket.value === 'purchased' ? adjustOrderId.value.trim() : null,
    })
    ElMessage.success(`调分成功，当前总余额 ${result.totalBalance} 积分`)
    adjustDialogOpen.value = false
    await fetchAccounts()
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '人工调分失败。')
  } finally {
    isAdjusting.value = false
  }
}

async function openLedgerDrawer(row: AdminPointAccountItem) {
  ledgerTarget.value = row
  ledgerDrawerOpen.value = true
  ledgerItems.value = []
  ledgerNextCursor.value = null
  await loadMoreLedger(false)
}

async function loadMoreLedger(append: boolean) {
  if (!ledgerTarget.value) return
  ledgerLoading.value = true
  try {
    const res = await adminPointsApi.userLedger(ledgerTarget.value.userId, append ? ledgerNextCursor.value : null)
    ledgerItems.value = append ? [...ledgerItems.value, ...res.items] : res.items
    ledgerNextCursor.value = res.nextCursor
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '加载流水失败。')
  } finally {
    ledgerLoading.value = false
  }
}

async function fetchCampaigns() {
  campaignsLoading.value = true
  try {
    const res = await adminPointsApi.listCampaigns()
    campaigns.value = res.items
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '加载优惠活动失败。')
  } finally {
    campaignsLoading.value = false
  }
}

/** 按当前基准原价实时试算活动折后价，帮助运营直观核对优惠数值是否生效。 */
const currentBasePoints = computed(() => settings.value?.reportBasePoints ?? 10)
const campaignValueLabel = computed(() => {
  if (campaignType.value === 'percent') return '折扣比例（%）'
  if (campaignType.value === 'fixedOff') return '立减积分'
  return '活动一口价'
})
const campaignPreview = computed(() => {
  const base = currentBasePoints.value
  const val = Math.max(0, Number(campaignValue.value ?? 0))
  let paid = base
  if (campaignType.value === 'percent') {
    paid = val === 0 ? 0 : Math.ceil((base * Math.min(99, val)) / 100)
  } else if (campaignType.value === 'fixedOff') {
    paid = Math.max(0, base - val)
  } else {
    paid = Math.min(base, val)
  }
  const discount = Math.max(0, base - paid)
  return { base, paid, discount, effective: paid < base }
})

function handleCampaignTypeChange(nextType: DiscountType) {
  const base = currentBasePoints.value
  if (nextType === 'percent') {
    campaignValue.value = 50
  } else if (nextType === 'fixedOff') {
    campaignValue.value = Math.max(1, Math.floor(base / 2))
  } else {
    campaignValue.value = Math.max(0, Math.floor(base / 2))
  }
}

function openCreateCampaign() {
  editingCampaign.value = null
  campaignName.value = ''
  campaignDesc.value = ''
  campaignType.value = 'percent'
  campaignValue.value = 50
  const now = new Date()
  campaignWindow.value = [now, new Date(now.getTime() + 7 * 24 * 3600 * 1000)]
  campaignEnabled.value = true
  campaignPerUser.value = undefined
  campaignMaxTotal.value = undefined
  campaignReason.value = '新建优惠活动'
  campaignDialogOpen.value = true
}

function openEditCampaign(row: AdminCampaignItem) {
  editingCampaign.value = row
  campaignName.value = row.name
  campaignDesc.value = row.description
  campaignType.value = row.discountType
  campaignValue.value = row.discountValue
  campaignWindow.value = [new Date(row.startsAt), new Date(row.endsAt)]
  campaignEnabled.value = row.isEnabled
  campaignPerUser.value = row.maxUsesPerUser ?? undefined
  campaignMaxTotal.value = row.maxTotalUses ?? undefined
  campaignReason.value = ''
  campaignDialogOpen.value = true
}

async function submitCampaign() {
  if (!campaignName.value.trim() || !campaignWindow.value) {
    ElMessage.warning('请填写活动名称与起止时间。')
    return
  }
  if (campaignReason.value.trim().length < 2) {
    ElMessage.warning('请填写操作原因（记入审计日志）。')
    return
  }
  isSavingCampaign.value = true
  try {
    const [start, end] = campaignWindow.value
    if (!editingCampaign.value) {
      await adminPointsApi.createCampaign({
        name: campaignName.value.trim(),
        description: campaignDesc.value.trim(),
        discountType: campaignType.value,
        discountValue: campaignValue.value,
        startsAt: start.toISOString(),
        endsAt: end.toISOString(),
        isEnabled: campaignEnabled.value,
        maxUsesPerUser: campaignPerUser.value ?? null,
        maxTotalUses: campaignMaxTotal.value ?? null,
        reason: campaignReason.value.trim(),
      })
      ElMessage.success('优惠活动已创建')
    } else {
      await adminPointsApi.updateCampaign(editingCampaign.value.campaignId, {
        expectedVersion: editingCampaign.value.version,
        name: campaignName.value.trim(),
        description: campaignDesc.value.trim(),
        discountType: campaignType.value,
        discountValue: campaignValue.value,
        startsAt: start.toISOString(),
        endsAt: end.toISOString(),
        isEnabled: campaignEnabled.value,
        maxUsesPerUser: campaignPerUser.value ?? null,
        clearMaxUsesPerUser: campaignPerUser.value === undefined,
        maxTotalUses: campaignMaxTotal.value ?? null,
        clearMaxTotalUses: campaignMaxTotal.value === undefined,
        reason: campaignReason.value.trim(),
      })
      ElMessage.success('优惠活动已更新')
    }
    campaignDialogOpen.value = false
    await fetchCampaigns()
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '保存优惠活动失败。')
  } finally {
    isSavingCampaign.value = false
  }
}

async function fetchSettings() {
  settingsLoading.value = true
  try {
    const res = await adminPointsApi.getSettings()
    settings.value = res
    editRegisterBonus.value = res.registerBonusPoints
    editReportBase.value = res.reportBasePoints
    settingsReason.value = ''
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '读取基准定价失败。')
  } finally {
    settingsLoading.value = false
  }
}

async function submitSettings() {
  if (!settings.value) return
  if (settingsReason.value.trim().length < 2) {
    ElMessage.warning('请填写调整定价的原因（记入审计日志）。')
    return
  }
  isSavingSettings.value = true
  try {
    const updated = await adminPointsApi.updateSettings({
      expectedVersion: settings.value.version,
      registerBonusPoints: editRegisterBonus.value,
      reportBasePoints: editReportBase.value,
      reason: settingsReason.value.trim(),
    })
    settings.value = updated
    settingsReason.value = ''
    ElMessage.success(`配置已更新至 v${updated.version}`)
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '保存基准定价失败。')
  } finally {
    isSavingSettings.value = false
  }
}

async function fetchCheckInSettings() {
  checkInLoading.value = true
  try {
    const res = await adminPointsApi.getCheckInSettings()
    checkInSettings.value = res
    editCheckInEnabled.value = res.checkInEnabled
    editCheckInBasePoints.value = res.checkInBasePoints
    editCheckInDay7Points.value = res.checkInDay7Points
    editCheckInBonusCap.value = res.checkInBonusCap
    checkInReason.value = ''
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '读取每日签到配置失败。')
  } finally {
    checkInLoading.value = false
  }
}

async function submitCheckInSettings() {
  if (checkInReason.value.trim().length < 2) {
    ElMessage.warning('请填写修改签到配置的原因（记入审计日志）。')
    return
  }
  isSavingCheckIn.value = true
  try {
    const updated = await adminPointsApi.updateCheckInSettings({
      checkInEnabled: editCheckInEnabled.value,
      checkInBasePoints: editCheckInBasePoints.value,
      checkInDay7Points: editCheckInDay7Points.value,
      checkInBonusCap: editCheckInBonusCap.value,
      reason: checkInReason.value.trim(),
    })
    checkInSettings.value = updated
    checkInReason.value = ''
    ElMessage.success(updated.checkInEnabled ? '每日签到配置已保存并实时生效' : '每日签到已暂停并保存配置')
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '保存每日签到配置失败。')
  } finally {
    isSavingCheckIn.value = false
  }
}

function handleTabChange() {
  if (activeTab.value === 'accounts') void fetchAccounts()
  else if (activeTab.value === 'campaigns') void fetchCampaigns()
  else if (activeTab.value === 'settings') void fetchSettings()
  else void fetchCheckInSettings()
}

onMounted(() => { void fetchAccounts() })
</script>

<template>
  <div>
    <div class="adminPageHeader">
      <div>
        <h1 class="adminPageTitle">积分管理</h1>
        <p class="adminPageSub">独立管理用户双桶积分与人工调分、优惠活动及基准定价配置</p>
      </div>
    </div>

    <div class="adminCard">
      <ElTabs v-model="activeTab" @tab-change="handleTabChange">
        <!-- Tab 1: 积分账户与人工调分 -->
        <ElTabPane label="积分账户与调分" name="accounts">
          <div class="filterBar">
            <ElInput
              v-model="accountKeyword"
              placeholder="按用户名搜索"
              clearable
              style="width: 240px"
              @keyup.enter="() => { accountPage = 1; fetchAccounts() }"
            />
            <ElButton type="primary" @click="() => { accountPage = 1; fetchAccounts() }">查询</ElButton>
          </div>

          <ElTable :data="accounts" v-loading="accountsLoading" border stripe>
            <ElTableColumn prop="username" label="用户名" min-width="140" />
            <ElTableColumn prop="totalBalance" label="可用总积分" width="120" align="right" />
            <ElTableColumn prop="bonusBalance" label="赠送积分" width="110" align="right" />
            <ElTableColumn prop="purchasedBalance" label="购买积分" width="110" align="right" />
            <ElTableColumn label="最近变动" width="170">
              <template #default="{ row }">
                <span class="numTabular">{{ formatTime(row.updatedAt) }}</span>
              </template>
            </ElTableColumn>
            <ElTableColumn label="操作" width="180" fixed="right">
              <template #default="{ row }">
                <ElButton link type="primary" size="small" @click="openAdjustDialog(row)">人工调分</ElButton>
                <ElButton link type="info" size="small" @click="openLedgerDrawer(row)">查看流水</ElButton>
              </template>
            </ElTableColumn>
          </ElTable>

          <div class="pagerRow">
            <ElPagination
              v-model:current-page="accountPage"
              :page-size="20"
              :total="accountTotal"
              layout="total, prev, pager, next"
              @current-change="fetchAccounts"
            />
          </div>
        </ElTabPane>

        <!-- Tab 2: 优惠活动管理 -->
        <ElTabPane label="优惠活动管理" name="campaigns">
          <div class="filterBar">
            <ElButton type="primary" @click="openCreateCampaign">＋ 新建优惠活动</ElButton>
            <ElButton @click="fetchCampaigns">刷新</ElButton>
          </div>

          <ElTable :data="campaigns" v-loading="campaignsLoading" border stripe>
            <ElTableColumn prop="name" label="活动名称" min-width="150" />
            <ElTableColumn label="优惠力度" width="140">
              <template #default="{ row }">
                <ElTag type="success" effect="plain" size="small">{{ formatDiscount(row) }}</ElTag>
              </template>
            </ElTableColumn>
            <ElTableColumn label="生效时间窗" min-width="260">
              <template #default="{ row }">
                <span class="numTabular">{{ formatTime(row.startsAt) }} ~ {{ formatTime(row.endsAt) }}</span>
              </template>
            </ElTableColumn>
            <ElTableColumn label="名额（已用/总限）" width="140" align="right">
              <template #default="{ row }">
                <span class="numTabular">{{ row.usedCount }} / {{ row.maxTotalUses ?? '不限' }}</span>
              </template>
            </ElTableColumn>
            <ElTableColumn label="每人限次" width="90" align="right">
              <template #default="{ row }">{{ row.maxUsesPerUser ?? '不限' }}</template>
            </ElTableColumn>
            <ElTableColumn label="状态" width="90">
              <template #default="{ row }">
                <ElTag :type="row.isEnabled ? 'success' : 'info'" size="small">
                  {{ row.isEnabled ? '启用' : '停用' }}
                </ElTag>
              </template>
            </ElTableColumn>
            <ElTableColumn label="操作" width="90" fixed="right">
              <template #default="{ row }">
                <ElButton link type="primary" size="small" @click="openEditCampaign(row)">编辑</ElButton>
              </template>
            </ElTableColumn>
          </ElTable>
        </ElTabPane>

        <!-- Tab 3: 基准定价配置 -->
        <ElTabPane label="基准定价配置" name="settings">
          <div v-loading="settingsLoading" class="settingsBox">
            <ElAlert
              title="修改配置立即对新请求生效，且自动递增版本号使旧报价令牌失效；固定充值比例 ¥1 = 10 积分受数据库约束保护不可修改。"
              type="info"
              :closable="false"
              show-icon
              class="mb16"
            />
            <ElForm v-if="settings" label-width="160px" style="max-width: 520px">
              <ElFormItem label="当前配置版本">
                <ElTag size="small">v{{ settings.version }}</ElTag>
              </ElFormItem>
              <ElFormItem label="新用户首次注册赠分">
                <ElInputNumber v-model="editRegisterBonus" :min="0" :max="100000" />
              </ElFormItem>
              <ElFormItem label="单份报告基准原价">
                <ElInputNumber v-model="editReportBase" :min="0" :max="10000" />
              </ElFormItem>
              <ElFormItem label="固定充值比例">
                <span>¥1 = {{ settings.pointsPerYuan }} 积分（锁定）</span>
              </ElFormItem>
              <ElFormItem label="调整原因（必填）">
                <ElInput v-model="settingsReason" placeholder="例如：上线初期调低解锁门槛" maxlength="240" />
              </ElFormItem>
              <ElFormItem>
                <ElButton type="primary" :loading="isSavingSettings" @click="submitSettings">保存配置</ElButton>
              </ElFormItem>
            </ElForm>
          </div>
        </ElTabPane>

        <!-- Tab 4: 每日签到配置 -->
        <ElTabPane label="每日签到配置" name="checkin">
          <div v-loading="checkInLoading" class="settingsBox">
            <ElAlert
              title="修改签到开关、单日奖励或赠送积分封顶后立即全站生效；关闭开关后用户端不再展示可签到入口，已有连签记录与积分流水不受影响。"
              type="info"
              :closable="false"
              show-icon
              class="mb16"
            />
            <ElForm v-if="checkInSettings" label-width="180px" style="max-width: 560px">
              <ElFormItem label="每日签到总开关">
                <ElSwitch
                  v-model="editCheckInEnabled"
                  active-text="已开启"
                  inactive-text="已暂停"
                />
              </ElFormItem>
              <ElFormItem label="第 1～6 天每日奖励">
                <ElInputNumber v-model="editCheckInBasePoints" :min="0" :max="100" />
                <span class="fieldHint">积分 / 天</span>
              </ElFormItem>
              <ElFormItem label="第 7 天周末大奖">
                <ElInputNumber v-model="editCheckInDay7Points" :min="0" :max="500" />
                <span class="fieldHint">积分（7 天累计：{{ checkInWeekTotalPreview }} 积分）</span>
              </ElFormItem>
              <ElFormItem label="赠送积分封顶上限">
                <ElInputNumber v-model="editCheckInBonusCap" :min="0" :max="100000" :step="10" />
                <span class="fieldHint">0 表示不封顶；达到上限后仍可打卡保连签但不发分</span>
              </ElFormItem>
              <ElFormItem label="最近更新时间">
                <span class="numTabular">{{ formatTime(checkInSettings.updatedAt) }}</span>
              </ElFormItem>
              <ElFormItem label="调整原因（必填）">
                <ElInput
                  v-model="checkInReason"
                  placeholder="例如：上线初期开启每日签到，默认 7 天累计 10 积分"
                  maxlength="240"
                />
              </ElFormItem>
              <ElFormItem>
                <ElButton type="primary" :loading="isSavingCheckIn" @click="submitCheckInSettings">
                  保存签到配置
                </ElButton>
              </ElFormItem>
            </ElForm>
          </div>
        </ElTabPane>
      </ElTabs>
    </div>

    <!-- 人工调分弹窗 -->
    <ElDialog v-model="adjustDialogOpen" title="人工调整用户积分" width="460px">
      <p class="dialogDesc">
        用户：<strong>{{ adjustTarget?.username }}</strong>（当前赠送 {{ adjustTarget?.bonusBalance }} · 购买 {{ adjustTarget?.purchasedBalance }}）
      </p>
      <ElForm label-position="top">
        <ElFormItem label="调整积分类型">
          <ElRadioGroup v-model="adjustBucket">
            <ElRadioButton value="bonus">赠送积分</ElRadioButton>
            <ElRadioButton value="purchased">购买积分（需单号）</ElRadioButton>
          </ElRadioGroup>
        </ElFormItem>
        <ElFormItem label="变动数值（正数为发分，负数为扣分，不可产生负余额）">
          <ElInputNumber v-model="adjustDelta" :min="-100000" :max="100000" :step="10" style="width: 100%" />
        </ElFormItem>
        <ElFormItem v-if="adjustBucket === 'purchased'" label="关联充值订单号（必填）">
          <ElInput v-model="adjustOrderId" placeholder="请输入原支付充值订单号" />
        </ElFormItem>
        <ElFormItem label="调分原因（必填，写入不可变流水与审计日志）">
          <ElInput v-model="adjustReason" type="textarea" :rows="2" maxlength="240" placeholder="例如：测试体验补贴 / 客服补偿" />
        </ElFormItem>
      </ElForm>
      <template #footer>
        <ElButton @click="adjustDialogOpen = false">取消</ElButton>
        <ElButton type="primary" :loading="isAdjusting" @click="submitAdjustment">确认调分</ElButton>
      </template>
    </ElDialog>

    <!-- 用户积分流水抽屉 -->
    <ElDrawer v-model="ledgerDrawerOpen" :title="`积分流水 · ${ledgerTarget?.username || ''}`" size="460px">
      <ElTable :data="ledgerItems" v-loading="ledgerLoading" size="small" border>
        <ElTableColumn prop="bizType" label="类型" width="110" />
        <ElTableColumn label="变动" width="80" align="right">
          <template #default="{ row }">{{ row.totalDelta > 0 ? `+${row.totalDelta}` : row.totalDelta }}</template>
        </ElTableColumn>
        <ElTableColumn prop="totalBalanceAfter" label="余额" width="75" align="right" />
        <ElTableColumn prop="remark" label="备注" min-width="160" />
      </ElTable>
      <div v-if="ledgerNextCursor" class="pagerRow">
        <ElButton size="small" :loading="ledgerLoading" @click="loadMoreLedger(true)">加载更多</ElButton>
      </div>
    </ElDrawer>

    <!-- 新建/编辑优惠活动弹窗 -->
    <ElDialog v-model="campaignDialogOpen" :title="editingCampaign ? '编辑优惠活动' : '新建优惠活动'" width="540px">
      <ElForm label-width="120px">
        <ElFormItem label="活动名称">
          <ElInput v-model="campaignName" maxlength="80" placeholder="例如：新品上线 5 折体验" />
        </ElFormItem>
        <ElFormItem label="活动说明">
          <ElInput v-model="campaignDesc" maxlength="240" placeholder="展示在用户解锁报价卡的说明文案" />
        </ElFormItem>
        <ElFormItem label="优惠方式">
          <ElSelect v-model="campaignType" style="width: 100%" @change="handleCampaignTypeChange">
            <ElOption label="百分比折扣（0=限免，50=5折，向上取整）" value="percent" />
            <ElOption label="固定立减（从原价减去指定积分，最低 0）" value="fixedOff" />
            <ElOption label="活动一口价（直接按该积分收费，须低于原价）" value="fixedPrice" />
          </ElSelect>
        </ElFormItem>
        <ElFormItem :label="campaignValueLabel">
          <div style="width: 100%">
            <ElInputNumber v-model="campaignValue" :min="0" :max="campaignType === 'percent' ? 99 : 10000" />
            <div
              style="margin-top: 6px; font-size: 12px; line-height: 1.5;"
              :style="{ color: campaignPreview.effective ? '#16a34a' : '#d97706' }"
            >
              <template v-if="campaignPreview.effective">
                按当前原价 {{ campaignPreview.base }} 积分试算：用户实付 <strong>{{ campaignPreview.paid }}</strong> 积分（立减 {{ campaignPreview.discount }} 积分）
              </template>
              <template v-else>
                按当前原价 {{ campaignPreview.base }} 积分试算：实付未低于原价，该活动不会生效
              </template>
            </div>
          </div>
        </ElFormItem>
        <ElFormItem label="生效时间窗">
          <ElDatePicker
            v-model="campaignWindow"
            type="datetimerange"
            range-separator="至"
            start-placeholder="开始时间"
            end-placeholder="结束时间"
            style="width: 100%"
          />
        </ElFormItem>
        <ElFormItem label="每人限用次数">
          <ElInputNumber v-model="campaignPerUser" :min="1" :max="10000" placeholder="留空表示不限" />
        </ElFormItem>
        <ElFormItem label="全站总名额">
          <ElInputNumber v-model="campaignMaxTotal" :min="1" :max="1000000" placeholder="留空表示不限" />
        </ElFormItem>
        <ElFormItem label="启用状态">
          <ElSwitch v-model="campaignEnabled" />
        </ElFormItem>
        <ElFormItem label="操作原因（必填）">
          <ElInput v-model="campaignReason" maxlength="240" placeholder="记录本次创建或修改原因" />
        </ElFormItem>
      </ElForm>
      <template #footer>
        <ElButton @click="campaignDialogOpen = false">取消</ElButton>
        <ElButton type="primary" :loading="isSavingCampaign" @click="submitCampaign">保存活动</ElButton>
      </template>
    </ElDialog>
  </div>
</template>

<style scoped>
.filterBar { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; }
.mb16 { margin-bottom: 16px; }
.pagerRow { margin-top: 16px; display: flex; justify-content: flex-end; }
.dialogDesc { margin: 0 0 14px; font-size: 13.5px; color: #475569; }
.settingsBox { padding-top: 8px; }
.fieldHint { margin-left: 10px; font-size: 12.5px; color: #64748b; }
</style>
