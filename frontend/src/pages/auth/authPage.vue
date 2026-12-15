<script setup lang="ts">
import { ElAlert, ElButton } from 'element-plus'
import { storeToRefs } from 'pinia'
import { onMounted, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import type { PublicUser } from '../../api/authApi'
import loginIllustration from '../../assets/loginIllustration.svg'
import IcpFilingLink from '../../components/icpFilingLink.vue'
import SiteBrand from '../../components/siteBrand.vue'
import { useAuthStore } from '../../store/authStore'
import { useSiteSettingsStore } from '../../store/siteSettingsStore'
import AuthForm from './authForm.vue'

const router = useRouter()
const authStore = useAuthStore()
const { user, isLoading, loadError } = storeToRefs(authStore)
const { siteName } = storeToRefs(useSiteSettingsStore())
const mode = shallowRef<'login' | 'register'>('login')
const initialUsername = shallowRef('')
const registrationNotice = shallowRef('')

/** 切换表单并清理上一次的提示。 */
function toggleForm() {
  registrationNotice.value = ''
  initialUsername.value = ''
  mode.value = mode.value === 'login' ? 'register' : 'login'
}

/** 注册成功后预填用户名，切回登录表单。 */
function handleRegistered(username: string) {
  initialUsername.value = username
  registrationNotice.value = '注册成功，请登录。'
  mode.value = 'login'
}

/** 将登录表单返回的用户交给会话状态，复用确认会话后的跳转。 */
function handleSignedIn(currentUser: PublicUser) {
  authStore.setCurrentUser(currentUser)
}

// 无论是表单登录还是恢复已有会话，确认用户身份后都替换登录页。
watch(() => !isLoading.value && !loadError.value && Boolean(user.value), async (isSignedIn) => {
  if (isSignedIn) await router.replace({ name: 'projects' })
})

onMounted(authStore.restoreUser)
</script>

<template>
  <div class="sitePage productTheme accountPage">
    <header class="accountHeader">
      <SiteBrand />
      <span class="headerNote">从你的项目经历，问得更深</span>
    </header>

    <main class="accountMain">
      <section class="accountHero" aria-labelledby="heroTitle">
        <div class="eyebrow">基于你的项目经历，而非通用题库</div>
        <h1 id="heroTitle">项目写进简历，<br /><span>也要经得起追问。</span></h1>
        <p class="heroDescription">
          上传简历导入项目，让 AI 从你的经历出发，<br class="desktopBreak" />
          围绕技术选型、实现细节与个人贡献，层层深入。
        </p>
        <img class="loginIllustration" :src="loginIllustration" alt="" width="360" height="300" />
      </section>

      <section class="authRegion" aria-labelledby="authTitle">
        <div class="authBox">
          <div class="sectionNumber">开始对话 <span>/ 从你的经历出发</span></div>
          <h2 id="authTitle">
            {{ mode === 'login' ? `登录${siteName}` : `加入${siteName}` }}
          </h2>
          <p v-if="isLoading" role="status">正在确认登录状态…</p>
          <template v-else-if="loadError">
            <ElAlert :title="loadError" type="error" :closable="false" show-icon />
            <ElButton @click="authStore.restoreUser">重试</ElButton>
          </template>
          <p v-else-if="user" role="status">正在进入项目经历…</p>
          <template v-else>
            <p class="formDescription">
              {{ mode === 'login' ? '登录后，开启基于项目经历的深度问答。' : '创建账号，开始梳理你的项目经历。' }}
            </p>
            <ElAlert
              v-if="registrationNotice"
              :title="registrationNotice"
              type="success"
              :closable="false"
              show-icon
            />
            <AuthForm
              :key="mode"
              :mode="mode"
              :initial-username="initialUsername"
              @registered="handleRegistered"
              @signed-in="handleSignedIn"
              @toggle-mode="toggleForm"
            />
          </template>
        </div>
      </section>
    </main>

    <footer class="accountFooter">
      <span>{{ siteName }} · 让项目经历经得起追问</span>
      <IcpFilingLink />
      <span class="footerTag">不止问做过什么，更问为什么</span>
    </footer>
  </div>
</template>

<style scoped>
.accountPage {
  background: radial-gradient(ellipse at 17% 22%, #0071e316, transparent 48%), #f5f5f7;
  max-width: none;
}
.accountHeader, .accountMain, .accountFooter { width: min(100%, 1240px); margin-inline: auto; }
.accountHeader, .accountFooter {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.headerNote {
  color: var(--siteMuted);
  font-size: 13px;
}

.accountMain {
  flex: 1;
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
  align-items: center;
  gap: 64px;
  padding: 48px 0;
}

.accountHero {
  padding: 32px 0;
}

.eyebrow {
  display: inline-block;
  padding: 5px 14px;
  border-radius: 999px;
  background: white;
  color: var(--siteMuted);
  font-size: 13px;
}

h1 {
  margin: 24px 0;
  font-size: clamp(36px, 4.4vw, 64px);
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -.025em;
}

h1 span { color: var(--siteAccentHover); }
.loginIllustration { display: block; width: min(100%, 380px); height: auto; margin-top: 24px; }

.heroDescription {
  margin: 0;
  color: var(--siteMuted);
  line-height: 1.9;
}

.authRegion {
  display: flex;
  justify-content: center;
  min-width: 0;
}

.authBox {
  width: 100%;
  max-width: 500px;
  min-width: 0;
  box-sizing: border-box;
  padding: clamp(20px, 3vw, 40px);
  border-radius: 28px;
  background: white;
  box-shadow: 0 22px 60px #1d1d1f16;
}

.sectionNumber {
  display: inline-block;
  margin-bottom: 20px;
  padding: 5px 12px;
  border-radius: 999px;
  background: #eaf2fd;
  color: var(--siteAccentHover);
  font-size: 12px;
}

.sectionNumber span { margin-left: 8px; }

h2 {
  margin: 0;
  font-size: 32px;
  font-weight: 500;
}

.formDescription {
  margin: 12px 0 32px;
  color: var(--siteMuted);
  font-size: 14px;
}

.el-alert { margin-bottom: 16px; }

.accountFooter {
  flex-wrap: wrap;
  row-gap: 8px;
  padding-top: 24px;
  border-top: 1px solid var(--siteLine);
  color: var(--siteMuted);
  font-size: 12px;
}

@media (min-width: 1440px) {
  .accountMain { gap: 96px; }
}

@media (max-width: 1024px) {
  .accountMain { grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr); gap: 24px; }
  h1 { font-size: 36px; }
  .heroDescription { font-size: 14px; }
}

@media (max-width: 767px) {
  .accountMain { grid-template-columns: minmax(0, 1fr); gap: 32px; padding: 32px 0; }
  .accountHero { padding: 24px 0; }
  h1 { margin: 16px 0; font-size: clamp(28px, 6.8vw, 36px); }
  .eyebrow { font-size: 12px; }
  .desktopBreak, .sectionNumber, .headerNote, .footerTag { display: none; }
  .authRegion { justify-content: flex-start; padding: 0; border: 0; }
  .authBox { max-width: none; border-radius: 22px; }
  .loginIllustration { width: min(100%, 220px); margin-top: 16px; }
  h2 { font-size: 28px; }
  .formDescription { margin-bottom: 24px; }
}
</style>
