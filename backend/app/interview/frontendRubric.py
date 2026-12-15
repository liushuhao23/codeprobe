"""前端工程师三档经验阶梯考察标准库（Rubric），按版本号不可变演进。"""

from dataclasses import dataclass
from typing import Literal

SeniorityBand = Literal["mid_2_5", "senior_5_10", "staff_10_plus"]
rubricVersion = "frontend-v1"
seniorityOrder: tuple[SeniorityBand, ...] = ("mid_2_5", "senior_5_10", "staff_10_plus")


@dataclass(frozen=True)
class RubricLevelSpec:
    """某一经验档位下的核心聚焦点、证据信号、常见误解与兜底题。"""

    focus: str
    targetSignals: tuple[str, ...]
    commonPitfalls: tuple[str, ...]
    followupAngles: tuple[str, ...]
    fallbackQuestion: str


@dataclass(frozen=True)
class RubricCriterion:
    """单个前端技术领域的完整考察标准。"""

    criterionId: str
    name: str
    keywords: tuple[str, ...]
    levels: dict[SeniorityBand, RubricLevelSpec]


def makeLevel(
    focus: str,
    targetSignals: tuple[str, ...],
    commonPitfalls: tuple[str, ...],
    followupAngles: tuple[str, ...],
    fallbackQuestion: str,
) -> RubricLevelSpec:
    """创建不可变档位规格对象。"""
    return RubricLevelSpec(
        focus=focus,
        targetSignals=targetSignals,
        commonPitfalls=commonPitfalls,
        followupAngles=followupAngles,
        fallbackQuestion=fallbackQuestion,
    )


