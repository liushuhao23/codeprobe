<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { useSiteSettingsStore } from '../store/siteSettingsStore'

defineProps<{ compactOnMobile?: boolean }>()

const { siteName } = storeToRefs(useSiteSettingsStore())
const steps = ['上传简历', '确认亮点', '深入追问']
</script>

<template>
  <figure class="projectFlow" :class="{ compactFlow: compactOnMobile }">
    <svg class="flowDrawing" viewBox="0 0 560 144" width="560" height="144" aria-hidden="true">
      <g fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
        <path class="flowTrack" d="M130 72h100m100 0h100" />
        <path class="flowArrow" d="m188 68 4 4-4 4m200-8 4 4-4 4" />
        <g class="flowNode">
          <rect x="30" y="22" width="100" height="100" rx="8" />
          <path d="M63 49h22l12 12v35H63ZM85 49v13h12M72 73h16M72 82h12" />
        </g>
        <g class="flowNode">
          <rect x="230" y="22" width="100" height="100" rx="8" />
          <path d="M266 51h28v16h-28ZM254 84h18v12h-18ZM288 84h18v12h-18ZM280 67v9m-17 8v-8h34v8" />
        </g>
        <g class="flowNode">
          <rect x="430" y="22" width="100" height="100" rx="8" />
          <path d="M457 52h46v32h-22l-13 11V84h-11ZM470 63h20m-20 10h12" />
        </g>
        <path class="flowDetail" d="M16 28v-8h8m112 0h8v8m72 0v-8h8m112 0h8v8m72 0v-8h8m112 0h8v8M24 124h-8v-8m128 0v8h-8m88 0h-8v-8m128 0v8h-8m88 0h-8v-8m128 0v8h-8" />
      </g>
    </svg>
    <figcaption>
      <ol class="flowLabels" :aria-label="`${siteName}使用流程`">
        <li v-for="(step, index) in steps" :key="step">
          <span v-if="compactOnMobile" aria-hidden="true">0{{ index + 1 }}</span>{{ step }}
        </li>
      </ol>
    </figcaption>
  </figure>
</template>

<style scoped>
.projectFlow {
  width: 100%;
  max-width: 560px;
  margin: 32px 0 0;
  color: #607797;
}

.flowDrawing {
  display: block;
  width: 100%;
  height: auto;
}

.flowTrack {
  stroke-dasharray: 10 6;
  stroke-linecap: butt;
  animation: streamLine 3s linear infinite;
}

.flowArrow { animation: moveArrow 3s linear infinite; }
.flowDetail { stroke: #9cacc2; }
.flowNode { fill: #fff; }
.flowNode:hover { stroke: var(--siteAccent); }

.flowLabels {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
  text-align: center;
  color: var(--siteText);
  font-size: 14px;
}

.compactFlow .flowLabels { font-size: 12px; }
.flowLabels span { margin-right: 8px; color: #607797; font-family: monospace; }

@keyframes streamLine { to { stroke-dashoffset: -32; } }
@keyframes moveArrow {
  0% { transform: translateX(-16px); opacity: 0; }
  12%, 88% { opacity: 1; }
  100% { transform: translateX(16px); opacity: 0; }
}

@media (max-width: 767px) {
  .projectFlow { margin-top: 24px; }
  .compactFlow .flowDrawing { display: none; }
}

@media (prefers-reduced-motion: reduce) {
  .flowTrack, .flowArrow { animation: none; }
}
</style>
