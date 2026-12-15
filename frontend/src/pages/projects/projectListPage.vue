<script setup lang="ts">
import { ElAlert, ElButton, ElDialog, ElDropdown, ElDropdownItem, ElDropdownMenu, ElInput } from 'element-plus'
import { storeToRefs } from 'pinia'
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import {
  deleteProject, deleteResume, fetchResumeWorkspace, ProjectWorkspaceError, renameResume,
  type ProjectListItem, type ResumeGroup, type ResumeWorkspaceSummary,
} from '../../api/projectApi'
import { fetchUserSessions, type SessionListItem } from '../../api/sessionApi'
import SiteBrand from '../../components/siteBrand.vue'
import SiteFooter from '../../components/siteFooter.vue'
import { useAuthStore } from '../../store/authStore'
import ProjectAccountMenu from './projectAccountMenu.vue'
import './projectWorkspace.css'

type DeleteTarget =
  | { kind: 'resume'; resumeId: string; name: string; count: number }
  | { kind: 'project'; projectId: string; name: string; resumeId: string | null }

type StatusFilter = 'all' | 'inprogress' | 'reported'

interface ProjectListReportState {
  activeGroupId: string
  searchQuery: string
  statusFilter: StatusFilter
  expandedProjectIds: string[]
  sidebarScrollTop: number
  mainScrollTop: number
  pageScrollTop: number
}

interface SidebarGroupItem {
  id: string
  kind: 'resume' | 'manual'
  name: string
  tag: string
  updatedAt: string
  count: number
  resume?: ResumeGroup
}

const router = useRouter()
const authStore = useAuthStore()
const {
  user: authUser,
  isLoading: isAuthLoading,
  loadError: authLoadError,
  isSigningOut,
  logoutError,
} = storeToRefs(authStore)

const resumes = ref<ResumeGroup[]>([])
const manualProjects = ref<ProjectListItem[]>([])
const workspaceSummary = ref<ResumeWorkspaceSummary>({
  totalProjects: 0,
  inProgressSessions: 0,
  reportCount: 0,
})
const userSessions = ref<SessionListItem[]>([])
const expandedProjectIds = ref<string[]>([])
const activeGroupId = ref<string>('')
const searchQuery = ref('')
const statusFilter = ref<StatusFilter>('all')
const workspaceSidebar = ref<HTMLElement | null>(null)
const workspaceMain = ref<HTMLElement | null>(null)

const bandLabels: Record<string, string> = {
  mid_2_5: '2–5 年',
  senior_5_10: '5–10 年',
  staff_10_plus: '10 年+',
}

const renameTarget = ref<ResumeGroup | null>(null)
const editingName = ref('')
const renameError = ref('')
const isRenaming = ref(false)

const deleteTarget = ref<DeleteTarget | null>(null)
const deleteError = ref('')
const isDeleting = ref(false)

const isLoading = ref(false)
const loadError = ref('')
const needsLogin = ref(false)
const notice = ref('')

const controller = new AbortController()
let extractPollTimer: number | null = null

const allProjects = computed<ProjectListItem[]>(() => [
  ...resumes.value.flatMap(group => group.projects),
  ...manualProjects.value,
])

const hasAnyContent = computed(() => resumes.value.length > 0 || manualProjects.value.length > 0)

const hasExtractingProjects = computed(() => (
  allProjects.value.some(item => item.claimStatus === 'extracting')
))

/** 按项目索引最近一场进行中的诊断会话，用于展示「继续诊断」入口与状态。 */
const activeSessionByProject = computed(() => {
  const map = new Map<string, SessionListItem>()
  for (const item of userSessions.value) {
    if (item.status === 'awaitingAnswer' && !map.has(item.projectId)) {
      map.set(item.projectId, item)
    }
  }
  return map
})

/** 按项目索引全部有效已完成诊断场次（含已出报告或有效作答 > 0，排除 0 作答提前结束/全跳过）。 */
const validCompletedSessionsByProject = computed(() => {
  const map = new Map<string, SessionListItem[]>()
  for (const item of userSessions.value) {
    if (item.status !== 'completed') continue
    const isValid = item.hasReport || (item.answeredTurnCount ?? 0) > 0
    if (!isValid) continue
    const list = map.get(item.projectId) ?? []
    list.push(item)
    map.set(item.projectId, list)
  }
  return map
})

/** 记录仅存在 0 有效作答（提前结束/全跳过）已完成场次的项目，用于准确标注「无有效作答」。 */
const zeroEvidenceProjects = computed(() => {
  const set = new Set<string>()
  for (const item of userSessions.value) {
    if (item.status === 'completed' && !item.hasReport && (item.answeredTurnCount ?? 0) === 0) {
      set.add(item.projectId)
    }
  }
  return set
})

function getProjectValidReports(projectId: string): SessionListItem[] {
  return validCompletedSessionsByProject.value.get(projectId) ?? []
}

function isProjectExpanded(projectId: string): boolean {
  return expandedProjectIds.value.includes(projectId)
}

function toggleProjectReports(projectId: string) {
  expandedProjectIds.value = isProjectExpanded(projectId)
    ? expandedProjectIds.value.filter(id => id !== projectId)
    : [...expandedProjectIds.value, projectId]
}

/** 左侧导航分组列表：所有简历版本，及存在历史未归属项目时的其他项目分组。 */
const sidebarGroups = computed<SidebarGroupItem[]>(() => {
  const items: SidebarGroupItem[] = resumes.value.map(group => ({
    id: group.resumeId,
    kind: 'resume',
    name: group.resumeName,
    tag: group.sourceType === 'resumeImport' ? '简历导入' : '历史归档',
    updatedAt: group.updatedAt || group.createdAt,
    count: group.projects.length,
    resume: group,
  }))
  if (manualProjects.value.length > 0) {
    const latestManualUpdated = manualProjects.value.reduce(
      (latest, item) => (item.updatedAt > latest ? item.updatedAt : latest),
      '',
    )
    items.push({
      id: 'manual',
      kind: 'manual',
      name: '其他项目',
      tag: '历史项目',
      updatedAt: latestManualUpdated,
      count: manualProjects.value.length,
    })
  }
  return items
})

