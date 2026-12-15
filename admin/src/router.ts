import { createRouter, createWebHistory } from 'vue-router'
import { useAdminAuthStore } from './stores/adminAuthStore'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/login',
      name: 'adminLogin',
      component: () => import('./pages/adminLoginPage.vue'),
      meta: { public: true },
    },
    {
      path: '/',
      component: () => import('./layouts/adminShell.vue'),
      redirect: '/users',
      children: [
        {
          path: 'users',
          name: 'userManagement',
          component: () => import('./pages/userManagementPage.vue'),
          meta: { title: '用户管理' },
        },
        {
          path: 'points',
          name: 'pointsManagement',
          component: () => import('./pages/pointsManagementPage.vue'),
          meta: { title: '积分管理' },
        },
        {
          path: 'payments',
          name: 'paymentOrders',
          component: () => import('./pages/paymentOrdersPage.vue'),
          meta: { title: '充值订单与退款' },
        },
        {
          path: 'usage',
          name: 'usageDashboard',
          component: () => import('./pages/usageDashboardPage.vue'),
          meta: { title: 'Token 用量看板' },
        },
        {
          path: 'audit-logs',
          name: 'auditLogs',
          component: () => import('./pages/auditLogsPage.vue'),
          meta: { title: '操作审计日志' },
        },
        {
          path: 'site-settings',
          name: 'siteSettings',
          component: () => import('./pages/siteSettingsPage.vue'),
          meta: { title: '站点设置' },
        },
      ],
    },
    { path: '/:pathMatch(.*)*', redirect: '/users' },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAdminAuthStore()
  if (!auth.initialized) {
    await auth.loadCurrentAdmin()
  }
  if (to.meta.public) {
    return auth.currentAdmin ? { name: 'userManagement' } : true
  }
  if (!auth.currentAdmin) {
    return { name: 'adminLogin' }
  }
  return true
})