frontendRubricList: tuple[RubricCriterion, ...] = (
    RubricCriterion(
        criterionId="frontend.component",
        name="组件抽象与复用设计",
        keywords=("组件", "封装", "组件库", "表单", "弹窗", "插槽", "低代码", "ui", "复用", "表格"),
        levels={
            "mid_2_5": makeLevel(
                focus="组件职责拆分、受控/非受控边界、插槽与 Props API 设计",
                targetSignals=(
                    "能说清抽象边界：哪些逻辑内聚在组件内，哪些通过 Props/插槽/事件交给调用方",
                    "考虑了边界状态与清理（如表单校验联动、定时器销毁、异步竞态）",
                    "能举例说明复用前后的代码简化或接入成本变化",
                ),
                commonPitfalls=(
                    "把大量业务逻辑硬编码在通用组件内，导致 Props 膨胀成几十个开关",
                    "只说用了组件库，说不清自己二次封装解决了什么痛点",
                ),
                followupAngles=("抽象边界与 API 设计", "异常状态与生命周期清理", "复用扩展与副作用"),
                fallbackQuestion="你在这个项目中封装了复用组件，当时是怎么划分通用逻辑和业务差异的？遇到调用方定制需求时怎么避免 Props 膨胀？",
            ),
            "senior_5_10": makeLevel(
                focus="企业级组件库架构、跨框架/主题扩展与向后兼容治理",
                targetSignals=(
                    "能对比不同抽象模式（组合式 Hook、Renderless、Schema 驱动）的取舍理由",
                    "设计了样式隔离、主题令牌（Design Token）或无障碍/键盘交互约束",
                    "有版本升级、破坏性变更迁移和文档/单测保障机制",
                ),
                commonPitfalls=(
                    "过度设计抽象层，导致业务同学排查和二开成本高于直接重写",
                    "缺少版本兼容策略，升级组件库频繁破坏存量页面",
                ),
                followupAngles=("抽象模式选型取舍", "样式/主题与向后兼容", "团队推广与质量保障"),
                fallbackQuestion="在组件库或通用基础组件演进中，你是如何权衡封装灵活度与接入复杂度的？如果发生 API 破坏性变更怎么保障存量业务平滑升级？",
            ),
            "staff_10_plus": makeLevel(
                focus="多团队资产沉淀、研发效能度量与长期维护成本控制",
                targetSignals=(
                    "能评估自研组件体系与开源生态的长期 ROI 和维护人力成本",
                    "建立了跨业务线共建治理机制（RFC 评审、准入红线、覆盖率度量）",
                    "能说明组件体系如何适应框架大版本或跨端战略演进",
                ),
                commonPitfalls=(
                    "为了统一而强推大一统组件库，忽视不同业务线的差异化演进节奏",
                    "缺乏退出或淘汰机制，历史组件债越积越多",
                ),
                followupAngles=("自研与开源长期 ROI", "跨团队共建治理机制", "跨代框架演进策略"),
                fallbackQuestion="从多团队长期维护成本看，你如何判断一套组件体系值得自研沉淀还是基于开源定制？在跨业务线推进共建时怎么解决标准统一与业务个性化的冲突？",
            ),
        },
    ),
    RubricCriterion(
        criterionId="frontend.state",
        name="状态管理与异步数据流",
        keywords=("pinia", "vuex", "redux", "zustand", "状态", "缓存", "数据流", "websocket", "竞态", "同步"),
        levels={
            "mid_2_5": makeLevel(
                focus="本地与全局状态边界、异步竞态控制与缓存更新",
                targetSignals=(
                    "能清晰区分组件局部状态、跨页共享状态与服务端缓存状态",
                    "能说清异步请求竞态（如快速切换筛选条件）的处理手段（AbortController / 序号比对）",
                    "清楚状态清理时机，避免切换账号或页面后残留脏数据",
                ),
                commonPitfalls=(
                    "把所有接口返回值都无脑塞进全局 Store，导致状态膨胀和内存泄漏",
                    "忽视并发请求乱序返回覆盖最新状态的问题",
                ),
                followupAngles=("状态分层与归属边界", "异步竞态与错误处理", "缓存失效与状态清理"),
                fallbackQuestion="在这个项目中，你是怎么划分本地状态和全局共享状态的？如果用户连续触发多次异步筛选请求，怎么防止旧请求晚返回覆盖新数据？",
            ),
            "senior_5_10": makeLevel(
                focus="复杂状态拓扑建模、多级缓存策略与高频数据更新优化",
                targetSignals=(
                    "能对比不同状态方案（Pinia/Redux/Query 缓存/事件总线）的适用边界与取舍",
                    "在高频推送（WebSocket/大屏/协同编辑）下设计了节流合批、增量更新或乐观更新回滚",
                    "设计了明确的单向数据流与错误恢复机制，降低跨模块隐式耦合",
                ),
                commonPitfalls=(
                    "过度依赖全局事件总线导致数据流不可追踪、难以排查触发源",
                    "高频推送直接触发整棵状态树全量更新造成界面卡顿",
                ),
                followupAngles=("状态方案选型取舍", "高频更新与缓存一致性", "复杂异常回滚与可调试性"),
                fallbackQuestion="面对该项目里的复杂状态流或高频数据更新，你当时对比过哪些状态管理方案？在缓存一致性和更新性能之间做了哪些具体取舍？",
            ),
            "staff_10_plus": makeLevel(
                focus="端到端数据契约、跨端/微前端状态隔离与离线一致性",
                targetSignals=(
                    "在微前端或多端协同场景下设计了清晰的通信契约与状态边界隔离",
                    "考虑了弱网/离线编辑、冲突解决或状态快照可回放能力",
                    "能从系统演进角度评估状态架构的可测试性与新人上手成本",
                ),
                commonPitfalls=(
                    "多个子应用共享可变全局对象，导致发布耦合和难以定位的线上串态",
                    "缺少端到端契约约束，前后端数据结构变更频繁引发崩溃",
                ),
                followupAngles=("多应用状态隔离契约", "极端弱网与冲突恢复", "长期演进与团队协作成本"),
                fallbackQuestion="在多模块或多应用协同的大规模前端系统里，你是如何设计状态隔离与通信契约的？如果数据规模或协作团队翻倍，现有数据流最先会在哪里暴露瓶颈？",
            ),
        },
    ),
    RubricCriterion(
        criterionId="frontend.framework",
        name="框架底层原理与渲染机制",
        keywords=("vue", "react", "响应式", "hooks", "fiber", "diff", "渲染", "重渲染", "虚拟dom", "生命周期"),
        levels={
            "mid_2_5": makeLevel(
                focus="响应式/更新粒度理解、重渲染定位与常见陷阱规避",
                targetSignals=(
                    "能结合项目场景解释 Vue 响应式依赖收集或 React Hooks 闭包/依赖数组引发的具体问题",
                    "能说明如何定位和减少无效重渲染（key 稳定性、computed/memo 合理使用）",
                    "理解异步更新队列（nextTick / 批量更新）与 DOM 时序关系",
                ),
                commonPitfalls=(
                    "只会背诵源码名词，但结合不到自己项目里的具体渲染问题",
                    "滥用 memo/watch 导致心智负担加重或隐蔽的循环触发",
                ),
                followupAngles=("响应式与更新触发机制", "无效重渲染定位与治理", "副作用清理与时序边界"),
                fallbackQuestion="你在这个项目中主要使用 Vue/React，有没有遇到过视图未按预期更新、闭包陷阱或频繁重渲染的问题？当时是怎么结合框架机制定位并解决的？",
            ),
            "senior_5_10": makeLevel(
                focus="渲染策略选型（CSR/SSR/流式）、浏览器管线与主线程调度",
                targetSignals=(
                    "能从首屏、SEO、交互延迟和服务端成本维度权衡 CSR / SSR / SSG 策略",
                    "理解浏览器渲染管线（Style → Layout → Paint → Composite）并据此规避强制同步布局",
                    "在重计算场景下合理运用时间切片、Web Worker 或细粒度订阅解耦渲染",
                ),
                commonPitfalls=(
                    "盲目上 SSR 却忽略注水（Hydration）开销、服务端压力和缓存复杂度",
                    "在高频动画或滚动回调里读写布局属性引发严重回流抖动",
                ),
                followupAngles=("渲染架构选型取舍", "浏览器管线与主线程优化", "复杂场景下的框架边界突破"),
                fallbackQuestion="在这个项目里选择当前渲染模式（如 CSR/SSR）背后的权衡是什么？遇到框架默认更新机制扛不住的高频渲染场景时，你是怎么破局的？",
            ),
            "staff_10_plus": makeLevel(
                focus="框架大版本平滑升级、异构技术栈并存与底层能力演进",
                targetSignals=(
                    "能设计跨大版本（如 Vue 2→3 或 React 升级）的渐进式迁移与灰度验证方案",
                    "能客观评估微前端、Web Components 或异构栈并存带来的运行时开销与维护代价",
                    "能基于业务特征制定未来 2–3 年的前端技术栈收敛或演进路线",
                ),
                commonPitfalls=(
                    "追新引入激进框架或全量重写，导致业务停滞数月且引入大量回归缺陷",
                    "忽视框架升级对三方生态、构建链路和团队技能结构的连锁影响",
                ),
                followupAngles=("不停机平滑迁移策略", "异构并存的运行时与运维代价", "长期技术栈收敛判断"),
                fallbackQuestion="如果要主导这个系统跨越框架大版本或收敛多套异构技术栈，你如何设计不停机、可灰度的迁移路径，并控制升级期间的业务风险？",
            ),
        },
    ),
    RubricCriterion(
        criterionId="frontend.performance",
        name="性能优化与指标归因",
        keywords=("性能", "首屏", "加载", "白屏", "卡顿", "虚拟滚动", "lcp", "fcp", "分包", "懒加载", "优化", "内存泄漏"),
        levels={
            "mid_2_5": makeLevel(
                focus="瓶颈定位手段、核心优化实现与量化基线口径",
                targetSignals=(
                    "能说清定位瓶颈的具体工具与步骤（Network / Performance / Lighthouse / Heap Snapshot）",
                    "能解释优化手段的触发机制与副作用（分包粒度、虚拟滚动动态高度、图片格式降级）",
                    "能给出可复核的前后基线口径（测试设备、网络环境、样本与具体指标）",
                ),
                commonPitfalls=(
                    "只罗列懒加载/CDN/gzip 等八股名词，说不清哪一项带来了核心收益",
                    "拿个人体感或未控变量的单次刷新当成量化结论",
                ),
                followupAngles=("瓶颈定位与排查过程", "核心实现与边界副作用", "量化基线与验证口径"),
                fallbackQuestion="你在项目中提到了性能优化，当时是用什么工具定位到最大瓶颈的？优化前后的数据是在什么测试口径下对比出来的？",
            ),
            "senior_5_10": makeLevel(
                focus="方案权衡（Trade-off）、长尾分布（P95）与防劣化工程卡点",
                targetSignals=(
                    "能对比多个备选优化方案的投入与副作用，说明放弃其他方案的理由",
                    "关注真实用户性能分布（RUM 的 P75/P95、低端机与弱网）而非仅看本地跑分",
                    "建立了防性能回退的持续机制（CI 包体积预算、线上告警阈值）",
                ),
                commonPitfalls=(
                    "只看均值或开发机 Lighthouse 分数，线上长尾用户依然卡顿",
                    "一次专项优化完就不管了，几个迭代后包体积和耗时又反弹",
                ),
                followupAngles=("优化方案对比与取舍", "线上长尾与弱网表现", "防劣化卡点与持续监控"),
                fallbackQuestion="这项性能优化里你当时权衡过哪些备选方案？上线后如何衡量真实用户的 P95 体验，又怎么防止后续需求迭代把性能拖回去？",
            ),
            "staff_10_plus": makeLevel(
                focus="性能与业务指标归因、全链路协同治理与长期 ROI",
                targetSignals=(
                    "能把核心体验指标（LCP/INP/白屏率）与业务转化/留存建立可验证的归因关系",
                    "推动跨端/后端/CDN/网关的端到端协同治理，而不仅限于前端局部微调",
                    "能衡量治理投入的人力 ROI，制定分阶段体验预算标准",
                ),
                commonPitfalls=(
                    "脱离业务价值盲目追求极限跑分，投入大量人力换来用户无感知的毫秒提升",
                    "只盯前端代码，忽视接口聚合、缓存架构与链路建连等上游主因",
                ),
                followupAngles=("业务指标归因与 ROI", "端到端全链路协同治理", "组织级性能预算体系"),
                fallbackQuestion="从业务回报和全链路视角看，这项性能治理是如何立项并证明其业务价值的？面对跨前端、网关与后端的瓶颈，你是如何推动协同落地并制定体验预算的？",
            ),
        },
    ),
    RubricCriterion(
        criterionId="frontend.networkSecurity",
        name="网络通信、鉴权与前端安全",
        keywords=("登录", "鉴权", "权限", "token", "rbac", "安全", "xss", "csrf", "上传", "分片", "断点续传", "接口", "axios"),
        levels={
            "mid_2_5": makeLevel(
                focus="鉴权续期并发处理、权限控制粒度与常见安全防护",
                targetSignals=(
                    "能说清 Token 过期时并发请求的排队刷新与失败兜底（避免多次刷新或死循环）",
                    "能区分前端路由/按钮权限控制（体验层）与后端鉴权（安全边界）的职责",
                    "了解大文件分片/断点续传或 XSS/CSRF 防护在项目中的具体落地点",
                ),
                commonPitfalls=(
                    "误以为前端隐藏按钮或路由守卫就等于接口安全",
                    "Token 存 localStorage 却未考虑 XSS 风险，或并发 401 时重复触发多次刷新",
                ),
                followupAngles=("鉴权与并发刷新细节", "权限边界与异常处理", "安全风险与数据防护"),
                fallbackQuestion="在项目的登录鉴权或权限控制中，如果同一时刻多个并发接口同时遇到登录态过期，你是怎么处理刷新与重试的？前后端的安全边界是怎么划分的？",
            ),
            "senior_5_10": makeLevel(
                focus="全链路安全模型、复杂传输可靠性与弱网容错设计",
                targetSignals=(
                    "能结合业务场景权衡 Cookie(HttpOnly/SameSite/Secure) 与 Token 方案的利弊",
                    "在分片上传、弱网重试或敏感数据提交中设计了幂等、校验和与降级恢复策略",
                    "考虑了依赖供应链安全、CSP、敏感信息脱敏与日志合规",
                ),
                commonPitfalls=(
                    "重试机制未区分幂等接口与非幂等写接口，引发重复提交资损",
                    "忽略第三方脚本、富文本渲染或 URL 跳转引入的安全漏洞",
                ),
                followupAngles=("认证安全架构取舍", "弱网重试与幂等容错", "合规脱敏与纵深防御"),
                fallbackQuestion="结合这个项目的安全与传输要求，你在认证方案（Cookie vs Token）或请求重试幂等上做过哪些关键取舍？如果遇到极端弱网或恶意输入，系统如何兜底？",
            ),
            "staff_10_plus": makeLevel(
                focus="企业级合规治理、多系统统一认证与安全防线体系化",
                targetSignals=(
                    "设计或落地过跨系统的 SSO / 统一权限治理及最小权限审计体系",
                    "建立了自动化安全门禁（依赖漏洞扫描、CSP/脱敏红线、发布前安全评审）",
                    "能在安全合规要求与用户体验、研发效率之间制定务实平衡策略",
                ),
                commonPitfalls=(
                    "安全治理停留在口头规范，缺少工程化拦截与持续审计手段",
                    "过度一刀切导致核心业务链路体验崩坏或团队绕过规范",
                ),
                followupAngles=("统一安全与合规架构", "自动化安全门禁建设", "安全与体验的平衡策略"),
                fallbackQuestion="在多业务线或高合规要求场景下，你如何把前端安全（隐私脱敏、鉴权、供应链漏洞）做成工程化自动防线，同时避免过度拖慢业务交付？",
            ),
        },
    ),
    RubricCriterion(
        criterionId="frontend.engineering",
        name="工程化、构建与研发效能",
        keywords=("vite", "webpack", "工程化", "构建", "打包", "monorepo", "ci", "cd", "typescript", "ts", "脚手架", "规范"),
        levels={
            "mid_2_5": makeLevel(
                focus="构建提速与产物体积分析、TS 类型约束与基础质量规范",
                targetSignals=(
                    "能说清使用分析工具（Bundle Analyzer / stats）定位大依赖并实施拆包/Tree-Shaking 的过程",
                    "在 TypeScript 实践中通过严格类型减少接口联调或重构回归，而非满屏 any",
                    "熟悉基础 lint、提交规范与自动化构建配置",
                ),
                commonPitfalls=(
                    "照搬网上的构建配置，说不清每项优化针对的是构建耗时还是运行时体积",
                    "写了 TypeScript 但到处用 any 或断言绕过校验",
                ),
                followupAngles=("构建瓶颈定位与优化", "TypeScript 类型治理", "工程规范与提效验证"),
                fallbackQuestion="在这个项目的工程化或构建配置中，你具体优化过打包体积或构建速度吗？当时是怎么定位主要耗时/体积来源并验证效果的？",
            ),
            "senior_5_10": makeLevel(
                focus="多仓/Monorepo 架构、CI/CD 质量红线与团队研发提效闭环",
                targetSignals=(
                    "能对比 Multi-repo 与 Monorepo 的收益及代价（依赖管理、CI 增量构建、权限边界）",
                    "建立了可执行的 CI 质量门禁（类型检查、单测/E2E、产物预算、灰度发布）",
                    "能用客观数据衡量工程化改造对构建时长、发布频率或线上故障率的实际改善",
                ),
                commonPitfalls=(
                    "盲目上 Monorepo 却没做增量构建与缓存，导致 CI 越跑越慢",
                    "工程基建脱离业务痛点，做完后团队抵触或没人使用",
                ),
                followupAngles=("仓库与构建架构取舍", "CI/CD 质量红线与灰度", "基建推广与效能度量"),
                fallbackQuestion="在推进工程化或 Monorepo/CI 改造时，你面临的最大落地阻力是什么？如何在不拖慢日常需求的前提下推动团队落地并量化提效收益？",
            ),
            "staff_10_plus": makeLevel(
                focus="组织级研发平台规划、工具链演进与工程效能体系",
                targetSignals=(
                    "能从研发全生命周期（开发、联调、测试、发布、观测）识别系统性效能瓶颈",
                    "规划过构建工具链跨代演进（如 Webpack→Vite/Rspack）的兼容与止损方案",
                    "建立了健康的工程效能度量体系，避免用代码行数等失真指标考核团队",
                ),
                commonPitfalls=(
                    "为了 KPI 造轮子重复建设平台，长期维护成本远高于收益",
                    "缺乏灰度与回退机制，工具链升级引发大面积阻塞",
                ),
                followupAngles=("全链路效能瓶颈诊断", "工具链跨代演进风险控制", "效能度量与投入产出"),
                fallbackQuestion="如果负责整个团队或部门的前端工程体系，你如何判断当前最值得投入的效能杠杆点，并平衡自研工具链的长期维护成本？",
            ),
        },
    ),
    RubricCriterion(
        criterionId="frontend.interaction",
        name="国际化、跨端与复杂交互实现",
        keywords=("国际化", "i18n", "多语言", "小程序", "跨端", "echarts", "canvas", "可视化", "大屏", "拖拽", "富文本", "移动端"),
        levels={
            "mid_2_5": makeLevel(
                focus="复杂交互/多语言/多端适配的具体实现细节与边界踩坑",
                targetSignals=(
                    "能讲清核心机制（如 i18n 在组件与纯 JS 模块共享实例、语言包按需加载、Canvas/ECharts 缩放与销毁）",
                    "考虑了真实边界问题（文案长度溢出、RTL/时区、小屏/刘海屏适配、图表内存回收）",
                    "能复述一个真实踩坑及排查修复过程",
                ),
                commonPitfalls=(
                    "只停留在调 API 层面，没考虑语言包体积、实例泄漏或极端屏幕下的布局错乱",
                    "多端适配靠堆叠大量硬编码判断，维护困难",
                ),
                followupAngles=("核心机制与跨上下文封装", "真实边界与兼容性踩坑", "资源体积与实例回收"),
                fallbackQuestion="在这个项目的国际化、跨端或可视化交互中，核心封装机制是怎么设计的？实际落地时遇到过哪些最棘手的兼容性或边界问题？",
            ),
            "senior_5_10": makeLevel(
                focus="复杂交互抽象架构、跨端技术选型取舍与渲染性能平衡",
                targetSignals=(
                    "能对比不同跨端/可视化/交互方案（如 H5 vs 小程序原生 vs 跨端框架、SVG vs Canvas）的取舍",
                    "在大数据量可视化或复杂拖拽中做好了分层渲染、事件代理与状态快照/撤销重做",
                    "建立了文案/多端资产的自动化同步与回归验证流程",
                ),
                commonPitfalls=(
                    "忽略多端平台差异强行 100% 复用代码，导致两端体验都打折",
                    "复杂交互状态散落在 DOM 与组件各处，难以支持撤销/恢复或协同",
                ),
                followupAngles=("技术方案对比与取舍", "大数据量/复杂交互性能", "资产流转与回归保障"),
                fallbackQuestion="在跨端、国际化或复杂交互架构设计中，你是如何权衡多端复用率与各端原生体验的？面对高密度交互或海量图形渲染怎么保证流畅度？",
            ),
            "staff_10_plus": makeLevel(
                focus="多端统一架构演进、全球化合规体验与平台级能力沉淀",
                targetSignals=(
                    "能设计面向多区域/多终端的长期演进架构（动态下发、地区合规、端能力抽象层）",
                    "建立了跨产品线的交互体验与可用性基准（可访问性、低带宽地区体验）",
                    "能评估跨端方案随操作系统/宿主平台变化的技术风险与退出成本",
                ),
                commonPitfalls=(
                    "被单一小众跨端框架深度绑定，缺乏逃生舱与降级方案",
                    "忽视全球化场景下的合规、字体/时区/货币与 CDN 区域调度",
                ),
                followupAngles=("多端长期演进与逃生舱", "全球化合规与区域体验", "平台级能力复用策略"),
                fallbackQuestion="面向多端或海外全球化业务，你如何设计既能高效复用、又不被单一跨端框架锁死的技术架构？如果宿主平台策略突变如何降低迁移成本？",
            ),
        },
    ),
    RubricCriterion(
        criterionId="frontend.reliability",
        name="稳定性、测试与线上排障",
        keywords=("监控", "埋点", "测试", "单测", "e2e", "白屏", "报错", "灰度", "回滚", "容灾", "降级", "稳定性", "排障"),
        levels={
            "mid_2_5": makeLevel(
                focus="异常捕获与降级体验、核心单测编写与线上问题复现排查",
                targetSignals=(
                    "能说清前端异常捕获范围（同步错误、未处理 Promise、资源加载失败）及兜底界面设计",
                    "能完整复述一次线上疑难 Bug 的排查链路（日志/SourceMap/复现/根因/回归测试）",
                    "清楚哪些核心逻辑值得写单测，而不是为了覆盖率写脆弱的样式快照",
                ),
                commonPitfalls=(
                    "接口异常或字段缺失直接导致整页白屏，没有任何降级提示",
                    "线上靠用户截图才知道出问题，缺少日志和 SourceMap 定位手段",
                ),
                followupAngles=("异常边界与降级体验", "线上排障完整链路", "测试策略与回归防护"),
                fallbackQuestion="在这个项目中，如果关键接口异常或第三方脚本加载失败，前端是怎么防止整页白屏并兜底的？能讲一次你印象最深的线上问题排查过程吗？",
            ),
            "senior_5_10": makeLevel(
                focus="可观测性体系、自动化测试金字塔与灰度回滚机制",
                targetSignals=(
                    "设计或落地过前端错误/性能监控与告警降噪（区分噪音与核心链路阻断）",
                    "合理分配单测、集成测试与 E2E 测试比例，保障核心业务发布信心",
                    "具备灰度放量、特性开关（Feature Flag）与快速回滚的发布容灾意识",
                ),
                commonPitfalls=(
                    "监控告警全量轰炸无人看，真故障反而被淹没",
                    "只有发布前人工点一遍，每次大改都提心吊胆",
                ),
                followupAngles=("监控告警与降噪设计", "测试分层与发布门禁", "灰度放量与快速止损"),
                fallbackQuestion="你是如何设计该项目的监控告警与测试防线的？如果一个上线改动引发了小比例用户白屏，你的团队多久能发现并在多长时间内止损回滚？",
            ),
            "staff_10_plus": makeLevel(
                focus="高可用 SLA 治理、故障复盘文化与容灾架构演进",
                targetSignals=(
                    "制定过核心链路的可用性指标（白屏率、核心转化成功率 SLA）与应急预案演练",
                    "推动无指责故障复盘（Postmortem），把单次事故转化为系统性防呆机制",
                    "在多活/CDN 容灾、弱依赖降级和发布架构上具备全局风控能力",
                ),
                commonPitfalls=(
                    "故障复盘停留在“下次开发注意”，没有沉淀到架构或流水线防呆",
                    "忽视外部依赖（CDN/第三方 SDK/后端慢接口）引发的雪崩级联影响",
                ),
                followupAngles=("核心链路 SLA 与容灾", "事故复盘到系统防呆", "弱依赖隔离与风控体系"),
                fallbackQuestion="在高流量或高可用要求的前端体系中，你如何定义和守住核心链路的 SLA？发生线上 P1 事故后，你如何通过架构和流程改造确保同类问题不会再发？",
            ),
        },
    ),
    RubricCriterion(
        criterionId="frontend.general",
        name="通用前端工程与业务闭环",
        keywords=(),
        levels={
            "mid_2_5": makeLevel(
                focus="个人真实贡献、核心实现细节与交付验证",
                targetSignals=(
                    "能清晰区分团队整体工作与本人独立负责的核心部分",
                    "能讲清楚关键模块的数据流、边界条件和具体实现细节",
                    "能说明最终交付结果是如何测试或验证的",
                ),
                commonPitfalls=(
                    "通篇用“我们做了”，说不清自己具体写和决策了哪一块",
                    "只描述产品功能界面，讲不出背后的技术实现与难点",
                ),
                followupAngles=("本人核心贡献与实现", "关键边界与异常兜底", "结果验证方式"),
                fallbackQuestion="在这个项目里，你本人最核心的技术贡献是哪一块？当时在实现过程中遇到的最大技术难点是什么，最终是怎么验证解决效果的？",
            ),
            "senior_5_10": makeLevel(
                focus="技术方案权衡、复杂度控制与跨角色协同落地",
                targetSignals=(
                    "能清晰阐述关键技术决策的备选方案、取舍理由与已知缺点",
                    "能识别项目中的核心复杂度来源并设计合理架构分层",
                    "能结合业务目标说明技术方案带来的实际价值与复盘改进点",
                ),
                commonPitfalls=(
                    "只说用了某个方案，说不出为什么不选其他方案以及该方案的代价",
                    "回头看项目找不到任何可优化点或架构遗憾",
                ),
                followupAngles=("关键技术决策与取舍", "复杂度拆解与扩展性", "业务价值与项目复盘"),
                fallbackQuestion="回顾这个项目中最关键的一次技术选型或架构设计，当时你对比过哪些方案？明知当前方案有哪些缺点，为什么还是决定采用它？",
            ),
            "staff_10_plus": makeLevel(
                focus="全局架构演进、长期技术债治理与技术商业闭环",
                targetSignals=(
                    "能从 1–3 年生命周期评估当前架构的可演进性与隐性维护成本",
                    "能将技术投入与业务增长、团队效能或风险降低建立清晰闭环",
                    "能在资源受限与多方博弈下推动高复杂度技术项目落地",
                ),
                commonPitfalls=(
                    "只谈局部技术亮点，缺少对团队协作成本、迁移风险和长期 ROI 的全局判断",
                    "对技术债治理缺乏渐进式落地策略",
                ),
                followupAngles=("长期演进与技术债治理", "技术投入与业务 ROI", "跨团队推进与风险管控"),
                fallbackQuestion="如果把时间拉长到 2 年维度看这个项目，你认为当前架构最大的演进风险是什么？你会如何平衡日常业务交付与底层技术债治理的投入比例？",
            ),
        },
    ),
)

