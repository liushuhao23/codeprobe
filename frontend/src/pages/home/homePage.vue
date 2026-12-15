<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { computed, onMounted, shallowRef } from 'vue'
import { RouterLink } from 'vue-router'
import IcpFilingLink from '../../components/icpFilingLink.vue'
import SiteBrand from '../../components/siteBrand.vue'
import { useAuthStore } from '../../store/authStore'
import { useSiteSettingsStore } from '../../store/siteSettingsStore'

const authStore = useAuthStore()
const { user, loadError } = storeToRefs(authStore)
const { siteName } = storeToRefs(useSiteSettingsStore())
const isCheckingSession = shallowRef(true)
const isSignedIn = computed(() => Boolean(user.value) && !loadError.value)
const accountTarget = computed(() => ({ name: isSignedIn.value ? 'projects' : 'auth' }))
const accountLabel = computed(() => isSignedIn.value ? '进入项目' : loadError.value ? '账号入口' : '登录')

// 每次进入首页都重新确认会话，确认前不使用上次访问留下的状态。
onMounted(async () => {
  await authStore.restoreUser()
  isCheckingSession.value = false
})

const previewTurns = [
  {
    question: '为什么选轮询，而不是 WebSocket？',
    answer: '订单状态变化不频繁，也不要求实时推送，所以先用轮询，接入更简单。页面切到后台时暂停轮询，避免发无用请求。',
  },
  {
    question: '如果上一次请求还没结束，怎么避免重复请求？',
    answer: '等当前请求结束后，再安排下一次轮询。切回页面时也先检查有没有请求正在进行，有的话就等它返回。',
  },
  {
    question: '什么情况下，你会改用 WebSocket？',
    answer: '如果状态更新变频繁，用户又需要立刻看到变化，我会先验证轮询的延迟和请求量。两者难以兼顾时，再考虑改用 WebSocket，并处理断线重连和状态补查。',
  },
]

const features = [
  {
    caption: '以经历为起点',
    title: '上传简历',
    description: '上传你的 PDF 简历，自动提取项目经历，让后续问答围绕真实经历展开。',
  },
  {
    caption: '让问题有依据',
    title: '聚焦项目',
    description: '从项目背景、技术选型到个人职责，找到值得深入讨论的细节。',
  },
  {
    caption: '把思路讲清楚',
    title: 'AI 深度问答',
    description: '围绕项目经历继续追问，梳理方案背后的判断、取舍与实现过程。',
  },
]
</script>

