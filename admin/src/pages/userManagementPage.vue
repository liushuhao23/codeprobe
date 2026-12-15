<script setup lang="ts">
import {
  ElAlert, ElButton, ElDescriptions, ElDescriptionsItem, ElDialog, ElDrawer, ElForm,
  ElFormItem, ElInput, ElMessage, ElOption, ElPagination, ElSelect, ElTable, ElTableColumn, ElTag,
} from 'element-plus'
import { onMounted, ref } from 'vue'
import {
  AdminApiError, adminUsersApi, type AdminUserDetail, type AdminUserSummary,
} from '../api/adminApi'

const items = ref<AdminUserSummary[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const keyword = ref('')
const statusFilter = ref<'all' | 'active' | 'disabled'>('all')
const isLoading = ref(false)
const loadError = ref('')

const detailDrawerOpen = ref(false)
const detailLoading = ref(false)
const activeDetail = ref<AdminUserDetail | null>(null)

const statusDialogOpen = ref(false)
const statusTarget = ref<AdminUserSummary | null>(null)
const targetNextActive = ref(true)
const statusReason = ref('')
const isUpdatingStatus = ref(false)

const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
})

function formatTime(value: string) {
  return dateFormat.format(new Date(value)).replace(/\//g, '-')
}

async function fetchUsers() {
  isLoading.value = true
  loadError.value = ''
  try {
    const isActive = statusFilter.value === 'all' ? null : statusFilter.value === 'active'
    const res = await adminUsersApi.list({
      keyword: keyword.value,
      isActive,
      page: page.value,
      pageSize: pageSize.value,
    })
    items.value = res.items
    total.value = res.total
  } catch (error) {
    loadError.value = error instanceof AdminApiError ? error.message : '加载用户列表失败。'
  } finally {
    isLoading.value = false
  }
}

function handleSearch() {
  page.value = 1
  void fetchUsers()
}

async function openDetail(row: AdminUserSummary) {
  detailDrawerOpen.value = true
  detailLoading.value = true
  activeDetail.value = null
  try {
    activeDetail.value = await adminUsersApi.detail(row.userId)
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '读取用户详情失败。')
  } finally {
    detailLoading.value = false
  }
}

function openStatusDialog(row: AdminUserSummary) {
  statusTarget.value = row
  targetNextActive.value = !row.isActive
  statusReason.value = ''
  statusDialogOpen.value = true
}

async function submitStatusUpdate() {
  if (!statusTarget.value) return
  const reason = statusReason.value.trim()
  if (reason.length < 2) {
    ElMessage.warning('请填写至少 2 个字的操作原因。')
    return
  }
  isUpdatingStatus.value = true
  try {
    await adminUsersApi.updateStatus(statusTarget.value.userId, targetNextActive.value, reason)
    ElMessage.success(targetNextActive.value ? '已启用该用户账号' : '已停用该用户账号并强制下线')
    statusDialogOpen.value = false
    await fetchUsers()
  } catch (error) {
    ElMessage.error(error instanceof AdminApiError ? error.message : '更新账号状态失败。')
  } finally {
    isUpdatingStatus.value = false
  }
}

onMounted(() => { void fetchUsers() })
</script>

