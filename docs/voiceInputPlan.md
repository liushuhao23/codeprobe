# CodeProbe 答题页语音输入方案（PC 扫码 + 手机端 ASR）

状态：待实施。本文只规划「PC 扫码配对 + 手机端语音转文字回传 PC」，不改变当前文字答题、追问、评级、报告和积分规则。

## 1. 首版范围与交互约定

- **核心形态**：在 PC 答题框旁增加「语音输入」按钮。点击后弹出配对二维码（不展示额外的隐私确认弹窗）；用户用手机（微信或系统相机）扫码免登录打开极简手机语音页，点击录音按钮说话，后端调用 ASR 模型解析后，将文字自动传回 PC 当前题的回答框末尾。
- **不断麦长语音续录**：单段最长 60 秒；超过 60 秒未说完时**不断开麦克风**，前端在每段第 50～60 秒的说话停顿处自动切片上传（若持续未停顿则到 60 秒自动切段），后端逐段转写并按段序号严格顺序回传拼接，单次连续录音上限 5 分钟，保证长回答语序连贯。
- **不覆盖、不自动提交**：回传文字追加到 PC 端**此刻**的回答草稿末尾，保留用户在等待期间手动编辑的内容。用户可继续修改文字、再录一段或直接打字，只有手动点击 PC 端「提交回答」才会提交进入下一题。
- **6,000 字符超长保护**：现有回答上限仍为 6,000 字符。若追加后超出上限，保留原草稿不动，在 PC 答题框下方展开临时转写区（支持一键复制和关闭），让用户自行选取需要的部分，绝不静默截断。
- **不做内容**：不做实时流式边说边出字、不做语音通话/回放、不保存原始音频文件。

## 2. 服务选型与环境前提

### 2.1 ASR 模型选型

首选 **硅基流动中国站的 `FunAudioLLM/SenseVoiceSmall`**。截至 2026 年 12 月，官方价格页标为免费，公开转写接口也明确支持。免费不代表不限速、永久免费或所有账号均可调用，上线前需用实际账号确认价格、限速、转写效果（含中英夹杂技术词）及音频留存条款。

| 服务 | 用途 | 与现有系统的关系 |
| --- | --- | --- |
| 硅基流动 `FunAudioLLM/SenseVoiceSmall` | 接收手机端上传的音频分片并返回转写文本 | 仅用于语音输入，使用独立服务端密钥与配置 |
| 现有文本模型配置 | 项目解析、出题、回答分析和报告 | 保持现有配置不变，不共用密钥与模型变量 |

首版不自动切换至其他模型，也不自动切换至付费服务。

