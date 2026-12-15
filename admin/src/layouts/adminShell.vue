<script setup lang="ts">
import { ElButton, ElMessage } from 'element-plus'
import { computed } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'
import { useAdminAuthStore } from '../stores/adminAuthStore'

const route = useRoute()
const router = useRouter()
const auth = useAdminAuthStore()

const navItems = [
  { name: 'userManagement', path: '/users', label: '用户管理', desc: '账号状态与基础统计' },
  { name: 'pointsManagement', path: '/points', label: '积分管理', desc: '余额调分、优惠与定价' },
  { name: 'paymentOrders', path: '/payments', label: '充值订单', desc: '支付宝查单、对账与退款' },
  { name: 'usageDashboard', path: '/usage', label: 'Token 看板', desc: '北京时间全站消耗' },
  { name: 'siteSettings', path: '/site-settings', label: '站点设置', desc: '网页项目名称配置' },
  { name: 'auditLogs', path: '/audit-logs', label: '操作审计', desc: '后台写操作留痕' },
]

const activeName = computed(() => String(route.name || ''))

async function handleLogout() {
  await auth.logout()
  ElMessage.success('已退出运营后台')
  await router.replace({ name: 'adminLogin' })
}
</script>

<template>
  <div class="shellRoot">
    <aside class="shellSidebar">
      <div class="sidebarBrand">
        <span class="brandMark">CP</span>
        <div>
          <div class="brandTitle">CodeProbe</div>
          <div class="brandSub">独立运营后台</div>
        </div>
      </div>
      <nav class="sidebarNav" aria-label="后台导航">
        <RouterLink
          v-for="item in navItems"
          :key="item.name"
          :to="item.path"
          class="navItem"
          :class="{ isActive: activeName === item.name }"
        >
          <span class="navLabel">{{ item.label }}</span>
          <span class="navDesc">{{ item.desc }}</span>
        </RouterLink>
      </nav>
    </aside>

    <div class="shellMain">
      <header class="shellTopbar">
        <div class="topbarTitle">{{ route.meta.title || '运营后台' }}</div>
        <div class="topbarRight">
          <span class="adminIdentity">
            管理员：<strong>{{ auth.currentAdmin?.displayName || auth.currentAdmin?.username }}</strong>
          </span>
          <ElButton size="small" plain @click="handleLogout">退出登录</ElButton>
        </div>
      </header>
      <main class="shellContent">
        <RouterView />
      </main>
    </div>
  </div>
</template>

<style scoped>
.shellRoot {
  min-height: 100vh;
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
}
.shellSidebar {
  background: #0f172a;
  color: #e2e8f0;
  padding: 20px 14px;
  display: flex;
  flex-direction: column;
  gap: 24px;
}
.sidebarBrand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 8px;
}
.brandMark {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: #2563eb;
  color: #ffffff;
  font-weight: 700;
  font-size: 13px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.brandTitle { font-size: 15px; font-weight: 600; color: #ffffff; }
.brandSub { font-size: 12px; color: #94a3b8; }

.sidebarNav { display: flex; flex-direction: column; gap: 6px; }
.navItem {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 11px 12px;
  border-radius: 10px;
  text-decoration: none;
  color: #cbd5e1;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.navItem:hover { background: rgba(255, 255, 255, 0.08); color: #ffffff; }
.navItem.isActive { background: #2563eb; color: #ffffff; }
.navLabel { font-size: 14px; font-weight: 600; }
.navDesc { font-size: 11.5px; opacity: 0.78; }

.shellMain { display: flex; flex-direction: column; min-width: 0; }
.shellTopbar {
  height: 58px;
  padding: 0 24px;
  background: #ffffff;
  border-bottom: 1px solid var(--adminBorder);
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.topbarTitle { font-size: 16px; font-weight: 600; color: var(--adminText); }
.topbarRight { display: flex; align-items: center; gap: 14px; font-size: 13px; color: var(--adminMuted); }
.adminIdentity strong { color: var(--adminText); }
.shellContent { flex: 1; padding: 22px 24px 48px; }

@media (max-width: 820px) {
  .shellRoot { grid-template-columns: 1fr; }
  .shellSidebar { padding: 14px; }
  .sidebarNav { flex-direction: row; overflow-x: auto; }
}
</style>