const activeGroup = computed<SidebarGroupItem | null>(() => (
  sidebarGroups.value.find(item => item.id === activeGroupId.value) ?? sidebarGroups.value[0] ?? null
))

const activeGroupProjects = computed<ProjectListItem[]>(() => {
  const group = activeGroup.value
  if (!group) return []
  if (group.kind === 'manual') return manualProjects.value
  return group.resume?.projects ?? []
})

const filteredProjects = computed<ProjectListItem[]>(() => {
  const keyword = searchQuery.value.trim().toLowerCase()
  return activeGroupProjects.value.filter((project) => {
    if (statusFilter.value === 'inprogress' && !activeSessionByProject.value.has(project.projectId)) {
      return false
    }
    if (statusFilter.value === 'reported' && !getProjectValidReports(project.projectId).some(item => item.hasReport)) {
      return false
    }
    if (keyword) {
      const haystack = `${project.projectName} ${project.techStack ?? ''}`.toLowerCase()
      if (!haystack.includes(keyword)) return false
    }
    return true
  })
})

const shortDateFormat = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
})

function formatShortTime(value: string): string {
  if (!value) return ''
  return shortDateFormat.format(new Date(value))
}

/** 将逗号/顿号/斜杠分隔的技术栈字符串拆成精简标签数组（最多显示 4 个，超出折叠为 +N）。 */
function parseTechTags(techStack: string | null): { visible: string[]; overflow: string[] } {
  if (!techStack?.trim()) return { visible: [], overflow: [] }
  const raw = techStack
    .split(/[、,，/]+/)
    .map(item => item.trim())
    .filter(Boolean)
  if (raw.length <= 4) return { visible: raw, overflow: [] }
  return { visible: raw.slice(0, 3), overflow: raw.slice(3) }
}

/** 计算单个项目在表格中的诊断状态展示元数据（按有效程度优先，不被 0 作答场次覆盖）。 */
function getProjectStatusMeta(project: ProjectListItem): {
  cls: string
  dotCls: string
  label: string
} {
  if (project.claimStatus === 'extracting') {
    return { cls: 'stInprogress', dotCls: 'dotBlue isPulse', label: '分析考察点中…' }
  }
  const active = activeSessionByProject.value.get(project.projectId)
  if (active) {
    return { cls: 'stInprogress', dotCls: 'dotBlue', label: `进行中 · 第 ${active.currentTurnNumber} 题` }
  }
  const validReports = getProjectValidReports(project.projectId)
  const unlockedCount = validReports.filter(item => item.hasReport).length
  if (unlockedCount > 0) {
    return {
      cls: 'stReported',
      dotCls: 'dotGreen',
      label: unlockedCount > 1 ? `已出报告 · ${unlockedCount} 份` : '已出报告',
    }
  }
  if (validReports.length > 0) {
    return {
      cls: 'stPendingUnlock',
      dotCls: 'dotAmber',
      label: validReports.length > 1 ? `待解锁 · ${validReports.length} 份` : '待解锁报告',
    }
  }
  if (zeroEvidenceProjects.value.has(project.projectId)) {
    return { cls: 'stPending', dotCls: 'dotGray', label: '无有效作答' }
  }
  return { cls: 'stPending', dotCls: 'dotGray', label: '未诊断' }
}

function ensureActiveGroupSelected() {
  const exists = sidebarGroups.value.some(item => item.id === activeGroupId.value)
  if (!exists) {
    activeGroupId.value = sidebarGroups.value[0]?.id ?? ''
  }
}

function selectGroup(groupId: string) {
  activeGroupId.value = groupId
  searchQuery.value = ''
  statusFilter.value = 'all'
}

/** 打开重命名简历弹窗。 */
function openRenameDialog(group: ResumeGroup) {
  renameTarget.value = group
  editingName.value = group.resumeName
  renameError.value = ''
}

function closeRenameDialog() {
  if (isRenaming.value) return
  renameTarget.value = null
  editingName.value = ''
  renameError.value = ''
}

/** 提交简历重命名。 */
async function submitRename() {
  const target = renameTarget.value
  if (!target || isRenaming.value) return
  const nextName = editingName.value.trim()
  if (!nextName) {
    renameError.value = '简历名称不能为空。'
    return
  }
  if (nextName === target.resumeName) {
    closeRenameDialog()
    return
  }
  isRenaming.value = true
  renameError.value = ''
  try {
    const updated = await renameResume(target.resumeId, nextName)
    resumes.value = resumes.value.map(item => (
      item.resumeId === target.resumeId
        ? { ...item, resumeName: updated.resumeName, updatedAt: updated.updatedAt }
        : item
    ))
    notice.value = `已重命名为「${updated.resumeName}」。`
    renameTarget.value = null
  } catch (error) {
    renameError.value = error instanceof ProjectWorkspaceError && error.status === 401
      ? '登录已失效，请重新登录后再修改。'
      : '暂时无法修改名称，请稍后重试。'
  } finally {
    isRenaming.value = false
  }
}

function openDeleteResume(group: ResumeGroup) {
  deleteError.value = ''
  deleteTarget.value = {
    kind: 'resume',
    resumeId: group.resumeId,
    name: group.resumeName,
    count: group.projects.length,
  }
}

function openDeleteProject(project: ProjectListItem, resumeId: string | null) {
  deleteError.value = ''
  deleteTarget.value = {
    kind: 'project',
    projectId: project.projectId,
    name: project.projectName,
    resumeId,
  }
}

async function confirmDelete() {
  const target = deleteTarget.value
  if (!target || isDeleting.value) return
  isDeleting.value = true
  deleteError.value = ''
  try {
    if (target.kind === 'resume') {
      await deleteResume(target.resumeId)
      resumes.value = resumes.value.filter(item => item.resumeId !== target.resumeId)
      notice.value = `已删除简历「${target.name}」及其关联项目。`
      ensureActiveGroupSelected()
    } else {
      await deleteProject(target.projectId)
      if (target.resumeId) {
        resumes.value = resumes.value.map(group => (
          group.resumeId === target.resumeId
            ? { ...group, projects: group.projects.filter(item => item.projectId !== target.projectId) }
            : group
        ))
      } else {
        manualProjects.value = manualProjects.value.filter(item => item.projectId !== target.projectId)
      }
      notice.value = `已删除项目「${target.name}」。`
    }
    deleteTarget.value = null
    await loadWorkspace({ silent: true })
  } catch (error) {
    deleteError.value = error instanceof ProjectWorkspaceError && error.status === 401
      ? '登录已失效，请重新登录后再删除。'
      : '暂时无法删除，请稍后重试。'
  } finally {
    isDeleting.value = false
  }
}

