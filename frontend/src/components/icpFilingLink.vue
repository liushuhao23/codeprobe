<script setup lang="ts">
/** 工信部 ICP 备案号文案与官网链接地址。 */
const icpRecordNumber = '京ICP备2026088625号'
const miitUrl = 'https://beian.miit.gov.cn/'
</script>

<template>
  <a
    class="icpFilingLink"
    :href="miitUrl"
    target="_blank"
    rel="noopener noreferrer"
  >
    {{ icpRecordNumber }}
  </a>
</template>

<style scoped>
.icpFilingLink {
  color: inherit;
  text-decoration: none;
  white-space: nowrap;
  transition: color 0.15s ease;
}

.icpFilingLink:hover,
.icpFilingLink:focus-visible {
  color: var(--siteText, #1d1d1f);
  text-decoration: underline;
  text-underline-offset: 3px;
}

.icpFilingLink:focus-visible {
  outline: 2px solid var(--siteAccent, #0071e3);
  outline-offset: 3px;
  border-radius: 3px;
}
</style>
