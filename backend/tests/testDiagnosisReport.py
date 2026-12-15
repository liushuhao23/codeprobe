"""M3-A 证据诊断报告生成、逐字引证核对、降级重试与接口安全测试。"""

from asyncio import run
from datetime import datetime, timezone
from json import dumps
from secrets import token_hex
from unittest import TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth.authRoutes import appOrigin, sessionCookie
from app.interview.modelGateway import NonRetryableGatewayError, RawModelReply
from app.interview.reportService import (
    aggregateTopicFindings, buildQuestionFindings, generateOrLoadSessionReport, verifyTurnQuote,
)
from app.interview.reportWorker import getSessionReportStatus
from app.interview.sessionService import SessionError
from main import app


class FakeReportResult:
    """模拟 SQLAlchemy execute 返回结果，支持 mappings().one()/one_or_none()/all() 与 scalar()。"""

    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return list(self.rows)

    def one(self):
        if len(self.rows) != 1:
            raise AssertionError(f"Expected 1 row, got {len(self.rows)}")
        return self.rows[0]

    def one_or_none(self):
        if not self.rows:
            return None
        return self.rows[0]


class FakeReportConnection:
    """按队列返回查询结果并记录写入参数。"""

    def __init__(self, queue: list, executed: list):
        self.queue = queue
        self.executed = executed

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def execute(self, statement, params=None):
        self.executed.append((statement, params))
        item = self.queue.pop(0) if self.queue else []
        return FakeReportResult(item)

    async def scalar(self, statement):
        self.executed.append((statement, None))
        return self.queue.pop(0) if self.queue else None


class FakeReportEngine:
    """离线替身数据库引擎，用于测试报告生成、降级与重试持久化流程。"""

    def __init__(self, queue: list):
        self.queue = list(queue)
        self.executed: list = []

    def connect(self):
        return FakeReportConnection(self.queue, self.executed)

    def begin(self):
        return FakeReportConnection(self.queue, self.executed)


def makeCompletedSessionRow(userId, sessionId, projectId):
    """构造已完成诊断会话的模拟数据库行。"""
    now = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)
    return {
        "sessionId": sessionId,
        "userId": userId,
        "projectId": projectId,
        "projectRevision": 2,
        "seniorityBand": "mid_2_5",
        "status": "completed",
        "stopReason": "natural",
        "rubricVersion": "frontend-v1",
        "snapshot": {"projectName": "星桥协同平台", "techStack": "Vue 3, Vite"},
        "plan": {
            "topics": [
                {
                    "topicId": "topic-1",
                    "criterionId": "frontend.component",
                    "criterionName": "组件抽象与复用设计",
                    "claimText": "基于 bpmn.js 二次封装流程图绘制组件",
                    "status": "completed",
                    "openGaps": [],
                },
                {
                    "topicId": "topic-2",
                    "criterionId": "frontend.performance",
                    "criterionName": "渲染与加载性能优化",
                    "claimText": "优化大列表渲染耗时",
                    "status": "skipped",
                    "openGaps": [],
                },
            ]
        },
        "createdAt": now,
        "updatedAt": now,
        "completedAt": now,
    }