function stopExtractPolling() {
  if (extractPollTimer !== null) {
    window.clearTimeout(extractPollTimer)
    extractPollTimer = null
  }
}

function scheduleExtractPolling() {
  stopExtractPolling()
  if (!hasExtractingProjects.value) return
  extractPollTimer = window.setTimeout(() => {
    void loadWorkspace({ silent: true })
  }, 2500)
}

async function loadWorkspace(options?: { silent?: boolean }) {
  const silent = options?.silent ?? false
  if (!silent) {
    isLoading.value = true
    loadError.value = ''
    needsLogin.value = false
  }
  try {
    const [workspace, sessions] = await Promise.all([
      fetchResumeWorkspace(controller.signal),
      fetchUserSessions({}, controller.signal).catch(() => [] as SessionListItem[]),
    ])
    resumes.value = workspace.resumes
    manualProjects.value = workspace.manualProjects
    workspaceSummary.value = workspace.summary
    userSessions.value = sessions
    ensureActiveGroupSelected()
    scheduleExtractPolling()
  } catch (error) {
    if (controller.signal.aborted) return
    if (!silent) {
      needsLogin.value = error instanceof ProjectWorkspaceError && error.status === 401
      loadError.value = needsLogin.value
        ? '请先登录后再查看你的简历与项目。'
        : '暂时无法读取简历与项目，请稍后重试。'
    } else {
      scheduleExtractPolling()
    }
  } finally {
    if (!silent) isLoading.value = false
  }
}

/** 账号菜单触发退出，仅在服务端撤销会话成功后返回登录页。 */
async function handleSignOut() {
  if (await authStore.signOut()) await router.replace({ name: 'auth' })
}

/** 打开报告前，把列表的展示状态保存到当前浏览器历史条目。 */
function saveReportReturnState() {
  const projectListReportState: ProjectListReportState = {
    activeGroupId: activeGroupId.value,
    searchQuery: searchQuery.value,
    statusFilter: statusFilter.value,
    expandedProjectIds: [...expandedProjectIds.value],
    sidebarScrollTop: workspaceSidebar.value?.scrollTop ?? 0,
    mainScrollTop: workspaceMain.value?.scrollTop ?? 0,
    pageScrollTop: window.scrollY,
  }
  window.history.replaceState({ ...window.history.state, projectListReportState }, '')
}

/** 先恢复筛选与展开，再等待列表渲染后恢复宽屏容器和窄屏页面滚动。 */
async function restoreWorkspace(saved?: ProjectListReportState) {
  if (saved) {
    activeGroupId.value = saved.activeGroupId
    searchQuery.value = saved.searchQuery
    statusFilter.value = saved.statusFilter
    expandedProjectIds.value = saved.expandedProjectIds
  }
  await loadWorkspace()
  if (!saved || loadError.value || controller.signal.aborted) return
  await nextTick()
  if (controller.signal.aborted) return
  if (workspaceSidebar.value) workspaceSidebar.value.scrollTop = saved.sidebarScrollTop
  if (workspaceMain.value) workspaceMain.value.scrollTop = saved.mainScrollTop
  window.scrollTo({ top: saved.pageScrollTop, behavior: 'instant' })
}

onMounted(() => {
  const state = window.history.state
  if (typeof state?.projectNotice === 'string') {
    notice.value = state.projectNotice
    window.history.replaceState({ ...state, projectNotice: null }, '')
  }
  void authStore.restoreUser()
  void restoreWorkspace(state?.projectListReportState)
})
onUnmounted(() => {
  stopExtractPolling()
  controller.abort()
})
</script>

