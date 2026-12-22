<script setup lang="ts">
import mpsFilingIcon from '../assets/mpsFilingIcon.png'

/** 工信部 ICP 备案与公安网安备案的文案及官方查询链接。 */
const icpRecordNumber = '京ICP备2026088625号'
const miitUrl = 'https://beian.miit.gov.cn/'
const mpsRecordNumber = '京公网安备11010502064818号'
const mpsUrl = 'https://beian.mps.gov.cn/#/query/webSearch?code=11010502064818'
</script>

<template>
  <span class="filingGroup">
    <a
      class="icpFilingLink"
      :href="miitUrl"
      target="_blank"
      rel="noopener noreferrer"
    >
      {{ icpRecordNumber }}
    </a>
    <span class="mpsFilingItem">
      <img
        class="mpsFilingIcon"
        :src="mpsFilingIcon"
        alt=""
        width="14"
        height="16"
      />
      <a
        class="icpFilingLink"
        :href="mpsUrl"
        rel="noreferrer"
        target="_blank"
      >{{ mpsRecordNumber }}</a>
    </span>
  </span>
</template>

<style scoped>
.filingGroup {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 6px 14px;
}

.mpsFilingItem {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}

.mpsFilingIcon {
  display: block;
  width: 14px;
  height: 16px;
  flex: none;
}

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
