"""M2-A 黄金离线评测单测：三档 Rubric、模型网关受控重试、5 节点追问图全分支与断点恢复。"""

from asyncio import run
from json import dumps, loads
from unittest import TestCase
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from pydantic import BaseModel

from app.interview.diagnosisGraph import EvaluationModelDraft, QuestionModelDraft, buildDiagnosisGraph
from app.interview.frontendRubric import getLevelSpec, matchCriterion, stepDownBand, stepUpBand
from app.interview.modelGateway import (
    NonRetryableGatewayError, RawModelReply, TransientGatewayError, invokeStructuredModel,
)


class SimpleDraft(BaseModel):
    value: str


def sampleInitialState(*, seniorityBand="mid_2_5", limits=None):
    return {
        "sessionId": str(uuid4()),
        "seniorityBand": seniorityBand,
        "projectSummary": {
            "projectName": "星桥工单平台",
            "projectDescription": "企业多端工单协作平台",
            "techStack": "Vue 3、TypeScript、Vite、Pinia",
            "workContent": "1. 基于 Vue-i18n 封装国际化方案\n2. 路由分包优化首屏加载",
            "workResults": "首屏加载耗时降低 40%",
        },
        "claims": [
            {
                "claimId": str(uuid4()),
                "claimText": "通过路由分包和懒加载优化首屏加载耗时 40%",
                "sourceType": "extracted",
                "sourceField": "workResults",
                "evidenceQuote": "首屏加载耗时降低 40%",
                "knowledgePoints": ["性能优化", "路由分包"],
                "status": "confirmed",
            },
            {
                "claimId": str(uuid4()),
                "claimText": "基于 Vue-i18n 封装跨组件和纯 JS 文件的国际化访问能力",
                "sourceType": "extracted",
                "sourceField": "workContent",
                "evidenceQuote": "基于 Vue-i18n 封装国际化方案",
                "knowledgePoints": ["Vue-i18n", "国际化"],
                "status": "confirmed",
            },
        ],
        "limits": limits or {},
    }


class FrontendRubricTests(TestCase):
    """校验三档前端考察标准匹配与升降阶。"""

    def testMatchesSpecificDomainAndFallsBackToGeneral(self):
        self.assertEqual(matchCriterion("通过虚拟滚动优化万级长列表卡顿", ["性能"]).criterionId, "frontend.performance")
        self.assertEqual(matchCriterion("封装多端小程序和国际化适配", ["i18n"]).criterionId, "frontend.interaction")
        self.assertEqual(matchCriterion("完成一个全新未知领域的业务模块", []).criterionId, "frontend.general")
        self.assertEqual(stepDownBand("staff_10_plus"), "senior_5_10")
        self.assertEqual(stepDownBand("mid_2_5"), "mid_2_5")
        self.assertEqual(stepUpBand("mid_2_5"), "senior_5_10")
        self.assertEqual(stepUpBand("staff_10_plus"), "staff_10_plus")


class ModelGatewayTests(TestCase):
    """校验受控重试：瞬时错误/结构非法重试 1 次，超时/4xx 绝不重试。"""

    def testRetriesTransientAndValidationOnceThenSucceeds(self):
        async def exercise():
            calls = 0

            async def flakyInvoker(_instruction, _payload, _draftType):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise TransientGatewayError("upstream", "upstreamGatewayError", 503)
                return RawModelReply(content='{"value":"ok"}', modelName="stub-model", promptTokens=12, completionTokens=5)

            result = await invokeStructuredModel(
                nodeName="testNode", instruction="sys", payload="user",
                draftType=SimpleDraft, rawInvoker=flakyInvoker,
            )
            self.assertEqual(calls, 2)
            self.assertEqual(result.parsed.value, "ok")
            self.assertEqual([e.status for e in result.usageEvents], ["upstreamGatewayError", "succeeded"])
            self.assertEqual(result.usageEvents[1].promptTokens, 12)

            calls = 0

            async def badJsonThenGood(_instruction, _payload, _draftType):
                nonlocal calls
                calls += 1
                if calls == 1:
                    return RawModelReply(content='{"wrong":1}', modelName="stub-model")
                return RawModelReply(content='{"value":"fixed"}', modelName="stub-model")

            fixed = await invokeStructuredModel(
                nodeName="testNode", instruction="sys", payload="user",
                draftType=SimpleDraft, rawInvoker=badJsonThenGood,
            )
            self.assertEqual(calls, 2)
            self.assertEqual(fixed.parsed.value, "fixed")
            self.assertEqual([e.status for e in fixed.usageEvents], ["schemaValidation", "succeeded"])

        run(exercise())

    def testNeverRetriesTimeoutOrNonRetryableError(self):
        async def exercise():
            calls = 0

            async def timeoutInvoker(_instruction, _payload, _draftType):
                nonlocal calls
                calls += 1
                raise NonRetryableGatewayError("upstream", "readTimeout")

            with self.assertRaises(NonRetryableGatewayError) as ctx:
                await invokeStructuredModel(
                    nodeName="testNode", instruction="sys", payload="user",
                    draftType=SimpleDraft, rawInvoker=timeoutInvoker,
                )
            self.assertEqual(ctx.exception.reason, "readTimeout")
            self.assertEqual(calls, 1)

        run(exercise())