<template>
  <div class="sitePage productTheme workspaceApp">
    <a class="workspaceSkip" href="#projectListMain">跳至主要内容</a>

    <!-- 通栏顶部导航栏 -->
    <header class="workspaceTopbar">
      <div class="topbarLeft">
        <SiteBrand />
        <span class="topbarDivider" aria-hidden="true"></span>
        <span class="pageTitle">简历与项目</span>
      </div>
      <div class="topbarRight">
        <RouterLink class="odBtn isPrimary" :to="{ name: 'projectNew' }">
          <svg class="odIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M12 5v14M5 12h14" />
          </svg>
          <span>上传简历</span>
        </RouterLink>
        <ProjectAccountMenu
          :user="authUser"
          :is-loading="isAuthLoading"
          :load-error="authLoadError"
          :is-signing-out="isSigningOut"
          :logout-error="logoutError"
          @retry="authStore.restoreUser()"
          @sign-out="handleSignOut"
        />
      </div>
    </header>

    <!-- 宽屏双栏工作台主体 -->
    <div class="workspaceBody">
      <!-- 左侧导航栏 -->
      <aside ref="workspaceSidebar" class="workspaceSidebar" aria-label="简历与项目导航">
        <section class="summaryCard" aria-label="项目概览">
          <div class="summaryGrid">
            <div class="summaryStat">
              <span class="sumNum">{{ workspaceSummary.totalProjects }}</span>
              <span class="sumLabel">全部项目</span>
            </div>
            <div class="summaryStat">
              <span class="sumNum">{{ workspaceSummary.inProgressSessions }}</span>
              <span class="sumLabel">进行中</span>
            </div>
            <div class="summaryStat">
              <span class="sumNum">{{ workspaceSummary.reportCount }}</span>
              <span class="sumLabel">已出报告</span>
            </div>
          </div>
        </section>

        <section class="sidebarSection" aria-label="简历版本">
          <h2 class="sectionLabel">简历版本</h2>
          <div v-if="sidebarGroups.length" class="groupList">
            <div
              v-for="item in sidebarGroups"
              :key="item.id"
              class="groupItem"
              :class="{ isActive: activeGroup?.id === item.id }"
            >
              <button
                type="button"
                class="groupMain"
                :aria-pressed="activeGroup?.id === item.id"
                @click="selectGroup(item.id)"
              >
                <span class="groupTitleRow">
                  <span class="groupName">{{ item.name }}</span>
                  <span v-if="item.kind === 'resume' && item.updatedAt" class="groupTime">
                    {{ formatShortTime(item.updatedAt) }}
                  </span>
                </span>
                <span class="groupSub">
                  {{ item.tag }} · {{ item.count }} 个项目
                </span>
              </button>
              <div v-if="item.kind === 'resume' && item.resume" class="groupItemActions">
                <button
                  type="button"
                  class="miniIconBtn"
                  title="重命名"
                  :aria-label="`重命名 ${item.name}`"
                  @click.stop="openRenameDialog(item.resume)"
                >
                  <svg class="odIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M12 20h9" /><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4Z" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="miniIconBtn isDanger"
                  title="删除简历"
                  :aria-label="`删除 ${item.name}`"
                  @click.stop="openDeleteResume(item.resume)"
                >
                  <svg class="odIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M3 6h18" /><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2" /><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" /><path d="M10 11v6" /><path d="M14 11v6" />
                  </svg>
                </button>
              </div>
            </div>
          </div>
          <p v-else class="sidebarEmptyHint">上传简历后，会在这里按版本归档展示。</p>
        </section>
      </aside>

      <!-- 右侧主工作区 -->
      <main id="projectListMain" ref="workspaceMain" class="workspaceMainArea" tabindex="-1">
        <ElAlert v-if="notice" class="listNotice" :title="notice" type="success" show-icon @close="notice = ''" />

        <div v-if="isLoading && !hasAnyContent" class="statePanel" role="status">
          正在读取简历与项目…
        </div>

        <div v-else-if="loadError" class="statePanel">
          <p role="alert">{{ loadError }}</p>
          <ElButton v-if="needsLogin" type="primary" :tag="RouterLink" :to="{ name: 'auth' }">去登录</ElButton>
          <ElButton v-else type="primary" @click="loadWorkspace()">重试</ElButton>
        </div>

        <template v-else-if="hasAnyContent && activeGroup">
          <div class="mainHeader">
            <div class="mainHeading">
              <div class="mainTitleRow">
                <h1 class="resumeTitle">{{ activeGroup.name }}</h1>
                <span class="sourceTag">{{ activeGroup.tag }}</span>
              </div>
              <p class="resumeUpdated">
                {{ activeGroup.updatedAt ? `更新于 ${formatShortTime(activeGroup.updatedAt)}` : '独立保存的项目经历' }}
              </p>
            </div>

            <div class="mainTools">
              <label class="searchBox">
                <svg class="odIcon searchIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" />
                </svg>
                <input
                  v-model="searchQuery"
                  type="search"
                  placeholder="搜索项目名称或技术栈"
                  aria-label="搜索项目"
                />
              </label>

              <div class="segmented" role="group" aria-label="状态筛选">
                <button
                  type="button"
                  class="segBtn"
                  :class="{ isActive: statusFilter === 'all' }"
                  @click="statusFilter = 'all'"
                >
                  全部
                </button>
                <button
                  type="button"
                  class="segBtn"
                  :class="{ isActive: statusFilter === 'inprogress' }"
                  @click="statusFilter = 'inprogress'"
                >
                  进行中
                </button>
                <button
                  type="button"
                  class="segBtn"
                  :class="{ isActive: statusFilter === 'reported' }"
                  @click="statusFilter = 'reported'"
                >
                  已出报告
                </button>
              </div>

              <ElDropdown
                v-if="activeGroup.kind === 'resume' && activeGroup.resume"
                trigger="click"
              >
                <button type="button" class="iconBtn" title="更多操作" aria-label="更多操作">
                  <svg class="odIcon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                    <circle cx="12" cy="5" r="1.6" /><circle cx="12" cy="12" r="1.6" /><circle cx="12" cy="19" r="1.6" />
                  </svg>
                </button>
                <template #dropdown>
                  <ElDropdownMenu>
                    <ElDropdownItem @click="openRenameDialog(activeGroup.resume!)">重命名简历</ElDropdownItem>
                    <ElDropdownItem divided @click="openDeleteResume(activeGroup.resume!)">
                      <span class="dangerMenuText">删除简历</span>
                    </ElDropdownItem>
                  </ElDropdownMenu>
                </template>
              </ElDropdown>
            </div>
          </div>

          <section class="listPanel" :aria-label="`${activeGroup.name} 项目列表`">
            <template v-if="filteredProjects.length">
              <div class="listHead" aria-hidden="true">
                <span>项目名称</span>
                <span>核心技术栈</span>
                <span>诊断状态</span>
                <span>最近修改</span>
                <span class="headActions">操作</span>
              </div>
              <div class="listBody">
                <div
                  v-for="project in filteredProjects"
                  :key="project.projectId"
                  class="projectRowGroup"
                >
                  <article class="projectRow">
                    <div class="colName">
                      <button
                        v-if="getProjectValidReports(project.projectId).length > 1"
                        type="button"
                        class="expandToggleBtn"
                        :aria-expanded="isProjectExpanded(project.projectId)"
                        :aria-label="`展开 ${project.projectName} 的多份诊断报告`"
                        @click="toggleProjectReports(project.projectId)"
                      >
                        <svg
                          class="expandChevron"
                          :class="{ isOpen: isProjectExpanded(project.projectId) }"
                          viewBox="0 0 24 24"
                          fill="none"
                          stroke="currentColor"
                          stroke-width="2"
                          stroke-linecap="round"
                          stroke-linejoin="round"
                          aria-hidden="true"
                        >
                          <path d="m9 6 6 6-6 6" />
                        </svg>
                      </button>
                      <RouterLink
                        class="projectNameLink"
                        :to="{ name: 'projectEdit', params: { projectId: project.projectId } }"
                      >
                        {{ project.projectName }}
                      </RouterLink>
                    </div>

                    <div class="colTech">
                      <template v-if="parseTechTags(project.techStack).visible.length">
                        <span
                          v-for="tag in parseTechTags(project.techStack).visible"
                          :key="tag"
                          class="techTag"
                        >
                          {{ tag }}
                        </span>
                        <span
                          v-if="parseTechTags(project.techStack).overflow.length"
                          class="techTag isMore"
                          :title="parseTechTags(project.techStack).overflow.join('、')"
                        >
                          +{{ parseTechTags(project.techStack).overflow.length }}
                        </span>
                      </template>
                      <span v-else class="techEmpty">—</span>
                    </div>

                    <div class="colStatus">
                      <span class="statusPill" :class="getProjectStatusMeta(project).cls">
                        <span class="statusDot" :class="getProjectStatusMeta(project).dotCls" aria-hidden="true"></span>
                        {{ getProjectStatusMeta(project).label }}
                      </span>
                    </div>

                    <time class="colUpdated" :datetime="project.updatedAt">
                      {{ formatShortTime(project.updatedAt) }}
                    </time>

                    <div class="colActions">
                      <span
                        v-if="project.claimStatus === 'extracting'"
                        class="odBtn isDisabled isSm"
                        aria-disabled="true"
                        title="正在后台提取技术考察点，完成后即可开始诊断"
                      >
                        分析中…
                      </span>
                      <RouterLink
                        v-else-if="activeSessionByProject.get(project.projectId)"
                        class="odBtn isPrimary isSm"
                        :aria-label="`继续诊断 ${project.projectName}`"
                        :to="{ name: 'sessionDetail', params: { sessionId: activeSessionByProject.get(project.projectId)!.sessionId } }"
                      >
                        继续诊断
                      </RouterLink>
                      <RouterLink
                        v-else
                        class="odBtn isPrimary isSm"
                        :aria-label="`深度诊断 ${project.projectName}`"
                        :to="{ name: 'projectDiagnose', params: { projectId: project.projectId } }"
                      >
                        深度诊断
                      </RouterLink>

                      <!-- 单份有效报告直接跳转；多份有效报告点击展开子列表 -->
                      <RouterLink
                        v-if="getProjectValidReports(project.projectId).length === 1"
                        class="odBtn isSm"
                        :class="getProjectValidReports(project.projectId)[0].hasReport ? 'isGhostGreen' : 'isGhostAmber'"
                        :aria-label="`查看报告 ${project.projectName}`"
                        :to="{ name: 'sessionReport', params: { sessionId: getProjectValidReports(project.projectId)[0].sessionId } }"
                        @click="saveReportReturnState"
                      >
                        {{ getProjectValidReports(project.projectId)[0].hasReport ? '查看报告' : '去解锁' }}
                      </RouterLink>
                      <button
                        v-else-if="getProjectValidReports(project.projectId).length > 1"
                        type="button"
                        class="odBtn isGhostGreen isSm"
                        :aria-expanded="isProjectExpanded(project.projectId)"
                        @click="toggleProjectReports(project.projectId)"
                      >
                        报告 ({{ getProjectValidReports(project.projectId).length }})
                        <svg
                          class="btnCaret"
                          :class="{ isOpen: isProjectExpanded(project.projectId) }"
                          viewBox="0 0 24 24"
                          fill="none"
                          stroke="currentColor"
                          stroke-width="2"
                          stroke-linecap="round"
                          stroke-linejoin="round"
                          aria-hidden="true"
                        >
                          <path d="m6 9 6 6 6-6" />
                        </svg>
                      </button>

                      <RouterLink
                        class="odBtn isGhost isSm"
                        :aria-label="`编辑 ${project.projectName}`"
                        :to="{ name: 'projectEdit', params: { projectId: project.projectId } }"
                      >
                        编辑
                      </RouterLink>

                      <button
                        type="button"
                        class="odBtn isGhost isDanger isSm"
                        :aria-label="`删除 ${project.projectName}`"
                        @click="openDeleteProject(project, activeGroup.kind === 'resume' ? activeGroup.id : null)"
                      >
                        删除
                      </button>
                    </div>
                  </article>

                  <!-- 多份有效报告子列表 -->
                  <div
                    v-if="getProjectValidReports(project.projectId).length > 1 && isProjectExpanded(project.projectId)"
                    class="reportSubList"
                    role="region"
                    :aria-label="`${project.projectName} 历史诊断报告列表`"
                  >
                    <div
                      v-for="(sessionItem, index) in getProjectValidReports(project.projectId)"
                      :key="sessionItem.sessionId"
                      class="reportSubRow"
                    >
                      <div class="subMeta">
                        <span class="subIndex">第 {{ getProjectValidReports(project.projectId).length - index }} 次</span>
                        <span class="subBand">{{ bandLabels[sessionItem.seniorityBand] || '2–5 年' }}</span>
                        <span class="subTurns">有效作答 {{ sessionItem.answeredTurnCount ?? 0 }} 题</span>
                        <span v-if="sessionItem.stopReason === 'userFinished'" class="subStopTag">提前结束</span>
                      </div>
                      <div class="subRight">
                        <span class="statusPill" :class="sessionItem.hasReport ? 'stReported' : 'stPendingUnlock'">
                          <span class="statusDot" :class="sessionItem.hasReport ? 'dotGreen' : 'dotAmber'" aria-hidden="true"></span>
                          {{ sessionItem.hasReport ? '已出报告' : '待解锁报告' }}
                        </span>
                        <time class="colUpdated" :datetime="sessionItem.completedAt || sessionItem.updatedAt">
                          {{ formatShortTime(sessionItem.completedAt || sessionItem.updatedAt) }}
                        </time>
                        <RouterLink
                          class="odBtn isSm"
                          :class="sessionItem.hasReport ? 'isGhostGreen' : 'isGhostAmber'"
                          :to="{ name: 'sessionReport', params: { sessionId: sessionItem.sessionId } }"
                          @click="saveReportReturnState"
                        >
                          {{ sessionItem.hasReport ? '查看报告' : '去解锁报告' }}
                        </RouterLink>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </template>

            <div v-else class="emptyPanel">
              <svg class="emptyIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M3 8.5 5 4h14l2 4.5" /><path d="M3 8.5V19a1 1 0 0 0 1 1h16a1 1 0 0 0 1-1V8.5" /><path d="M3 8.5h18" />
              </svg>
              <div class="emptyTitle">
                {{ activeGroupProjects.length === 0 ? '该分组暂无项目' : '未找到匹配的项目' }}
              </div>
              <div class="emptySub">
                {{
                  activeGroupProjects.length === 0
                    ? '点击右上角「上传简历」导入项目经历。'
                    : '请尝试更换关键词，或切换到其他诊断状态筛选。'
                }}
              </div>
            </div>
          </section>
        </template>

        <section v-else class="listPanel emptyPanel isFullEmpty">
          <svg class="emptyIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6" />
          </svg>
          <div class="emptyTitle">还没有保存过项目经历</div>
          <div class="emptySub">支持上传 PDF 简历自动提取多段项目经历，一键开启深度诊断。</div>
          <RouterLink class="odBtn isPrimary emptyCta" :to="{ name: 'projectNew' }">去上传简历</RouterLink>
        </section>
      </main>
    </div>

    <SiteFooter compact />

    <!-- 重命名简历弹窗 -->
    <ElDialog
      :model-value="renameTarget !== null"
      title="重命名简历版本"
      width="min(420px, calc(100% - 32px))"
      @close="closeRenameDialog"
    >
      <label class="dialogFieldLabel" for="renameResumeInput">简历名称</label>
      <ElInput
        id="renameResumeInput"
        v-model="editingName"
        :maxlength="120"
        :disabled="isRenaming"
        placeholder="请输入简历版本名称"
        @keyup.enter="submitRename"
      />
      <p v-if="renameError" class="dialogError" role="alert">{{ renameError }}</p>
      <template #footer>
        <ElButton :disabled="isRenaming" @click="closeRenameDialog">取消</ElButton>
        <ElButton type="primary" :loading="isRenaming" @click="submitRename">保存</ElButton>
      </template>
    </ElDialog>

    <!-- 删除确认弹窗 -->
    <ElDialog
      :model-value="deleteTarget !== null"
      :title="deleteTarget?.kind === 'resume' ? '删除这份简历？' : '删除这个项目？'"
      width="min(420px, calc(100% - 32px))"
      @close="deleteTarget = null"
    >
      <p v-if="deleteTarget?.kind === 'resume'" class="dialogText">
        「{{ deleteTarget.name }}」下的 {{ deleteTarget.count }} 个项目以及它们的诊断记录都会一并删除，无法恢复。
      </p>
      <p v-else-if="deleteTarget" class="dialogText">
        删除「{{ deleteTarget.name }}」后，该项目及其诊断记录将无法恢复。
      </p>
      <p v-if="deleteError" class="dialogError" role="alert">{{ deleteError }}</p>
      <template #footer>
        <ElButton :disabled="isDeleting" @click="deleteTarget = null">取消</ElButton>
        <ElButton type="danger" :loading="isDeleting" @click="confirmDelete">确认删除</ElButton>
      </template>
    </ElDialog>
  </div>
