<script setup lang="ts">
import IcpFilingLink from './icpFilingLink.vue'

/**
 * 全站通用页脚组件：
 * 默认用于常规纵向流式页面底部；传入 compact 时用于全屏工作台底栏。
 */
const { compact = false } = defineProps<{
  compact?: boolean
}>()
</script>

<template>
  <footer class="siteFooter" :class="{ isCompact: compact }">
    <div class="siteFooterInner">
      <IcpFilingLink />
    </div>
  </footer>
</template>

<style scoped>
.siteFooter {
  margin-top: auto;
  width: 100%;
  box-sizing: border-box;
  padding: 16px 24px 20px;
  border-top: 1px solid var(--siteLine, #e1e1e6);
  color: var(--siteMuted, #6e6e73);
  font-size: 12px;
  line-height: 1.5;
}

.siteFooterInner {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 8px 16px;
  max-width: 1120px;
  margin-inline: auto;
}

.siteFooter.isCompact {
  margin-top: 0;
  padding: 8px 24px;
  background: var(--od-surface, #ffffff);
  border-top-color: var(--od-border, #e5eaf3);
  color: var(--od-ink-3, #6e6e73);
}

.siteFooter.isCompact .siteFooterInner {
  max-width: none;
}

@media (max-width: 640px) {
  .siteFooter {
    padding: 14px 16px 18px;
  }

  .siteFooter.isCompact {
    padding: 10px 16px;
  }
}
</style>