class ReportEvidenceVerificationTests(TestCase):
    """验证逐字引证偏移量计算、防幻觉降级与全跳过覆盖不足逻辑。"""

    def testVerifyTurnQuoteComputesExactOffsetsAndRejectsFabrication(self):
        """真实子串返回精确起止偏移；编造引证返回 None。"""
        answer = "画布状态放在组件内部，业务规则通过校验函数注入。"
        matched = verifyTurnQuote(answer, "画布状态放在组件内部")
        self.assertIsNotNone(matched)
        text, start, end = matched
        self.assertEqual(text, "画布状态放在组件内部")
        self.assertEqual(answer[start:end], "画布状态放在组件内部")
        self.assertIsNone(verifyTurnQuote(answer, "使用了 WebWorker 多线程计算"))

    def testQuestionFindingsSortAndRejectOtherAnswersOrMissingEvidence(self):
        shared = {"topicId": "topic-1", "questionText": "怎么处理重复请求？"}
        turns = [
            {**shared, "turnId": uuid4(), "turnNumber": number, "answerStatus": status}
            for number, status in [(4, "cancelled"), (3, "skipped"), (1, "answered"), (2, "answered")]
        ]
        turns[2].update(
            answerText="新的请求发出前取消旧请求。\n第二段补充保持原样。",
            evaluation={
                "status": "supported", "rationale": "说明了取消的触发条件。",
                "evidenceQuote": "新的请求发出前取消旧请求", "targetAngle": "请求竞态",
            },
        )
        turns[3].update(
            answerText="还在排查。",
            evaluation={"status": "misconception", "evidenceQuote": "新的请求发出前取消旧请求", "rationale": "不可泄露的无证据结论"},
        )
        turns[0]["answerText"] = "已取消题不应返回的残留文本"
        turns[1]["answerText"] = "已跳过题不应返回的残留文本"
        items = buildQuestionFindings([{"topicId": "topic-1", "criterionName": "异步流程"}], turns)
        self.assertEqual([item.turnNumber for item in items], [1, 2, 3, 4])
        self.assertEqual(items[0].targetAngle, "请求竞态")
        self.assertEqual(items[0].evidenceQuote, "新的请求发出前取消旧请求")
        self.assertEqual(items[0].answerText, turns[2]["answerText"])
        self.assertEqual(items[1].answerText, "还在排查。")
        self.assertIsNone(items[1].evidenceQuote)
        self.assertEqual([item.missingReason for item in items], [None, "insufficientEvidence", "skipped", "unanswered"])
        self.assertNotIn("不可泄露的无证据结论", items[1].model_dump_json())
        self.assertEqual([item.answerText for item in items[2:]], [None, None])

    def testOnlyVerifiedFollowupCanCloseItsOwnGap(self):
        gap = "未说明取消请求的时机"
        topics = [{"topicId": "topic-1", "criterionName": "异步流程", "openGaps": [gap]}]
        turns = [
            {
                "turnId": uuid4(), "turnNumber": 1, "topicId": "topic-1", "questionText": "怎么防止旧请求覆盖？",
                "answerStatus": "answered", "answerText": "会取消旧请求。",
                "evaluation": {"status": "partial", "targetAngle": "请求竞态", "gap": gap, "evidenceQuote": "会取消旧请求"},
            },
            {
                "turnId": uuid4(), "turnNumber": 2, "topicId": "topic-1", "questionText": "什么时候取消旧请求？",
                "answerStatus": "answered", "answerText": "发出新请求前取消旧请求。",
                "evaluation": {
                    "status": "supported", "targetAngle": "请求竞态",
                    "evidenceQuote": "发出新请求前取消旧请求", "resolvedGapTurnNumber": 1,
                },
            },
        ]
        self.assertEqual(buildQuestionFindings(topics, turns)[0].gapResolvedByTurnNumber, 2)
        self.assertEqual(aggregateTopicFindings(topics, turns)[0][0].status, "supported")
        self.assertEqual(aggregateTopicFindings(topics, turns)[0][0].openGaps, [])
        quote = "这个上下文用来列举相关历史。" * 20 + "发出新请求前取消旧请求。"
        turns[1]["answerText"] = quote + "引证之外的回答不返回。"
        turns[1]["evaluation"]["evidenceQuote"] = quote
        prior, followup = buildQuestionFindings(topics, turns)
        self.assertEqual(prior.gapResolvedByTurnNumber, 2)
        self.assertEqual(followup.evidenceQuote, quote)
        self.assertEqual(followup.answerText, turns[1]["answerText"])
        turns[1]["evaluation"]["status"] = "partial"
        turns[1]["evaluation"]["gap"] = "尚未验证失败后的提示"
        self.assertEqual(buildQuestionFindings(topics, turns)[0].gapResolvedByTurnNumber, 2)
        self.assertEqual(aggregateTopicFindings(topics, turns)[0][0].openGaps, ["尚未验证失败后的提示"])
        for overrides in ({"targetAngle": "缓存"}, {"evidenceQuote": "虚构引证"}, {"resolvedGapTurnNumber": 2}):
            with self.subTest(overrides=overrides):
                otherTurn = {**turns[1], "evaluation": {**turns[1]["evaluation"], **overrides}}
                self.assertIsNone(buildQuestionFindings(topics, [turns[0], otherTurn])[0].gapResolvedByTurnNumber)
                self.assertIn(gap, aggregateTopicFindings(topics, [turns[0], otherTurn])[0][0].openGaps)

    def testAggregateFindingsDowngradesUnverifiedQuotesAndMarksSkipped(self):
        """编造引证自动降级为 unverified；跳过和未问主题正确标 missingReason。"""
        turn1Id, turn2Id = uuid4(), uuid4()
        topics = [
            {
                "topicId": "topic-1",
                "criterionId": "frontend.component",
                "criterionName": "组件抽象与复用设计",
                "claimText": "二次封装流程图组件",
                "status": "completed",
                "openGaps": [],
            },
            {
                "topicId": "topic-2",
                "criterionId": "frontend.performance",
                "criterionName": "性能优化",
                "claimText": "首屏优化",
                "status": "completed",
                "openGaps": [],
            },
            {
                "topicId": "topic-3",
                "criterionId": "frontend.engineering",
                "criterionName": "工程化",
                "claimText": "构建提速",
                "status": "skipped",
                "openGaps": [],
            },
        ]
        turns = [
            {
                "turnId": turn1Id,
                "turnNumber": 1,
                "topicId": "topic-1",
                "answerStatus": "answered",
                "answerText": "通用校验放在组件内，业务校验由调用方传入函数。",
                "evaluation": {
                    "status": "supported",
                    "rationale": "清晰区分了通用与业务校验边界。",
                    "evidenceQuote": "业务校验由调用方传入函数",
                    "gap": None,
                },
            },
            {
                "turnId": turn2Id,
                "turnNumber": 2,
                "topicId": "topic-2",
                "answerStatus": "answered",
                "answerText": "我们做了一些基础优化。",
                "evaluation": {
                    "status": "supported",
                    "rationale": "模型错误声称有数据。",
                    "evidenceQuote": "首屏 LCP 降低 60%",
                    "gap": None,
                },
            },
        ]

        findings, stats = aggregateTopicFindings(topics, turns)
        self.assertEqual(stats, {"answeredCount": 2, "skippedCount": 0, "totalTurns": 2})
        self.assertEqual(findings[0].status, "supported")
        self.assertEqual(len(findings[0].evidence), 1)
        self.assertEqual(findings[0].evidence[0].quote, "业务校验由调用方传入函数")
        # 第二题模型编造引用 → 必须降级为 unverified
        self.assertEqual(findings[1].status, "unverified")
        self.assertEqual(findings[1].missingReason, "unverifiedQuote")
        self.assertEqual(findings[1].evidence, [])
        # 第三题跳过 → unverified + skipped
        self.assertEqual(findings[2].status, "unverified")
        self.assertEqual(findings[2].missingReason, "skipped")


