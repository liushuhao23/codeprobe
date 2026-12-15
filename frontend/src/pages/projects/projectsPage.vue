<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { computed, nextTick, onMounted, shallowRef, useTemplateRef, watch } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import SiteBrand from '../../components/siteBrand.vue'
import SiteFooter from '../../components/siteFooter.vue'
import { useAuthStore } from '../../store/authStore'
import ProjectAccountMenu from './projectAccountMenu.vue'
import ProjectEditor from './projectEditor.vue'
import ProjectIntro from './projectIntro.vue'

const props = defineProps<{ openEditor?: boolean }>()
const router = useRouter()
const authStore = useAuthStore()
const { user, isLoading, loadError, isSigningOut, logoutError } = storeToRefs(authStore)
const startMode = shallowRef<'manual' | 'resume' | null>(null)
const isRestoringUser = shallowRef(true)
const canRecognize = computed(() => Boolean(user.value && !isLoading.value && !loadError.value))
const showEditor = computed(() => props.openEditor || startMode.value !== null)
const projectMain = useTemplateRef<HTMLElement>('projectMain')
const privacyNotice = '未保存的填写内容仅保留在当前页面，刷新或离开后不保留。'

/** 根据介绍页入口打开手填表单或简历上传。 */
function handleStart(mode: 'manual' | 'resume') {
  if (mode === 'resume' && !canRecognize.value) return
  startMode.value = mode
}

/** 编辑器允许离开后，按入口返回列表或介绍页。 */
async function handleBack() {
  if (props.openEditor) {
    await router.push({ name: 'projectList' })
    return
  }
  startMode.value = null
  await nextTick()
  projectMain.value?.focus()
}

/** 批量保存成功后进入列表，附带本次保存数量。 */
async function handleSaved(count: number) {
  await router.push({ name: 'projectList', state: { projectNotice: `已保存 ${count} 个项目。` } })
}

/** 账号菜单触发退出，仅在服务端撤销会话成功后返回登录页。 */
async function handleSignOut() {
  if (await authStore.signOut()) await router.replace({ name: 'auth' })
}

// 两个路由复用同一页面，切换入口时不保留介绍页的填写状态。
watch(() => props.openEditor, () => { startMode.value = null })

onMounted(async () => {
  await authStore.restoreUser()
  isRestoringUser.value = false
})
</script>

<template>
  <div class="sitePage productTheme projectsWorkspace">
    <a class="projectSkip" href="#projectMain">跳至主要内容</a>
    <header class="projectHeader">
      <div class="projectWidth headerContent">
        <SiteBrand />
        <div class="projectHeaderActions">
          <RouterLink v-if="user && !isLoading && !loadError && !showEditor" class="projectListLink" :to="{ name: 'projectList' }">简历与项目</RouterLink>
          <ProjectAccountMenu
            :user="user"
            :is-loading="isLoading"
            :load-error="loadError"
            :is-signing-out="isSigningOut"
            :logout-error="logoutError"
            @retry="authStore.restoreUser"
            @sign-out="handleSignOut"
          />
        </div>
      </div>
    </header>
    <main id="projectMain" ref="projectMain" class="projectWidth projectMain" :class="{ initialView: !showEditor }" tabindex="-1">
      <p v-if="showEditor && isRestoringUser" role="status">正在确认登录状态…</p>
      <ProjectEditor
        v-else-if="showEditor"
        :key="`${props.openEditor ? 'new' : 'intro'}:${user?.userId ?? 'guest'}`"
        :can-recognize="canRecognize"
        :start-with-resume="Boolean(props.openEditor || startMode === 'resume')"
        @back="handleBack"
        @saved="handleSaved"
      />
      <ProjectIntro v-else :is-loading="isLoading" :can-import-resume="canRecognize" :privacy-notice="privacyNotice" @start="handleStart" />

      <!-- <p class="projectPrivacy">{{ privacyNotice }}</p> -->
    </main>
    <SiteFooter />
  </div>
</template>

<style scoped>
.sitePage.projectsWorkspace {
  --projectShadow: 0 1px 2px #1d1d1f08, 0 20px 48px #1d1d1f12;
  max-width: none;
  padding: 0;
  background:
    radial-gradient(64% 54% at 50% -8%, #0071e31c, transparent 72%),
    radial-gradient(42% 46% at 96% 0%, #0071e30d, transparent 74%),
    #f5f5f7;
  background-size: 100% min(760px, 96vh), 100% min(760px, 96vh), auto;
  background-repeat: no-repeat;
}

.projectWidth { width: calc(100% - 48px); margin-inline: auto; }
.headerContent { min-height: 76px; display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.headerContent :deep(.brandDivider), .headerContent :deep(.brandSub) { display: none; }

.projectMain { padding: 32px 0; }
.projectHeaderActions { display: flex; align-items: center; gap: 12px; }
.projectListLink { color: var(--siteAccentHover); white-space: nowrap; text-decoration: none; font-size: 14px; }
.projectListLink:hover { text-decoration: underline; }
.projectPrivacy { margin: 16px 0 0; color: var(--siteMuted); font-size: 14px; }

.projectsWorkspace :deep(.el-button) { min-height: 44px; border-radius: 999px; }
.projectsWorkspace :deep(.el-button + .el-button) { margin-left: 0; }
.projectsWorkspace :deep(.el-button.projectPrimary) {
  --el-button-bg-color: var(--siteAccent);
  --el-button-border-color: var(--siteAccent);
  --el-button-hover-bg-color: var(--siteAccentHover);
  --el-button-hover-border-color: var(--siteAccentHover);
  --el-button-active-bg-color: var(--siteAccentHover);
  --el-button-active-border-color: var(--siteAccentHover);
}
.projectsWorkspace :deep(.el-button.projectPrimary:not(:disabled)) {
  border-color: transparent;
  background: linear-gradient(120deg, var(--siteAccent), #2196f3);
  box-shadow: 0 8px 20px #0071e326;
}
.projectsWorkspace :deep(.el-button.projectPrimary:hover:not(:disabled)) {
  background: linear-gradient(120deg, var(--siteAccentHover), #1e88e5);
}

.projectSkip:not(:focus) {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
}
.projectSkip:focus {
  position: absolute;
  z-index: 3;
  top: 12px;
  left: 12px;
  padding: 8px 16px;
  background: white;
  color: var(--siteAccent);
}

@media (min-width: 1024px) {
  .initialView { flex: 1; display: flex; flex-direction: column; }
  .initialView > .projectPrivacy { display: none; }
}

@media (max-width: 640px) {
  .projectWidth { width: calc(100% - 32px); }
  .headerContent { min-height: 68px; }
  .projectMain { padding-block: 24px 28px; }
}
</style>