<template>
  <div>
    <div class="adminPageHeader">
      <div>
        <h1 class="adminPageTitle">用户管理</h1>
        <p class="adminPageSub">管理普通用户账号状态与基础统计（不展示简历、项目、问答或报告原文）</p>
      </div>
    </div>

    <div class="adminCard">
      <div class="filterBar">
        <ElInput
          v-model="keyword"
          placeholder="搜索用户名"
          clearable
          style="width: 240px"
          @keyup.enter="handleSearch"
        />
        <ElSelect v-model="statusFilter" style="width: 140px" @change="handleSearch">
          <ElOption label="全部状态" value="all" />
          <ElOption label="已启用" value="active" />
          <ElOption label="已停用" value="disabled" />
        </ElSelect>
        <ElButton type="primary" @click="handleSearch">查询</ElButton>
      </div>

      <ElAlert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon class="mb16" />

      <ElTable :data="items" v-loading="isLoading" border stripe>
        <ElTableColumn prop="username" label="用户名" min-width="150" />
        <ElTableColumn label="账号状态" width="110">
          <template #default="{ row }">
            <ElTag :type="row.isActive ? 'success' : 'danger'" size="small">
              {{ row.isActive ? '正常启用' : '已停用' }}
            </ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn prop="projectCount" label="项目数" width="100" align="right" />
        <ElTableColumn prop="sessionCount" label="诊断场次" width="100" align="right" />
        <ElTableColumn label="注册时间" width="170">
          <template #default="{ row }">
            <span class="numTabular">{{ formatTime(row.createdAt) }}</span>
          </template>
        </ElTableColumn>
        <ElTableColumn label="操作" width="180" fixed="right">
          <template #default="{ row }">
            <ElButton link type="primary" size="small" @click="openDetail(row)">详情</ElButton>
            <ElButton
              link
              :type="row.isActive ? 'danger' : 'success'"
              size="small"
              @click="openStatusDialog(row)"
            >
              {{ row.isActive ? '停用账号' : '恢复启用' }}
            </ElButton>
          </template>
        </ElTableColumn>
      </ElTable>

      <div class="pagerRow">
        <ElPagination
          v-model:current-page="page"
          :page-size="pageSize"
          :total="total"
          layout="total, prev, pager, next"
          @current-change="fetchUsers"
        />
      </div>
    </div>

    <ElDrawer v-model="detailDrawerOpen" title="用户基础详情" size="420px">
      <div v-if="detailLoading">加载中…</div>
      <ElDescriptions v-else-if="activeDetail" :column="1" border>
        <ElDescriptionsItem label="用户 ID">{{ activeDetail.userId }}</ElDescriptionsItem>
        <ElDescriptionsItem label="用户名">{{ activeDetail.username }}</ElDescriptionsItem>
        <ElDescriptionsItem label="账号状态">
          <ElTag :type="activeDetail.isActive ? 'success' : 'danger'" size="small">
            {{ activeDetail.isActive ? '正常启用' : '已停用' }}
          </ElTag>
        </ElDescriptionsItem>
        <ElDescriptionsItem label="项目数量">{{ activeDetail.projectCount }}</ElDescriptionsItem>
        <ElDescriptionsItem label="诊断总场次">{{ activeDetail.sessionCount }}</ElDescriptionsItem>
        <ElDescriptionsItem label="已完成诊断">{{ activeDetail.completedSessionCount }}</ElDescriptionsItem>
        <ElDescriptionsItem label="已解锁报告">{{ activeDetail.unlockedReportCount }}</ElDescriptionsItem>
        <ElDescriptionsItem label="注册时间">{{ formatTime(activeDetail.createdAt) }}</ElDescriptionsItem>
      </ElDescriptions>
    </ElDrawer>

    <ElDialog
      v-model="statusDialogOpen"
      :title="targetNextActive ? '确认恢复启用账号' : '确认停用用户账号'"
      width="440px"
    >
      <p class="dialogDesc">
        目标用户：<strong>{{ statusTarget?.username }}</strong>。
        {{ targetNextActive ? '恢复后该用户可重新登录使用平台。' : '停用后将立即撤销其所有有效登录会话，用户无法继续访问。' }}
      </p>
      <ElForm label-position="top">
        <ElFormItem label="操作原因（必填，记入审计日志）">
          <ElInput v-model="statusReason" type="textarea" :rows="3" maxlength="240" placeholder="请输入启停原因" />
        </ElFormItem>
      </ElForm>
      <template #footer>
        <ElButton @click="statusDialogOpen = false">取消</ElButton>
        <ElButton
          :type="targetNextActive ? 'primary' : 'danger'"
          :loading="isUpdatingStatus"
          @click="submitStatusUpdate"
        >
          确认执行
        </ElButton>
      </template>
    </ElDialog>
  </div>
</template>

<style scoped>
.filterBar { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; }
.mb16 { margin-bottom: 16px; }
.pagerRow { margin-top: 16px; display: flex; justify-content: flex-end; }
.dialogDesc { margin: 0 0 14px; font-size: 13.5px; color: #475569; line-height: 1.6; }
</style>
