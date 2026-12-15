<script setup lang="ts">
import { ElAvatar, ElButton, ElDialog, ElDropdown, ElDropdownItem, ElDropdownMenu, ElInput } from 'element-plus'
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import type { PublicUser } from '../../api/authApi'
import type { PointsAccountView } from '../../api/pointsApi'
import PointsDrawer from '../../components/pointsDrawer.vue'

const props = defineProps<{
  user: PublicUser | null
  isLoading: boolean
  loadError: string
  isSigningOut: boolean
  logoutError: string
}>()
const emit = defineEmits<{ retry: []; signOut: [] }>()

const isProfileOpen = ref(false)
const pointsAccount = ref<PointsAccountView | null>(null)
const pointsDrawerRef = ref<InstanceType<typeof PointsDrawer> | null>(null)
const avatarText = computed(() => Array.from(props.user?.username ?? '')[0]?.toUpperCase() ?? '')
</script>

<template>
  <div class="projectAccount">
    <p v-if="isLoading" role="status">正在确认登录状态…</p>
    <div v-else-if="loadError" class="accountError">
      <span>{{ loadError }}</span>
      <ElButton text @click="emit('retry')">重试</ElButton>
    </div>
    <template v-else-if="user">
      <ElDropdown trigger="click" :teleported="false">
        <ElButton text class="accountButton" :aria-label="`账号菜单：${user.username}`">
          <ElAvatar :size="32" aria-hidden="true">{{ avatarText }}</ElAvatar>
          <span class="accountName">{{ user.username }}</span>
          <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
            <path d="m6 9 6 6 6-6" fill="none" stroke="currentColor" stroke-width="1.5" />
          </svg>
        </ElButton>
        <template #dropdown>
          <ElDropdownMenu>
            <ElDropdownItem @click="pointsDrawerRef?.openDrawer()">
              <span class="menuPointsRow">
                <span>我的积分</span>
                <span class="menuPointsValue">{{ pointsAccount ? `${pointsAccount.totalBalance} 积分` : '查看明细' }}</span>
              </span>
            </ElDropdownItem>
            <ElDropdownItem @click="isProfileOpen = true">基本信息设置</ElDropdownItem>
            <ElDropdownItem divided :disabled="isSigningOut" @click="emit('signOut')">
              {{ isSigningOut ? '正在退出…' : '退出登录' }}
            </ElDropdownItem>
          </ElDropdownMenu>
        </template>
      </ElDropdown>
      <PointsDrawer ref="pointsDrawerRef" :show-trigger="false" @loaded="pointsAccount = $event" />
      <p v-if="logoutError" class="signOutError" role="alert">{{ logoutError }}</p>

      <ElDialog
        v-model="isProfileOpen"
        title="基本信息设置"
        width="min(440px, calc(100% - 32px))"
      >
        <p class="profileHint">目前显示登录用户名，昵称编辑与保存将在后续接入。</p>
        <label class="profileLabel" for="projectNickname">显示昵称</label>
        <ElInput id="projectNickname" :model-value="user.username" readonly />
        <template #footer>
          <ElButton @click="isProfileOpen = false">关闭</ElButton>
        </template>
      </ElDialog>
    </template>
    <RouterLink v-else class="accountLogin" :to="{ name: 'auth' }">登录</RouterLink>
  </div>
</template>

<style scoped>
.projectAccount { min-width: 0; }
.projectAccount > p, .accountError { color: var(--siteMuted); font-size: 14px; margin: 0; }
.accountError { display: flex; align-items: center; flex-wrap: wrap; justify-content: flex-end; }
.projectAccount > .signOutError { color: var(--el-color-danger); }
.accountButton.el-button { padding: 4px 8px; color: var(--siteText); }
.accountButton :deep(span) { gap: 8px; }
.accountButton .el-avatar { flex: none; color: white; background: var(--siteAccent); }
.accountName { max-width: min(24vw, 160px); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.accountLogin { display: inline-flex; align-items: center; min-height: 44px; color: var(--siteAccent); text-decoration: none; }
.accountLogin:hover { text-decoration: underline; }
.profileHint { color: var(--siteMuted); margin: 0 0 16px; }
.profileLabel { display: block; font-weight: 600; margin-bottom: 8px; }
.menuPointsRow { display: inline-flex; align-items: center; justify-content: space-between; gap: 16px; min-width: 148px; }
.menuPointsValue { color: var(--siteAccent); font-weight: 600; font-variant-numeric: tabular-nums; }
</style>