<template>
  <div class="sitePage productTheme homePage">
    <a class="skipLink" href="#mainContent">跳至主要内容</a>
    <header class="homeHeader">
      <SiteBrand />
      <nav class="homeNav" aria-label="主导航">
        <RouterLink :to="{ name: 'home', query: $route.query, hash: '#features' }" class="navIntro">功能介绍</RouterLink>
        <RouterLink
          v-if="!isCheckingSession"
          :class="isSignedIn ? 'projectsLink' : 'loginLink'"
          :to="accountTarget"
        >
          <span>{{ accountLabel }}</span>
        </RouterLink>
      </nav>
    </header>

    <main id="mainContent" tabindex="-1">
      <section class="homeHero" aria-labelledby="homeTitle">
        <div class="heroCopy">
          <p class="homeEyebrow"><span class="statusDot" aria-hidden="true"></span>从你的经历出发，让每一次问答更有针对性</p>
          <h1 id="homeTitle">让每一段项目经历，<br /><span>经得起深入追问。</span></h1>
          <p class="homeDescription">
            {{ siteName }}是一款围绕项目经历的 AI 问答工具。<br class="wideBreak" />
            上传你的简历，围绕真实项目经历，梳理技术选择、实现过程与个人贡献。
          </p>
          <div class="heroActions">
            <component
              :is="isCheckingSession ? 'button' : RouterLink"
              :to="isCheckingSession ? undefined : accountTarget"
              :disabled="isCheckingSession || undefined"
              :type="isCheckingSession ? 'button' : undefined"
              class="startLink"
            >
              <span>开始使用</span>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14m-6-6 6 6-6 6" /></svg>
            </component>
            <RouterLink :to="{ name: 'home', query: $route.query, hash: '#features' }" class="learnLink">
              <span>了解功能</span>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14m-6-6 6 6 6-6" /></svg>
            </RouterLink>
          </div>
          <p class="startNote">{{ !isCheckingSession && !isSignedIn && !loadError ? '登录后开始 · ' : '' }}基于你简历中的项目经历</p>
        </div>
        <div class="heroPreview">
          <figure class="productPreview" aria-labelledby="previewTitle">
            <figcaption id="previewTitle">
              <span class="windowLights" aria-hidden="true"><i></i><i></i><i></i></span>
              {{ siteName }} · AI 深度问答示例
            </figcaption>
            <ul class="previewChat" role="list">
              <template v-for="turn in previewTurns" :key="turn.question">
                <li class="previewQuestion">
                  <p class="previewRole"><span class="previewDot" aria-hidden="true"></span>AI 提问</p>
                  <p class="previewMessage">{{ turn.question }}</p>
                </li>
                <li class="previewAnswer">
                  <p class="previewRole">我的回答</p>
                  <p class="previewMessage">{{ turn.answer }}</p>
                </li>
              </template>
            </ul>
          </figure>
          <p class="heroSignature">不止问「做过什么」，更问「为什么」</p>
        </div>
      </section>

      <section id="features" class="features" tabindex="-1" aria-labelledby="featuresTitle">
        <div class="sectionHeading">
          <div>
            <p class="sectionEyebrow">使用方式</p>
            <h2 id="featuresTitle">从经历出发，向项目深处。</h2>
          </div>
          <p class="sectionDescription">不从千篇一律的问题开始，<br />而从你写下的每一段经历开始。</p>
        </div>
        <ol class="featureGrid">
          <li v-for="(feature, index) in features" :key="feature.title" class="featureItem">
            <div class="featureTop">
              <span class="stepNumber" aria-hidden="true">0{{ index + 1 }}</span>
              <span class="stepCaption">{{ feature.caption }}</span>
            </div>
            <h3>{{ feature.title }}</h3>
            <p>{{ feature.description }}</p>
          </li>
        </ol>
      </section>
    </main>

    <footer class="homeFooter">
      <span>{{ siteName }} · 让项目经历经得起追问</span>
      <IcpFilingLink />
      <span>AI 深度问答尚未开放</span>
    </footer>
  </div>
</template>