rubricById: dict[str, RubricCriterion] = {item.criterionId: item for item in frontendRubricList}


def getCriterion(criterionId: str) -> RubricCriterion:
    """按标识获取考察标准，未知标识安全回退到通用工程标准。"""
    return rubricById.get(criterionId, rubricById["frontend.general"])


def matchCriterion(text: str, knowledgePoints: list[str] | tuple[str, ...] = ()) -> RubricCriterion:
    """按声明文本与知识点关键词确定性匹配最贴合的前端考察领域。"""
    combined = f"{text} {' '.join(knowledgePoints)}".lower()
    best: RubricCriterion | None = None
    bestScore = 0
    for criterion in frontendRubricList:
        if not criterion.keywords:
            continue
        score = sum(1 for keyword in criterion.keywords if keyword in combined)
        if score > bestScore:
            best = criterion
            bestScore = score
    return best if best is not None else rubricById["frontend.general"]


def getLevelSpec(criterionId: str, band: SeniorityBand) -> RubricLevelSpec:
    """获取指定领域在给定经验档位下的具体考察规格。"""
    criterion = getCriterion(criterionId)
    return criterion.levels.get(band, criterion.levels["mid_2_5"])


def stepDownBand(band: SeniorityBand) -> SeniorityBand:
    """降阶核实基础时向下退一档，最低为 mid_2_5。"""
    index = seniorityOrder.index(band)
    return seniorityOrder[max(0, index - 1)]


def stepUpBand(band: SeniorityBand) -> SeniorityBand:
    """探顶追问时向上升一档，最高为 staff_10_plus。"""
    index = seniorityOrder.index(band)
    return seniorityOrder[min(len(seniorityOrder) - 1, index + 1)]