class ReportServiceWorkflowTests(TestCase):
    """验证零作答、正常汇总、模型失败降级及重试升级链路。"""

    def testPreviouslyGeneratedReportAddsQuestionDetailsOnlyWhenUnlocked(self):
        userId, sessionId, projectId = uuid4(), uuid4(), uuid4()
        session = makeCompletedSessionRow(userId, sessionId, projectId)
        stored = {
            **session, "reportId": uuid4(), "reportMode": "full", "coverageStatus": "partial", "findings": [],
            "projectSnapshot": {"projectName": "历史项目", "answeredCount": 1, "skippedCount": 0, "totalTurns": 1},
            "summary": {"overallGrade": "good", "headline": "旧报告",
                        "overallSummary": "保留原报告摘要", "coverageNote": "原覆盖说明"},
        }
        turn = {
            "turnId": uuid4(), "turnNumber": 1, "topicId": "topic-1", "questionText": "组件怎么做扩展？",
            "answerStatus": "answered", "answerText": "通过函数注入。\n这是只在已解锁报告中展示的第二段。",
            "evaluation": {"status": "supported", "evidenceQuote": "通过函数注入"},
        }

        engine = FakeReportEngine([[session], [turn], [{"refundedAt": None}], [stored]])
        ready = run(getSessionReportStatus(engine, userId=userId, sessionId=sessionId))
        self.assertEqual(ready.status, "ready")
        self.assertEqual(ready.report.summary.overallGrade, "good")
        self.assertEqual(ready.report.questionFindings[0].evidenceQuote, "通过函数注入")
        self.assertEqual(ready.report.questionFindings[0].answerText, turn["answerText"])

        engine = FakeReportEngine([[session], [turn], [], [stored], []])
        with patch("app.interview.reportWorker.buildUnlockQuote", new=AsyncMock(return_value=None)):
            locked = run(getSessionReportStatus(engine, userId=userId, sessionId=sessionId))
        self.assertEqual(locked.status, "locked")
        self.assertIsNone(locked.report)
        self.assertNotIn("通过函数注入", locked.model_dump_json())
        self.assertNotIn("这是只在已解锁报告中展示的第二段", locked.model_dump_json())

        refunded = {"refundedAt": session["updatedAt"], "bonusUsed": 1, "purchasedUsed": 0}
        engine = FakeReportEngine([[session], [turn], [refunded], [stored], []])
        with patch("app.interview.reportWorker.buildUnlockQuote", new=AsyncMock(return_value=None)):
            deliveryFailed = run(getSessionReportStatus(engine, userId=userId, sessionId=sessionId))
        self.assertEqual(deliveryFailed.status, "deliveryFailed")
        self.assertIsNone(deliveryFailed.report)
        self.assertNotIn("这是只在已解锁报告中展示的第二段", deliveryFailed.model_dump_json())

    def testNoAnswerReportReturnsSkippedAndUnansweredQuestionsWithoutUnlock(self):
        userId, sessionId, projectId = uuid4(), uuid4(), uuid4()
        session = makeCompletedSessionRow(userId, sessionId, projectId)
        turns = [
            {"turnId": uuid4(), "turnNumber": number, "topicId": "topic-1",
             "questionText": "请说明实现", "answerStatus": state}
            for number, state in [(1, "skipped"), (2, "cancelled")]
        ]
        engine = FakeReportEngine([[session], turns, []])
        response = run(getSessionReportStatus(engine, userId=userId, sessionId=sessionId))
        self.assertEqual(response.status, "insufficientCoverage")
        self.assertEqual([item.missingReason for item in response.report.questionFindings], ["skipped", "unanswered"])
        self.assertEqual(len(engine.executed), 3)

    def testZeroAnsweredSessionProducesInsufficientReportWithoutCallingModel(self):
        """全部跳过时直接生成 insufficient 报告，不消耗模型调用。"""
        userId, sessionId, projectId = uuid4(), uuid4(), uuid4()
        now = datetime(2026, 12, 2, 15, 5, tzinfo=timezone.utc)
        sessionRow = makeCompletedSessionRow(userId, sessionId, projectId)
        skippedTurns = [{
            "turnId": uuid4(),
            "turnNumber": 1,
            "topicId": "topic-1",
            "answerStatus": "skipped",
            "answerText": None,
            "evaluation": {"status": "unverified", "missingReason": "skipped"},
        }]

        def makeInsertedRow():
            return {
                "reportId": uuid4(),
                "sessionId": sessionId,
                "userId": userId,
                "projectId": projectId,
                "resumeId": None,
                "projectRevision": 2,
                "rubricVersion": "frontend-v1",
                "seniorityBand": "mid_2_5",
                "reportMode": "insufficient",
                "coverageStatus": "insufficient",
                "projectSnapshot": {
                    "projectName": "星桥协同平台",
                    "techStack": "Vue 3, Vite",
                    "stopReason": "natural",
                    "answeredCount": 0,
                    "skippedCount": 1,
                    "totalTurns": 1,
                },
                "summary": {
                    "headline": "「星桥协同平台」本场覆盖不足，尚无有效技术实证",
                    "overallSummary": "本场共记录 1 轮跳过、0 轮有效作答。",
                    "coverageNote": "覆盖不足。",
                    "strengths": [],
                    "riskGaps": [],
                    "nextActions": ["重新开启一场诊断"],
                },
                "findings": [],
                "createdAt": now,
                "updatedAt": now,
            }

        async def forbidModelCall(*_args):
            raise AssertionError("零有效作答场景不应调用报告汇总模型")

        engine = FakeReportEngine([
            [sessionRow],   # select interviewSessions
            [],             # select diagnosisReports (not exists)
            skippedTurns,   # select interviewTurns
            None,           # scalar projects.resumeId
            [makeInsertedRow()],  # insert diagnosisReports returning
        ])

        report = run(generateOrLoadSessionReport(
            engine, userId=userId, sessionId=sessionId, rawInvoker=forbidModelCall,
        ))
        self.assertEqual(report.reportMode, "insufficient")
        self.assertEqual(report.coverageStatus, "insufficient")
        self.assertEqual(report.projectSnapshot.answeredCount, 0)

    def testModelFailureFallsBackCleanlyAndDoesNotLoseFindings(self):
        """报告模型异常时生成 fallback 简版报告并保留所有已核对的逐字证据。"""
        userId, sessionId, projectId, turnId = uuid4(), uuid4(), uuid4(), uuid4()
        now = datetime(2026, 12, 2, 15, 10, tzinfo=timezone.utc)
        sessionRow = makeCompletedSessionRow(userId, sessionId, projectId)
        turns = [{
            "turnId": turnId,
            "turnNumber": 1,
            "topicId": "topic-1",
            "answerStatus": "answered",
            "answerText": "画布状态放在组件内部，业务校验通过函数注入。",
            "evaluation": {
                "status": "supported",
                "rationale": "清晰区分了组件内聚状态和外部扩展点。",
                "evidenceQuote": "业务校验通过函数注入",
                "gap": None,
            },
        }]

        capturedInsertParams = {}

        class CapturingEngine(FakeReportEngine):
            def begin(self):
                parent = self

                class CapturingConn(FakeReportConnection):
                    async def execute(self, statement, params=None):
                        compiled = statement.compile().params
                        if "reportId" not in compiled:
                            return FakeReportResult([])
                        capturedInsertParams.update(compiled)
                        return FakeReportResult([{
                            "reportId": compiled["reportId"],
                            "sessionId": sessionId,
                            "userId": userId,
                            "projectId": projectId,
                            "resumeId": None,
                            "projectRevision": 2,
                            "rubricVersion": "frontend-v1",
                            "seniorityBand": "mid_2_5",
                            "reportMode": compiled["reportMode"],
                            "coverageStatus": compiled["coverageStatus"],
                            "projectSnapshot": compiled["projectSnapshot"],
                            "summary": compiled["summary"],
                            "findings": compiled["findings"],
                            "createdAt": now,
                            "updatedAt": now,
                        }])

                return CapturingConn(parent.queue, parent.executed)

        async def failingModel(*_args):
            raise NonRetryableGatewayError("upstream", "readTimeout")

        engine = CapturingEngine([
            [sessionRow],
            [],
            turns,
            None,
        ])
        report = run(generateOrLoadSessionReport(
            engine, userId=userId, sessionId=sessionId, rawInvoker=failingModel,
        ))
        self.assertEqual(report.reportMode, "fallback")
        self.assertEqual(report.coverageStatus, "partial")
        self.assertEqual(report.findings[0].status, "supported")
        self.assertEqual(report.findings[0].evidence[0].quote, "业务校验通过函数注入")
        self.assertIn("简版报告", report.summary.coverageNote)

    def testFullReportSynthesisPreservesVerifiedStatusAndRecordsUsage(self):
        """报告模型正常返回时生成 full 报告，且保留后端核对的证据偏移量。"""
        userId, sessionId, projectId, turnId = uuid4(), uuid4(), uuid4(), uuid4()
        now = datetime(2026, 12, 2, 15, 15, tzinfo=timezone.utc)
        sessionRow = makeCompletedSessionRow(userId, sessionId, projectId)
        priorReportId = uuid4()
        turns = [{
            "turnId": turnId,
            "turnNumber": 1,
            "topicId": "topic-1",
            "answerStatus": "answered",
            "answerText": "画布状态放在组件内部，业务校验通过函数注入。",
            "evaluation": {
                "status": "supported",
                "rationale": "清晰区分了组件内聚状态。",
                "evidenceQuote": "画布状态放在组件内部",
                "gap": None,
            },
        }]

        async def stubModel(_instruction, _payload, _draftType):
            return RawModelReply(
                content=dumps({
                    "headline": "组件抽象边界扎实，性能维度待补齐实证",
                    "overallSummary": "本场围绕流程编辑器二次封装给出了清晰的职责边界，但性能主题跳过暂未验证。",
                    "strengths": ["能明确区分画布内聚状态与业务扩展点"],
                    "riskGaps": ["性能优化主题尚未展开验证"],
                    "nextActions": ["补充大列表渲染优化前后的性能基线对比"],
                    "actionPlan": [{
                        "priority": "high",
                        "title": "补齐性能维度基线验证",
                        "description": "针对大列表渲染补充改造前后的帧率与耗时对比数据。",
                    }],
                    "topicNotes": [{
                        "topicId": "topic-1",
                        "rationale": "回答明确说明了画布状态内聚与校验函数注入设计。",
                        "suggestion": "进一步梳理卸载清理与异步保存竞态处理。",
                        "gapDetail": "尚未展开卸载清理与异步保存竞态处理细节。",
                        "actionStep": "梳理保存接口防重与组件销毁时的事件解绑逻辑。",
                        "verifyMethod": "模拟弱网连续点击保存并核查请求取消与状态回滚。",
                    }],
                }, ensure_ascii=False),
                modelName="deepseek/deepseek-v4.1-flash-1017",
                promptTokens=420,
                completionTokens=180,
            )

        class CapturingEngine(FakeReportEngine):
            def begin(self):
                parent = self

                class CapturingConn(FakeReportConnection):
                    async def execute(self, statement, params=None):
                        compiled = statement.compile().params
                        return FakeReportResult([{
                            "reportId": compiled.get("reportId", priorReportId),
                            "sessionId": sessionId,
                            "userId": userId,
                            "projectId": projectId,
                            "resumeId": None,
                            "projectRevision": 2,
                            "rubricVersion": "frontend-v1",
                            "seniorityBand": "mid_2_5",
                            "reportMode": compiled["reportMode"],
                            "coverageStatus": compiled["coverageStatus"],
                            "projectSnapshot": compiled["projectSnapshot"],
                            "summary": compiled["summary"],
                            "findings": compiled["findings"],
                            "createdAt": now,
                            "updatedAt": now,
                        }])

                return CapturingConn(parent.queue, parent.executed)

        engine = CapturingEngine([
            [sessionRow],
            [],
            turns,
            None,
        ])
        with patch("app.interview.reportService.recordUsageEvents") as mockUsage:
            report = run(generateOrLoadSessionReport(
                engine, userId=userId, sessionId=sessionId, rawInvoker=stubModel,
            ))
        self.assertEqual(report.reportMode, "full")
        self.assertEqual(report.summary.overallGrade, "good")
        self.assertEqual(report.summary.headline, "组件抽象边界扎实，性能维度待补齐实证")
        self.assertEqual(report.findings[0].grade, "excellent")
        self.assertEqual(report.findings[0].adviceDetail.gapDetail, "尚未展开卸载清理与异步保存竞态处理细节。")
        self.assertEqual(report.findings[0].evidence[0].quote, "画布状态放在组件内部")
        mockUsage.assert_called_once()

        stored = report.model_dump()
        stored.update(reportId=priorReportId, reportMode="fallback")
        stored["summary"].update(overallGrade="fair", gradeReason="")
        engine = CapturingEngine([[sessionRow], [stored], turns, None])
        with patch("app.interview.reportService.recordUsageEvents"):
            upgraded = run(generateOrLoadSessionReport(
                engine, userId=userId, sessionId=sessionId, retryFallback=True, rawInvoker=stubModel,
            ))
        self.assertEqual(upgraded.reportMode, "full")
        self.assertEqual(upgraded.summary.overallGrade, "fair")
        self.assertEqual(upgraded.findings[0].evidence, report.findings[0].evidence)