<style scoped>
.sitePage.homePage {
  --siteLine: #d2d2d7;
  --siteControlBorder: #c7c7cc;
  --siteMuted: #6e6e73;
  --siteShadow: none;
  max-width: none;
  padding: 32px max(64px, calc((100% - 1536px) / 2)) 24px;
  background:
    radial-gradient(72% 58% at 50% -8%, #0071e31f, transparent 72%),
    radial-gradient(48% 52% at 6% 0%, #0071e30d, transparent 74%),
    radial-gradient(48% 52% at 94% 0%, #0071e30d, transparent 74%);
  background-size: 100% min(980px, 118vh);
  background-repeat: no-repeat;
  background-color: #f5f5f7;
  font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", system-ui, sans-serif;
  line-height: 1.7;
}
.homePage main { flex: 1; }

.homeHeader, .homeNav, .homeFooter {
  display: flex;
  align-items: center;
}

.homeHeader, .homeFooter {
  justify-content: space-between;
  gap: 16px;
}

.homeNav { gap: 28px; }

.homeNav a {
  display: flex;
  align-items: center;
  min-height: 44px;
  color: var(--siteMuted);
  font-size: 15px;
  text-decoration: none;
}
.homeNav a:hover { color: var(--siteText); }
.homeNav .loginLink {
  box-sizing: border-box;
  padding: 8px 22px;
  border: 1.5px solid var(--siteControlBorder);
  border-radius: 999px;
  color: var(--siteText);
  font-weight: 600;
}
.homeNav .loginLink:hover { background: #e8e8ed; border-color: var(--siteMuted); }
.homeNav .projectsLink {
  font-weight: 600;
  color: var(--siteAccentHover);
}
.homeNav .projectsLink:is(:hover, :focus-visible) {
  color: var(--siteAccentHover);
  text-decoration: underline;
  text-underline-offset: 4px;
}

.homeHero { padding: 60px 0 48px; text-align: center; }
.heroCopy { max-width: 900px; margin-inline: auto; }

.homeEyebrow {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  padding: 8px 18px;
  border: 1px solid var(--siteLine);
  border-radius: 999px;
  background: white;
  color: var(--siteMuted);
  font-size: 13px;
  letter-spacing: .03em;
}
.statusDot, .previewDot {
  width: 7px;
  height: 7px;
  flex: none;
  border-radius: 50%;
  background: var(--siteAccent);
}

h1 {
  margin: 26px 0 22px;
  font-size: clamp(44px, 5.4vw, 78px);
  font-weight: 600;
  line-height: 1.1;
  letter-spacing: -.028em;
}

h1 span { color: var(--siteAccentHover); }

.homeDescription {
  max-width: 600px;
  margin: 0 auto;
  color: var(--siteMuted);
  font-size: 17px;
  line-height: 1.8;
  text-wrap: pretty;
}

.heroActions {
  display: flex;
  justify-content: center;
  flex-wrap: wrap;
  align-items: center;
  gap: 24px;
  margin-top: 28px;
}

.heroActions > * {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  padding-inline: 4px;
  font: inherit;
  text-decoration: none;
  white-space: nowrap;
}

.heroActions a:is(:hover, :focus-visible) span { text-decoration: underline; text-underline-offset: 4px; }

.heroActions svg {
  width: 16px;
  height: 16px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.5;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.startLink {
  color: var(--siteAccentHover);
}
.heroActions .startLink {
  font-size: 18px;
  font-weight: 600;
}
.startLink:disabled {
  border: 0;
  background: none;
  color: var(--siteMuted);
}
.heroActions .learnLink { color: var(--siteMuted); font-size: 15px; }

.startNote { margin: 18px 0 0; color: var(--siteMuted); font-size: 12.5px; letter-spacing: .03em; }

.productPreview {
  box-sizing: border-box;
  position: relative;
  width: min(94%, 760px);
  margin: 72px auto 0;
  overflow: hidden;
  border: 1px solid var(--siteLine);
  border-radius: 22px;
  background: linear-gradient(180deg, white, var(--siteSurface));
  box-shadow: 0 40px 90px #0000001f, inset 0 1px white;
  text-align: left;
}
.productPreview::before {
  content: "";
  position: absolute;
  inset: -40% -20% auto;
  height: 70%;
  background: radial-gradient(40% 60% at 50% 0%, #0071e31a, transparent 70%);
  pointer-events: none;
}
.productPreview figcaption {
  display: flex;
  align-items: center;
  gap: 18px;
  padding: 16px 20px;
  border-bottom: 1px solid var(--siteLine);
  color: var(--siteMuted);
  font-size: 13px;
  letter-spacing: .02em;
}
.windowLights { display: inline-flex; gap: 8px; }
.windowLights i { width: 11px; height: 11px; border-radius: 50%; background: #ff5f57; }
.windowLights i:nth-child(2) { background: #febc2e; }
.windowLights i:nth-child(3) { background: #28c840; }
.previewChat {
  box-sizing: border-box;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 18px;
  margin: 0;
  padding: 22px 26px 28px;
  list-style: none;
  font-size: 15px;
}
.previewChat li {
  padding: 16px 18px;
  border: 1px solid var(--siteLine);
  border-radius: 16px;
  background: #f5f5f7;
}
.previewRole {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 8px;
  color: var(--siteMuted);
  font-size: 13px;
  font-weight: 600;
}
.previewMessage { margin: 0; line-height: 1.75; overflow-wrap: anywhere; }
.previewQuestion .previewMessage { font-weight: 600; }
.previewAnswer + .previewQuestion { margin-top: 10px; }
.previewChat .previewAnswer {
  border-color: #cfe2f7;
  background: #eaf2fd;
}
.previewAnswer .previewRole { color: var(--siteAccentHover); }
.previewDot { width: 8px; height: 8px; }
.heroSignature { margin: 22px 0 0; color: var(--siteMuted); font-size: 13px; letter-spacing: .08em; }

.features { margin-top: 108px; scroll-margin-top: 24px; }

.sectionHeading {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 40px;
  margin-bottom: 40px;
}
.sectionEyebrow { margin: 0 0 12px; color: var(--siteAccentHover); font-size: 12px; letter-spacing: .16em; }
.sectionHeading h2 { margin: 0; font-size: clamp(28px, 3.4vw, 44px); line-height: 1.25; letter-spacing: -.02em; }
.sectionDescription { max-width: 24em; margin: 0; color: var(--siteMuted); font-size: 14px; line-height: 1.85; text-align: right; }

.featureGrid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 20px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.featureItem {
  min-width: 0;
  padding: 36px 32px 40px;
  border: 1px solid var(--siteLine);
  border-radius: 20px;
  background: white;
  box-shadow: inset 0 1px white;
}
.featureTop { display: flex; align-items: baseline; gap: 14px; }
.stepNumber { color: var(--siteAccentHover); font-size: 13px; font-weight: 600; }
.stepCaption { color: var(--siteMuted); font-size: 12px; letter-spacing: .06em; }
.featureItem h3 { margin: 20px 0 12px; font-size: 24px; line-height: 1.3; }
.featureItem p { max-width: 30em; margin: 0; color: var(--siteMuted); font-size: 15px; line-height: 1.85; }

.homeFooter {
  flex-wrap: wrap;
  row-gap: 8px;
  margin-top: 88px;
  padding-top: 24px;
  border-top: 1px solid var(--siteLine);
  color: var(--siteMuted);
  font-size: 13px;
  letter-spacing: .02em;
}

.skipLink {
  position: absolute;
  z-index: 1;
  top: 8px;
  left: 8px;
  padding: 12px 20px;
  transform: translateY(-180%);
  background: var(--siteAccent);
  color: #fff;
}

.skipLink:focus { transform: none; }

@media (min-width: 1025px) {
  .productPreview { width: min(94%, 1120px); }
  .productPreview figcaption { padding: 18px 28px; }
  .previewChat {
    max-width: 856px;
    margin-inline: auto;
    gap: 24px;
    padding: 40px 32px;
    font-size: 17px;
  }
  .previewChat li { padding: 22px 26px; }
  .previewQuestion { margin-right: 12%; }
  .previewAnswer { margin-left: 12%; }
}

@media (min-width: 1440px) {
  .heroCopy { max-width: 1280px; }
  .heroCopy h1 { font-size: clamp(56px, 4.2vw, 68px); }
  .heroCopy h1 br { display: none; }
}

@media (max-width: 1024px) {
  .sitePage.homePage { padding: 28px 32px 20px; }
  .homeHero { padding-top: 56px; }
  h1 { font-size: clamp(40px, 6.6vw, 64px); }
  .features { margin-top: 80px; }
  .featureItem { padding: 30px 26px 34px; }
}

@media (max-width: 767px) {
  .sitePage.homePage { padding: 20px 20px 16px; }
  .homeNav .navIntro, .wideBreak, .sectionDescription br { display: none; }
  .homeHero { padding-top: 44px; }
  h1 { margin: 20px 0 18px; font-size: clamp(34px, 11vw, 52px); line-height: 1.12; text-wrap: balance; }
  .homeEyebrow { gap: 8px; padding: 7px 14px; font-size: 12px; }
  .homeDescription { font-size: 15px; }
  .heroActions { margin-top: 24px; gap: 16px; }
  .productPreview { width: 100%; margin-top: 52px; border-radius: 18px; }
  .previewChat { padding: 18px 16px 24px; font-size: 14px; }
  .features { margin-top: 64px; }
  .sectionHeading { display: grid; gap: 14px; margin-bottom: 24px; }
  .sectionDescription { text-align: left; }
  .featureGrid { grid-template-columns: minmax(0, 1fr); gap: 14px; }
  .featureItem { padding: 28px 24px 30px; }
  .featureItem h3 { font-size: 21px; }
  .homeFooter { margin-top: 56px; }
}

@media (prefers-reduced-motion: no-preference) {
  .homeNav .projectsLink span { position: relative; }
  .homeNav .projectsLink span::after {
    content: "";
    position: absolute;
    inset: auto 0 -2px;
    height: 1px;
    background: currentColor;
    transform: scaleX(0);
    transform-origin: left;
    transition: transform .18s ease-out;
  }
  .homeNav .projectsLink:is(:hover, :focus-visible) { text-decoration: none; }
  .homeNav .projectsLink:is(:hover, :focus-visible) span::after { transform: scaleX(1); }
  .heroActions svg { transition: transform .18s ease-out; }
  .heroActions a.startLink:is(:hover, :focus-visible) svg { transform: translateX(4px); }
  .heroActions .learnLink:is(:hover, :focus-visible) svg { transform: translateY(4px); }
  .previewDot { animation: previewPulse 2.2s ease-in-out infinite; }
}
@keyframes previewPulse {
  0%, 100% { opacity: .45; }
  50% { opacity: 1; }
}

</style>
