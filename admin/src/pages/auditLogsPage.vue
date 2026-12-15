<script setup lang="ts">
import {
  ElAlert, ElButton, ElOption, ElPagination, ElSelect, ElTable, ElTableColumn, ElTag,
} from 'element-plus'
import { onMounted, ref } from 'vue'
import { AdminApiError, adminMonitorApi, type AdminAuditLogItem } from '../api/adminApi'

const items = ref<AdminAuditLogItem[]>([])
const total = ref(0)
const page = ref(1)
const actionFilter = ref('')
const isLoading = ref(false)
const loadError = ref('')

const actionLabels: Record<string, string> = {
  userStatusUpdate: '用户启停',
  pointAdminAdjust: '人工调分',
  pointSettingsUpdate: '定价配置修改',
  siteSettingsUpdate: '站点配置修改',
  campaignCreate: '新建优惠活动',
  campaignUpdate: '修改优惠活动',
}

const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})

function formatTime(value: string) {
  return dateFormat.format(new Date(value)).replace(/\//g, '-')
}

function formatJson(value: Record<string, unknown> | null) {
  return value ? JSON.stringify(value) : '-'
}

async function fetchLogs() {
  isLoading.value = true
  loadError.value = ''
  try {
    const res = await adminMonitorApi.auditLogs({
      action: actionFilter.value || undefined,
      page: page.value,
      pageSize: 20,
    })
    items.value = res.items
    total.value = res.total
  } catch (error) {
    loadError.value = error instanceof AdminApiError ? error.message : '加载审计日志失败。'
  } finally {
    isLoading.value = false
  }
}

onMounted(() => { void fetchLogs() })
</script>

<template>
  <div>
    <div class="adminPageHeader">
      <div>
        <h1 class="adminPageTitle">操作审计日志</h1>
        <p class="adminPageSub">记录所有后台写操作（用户启停、人工调分、配置变更与优惠活动修改），不可篡改</p>
      </div>
    </div>

    <div class="adminCard">
      <div class="filterBar">
        <ElSelect
          v-model="actionFilter"
          placeholder="筛选操作类型"
          clearable
          style="width: 200px"
          @change="() => { page = 1; fetchLogs() }"
        >
          <ElOption label="用户启停" value="userStatusUpdate" />
          <ElOption label="人工调分" value="pointAdminAdjust" />
          <ElOption label="定价配置修改" value="pointSettingsUpdate" />
          <ElOption label="站点配置修改" value="siteSettingsUpdate" />
          <ElOption label="新建优惠活动" value="campaignCreate" />
          <ElOption label="修改优惠活动" value="campaignUpdate" />
        </ElSelect>
        <ElButton type="primary" @click="fetchLogs">刷新</ElButton>
      </div>

      <ElAlert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon class="mb16" />

      <ElTable :data="items" v-loading="isLoading" border stripe size="small">
        <ElTableColumn label="时间" width="170">
          <template #default="{ row }">
            <span class="numTabular">{{ formatTime(row.createdAt) }}</span>
          </template>
        </ElTableColumn>
        <ElTableColumn prop="adminUsername" label="管理员" width="120" />
        <ElTableColumn label="动作" width="120">
          <template #default="{ row }">
            <ElTag size="small" effect="plain">{{ actionLabels[row.action] || row.action }}</ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn prop="reason" label="操作原因" min-width="160" />
        <ElTableColumn label="变更前" min-width="180">
          <template #default="{ row }">
            <code class="jsonCell">{{ formatJson(row.beforeValue) }}</code>
          </template>
        </ElTableColumn>
        <ElTableColumn label="变更后" min-width="180">
          <template #default="{ row }">
            <code class="jsonCell">{{ formatJson(row.afterValue) }}</code>
          </template>
        </ElTableColumn>
      </ElTable>

      <div class="pagerRow">
        <ElPagination
          v-model:current-page="page"
          :page-size="20"
          :total="total"
          layout="total, prev, pager, next"
          @current-change="fetchLogs"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.filterBar { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; }
.mb16 { margin-bottom: 16px; }
.pagerRow { margin-top: 16px; display: flex; justify-content: flex-end; }
.jsonCell { font-size: 11.5px; color: #475569; word-break: break-all; }
</style>