class DiagnosisGraphGoldenTests(TestCase):
    """覆盖追问图核心分支：深入/探顶、误解降阶、澄清、跳过、提前结束、防伪造引用、兜底题与断点恢复。"""

    def testVerifiedAnswerClosesTheSpecificPriorGap(self):
        async def exercise():
            gap = "缺少对照口径"
            async def stubInvoker(instruction, payload, draftType):
                data = loads(payload)
                if draftType is QuestionModelDraft:
                    draft = {"text": "性能对照测试采用了什么条件？", "intent": "对照测试", "targetAngle": data["targetAngle"]}
                elif data["priorGap"] is None:
                    self.assertIn("只评价题干实际问到的内容", instruction)
                    draft = {"status": "partial", "rationale": "有测量但没说对照条件", "evidenceQuote": "测试了加载耗时",
                             "gap": gap, "suggestedNext": "clarify"}
                else:
                    self.assertEqual(data["priorGap"], gap)
                    draft = {"status": "partial", "rationale": "对照口径已说明，但缺少设备明细", "evidenceQuote": "同设备和网络下对照",
                             "gap": "缺少设备明细", "resolvedPriorGap": True, "suggestedNext": "deepen"}
                return RawModelReply(content=dumps(draft), modelName="stub")

            graph = buildDiagnosisGraph(MemorySaver(), rawInvoker=stubInvoker)
            config = {"configurable": {"thread_id": str(uuid4())}}
            await graph.ainvoke(sampleInitialState(), config)
            await graph.ainvoke(Command(resume={"type": "answer", "answerText": "我们测试了加载耗时。"}), config)
            first = (await graph.aget_state(config)).values
            self.assertEqual(first["lastEvaluation"]["gap"], gap)
            await graph.ainvoke(Command(resume={"type": "answer", "answerText": "在同设备和网络下对照优化前后耗时。"}), config)
            second = (await graph.aget_state(config)).values
            self.assertEqual(second["lastEvaluation"]["resolvedGapTurnNumber"], 1)
            self.assertNotIn(gap, second["topics"][0]["openGaps"])
            self.assertIn("缺少设备明细", second["topics"][0]["openGaps"])
        run(exercise())

    def testMisconceptionTriggersSingleDowngradeAndFakeQuoteDowngradesToUnverified(self):
        async def exercise():
            qCount = 0
            eCount = 0

            async def stubInvoker(_instruction, _payload, draftType):
                nonlocal qCount, eCount
                if draftType is QuestionModelDraft:
                    qCount += 1
                    return RawModelReply(
                        content=dumps({
                            "text": f"追问第 {qCount} 题：请说明首屏优化的排查与基线。",
                            "intent": f"intent-{qCount}",
                            "targetAngle": "瓶颈定位与排查过程",
                        }, ensure_ascii=False),
                        modelName="stub",
                    )
                eCount += 1
                if eCount == 1:
                    # 明确误解 + 真实原文引用 → 应触发 1 次降阶（senior_5_10 -> mid_2_5）
                    return RawModelReply(
                        content=dumps({
                            "status": "misconception",
                            "rationale": "把浏览器缓存和路由懒加载概念混淆。",
                            "evidenceQuote": "懒加载就是把文件存进 localStorage",
                            "coveredAngle": None,
                            "gap": "路由分包触发时机",
                            "suggestedNext": "downgrade",
                        }, ensure_ascii=False),
                        modelName="stub",
                    )
                # 第 2 次：模型编造了用户没说过的引用 → 后端必须强制降级为 unverified
                return RawModelReply(
                    content=dumps({
                        "status": "supported",
                        "rationale": "回答非常具体。",
                        "evidenceQuote": "我用了 Lighthouse 测了十次取中位数",
                        "coveredAngle": "瓶颈定位与排查过程",
                        "gap": None,
                        "suggestedNext": "deepen",
                    }, ensure_ascii=False),
                    modelName="stub",
                )

            saver = MemorySaver()
            graph = buildDiagnosisGraph(saver, rawInvoker=stubInvoker)
            config = {"configurable": {"thread_id": f"thread-{uuid4()}"}}

            await graph.ainvoke(sampleInitialState(seniorityBand="senior_5_10"), config)
            snap1 = await graph.aget_state(config)
            self.assertEqual(snap1.values["pendingQuestion"]["effectiveBand"], "senior_5_10")

            # 第 1 轮回答含误解 → 触发降阶，下一题变为 mid_2_5
            await graph.ainvoke(
                Command(resume={"type": "answer", "answerText": "我觉得懒加载就是把文件存进 localStorage 里。"}),
                config,
            )
            snap2 = await graph.aget_state(config)
            self.assertEqual(snap2.values["lastEvaluation"]["status"], "misconception")
            self.assertEqual(snap2.values["pendingQuestion"]["intent"], "downgrade")
            self.assertEqual(snap2.values["pendingQuestion"]["effectiveBand"], "mid_2_5")

            # 第 2 轮模型编造引用 → 被后端拦截降级为 unverified 且切换下一主题
            await graph.ainvoke(
                Command(resume={"type": "answer", "answerText": "我不太记得具体工具名字了。"}),
                config,
            )
            snap3 = await graph.aget_state(config)
            self.assertEqual(snap3.values["lastEvaluation"]["status"], "unverified")
            self.assertEqual(snap3.values["lastEvaluation"]["missingReason"], "unverifiedQuote")
            self.assertIsNone(snap3.values["lastEvaluation"]["evidenceQuote"])
            self.assertEqual(snap3.values["topicIndex"], 1)

        run(exercise())

    def testSkipFinishMaxQuestionsFallbackAndCheckpointRecovery(self):
        async def exercise():
            async def failingQuestionInvoker(_instruction, _payload, draftType):
                if draftType is QuestionModelDraft:
                    raise NonRetryableGatewayError("upstream", "readTimeout")
                raise AssertionError("跳过和提前结束不应调用评判模型")

            saver = MemorySaver()
            threadId = f"thread-{uuid4()}"
            config = {"configurable": {"thread_id": threadId}}
            graph1 = buildDiagnosisGraph(saver, rawInvoker=failingQuestionInvoker)

            # 出题超时 → 自动降级到对应领域 Rubric 兜底题
            await graph1.ainvoke(sampleInitialState(seniorityBand="mid_2_5"), config)
            snap1 = await graph1.aget_state(config)
            firstCriterionId = snap1.values["topics"][0]["criterionId"]
            expectedFallback = getLevelSpec(firstCriterionId, "mid_2_5").fallbackQuestion
            self.assertEqual(snap1.values["pendingQuestion"]["text"], expectedFallback)

            # 模拟进程重启：用同一 checkpointer 重新编译图并恢复原线程，执行 skip 切下一主题
            graph2 = buildDiagnosisGraph(saver, rawInvoker=failingQuestionInvoker)
            await graph2.ainvoke(Command(resume={"type": "skip"}), config)
            snap2 = await graph2.aget_state(config)
            self.assertEqual(snap2.values["lastEvaluation"]["missingReason"], "skipped")
            self.assertEqual(snap2.values["topicIndex"], 1)
            self.assertEqual(snap2.values["pendingQuestion"]["criterionId"], "frontend.performance")

            # 提前结束 → 不调模型，直接 END 并记录 userFinished
            await graph2.ainvoke(Command(resume={"type": "finish"}), config)
            snap3 = await graph2.aget_state(config)
            self.assertEqual(snap3.next, ())
            self.assertEqual(snap3.values["stopReason"], "userFinished")

        run(exercise())

    def testHardMaxQuestionsLimitAlwaysStopsSession(self):
        async def exercise():
            async def alwaysPartial(_instruction, _payload, draftType):
                if draftType is QuestionModelDraft:
                    return RawModelReply(
                        content='{"text":"请继续展开你在该模块中的边界处理。","intent":"deepen","targetAngle":"边界"}',
                        modelName="stub",
                    )
                return RawModelReply(
                    content=dumps({
                        "status": "partial",
                        "rationale": "提到了基本方向但缺少细节。",
                        "evidenceQuote": "按需分包加载",
                        "coveredAngle": None,
                        "gap": "缺少压测口径",
                        "suggestedNext": "deepen",
                    }, ensure_ascii=False),
                    modelName="stub",
                )

            graph = buildDiagnosisGraph(MemorySaver(), rawInvoker=alwaysPartial)
            config = {"configurable": {"thread_id": f"thread-{uuid4()}"}}
            await graph.ainvoke(sampleInitialState(limits={"maxQuestions": 2}), config)
            await graph.ainvoke(Command(resume={"type": "answer", "answerText": "我们做了按需分包加载。"}), config)
            await graph.ainvoke(Command(resume={"type": "answer", "answerText": "还做了按需分包加载优化。"}), config)
            finalSnap = await graph.aget_state(config)
            self.assertEqual(finalSnap.next, ())
            self.assertEqual(finalSnap.values["stopReason"], "maxQuestions")
            self.assertEqual(finalSnap.values["turnNumber"], 2)

        run(exercise())

    def testFollowupAdvancesAngleAndPassesTopicHistory(self):
        """第 1 题答出证据后，第 2 题必须推进到下一规范角度并携带上一轮问答上下文。"""
        from json import loads

        async def exercise():
            questionPayloads: list[dict] = []

            async def stubInvoker(_instruction, payload, draftType):
                if draftType is QuestionModelDraft:
                    parsed = loads(payload)
                    questionPayloads.append(parsed)
                    turnIdx = len(questionPayloads)
                    return RawModelReply(
                        content=dumps({
                            "text": f"第 {turnIdx} 题：围绕 {parsed['targetAngle']} 展开说明。",
                            "intent": f"ask-{turnIdx}",
                            "targetAngle": parsed["targetAngle"].replace(" ", ""),
                        }, ensure_ascii=False),
                        modelName="stub",
                    )
                return RawModelReply(
                    content=dumps({
                        "status": "supported",
                        "rationale": "回答明确区分了组件内聚状态和外部插槽扩展边界。",
                        "evidenceQuote": "画布状态放在组件内部，业务规则通过校验函数注入",
                        "coveredAngle": "抽象边界与API设计",
                        "gap": None,
                        "suggestedNext": "deepen",
                    }, ensure_ascii=False),
                    modelName="stub",
                )

            initial = sampleInitialState(seniorityBand="mid_2_5")
            initial["claims"] = [{
                "claimId": str(uuid4()),
                "claimText": "基于 bpmn.js 二次封装流程图绘制组件",
                "sourceType": "extracted",
                "sourceField": "workContent",
                "evidenceQuote": "基于 bpmn.js 二次封装流程图绘制组件",
                "knowledgePoints": ["组件封装", "插槽"],
                "status": "confirmed",
            }]
            graph = buildDiagnosisGraph(MemorySaver(), rawInvoker=stubInvoker)
            config = {"configurable": {"thread_id": f"thread-{uuid4()}"}}

            await graph.ainvoke(initial, config)
            snap1 = await graph.aget_state(config)
            self.assertEqual(snap1.values["pendingQuestion"]["targetAngle"], "抽象边界与 API 设计")
            self.assertEqual(questionPayloads[0]["topicHistory"], [])

            answer1 = "画布状态放在组件内部，业务规则通过校验函数注入。"
            await graph.ainvoke(Command(resume={"type": "answer", "answerText": answer1}), config)
            snap2 = await graph.aget_state(config)
            # 即使模型返回的 coveredAngle 少了空格，第 2 题也必须推进到第二个角度
            self.assertEqual(snap2.values["pendingQuestion"]["targetAngle"], "异常状态与生命周期清理")
            self.assertEqual(len(questionPayloads), 2)
            self.assertEqual(len(questionPayloads[1]["topicHistory"]), 1)
            self.assertEqual(questionPayloads[1]["topicHistory"][0]["answerText"], answer1)
            self.assertIn("第 1 题", questionPayloads[1]["topicHistory"][0]["questionText"])

        run(exercise())