</template>

<style scoped>
.sitePage.workspaceApp {
  --od-canvas: #f6f8fc;
  --od-surface: #ffffff;
  --od-surface-2: #fbfcfe;
  --od-border: #e5eaf3;
  --od-border-strong: #d7deeb;
  --od-brand: #1677ff;
  --od-brand-hover: #0e63d8;
  --od-brand-soft: #eaf2ff;
  --od-green: #16a34a;
  --od-green-soft: #e8f6ee;
  --od-red: #ef4444;
  --od-red-soft: #fdecec;
  --od-ink-1: #101828;
  --od-ink-2: #475467;
  --od-ink-3: #98a2b3;
  --od-shadow-sm: 0 1px 2px rgba(16, 24, 40, 0.05);

  width: 100%;
  max-width: none;
  margin: 0;
  padding: 0;
  height: 100vh;
  display: grid;
  grid-template-rows: 60px minmax(0, 1fr) auto;
  background: var(--od-canvas);
  color: var(--od-ink-1);
}

.workspaceSkip {
  position: absolute;
  z-index: 50;
  top: 8px;
  left: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--od-surface);
  color: var(--od-brand);
  box-shadow: var(--od-shadow-sm);
  transform: translateY(-220%);
}

.workspaceSkip:focus {
  transform: none;
}

