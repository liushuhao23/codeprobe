<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { RouterLink } from 'vue-router'
import { useSiteSettingsStore } from '../store/siteSettingsStore'

const { siteName } = storeToRefs(useSiteSettingsStore())
</script>

<template>
  <RouterLink class="siteBrand" :to="{ name: 'home' }" :aria-label="`${siteName}首页`">
    <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">
      <path d="M7 5h22v20H17l-8 7v-7H7Z" />
      <path d="M14 13a4 4 0 0 1 8 0c0 3-4 3-4 6m0 3v1" />
    </svg>
    <span>{{ siteName }}</span>
    <span class="brandDivider" aria-hidden="true">/</span>
    <span class="brandSub">AI 项目深度问答</span>
  </RouterLink>
</template>

<style scoped>
.siteBrand {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  color: var(--siteText);
  text-decoration: none;
  font-size: 24px;
  font-weight: 650;
  letter-spacing: 2px;
}

.siteBrand:hover { color: var(--siteAccent); }

svg {
  flex: none;
  fill: none;
  stroke: currentColor;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.brandDivider, .brandSub {
  color: var(--siteMuted);
  font-weight: 400;
}

.brandSub {
  font-size: 14px;
  letter-spacing: 0;
}

@media (max-width: 1024px) {
  .brandDivider, .brandSub { display: none; }
}

@media (max-width: 767px) {
  .siteBrand { font-size: 22px; }
}
</style>
