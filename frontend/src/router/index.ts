import { createRouter, createWebHistory } from 'vue-router'
import AuthPage from '../pages/auth/authPage.vue'
import HomePage from '../pages/home/homePage.vue'
import M0Validation from '../pages/m0/m0Validation.vue'

export const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  // 沿用旧入口的精确匹配，只有 /m0 进入验证页。
  strict: true,
  sensitive: true,
  // 浏览器回退时恢复位置，切换页面回到顶部，首页深链接定位到对应内容。
  scrollBehavior(to, from, savedPosition) {
    if (savedPosition) return savedPosition
    if (to.name === 'home' && to.hash === '#features') {
      // 只对首页内的功能区导航启用平滑滚动；直接打开深链接仍立即定位。
      const isSamePage = from.name === 'home'
      // 保留原生锚点的焦点行为，但不让聚焦抢先滚动。
      if (isSamePage) document.getElementById('features')?.focus({ preventScroll: true })
      const smooth = isSamePage && window.matchMedia('(prefers-reduced-motion: no-preference)').matches
      return { el: to.hash, behavior: smooth ? 'smooth' : 'auto' }
    }
    if (to.name === 'home' && to.hash === '#mainContent') {
      return { el: to.hash }
    }
    if (to.path !== from.path) return { top: 0 }
  },
  routes: [
    { path: '/', name: 'home', component: HomePage },
    { path: '/login', name: 'auth', component: AuthPage },
    { path: '/projects', name: 'projects', component: () => import('../pages/projects/projectsPage.vue') },
    { path: '/projects/list', name: 'projectList', component: () => import('../pages/projects/projectListPage.vue') },
    { path: '/projects/new', name: 'projectNew', props: { openEditor: true }, component: () => import('../pages/projects/projectsPage.vue') },
    { path: '/projects/:projectId/edit', name: 'projectEdit', props: true, component: () => import('../pages/projects/projectEditPage.vue') },
    { path: '/projects/:projectId/diagnose', name: 'projectDiagnose', props: true, component: () => import('../pages/interview/interviewSessionPage.vue') },
    { path: '/sessions/:sessionId', name: 'sessionDetail', props: true, component: () => import('../pages/interview/interviewSessionPage.vue') },
    { path: '/sessions/:sessionId/report', name: 'sessionReport', props: true, component: () => import('../pages/interview/diagnosisReportPage.vue') },
    { path: '/payments/alipay/return', name: 'alipayReturn', component: () => import('../pages/payments/paymentReturnPage.vue') },
    { path: '/m0', name: 'm0', component: M0Validation },
    { path: '/:pathMatch(.*)*', component: AuthPage },
  ],
})