参考：[硅基流动模型价格](https://www.siliconflow.cn/pricing) · [公开语音转文字接口](https://docs.siliconflow.cn/docs/api/audio-transcriptions-post)

### 2.2 独立环境变量（避免与现有 `SILICONFLOW_*` 冲突）

现有 `backend/.env.example` 与 `composeProd.yaml` 已将 `SILICONFLOW_*` 用于文本模型，因此语音转写使用完全独立的环境变量前缀：

- `VOICE_ASR_ENABLED=0`：功能总开关，默认关闭；未开启或未配置密钥时 PC 端自动隐藏「语音输入」入口，可随时秒级熔断。
- `VOICE_ASR_BASE_URL=https://api.siliconflow.cn/v1`：语音转写上游基地址。
- `VOICE_ASR_API_KEY=`：独立服务端密钥，绝不回退读取 `SILICONFLOW_API_KEY`，不进入前端、仓库或日志。
- `VOICE_ASR_MODEL=FunAudioLLM/SenseVoiceSmall`：固定识别模型。
- `VOICE_ASR_TIMEOUT_SECONDS=25`：上游调用总超时秒数。
- `VOICE_MOBILE_BASE_URL=`：可选，用于拼接二维码中手机页地址的前缀；未设置时默认取当前请求来源或 `AUTH_APP_ORIGIN`。

### 2.3 域名、HTTPS 与权限前提

- 手机浏览器与微信内置浏览器强制要求 **HTTPS** 才开放麦克风权限（`navigator.mediaDevices.getUserMedia`），且首次录音会弹出系统/浏览器麦克风授权提示（授权后同一域名下通常不再反复弹窗）。
- 线上环境直接复用主站 HTTPS 域名（如 `https://codeprode.cn/m/voice/{pairToken}`），无需新购域名。
- 本地开发自测可在电脑浏览器访问 `http://localhost:5173/m/voice/{pairToken}`（`localhost` 例外放行麦克风）；如需真机扫码测麦克风，可通过临时 HTTPS 转发工具（如 `cloudflared` / `ngrok`）配置到 `VOICE_MOBILE_BASE_URL`。

## 3. 数据库与后端技术方案

不引入 Redis、独立对象存储或 WebSocket 集群，全部复用现有 PostgreSQL（`business` schema）、FastAPI 与 `httpx`。

### 3.1 新增数据表（配套 Alembic 迁移）

1. **`voicePairSessions`（扫码配对会话表）**
   - 核心字段：`pairId`（UUID 主键）、`pairTokenHash`（SHA-256 哈希，唯一索引）、`userId`、`sessionId`、`questionId`、`questionText`、`status`（`active` / `closed` / `expired`）、`mobileConnectedAt`、`expiresAt`（默认 15 分钟）、`createdAt`。
   - 安全约束：明文 `pairToken` 仅在创建时返回给 PC 端生成二维码，服务端不落明文；最小权限仅绑定当前 `sessionId + questionId`，不可用于提交答卷、切题或读取其他用户数据。

2. **`voiceTranscriptChunks`（短期转写分片中转表）**
   - 核心字段：`chunkId`（UUID 主键）、`pairId`（外键级联删除）、`segmentSeq`（整数，与 `pairId` 联合唯一防重）、`transcriptText`、`createdAt`。
   - 仅存短期文本分片，**绝不存储音频二进制**。

### 3.2 HTTP 接口契约

所有接口统一返回 `ErrorResponse` 错误结构并附加 `Cache-Control: no-store`。

| 接口 | 调用方 | 鉴权与校验 | 职责 |
| --- | --- | --- | --- |
| `POST /api/v1/sessions/{sessionId}/voice/pair` | PC 端 | 登录 + `checkOrigin` + 会话归属 + 当前待答题 + 功能开关 | 创建短期配对并失效同会话旧配对，返回 `{ pairId, mobileUrl, expiresAt }` |
| `GET /api/v1/sessions/{sessionId}/voice/pair/{pairId}/chunks?afterSeq=0` | PC 端 | 登录 + 会话与配对归属 | 轻量增量拉取手机连接状态、配对是否有效及 `segmentSeq > afterSeq` 的转写分片 |
| `DELETE /api/v1/sessions/{sessionId}/voice/pair/{pairId}` | PC 端 | 登录 + `checkOrigin` + 归属 | 关闭弹窗或切题时主动失效配对 |
| `GET /api/v1/voice/mobile/{pairToken}` | 手机端 | 校验 `pairTokenHash` 有效、未过期、会话未结束且仍为当前待答题 | 标记 `mobileConnectedAt`，返回当前题目文案、配对状态与剩余有效期 |
| `POST /api/v1/voice/mobile/{pairToken}/transcribe` | 手机端 | 校验 `pairTokenHash` + `checkOrigin` + 题目未切换 + 并发与限频 | 接收 `multipart/form-data`（`segmentSeq`、`audio`），调用硅基流动 ASR，写入分片并返回 `{ segmentSeq, text }` |

同时在 `SessionView` 中补充只读布尔字段 `voiceInputEnabled`，由后端根据 `VOICE_ASR_ENABLED` 与 `VOICE_ASR_API_KEY` 是否就绪计算。

### 3.3 服务端校验、限流与隐私约束

- **音频硬校验**：限制单段上传 ≤ 5 MiB（现有 Nginx `client_max_body_size 6m` 满足要求）；服务端检查 WAV 文件头魔数（`RIFF....WAVE`）并由文件头计算时长（≤ 65 秒，留 5 秒容差），不轻信客户端 `Content-Type`。
- **并发与频率限制**：按 `userId` 限制同一账号最多 1 路进行中的转写请求；复用现有 `consumeAuthBudget`（PostgreSQL 固定窗口）做账户级调用频率限制，防止刷爆免费额度。
- **上游调用与清洗**：调用 `POST {VOICE_ASR_BASE_URL}/audio/transcriptions`，仅传 `file` 与 `model`，不附带用户身份、项目原文或历史问答；对返回的文本清洗可能残留的模型特殊标记（如 `<|...|>`）并做空白规整；空文本返回 `422 VOICE_EMPTY_TRANSCRIPT`。
- **零留存与脱敏日志**：音频字节仅在内存流转并在请求结束时释放；错误日志仅记录 `requestId`、错误码、耗时与音频字节数，不记录音频与转写文本。

### 3.4 后端文件拆分

- 新增 `backend/app/interview/voiceTables.py`：定义 `voicePairSessions`、`voiceTranscriptChunks`。
- 新增 `backend/app/interview/voiceModels.py`：定义请求与响应 Pydantic 模型。
- 新增 `backend/app/interview/voiceService.py`：配置加载、配对管理、WAV 校验、限频并发、硅基流动 ASR 调用与文本清洗。
- 新增 `backend/app/interview/voiceRoutes.py`：挂载 PC 与手机端 5 个路由，在 `backend/main.py` 注册。
- 新增数据库迁移脚本（`backend/migrations/`）。
- 修改 `backend/app/interview/sessionModels.py` 与 `backend/app/interview/sessionService.py`：在 `SessionView` 补充 `voiceInputEnabled`。

## 4. 前端技术方案

### 4.1 跨浏览器音频录制策略（统一 16kHz 单声道 WAV）

为避免 Chrome（`webm/opus`）与 iOS Safari / 微信内置浏览器（`mp4/aac`）容器不统一以及 `MediaRecorder` 切段丢帧的问题，手机端采用 **Web Audio API 录制 PCM 并直接封装为 16kHz 单声道 16-bit WAV**：

- 体积可控：60 秒约 **1.9 MB**，远低于服务端 5 MiB 与网关 6 MiB 限制。
- 无缝续录：从每段第 50 秒起监测连续静音停顿（约 300ms）即切片上传，否则第 60 秒内存级硬切，全程不断麦、0 毫秒丢采样，单次最长 5 分钟。
- 设备释放：点击停止、取消、链接失效或页面卸载时，立即停止所有 `MediaStreamTrack` 释放麦克风并中止未完成请求。

### 4.2 前端依赖与文件拆分

- 新增依赖（`frontend/`）：安装 `qrcode` 与 `@types/qrcode`，在 PC 端纯前端生成二维码。
- 新增 `frontend/src/api/voiceApi.ts`：封装 PC 配对/轮询/关闭与手机端查询/上传转写接口及错误模型。
- 新增 `frontend/src/pages/interview/audioRecorder.ts`：封装 16kHz 单声道 WAV 录音、静音停顿自动切段、计时与麦克风释放逻辑。
- 新增 `frontend/src/pages/interview/voiceQrDialog.vue`：PC 端二维码弹窗组件，展示二维码、手机连接状态与已接收段数，以 1.5 秒间隔增量轮询并向父组件 emit 新分片；切题、提交或关闭时自动失效配对并停止轮询。
- 新增 `frontend/src/pages/interview/mobileVoicePage.vue`：手机端极简语音页（新增路由 `/m/voice/:pairToken`），仅包含：顶部当前题目文案（可折叠）、中间大录音按钮与计时/转写状态、下方本次已传回 PC 的文字记录。
- 修改 `frontend/src/pages/interview/interviewSessionPage.vue`：
  - 当 `session.voiceInputEnabled` 为真时，在答题框操作区展示「语音输入」按钮并接入 `VoiceQrDialog`。
  - 接收分片时校验 `questionId === currentQuestionId` 且会话未结束；按 `segmentSeq` 顺序追加到此刻 `answerText`；超过 6,000 字时保留原草稿并展示临时可复制区域。
- 修改 `frontend/src/router/index.ts`：注册 `/m/voice/:pairToken` 路由（免登录访问，凭 `pairToken` 校验）。

## 5. 主要调用链

```
PC 答题页点击「语音输入」
  → POST /api/v1/sessions/{sessionId}/voice/pair 生成短期配对
  → PC 弹窗渲染二维码并启动 1.5s 增量轮询（GET .../chunks）
  → 手机扫码打开 /m/voice/{pairToken}
  → GET /api/v1/voice/mobile/{pairToken} 校验并展示当前题目、标记手机已连接
  → 手机点击录音（Web Audio 16kHz WAV，超 60s 在停顿处自动切片续录）
  → POST /api/v1/voice/mobile/{pairToken}/transcribe
  → 后端校验配对/WAV/限频 → 调用硅基流动 SenseVoiceSmall → 清洗并写入分片表
  → PC 轮询拉取新分片 → 核对当前 questionId → 按序追加到此刻回答草稿（超 6,000 字展开可复制区）
  → 用户在 PC 修改并手动点击「提交回答」→ 走原有诊断与报告流程
```

## 6. 实施顺序与验收方式

1. **后端表结构、迁移与语音配对/ASR 服务实现**
   - 验证方式：执行 Alembic 迁移，编写并运行后端单元测试与接口测试，覆盖未登录、跨账号越权配对、过期/切题 `pairToken` 拒绝、非 WAV/超大文件/超长音频拦截、并发与限频、ASR Mock 转写清洗及按 `segmentSeq` 增量拉取，确认绝不写答卷、不推进诊断图、不扣积分。
2. **前端二维码弹窗、手机端 WAV 录音页与 PC 回填接入**
   - 验证方式：在 `frontend/` 执行 `npm run build`（`vue-tsc --noEmit && vite build`），确认类型检查与生产构建零报错。
3. **真实硅基流动密钥与真机联调验收**
   - 验证方式：配置 `VOICE_ASR_ENABLED=1` 与独立 `VOICE_ASR_API_KEY`，使用手机扫码实测普通录音、超过 60 秒不断麦续录、中英技术词识别效果、切题后迟到响应丢弃、等待期间 PC 手打草稿保留、6,000 字符超长保护，以及最终手动提交进入诊断与报告全流程。
