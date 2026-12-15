<script setup lang="ts">
import { ElButton } from 'element-plus'
import projectIllustration from '../../assets/projectIllustration.svg'

defineProps<{ isLoading: boolean; canImportResume: boolean; privacyNotice: string }>()

const emit = defineEmits<{ start: [mode: 'manual' | 'resume'] }>()
</script>

<template>
  <section class="introPanel" aria-labelledby="projectIntroTitle">
    <div class="introCopy">
      <p class="introKicker">上传简历</p>
      <h1 id="projectIntroTitle">从你的简历开始</h1>
      <p v-if="canImportResume">上传 PDF 简历，系统会自动提取其中的项目经历，供你核对并开启深度技术诊断。</p>
      <p v-else>登录后即可上传 PDF 简历，自动提取项目经历并开启深度技术诊断。</p>
      <div class="introActions">
        <ElButton
          type="primary"
          class="projectPrimary startButton"
          :disabled="isLoading || !canImportResume"
          @click="emit('start', 'resume')"
        >
          上传 PDF 简历
          <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 15V4m-4 4 4-4 4 4M5 15v3a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-3" fill="none" stroke="currentColor" stroke-width="1.5" />
          </svg>
        </ElButton>
      </div>
    </div>

    <div class="introIllustration">
      <img :src="projectIllustration" alt="" width="320" height="240" />
    </div>

    <section class="introGuide" aria-labelledby="projectGuideTitle">
      <header>
        <h2 id="projectGuideTitle">填写参考</h2>
        <p>可以照着示例写，也可以粘贴没有字段标题的一段话。</p>
      </header>
      <div class="introGuideGrid">
        <div class="introReference">
          <h3>项目经历示例</h3>
          <dl>
            <div><dt>项目名称：</dt><dd>订单管理平台</dd></div>
            <div><dt>项目描述：</dt><dd>将分散的订单查询与处理集中到一个后台。</dd></div>
            <div><dt>技术栈：</dt><dd>Vue 3、TypeScript</dd></div>
            <div><dt>个人职责：</dt><dd>负责订单检索和筛选，梳理异常状态并补充测试。</dd></div>
            <div><dt>项目成果：</dt><dd>客服可在同一页面定位和处理异常订单。</dd></div>
          </dl>
        </div>
        <aside aria-labelledby="projectTipsTitle">
          <h3 id="projectTipsTitle">写清这两点</h3>
          <ul>
            <li><strong>职责写自己的贡献</strong><p>区分团队做了什么、你负责哪一部分。</p></li>
            <li><strong>成果写可验证的变化</strong><p>有数据就写前后对比；没有数据，就写实际交付或验证方式。</p></li>
          </ul>
        </aside>
      </div>
    </section>

    <p class="introPrivacy">{{ privacyNotice }}</p>
  </section>
</template>

<style scoped>
.introPanel {
  --introColumns: minmax(0, 1.08fr) minmax(0, .92fr);
  --introInset: clamp(22px, 3vw, 44px);
  display: grid;
  grid-template-columns: var(--introColumns);
  align-items: center;
  column-gap: clamp(20px, 4vw, 64px);
}

.introCopy { padding: 10px var(--introInset); }
.introCopy p, .introGuide p, dd { color: var(--siteMuted); }
.introCopy .introKicker {
  display: inline-block;
  margin: 0;
  padding: 7px 16px;
  border-radius: 999px;
  background: white;
  box-shadow: 0 1px 2px #1d1d1f0d;
  color: var(--siteAccentHover);
  font-size: 13px;
  font-weight: 600;
  letter-spacing: .05em;
}
.introCopy h1 { margin: 18px 0 12px; font-size: clamp(28px, 3.8vw, 54px); line-height: 1.14; letter-spacing: -.025em; }
.introCopy h1 + p { max-width: 34em; margin: 0; }
.introActions { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 26px; }
.startButton.el-button { min-height: 50px; padding-inline: 26px; }
.manualButton.el-button {
  --el-button-bg-color: transparent;
  --el-button-text-color: var(--siteText);
  --el-button-hover-bg-color: #e8e8ed;
  --el-button-hover-text-color: var(--siteText);
  --el-button-hover-border-color: var(--siteMuted);
}
.startButton svg { margin-left: 8px; }

.introIllustration { display: grid; place-items: center; min-width: 0; }
.introIllustration img {
  display: block;
  width: min(100%, clamp(260px, 37vh, 420px));
  height: auto;
  filter: drop-shadow(0 18px 28px #0071e31a);
}

.introGuide { grid-column: 1 / -1; padding-top: 14px; }
.introGuide header { text-align: center; }
.introGuide h2 { margin: 0; font-size: clamp(24px, 2.4vw, 30px); line-height: 1.3; }
.introGuide header p { margin: 6px 0 18px; }
.introGuideGrid { display: grid; grid-template-columns: var(--introColumns); gap: 20px; }
.introReference, .introGuideGrid aside {
  padding: clamp(15px, 2.25vh, 28px) clamp(18px, 2.6vw, 32px);
  border-radius: 20px;
  background: white;
  box-shadow: var(--projectShadow);
}
.introGuideGrid h3 { margin: 0 0 10px; font-size: 17px; }
dl, dd, li p { margin: 0; }
dl > div { display: grid; grid-template-columns: 5em minmax(0, 1fr); gap: 8px; }
dl div + div, li + li { margin-top: 5px; }
dt { font-weight: 600; }
ul { margin: 0; padding-left: 20px; }
li::marker { color: var(--siteAccent); }

.introPrivacy { display: none; }
@media (min-width: 1024px) {
  .introPanel { flex: 1; grid-template-rows: minmax(min-content, auto) auto max-content; }
  .introPrivacy {
    display: block;
    grid-column: 1 / -1;
    margin: 18px 0 0;
    color: var(--siteMuted);
    font-size: 13px;
  }
}

@media (max-width: 640px) {
  .introPanel { --introColumns: minmax(0, 1fr); }
  .introCopy { padding-inline: 0; }
  .introIllustration { grid-row: 1; }
  .introIllustration img { width: min(100%, 240px); }
}
</style>