.odIcon {
  width: 15px;
  height: 15px;
  flex: none;
}

/* 通栏顶栏 */
.workspaceTopbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  height: 60px;
  padding: 0 24px;
  background: var(--od-surface);
  border-bottom: 1px solid var(--od-border);
  position: relative;
  z-index: 30;
}

.topbarLeft,
.topbarRight {
  display: flex;
  align-items: center;
}

.topbarLeft {
  gap: 14px;
  min-width: 0;
}

.topbarRight {
  gap: 12px;
  flex: none;
}

.topbarDivider {
  width: 1px;
  height: 20px;
  background: var(--od-border);
}

.pageTitle {
  font-size: 14px;
  color: var(--od-ink-2);
  font-weight: 500;
  white-space: nowrap;
}

/* 双栏工作台主体 */
.workspaceBody {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  min-height: 0;
}

/* 左侧导航栏 */
.workspaceSidebar {
  min-height: 0;
  border-right: 1px solid var(--od-border);
  background: var(--od-canvas);
  overflow-y: auto;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.summaryCard {
  background: var(--od-surface);
  border: 1px solid var(--od-border);
  border-radius: 12px;
  padding: 14px 12px;
  box-shadow: var(--od-shadow-sm);
}

.summaryGrid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
}

.summaryStat {
  display: grid;
  gap: 2px;
  text-align: center;
}

.summaryStat + .summaryStat {
  border-left: 1px solid var(--od-border);
}

.sumNum {
  font-size: 20px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
  color: var(--od-ink-1);
}

.sumLabel {
  font-size: 12px;
  color: var(--od-ink-3);
}

.sectionLabel {
  font-size: 12px;
  color: var(--od-ink-3);
  font-weight: 500;
  margin: 0 0 8px;
  padding-left: 2px;
  letter-spacing: 0.02em;
}

