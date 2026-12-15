<script setup lang="ts">
import {
  ElAlert, ElButton, ElDatePicker, ElTable, ElTableColumn,
} from 'element-plus'
import { onMounted, ref } from 'vue'
import { AdminApiError, adminMonitorApi, type AdminUsageSummary } from '../api/adminApi'

const dateRange = ref<[string, string] | null>(null)
const summary = ref<AdminUsageSummary | null>(null)
const isLoading = ref(false)
const loadError = ref('')

async function fetchUsage() {
  isLoading.value = true
  loadError.value = ''
  try {
    summary.value = await adminMonitorApi.usage({
      startDate: dateRange.value?.[0],
      endDate: dateRange.value?.[1],
    })
  } catch (error) {
    loadError.value = error instanceof AdminApiError ? error.message : '加载 Token 用量失败。'
  } finally {
    isLoading.value = false
  }
}

onMounted(() => { void fetchUsage() })
</script>

<template>
  <div>
    <div class="adminPageHeader">
      <div>
        <h1 class="adminPageTitle">全站 Token 用量看板</h1>
        <p class="adminPageSub">按北京时间（Asia/Shanghai）切日统计全站调用次数、输入/输出 Token 与未知用量次数</p>
      </div>
      <div class="toolbar">
        <ElDatePicker
          v-model="dateRange"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
        />
        <ElButton type="primary" :loading="isLoading" @click="fetchUsage">查询</ElButton>
      </div>
    </div>

    <ElAlert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon class="mb16" />

    <div v-if="summary" class="kpiGrid">
      <div class="adminCard kpiCard">
        <span class="kpiLabel">统计区间（北京时间）</span>
        <strong class="kpiVal small numTabular">{{ summary.startDate }} ~ {{ summary.endDate }}</strong>
      </div>
      <div class="adminCard kpiCard">
        <span class="kpiLabel">总模型调用次数</span>
        <strong class="kpiVal numTabular">{{ summary.totalCalls }}</strong>
      </div>
      <div class="adminCard kpiCard">
        <span class="kpiLabel">累计总 Token（输入 / 输出）</span>
        <strong class="kpiVal numTabular">{{ summary.totalTokens.toLocaleString() }}</strong>
        <span class="kpiSub numTabular">{{ summary.promptTokens.toLocaleString() }} / {{ summary.completionTokens.toLocaleString() }}</span>
      </div>
      <div class="adminCard kpiCard">
        <span class="kpiLabel">未知用量调用次数</span>
        <strong class="kpiVal numTabular">{{ summary.unknownCalls }}</strong>
      </div>
    </div>

    <div v-if="summary" class="tablesGrid">
      <div class="adminCard">
        <h3 class="cardTitle">按北京时间自然日分布</h3>
        <ElTable :data="summary.byDay" size="small" border stripe>
          <ElTableColumn prop="key" label="日期" width="120" />
          <ElTableColumn prop="calls" label="调用" width="80" align="right" />
          <ElTableColumn prop="totalTokens" label="总 Token" align="right" />
          <ElTableColumn prop="unknownCalls" label="未知" width="70" align="right" />
        </ElTable>
      </div>

      <div class="adminCard">
        <h3 class="cardTitle">按模型分布</h3>
        <ElTable :data="summary.byModel" size="small" border stripe>
          <ElTableColumn prop="key" label="模型" min-width="160" />
          <ElTableColumn prop="calls" label="调用" width="80" align="right" />
          <ElTableColumn prop="totalTokens" label="总 Token" align="right" />
          <ElTableColumn prop="unknownCalls" label="未知" width="70" align="right" />
        </ElTable>
      </div>

      <div class="adminCard">
        <h3 class="cardTitle">按业务环节分布</h3>
        <ElTable :data="summary.byNode" size="small" border stripe>
          <ElTableColumn prop="key" label="节点 / 环节" min-width="150" />
          <ElTableColumn prop="calls" label="调用" width="80" align="right" />
          <ElTableColumn prop="totalTokens" label="总 Token" align="right" />
          <ElTableColumn prop="unknownCalls" label="未知" width="70" align="right" />
        </ElTable>
      </div>
    </div>
  </div>
</template>

<style scoped>
.toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.mb16 { margin-bottom: 16px; }
.kpiGrid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 14px;
  margin-bottom: 18px;
}
.kpiCard { display: flex; flex-direction: column; gap: 6px; }
.kpiLabel { font-size: 12.5px; color: var(--adminMuted); }
.kpiVal { font-size: 26px; font-weight: 700; color: var(--adminText); }
.kpiVal.small { font-size: 16px; margin-top: 6px; }
.kpiSub { font-size: 12px; color: var(--adminMuted); }
.tablesGrid { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 16px; }
.cardTitle { margin: 0 0 12px; font-size: 15px; font-weight: 600; color: var(--adminText); }
</style>