class ReportHttpSecurityTests(TestCase):
    """验证报告接口鉴权、Origin 校验与未完成会话 409 契约。"""

    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.userId = uuid4()
        self.token = token_hex(32)
        self.headers = {
            "Origin": appOrigin,
            "Cookie": f"{sessionCookie}={self.token}",
        }
        self.enterContext(patch.object(
            app.state.authStore,
            "findUser",
            new=AsyncMock(side_effect={self.token: {"userId": self.userId, "username": "dev"}}.get),
        ))

    def testReportEndpointsEnforceAuthOriginAndNotCompletedStatus(self):
        """未登录 401、解锁/重试无来源 403、进行中会话 GET 报告只读返回 notCompleted。"""
        from app.interview.reportModels import ReportStatusResponse

        sid = uuid4()
        self.assertEqual(self.client.get(f"/api/v1/sessions/{sid}/report").status_code, 401)
        self.assertEqual(
            self.client.post(
                f"/api/v1/sessions/{sid}/report/unlock",
                json={"idempotencyKey": "unlock-key-001"},
                headers={"Cookie": self.headers["Cookie"]},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/sessions/{sid}/report/retry",
                json={"idempotencyKey": "retry-key-001"},
                headers={"Cookie": self.headers["Cookie"]},
            ).status_code,
            403,
        )

        async def returnNotCompleted(*_args, **_kwargs):
            return ReportStatusResponse(sessionId=sid, status="notCompleted")

        with (
            patch.object(app.state, "engine", FakeReportEngine([]), create=True),
            patch("app.interview.sessionRoutes.getSessionReportStatus", side_effect=returnNotCompleted),
        ):
            response = self.client.get(
                f"/api/v1/sessions/{sid}/report",
                headers={"Cookie": self.headers["Cookie"]},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "notCompleted")