.groupList {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.groupItem {
  display: flex;
  align-items: center;
  gap: 2px;
  border-radius: 9px;
  border: 1px solid transparent;
  transition: background 0.15s ease, border-color 0.15s ease;
}

.groupItem:hover {
  background: rgba(16, 24, 40, 0.04);
}

.groupItem.isActive {
  background: var(--od-surface);
  border-color: var(--od-border);
  box-shadow: var(--od-shadow-sm);
}

.groupMain {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
  text-align: left;
  padding: 10px 8px 10px 12px;
  background: none;
  border: 0;
  border-radius: 9px;
  cursor: pointer;
}

.groupTitleRow {
  width: 100%;
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.groupName {
  min-width: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--od-ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.groupTime {
  flex-shrink: 0;
  font-size: 12px;
  font-weight: 500;
  color: var(--od-ink-3);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.groupItem.isActive .groupName {
  color: var(--od-brand);
}

.groupSub {
  font-size: 12px;
  color: var(--od-ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.groupItemActions {
  display: none;
  align-items: center;
  gap: 2px;
  padding-right: 6px;
}

.groupItem:hover .groupItemActions,
.groupItem:focus-within .groupItemActions {
  display: flex;
}

.miniIconBtn {
  width: 28px;
  height: 28px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 0;
  background: none;
  border-radius: 6px;
  color: var(--od-ink-3);
  cursor: pointer;
}

.miniIconBtn:hover {
  background: #eef2f9;
  color: var(--od-ink-1);
}

.miniIconBtn.isDanger:hover {
  background: var(--od-red-soft);
  color: var(--od-red);
}

.sidebarEmptyHint {
  margin: 0;
  padding: 8px 4px;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--od-ink-3);
}

.quickCard {
  background: var(--od-surface);
  border: 1px solid var(--od-border);
  border-radius: 12px;
  padding: 14px;
  box-shadow: var(--od-shadow-sm);
  margin-top: auto;
}

.quickTitle {
  font-size: 12px;
  color: var(--od-ink-3);
  margin: 0 0 8px;
}

.quickBtn {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 10px;
  border-radius: 9px;
  font-size: 13px;
  color: var(--od-ink-2);
  text-decoration: none;
  transition: background 0.15s ease, color 0.15s ease;
}

.quickBtn:hover {
  background: var(--od-brand-soft);
  color: var(--od-brand);
}

.quickBtn .odIcon {
  width: 16px;
  height: 16px;
  color: var(--od-brand);
}

/* 右侧主工作区 */
.workspaceMainArea {
  min-height: 0;
  overflow-y: auto;
  padding: 24px 32px 40px;
}

.listNotice {
  margin-bottom: 16px;
}

.statePanel {
  background: var(--od-surface);
  border: 1px solid var(--od-border);
  border-radius: 12px;
  padding: 48px 24px;
  text-align: center;
  color: var(--od-ink-2);
}

.mainHeader {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.mainTitleRow {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.resumeTitle {
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.01em;
  margin: 0;
  color: var(--od-ink-1);
}

.sourceTag {
  font-size: 12px;
  color: var(--od-ink-2);
  background: #eef2f9;
  border: 1px solid var(--od-border);
  padding: 2px 9px;
  border-radius: 999px;
  white-space: nowrap;
}

.resumeUpdated {
  font-size: 13px;
  color: var(--od-ink-3);
  margin: 5px 0 0;
}

.mainTools {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.searchBox {
  position: relative;
  display: flex;
  align-items: center;
}

.searchIcon {
  position: absolute;
  left: 11px;
  width: 16px;
  height: 16px;
  color: var(--od-ink-3);
  pointer-events: none;
}

.searchBox input {
  width: 220px;
  height: 36px;
  padding: 0 12px 0 34px;
  border: 1px solid var(--od-border);
  border-radius: 9px;
  background: var(--od-surface);
  font-size: 13px;
  color: var(--od-ink-1);
  font-family: inherit;
}

.searchBox input::placeholder {
  color: var(--od-ink-3);
}

.searchBox input:focus {
  border-color: var(--od-brand);
  outline: none;
  box-shadow: 0 0 0 3px var(--od-brand-soft);
}

.segmented {
  display: flex;
  background: #eef2f9;
  border: 1px solid var(--od-border);
  border-radius: 9px;
  padding: 3px;
  gap: 2px;
}

.segBtn {
  font-size: 13px;
  color: var(--od-ink-2);
  padding: 5px 14px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  cursor: pointer;
}

.segBtn.isActive {
  background: var(--od-surface);
  color: var(--od-ink-1);
  font-weight: 600;
  box-shadow: var(--od-shadow-sm);
}

.iconBtn {
  width: 36px;
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--od-border);
  background: var(--od-surface);
  border-radius: 9px;
  color: var(--od-ink-2);
  cursor: pointer;
}

.iconBtn:hover {
  color: var(--od-ink-1);
  border-color: var(--od-border-strong);
}

.dangerMenuText {
  color: var(--od-red);
}

/* 项目列表面板 */
.listPanel {
  background: var(--od-surface);
  border: 1px solid var(--od-border);
  border-radius: 12px;
  box-shadow: var(--od-shadow-sm);
  overflow: hidden;
}

.listHead,
.projectRow {
  display: grid;
  grid-template-columns: minmax(190px, 1.8fr) minmax(170px, 1.7fr) 140px 100px 304px;
  column-gap: 20px;
  align-items: center;
}

.listHead {
  font-size: 12px;
  color: var(--od-ink-3);
  padding: 12px 20px;
  background: var(--od-surface-2);
  border-bottom: 1px solid var(--od-border);
  white-space: nowrap;
}

.headActions {
  text-align: right;
}

.projectRowGroup {
  border-bottom: 1px solid var(--od-border);
}

.projectRowGroup:last-child {
  border-bottom: 0;
}

.projectRow {
  padding: 16px 20px;
  transition: background 0.12s ease;
}

.projectRow:hover {
  background: var(--od-surface-2);
}

.colName {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.expandToggleBtn {
  width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--od-ink-3);
  cursor: pointer;
  flex: none;
  padding: 0;
}

.expandToggleBtn:hover {
  background: #eef2f9;
  color: var(--od-ink-1);
}

.expandChevron,
.btnCaret {
  width: 14px;
  height: 14px;
  transition: transform 0.16s ease;
}

.expandChevron.isOpen {
  transform: rotate(90deg);
}

.btnCaret.isOpen {
  transform: rotate(180deg);
}

.projectNameLink {
  display: block;
  font-size: 14px;
  font-weight: 600;
  color: var(--od-ink-1);
  text-decoration: none;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.projectNameLink:hover {
  color: var(--od-brand);
}

.colTech {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}

.techTag {
  font-size: 12px;
  color: var(--od-ink-2);
  background: #f2f5fa;
  border: 1px solid var(--od-border);
  padding: 2px 8px;
  border-radius: 6px;
  white-space: nowrap;
  line-height: 1.5;
}

.techTag.isMore {
  color: var(--od-ink-3);
  background: var(--od-surface);
  border-style: dashed;
}

.techEmpty {
  color: var(--od-ink-3);
  font-size: 13px;
}

.statusPill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
}

.statusDot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: none;
}

.dotBlue {
  background: var(--od-brand);
  box-shadow: 0 0 0 3px var(--od-brand-soft);
}

.dotBlue.isPulse {
  animation: dotPulse 1.4s ease-in-out infinite;
}

.dotGreen {
  background: var(--od-green);
  box-shadow: 0 0 0 3px var(--od-green-soft);
}

.dotAmber {
  background: #d97706;
  box-shadow: 0 0 0 3px #fef3c7;
}

.dotGray {
  background: #c3cbd8;
}

.stInprogress {
  color: var(--od-ink-1);
}

.stReported {
  color: var(--od-green);
}

.stPendingUnlock {
  color: #b45309;
}

.stPending {
  color: var(--od-ink-3);
}

.colUpdated {
  font-size: 13px;
  color: var(--od-ink-3);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.colActions {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
  flex-wrap: nowrap;
}

/* 按钮体系 */
.odBtn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border-radius: 9px;
  border: 1px solid transparent;
  font-size: 13px;
  font-weight: 500;
  text-decoration: none;
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.odBtn.isPrimary {
  background: var(--od-brand);
  color: #fff;
  padding: 8px 16px;
}

.odBtn.isPrimary:hover {
  background: var(--od-brand-hover);
}

.odBtn.isSm {
  padding: 6px 12px;
  font-size: 12.5px;
}

.odBtn.isGhost {
  background: var(--od-surface);
  border-color: var(--od-border);
  color: var(--od-ink-2);
}

.odBtn.isGhost:hover {
  color: var(--od-ink-1);
  border-color: var(--od-border-strong);
  background: #f8fafd;
}

.odBtn.isGhostGreen {
  background: var(--od-surface);
  border-color: var(--od-border);
  color: var(--od-green);
}

.odBtn.isGhostGreen:hover {
  background: var(--od-green-soft);
  border-color: #bfe3cc;
}

.odBtn.isGhostAmber {
  background: var(--od-surface);
  border-color: #fde68a;
  color: #b45309;
}

.odBtn.isGhostAmber:hover {
  background: #fef3c7;
  border-color: #f59e0b;
}

/* 多份报告子列表 */
.reportSubList {
  background: #f8fafd;
  border-top: 1px dashed var(--od-border);
  padding: 6px 20px 10px 48px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.reportSubRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 10px 14px;
  background: var(--od-surface);
  border: 1px solid var(--od-border);
  border-radius: 9px;
}

.subMeta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
}

.subIndex {
  font-size: 13px;
  font-weight: 600;
  color: var(--od-ink-1);
}

.subBand {
  font-size: 12px;
  color: var(--od-brand);
  background: var(--od-brand-soft);
  padding: 2px 8px;
  border-radius: 6px;
  font-weight: 500;
}

.subTurns {
  font-size: 12.5px;
  color: var(--od-ink-2);
}

.subStopTag {
  font-size: 11.5px;
  color: var(--od-ink-3);
  background: #eef2f9;
  padding: 1px 7px;
  border-radius: 999px;
}

.subRight {
  display: flex;
  align-items: center;
  gap: 16px;
  flex: none;
}

.odBtn.isDanger:hover {
  color: var(--od-red);
  background: var(--od-red-soft);
  border-color: #f3c0c0;
}

.odBtn.isDisabled {
  background: #f2f5fa;
  color: var(--od-ink-3);
  border-color: var(--od-border);
  cursor: not-allowed;
}

/* 空状态 */
.emptyPanel {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 64px 24px;
  text-align: center;
  color: var(--od-ink-3);
}

.emptyPanel.isFullEmpty {
  min-height: 360px;
}

.emptyIcon {
  width: 40px;
  height: 40px;
  color: var(--od-border-strong);
}

.emptyTitle {
  font-size: 15px;
  font-weight: 600;
  color: var(--od-ink-2);
}

.emptySub {
  font-size: 13px;
  color: var(--od-ink-3);
  max-width: 420px;
  line-height: 1.6;
}

.emptyCta {
  margin-top: 8px;
}

/* 弹窗辅助样式 */
.dialogFieldLabel {
  display: block;
  font-size: 13px;
  color: var(--od-ink-2);
  margin-bottom: 8px;
}

.dialogText {
  margin: 0;
  font-size: 14px;
  line-height: 1.65;
  color: var(--od-ink-2);
}

.dialogError {
  margin: 10px 0 0;
  font-size: 12.5px;
  color: var(--od-red);
}

@keyframes dotPulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.4; }
}

/* 响应式 */
@media (hover: none) {
  .groupItemActions {
    display: flex;
  }
}

@media (max-width: 1200px) {
  .listHead,
  .projectRow {
    grid-template-columns: minmax(160px, 1.7fr) minmax(130px, 1.3fr) 128px 94px 292px;
    column-gap: 14px;
  }

  .searchBox input {
    width: 185px;
  }
}

@media (max-width: 959px) {
  .sitePage.workspaceApp {
    height: auto;
    min-height: 100vh;
    grid-template-rows: 60px minmax(0, 1fr) auto;
  }

  .workspaceBody {
    grid-template-columns: 1fr;
  }

  .workspaceSidebar {
    border-right: 0;
    border-bottom: 1px solid var(--od-border);
    overflow: visible;
  }

  .workspaceMainArea {
    overflow: visible;
    padding: 20px;
  }
}

@media (max-width: 680px) {
  .pageTitle,
  .topbarDivider {
    display: none;
  }

  .mainHeader {
    align-items: flex-start;
    flex-direction: column;
  }

  .mainTools {
    width: 100%;
  }

  .searchBox {
    flex: 1;
    width: 100%;
  }

  .searchBox input {
    width: 100%;
  }

  .listHead {
    display: none;
  }

  .projectRow {
    grid-template-columns: 1fr;
    gap: 12px;
    padding: 16px;
  }

  .colActions {
    justify-content: flex-start;
    flex-wrap: wrap;
  }
}
</style>
