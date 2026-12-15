"""校验 M2-B 诊断会话接口、LangSmith 开关、Token 维度落库与按天统计。"""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from os import environ
from secrets import token_hex
from unittest import TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth.authRoutes import appOrigin
from app.auth.authSessionStore import sessionCookie
from app.interview import modelGateway, sessionService
from app.interview.usageTracker import aggregateUsageRows, computeTotalTokens
from main import app


class FakeResult:
    """模拟 SQLAlchemy 结果集。"""

    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def one(self):
        return self._rows[0]

    def one_or_none(self):
        return self._rows[0] if self._rows else None


class FakeEngine:
    """按顺序返回预置查询结果，记录执行语句。"""

    def __init__(self, results):
        self._results = list(results)
        self.executed = []

    @asynccontextmanager
    async def connect(self):
        yield self

    @asynccontextmanager
    async def begin(self):
        yield self

    async def execute(self, statement, params=None):
        self.executed.append((statement, params))
        return FakeResult(self._results.pop(0) if self._results else [])

    async def scalar(self, statement, params=None):
        self.executed.append((statement, params))
        return self._results.pop(0) if self._results else None


class UsageAndTracingTests(TestCase):
    """验证 Token 聚合（区分未知调用）与 LangSmith 环境变量开关。"""

    def testAggregateUsageRowsPreservesUnknownCallsAndBreaksDownByModel(self):
        self.assertIsNone(computeTotalTokens(None, 20))
        self.assertEqual(computeTotalTokens(100, 50), 150)
        summary = aggregateUsageRows([
            {"modelName": "qwen-a", "promptTokens": 120, "completionTokens": 40, "totalTokens": 160},
            {"modelName": "qwen-a", "promptTokens": None, "completionTokens": None, "totalTokens": None},
            {"modelName": "qwen-b", "promptTokens": 80, "completionTokens": 20, "totalTokens": 100},
        ])
        self.assertEqual(summary["totalCalls"], 3)
        self.assertEqual(summary["promptTokens"], 200)
        self.assertEqual(summary["completionTokens"], 60)
        self.assertEqual(summary["totalTokens"], 260)
        self.assertEqual(summary["unknownCalls"], 1)
        self.assertEqual(len(summary["byModel"]), 2)

    def testLangsmithTracingSwitchDefaultsOffAndEnablesOnlyWithKey(self):
        with patch.dict(environ, {"LANGSMITH_TRACING_ENABLED": "0", "LANGSMITH_API_KEY": ""}, clear=False), \
            patch.object(modelGateway, "tracing_context") as ctx:
            modelGateway.langsmithTracingContext()
            ctx.assert_called_once_with(enabled=False, parent=False)

        with patch.dict(
            environ,
            {"LANGSMITH_TRACING_ENABLED": "1", "LANGSMITH_API_KEY": "synthetic-key", "LANGSMITH_PROJECT": "cp-dev"},
            clear=False,
        ), patch.object(modelGateway, "tracing_context") as ctx:
            modelGateway.langsmithTracingContext()
            ctx.assert_called_once_with(enabled=True, project_name="cp-dev")


class SessionAndUsageHttpTests(TestCase):
    """验证 /api/v1/sessions 与 /api/v1/usage/daily 权限、幂等、乐观锁与维度统计。"""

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
            new=AsyncMock(side_effect={self.token: {"userId": self.userId, "username": "tester"}}.get),
        ))

    def testSessionRoutesEnforceAuthOriginAndNotFound(self):
        sessionId = uuid4()
        self.assertEqual(self.client.get("/api/v1/sessions").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/usage/daily").status_code, 401)

        noOrigin = self.client.post(
            "/api/v1/sessions",
            json={"projectId": str(uuid4()), "idempotencyKey": "start-key-001"},
            headers={"Cookie": self.headers["Cookie"]},
        )
        self.assertEqual(noOrigin.status_code, 403)

        engine = FakeEngine([[]])
        with patch.object(app.state, "engine", engine, create=True):
            missing = self.client.get(
                f"/api/v1/sessions/{sessionId}",
                headers={"Cookie": self.headers["Cookie"]},
            )
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["code"], "SESSION_NOT_FOUND")
        self.assertEqual(missing.headers["cache-control"], "no-store")

    def testActionEnforcesIdempotencyConflictAndOptimisticVersionLock(self):
        sessionId = uuid4()
        questionId = uuid4()
        now = datetime(2026, 12, 1, 17, 20, tzinfo=timezone.utc)

        # 1. 同幂等键不同负载 → 409 IDEMPOTENCY_CONFLICT（先锁会话行再查幂等记录）
        conflictEngine = FakeEngine([
            [{
                "sessionId": sessionId,
                "userId": self.userId,
                "projectId": uuid4(),
                "status": "awaitingAnswer",
                "version": 2,
                "currentQuestionId": questionId,
                "threadId": "diag-1",
                "snapshot": {},
                "createdAt": now,
                "updatedAt": now,
                "completedAt": None,
            }],
            [{
                "operationId": uuid4(),
                "requestHash": "different-hash",
                "status": "succeeded",
            }],
        ])
        with patch.object(app.state, "engine", conflictEngine, create=True):
            conflict = self.client.post(
                f"/api/v1/sessions/{sessionId}/actions",
                json={
                    "action": "skip",
                    "expectedVersion": 2,
                    "idempotencyKey": "action-key-001",
                    "questionId": str(questionId),
                },
                headers=self.headers,
            )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["code"], "IDEMPOTENCY_CONFLICT")

        # 2. 乐观锁版本号不一致 → 409 SESSION_VERSION_CONFLICT
        staleEngine = FakeEngine([
            [{
                "sessionId": sessionId,
                "userId": self.userId,
                "projectId": uuid4(),
                "status": "awaitingAnswer",
                "version": 3,
                "currentQuestionId": questionId,
                "threadId": "diag-1",
                "snapshot": {},
                "createdAt": now,
                "updatedAt": now,
                "completedAt": None,
            }],
            [],
        ])
        with patch.object(app.state, "engine", staleEngine, create=True):
            stale = self.client.post(
                f"/api/v1/sessions/{sessionId}/actions",
                json={
                    "action": "skip",
                    "expectedVersion": 2,
                    "idempotencyKey": "action-key-002",
                    "questionId": str(questionId),
                },
                headers=self.headers,
            )
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["code"], "SESSION_VERSION_CONFLICT")

    def testDailyUsageEndpointReturnsProjectAndResumeDimensionBreakdown(self):
        resumeId = uuid4()
        projectId = uuid4()
        sessionId = uuid4()
        engine = FakeEngine([[
            {
                "userId": self.userId,
                "resumeId": resumeId,
                "projectId": projectId,
                "sessionId": sessionId,
                "modelName": "Qwen/Qwen3.5-35B-A3B",
                "promptTokens": 500,
                "completionTokens": 180,
                "totalTokens": 680,
            },
            {
                "userId": self.userId,
                "resumeId": resumeId,
                "projectId": projectId,
                "sessionId": sessionId,
                "modelName": "Qwen/Qwen3.5-35B-A3B",
                "promptTokens": 400,
                "completionTokens": 120,
                "totalTokens": 520,
            },
        ]])
        with patch.object(app.state, "engine", engine, create=True), \
            self.assertLogs("uvicorn.error.tokenUsage", level="INFO") as logs:
            response = self.client.get(
                "/api/v1/usage/daily?date=2026-12-01",
                headers={"Cookie": self.headers["Cookie"]},
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["date"], "2026-12-01")
        self.assertEqual(body["totalCalls"], 2)
        self.assertEqual(body["promptTokens"], 900)
        self.assertEqual(body["completionTokens"], 300)
        self.assertEqual(body["totalTokens"], 1200)
        self.assertEqual(body["byProject"][0]["projectId"], str(projectId))
        self.assertEqual(body["byProject"][0]["resumeId"], str(resumeId))
        self.assertTrue(any("[Token统计-当日总量]" in line for line in logs.output))

    def testCreateSessionStreamEmitsStageDeltaAndDoneWithoutUserTokenStats(self):
        from app.interview.sessionModels import PendingQuestionView, SessionTopicSummary, SessionView

        now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
        sessionId = uuid4()
        projectId = uuid4()
        questionId = uuid4()
        stubView = SessionView(
            sessionId=sessionId,
            projectId=projectId,
            projectName="星桥平台",
            projectRevision=1,
            seniorityBand="mid_2_5",
            status="awaitingAnswer",
            version=2,
            currentTurnNumber=1,
            maxQuestions=8,
            stopReason=None,
            topics=[SessionTopicSummary(
                topicId="topic-1",
                criterionId="frontend.performance",
                criterionName="性能优化与指标归因",
                claimText="首屏加载耗时降低 40%",
                status="open",
                depth=0,
                coveredAngles=[],
                openGaps=[],
            )],
            pendingQuestion=PendingQuestionView(
                questionId=questionId,
                turnNumber=1,
                topicId="topic-1",
                topicName="性能优化与指标归因",
                criterionId="frontend.performance",
                intent="main",
                targetAngle="瓶颈定位",
                effectiveBand="mid_2_5",
                text="请说明你在星桥平台首屏优化时的具体排查工具和基线口径。",
            ),
            createdAt=now,
            updatedAt=now,
            completedAt=None,
        )
        with patch.object(app.state, "engine", FakeEngine([]), create=True), \
            patch("app.interview.sessionRoutes.startOrResumeSession", new=AsyncMock(return_value=stubView)):
            response = self.client.post(
                "/api/v1/sessions/stream",
                json={"projectId": str(projectId), "idempotencyKey": "stream-key-001"},
                headers=self.headers,
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        self.assertEqual(response.headers["cache-control"], "no-store")
        text = response.text
        self.assertIn("event: stage\n", text)
        self.assertIn("event: delta\n", text)
        self.assertIn("event: done\n", text)
        self.assertNotIn("usageSummary", text)

    def testRewindRestoresPreviousTurnAndPreservesModelBudget(self):
        """返回上一题需鉴权与 Origin 校验；回溯检查点后带回原回答且保留累计模型调用预算。"""
        from asyncio import run
        from json import dumps
        from uuid import UUID
        from langgraph.checkpoint.memory import MemorySaver
        from langgraph.types import Command
        from app.interview.diagnosisGraph import QuestionModelDraft, buildDiagnosisGraph
        from app.interview.modelGateway import RawModelReply
        from app.interview.sessionModels import SessionRewindInput
        from app.interview.sessionService import rewindPreviousTurn

        sessionId = uuid4()
        self.assertEqual(
            self.client.post(
                f"/api/v1/sessions/{sessionId}/rewind",
                json={"expectedVersion": 2, "idempotencyKey": "rw-000001"},
                headers={"Origin": appOrigin},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/sessions/{sessionId}/rewind",
                json={"expectedVersion": 2, "idempotencyKey": "rw-000001"},
                headers={"Cookie": self.headers["Cookie"]},
            ).status_code,
            403,
        )

        async def exercise():
            calls = 0

            async def stubInvoker(_inst, _payload, draftType):
                nonlocal calls
                calls += 1
                if draftType is QuestionModelDraft:
                    return RawModelReply(
                        content=dumps({
                            "text": f"这是第 {calls} 次生成的具体前端架构追问题目。",
                            "intent": f"intent-{calls}",
                            "targetAngle": f"angle-{calls}",
                        }, ensure_ascii=False),
                        modelName="stub",
                    )
                return RawModelReply(
                    content=dumps({
                        "status": "partial",
                        "rationale": "回答提到了核心思路但缺少边界条件。",
                        "evidenceQuote": "回答内容",
                        "coveredAngle": None,
                        "gap": "缺少异常边界说明",
                        "suggestedNext": "deepen",
                    }, ensure_ascii=False),
                    modelName="stub",
                )

            graph = buildDiagnosisGraph(MemorySaver(), rawInvoker=stubInvoker)
            threadId = f"diag-{sessionId}"
            cfg = {"configurable": {"thread_id": threadId}}
            await graph.ainvoke({
                "sessionId": str(sessionId),
                "seniorityBand": "mid_2_5",
                "projectSummary": {"projectName": "星桥平台"},
                "claims": [],
                "limits": {"maxQuestions": 5, "maxModelCalls": 16},
            }, cfg)
            snap1 = await graph.aget_state(cfg)
            q1Id = UUID(snap1.values["pendingQuestion"]["questionId"])

            await graph.ainvoke(Command(resume={"type": "answer", "answerText": "初版回答内容"}), cfg)
            snap2 = await graph.aget_state(cfg)
            q2Id = UUID(snap2.values["pendingQuestion"]["questionId"])
            callsBeforeRewind = int(snap2.values["modelCallsUsed"])
            self.assertGreaterEqual(callsBeforeRewind, 3)

            now = datetime(2026, 12, 2, 16, 15, tzinfo=timezone.utc)
            projectId = uuid4()
            prevTurnId = uuid4()
            updatedRow = {
                "sessionId": sessionId,
                "userId": self.userId,
                "projectId": projectId,
                "projectRevision": 1,
                "seniorityBand": "mid_2_5",
                "threadId": threadId,
                "snapshot": {"projectName": "星桥平台"},
                "plan": {
                    "limits": snap1.values["limits"],
                    "topics": snap1.values["topics"],
                    "pendingQuestion": snap1.values["pendingQuestion"],
                },
                "status": "awaitingAnswer",
                "currentQuestionId": q1Id,
                "currentTurnNumber": 1,
                "version": 4,
                "stopReason": None,
                "createdAt": now,
                "updatedAt": now,
                "completedAt": None,
            }
            engine = FakeEngine([
                [],  # existingOp
                [updatedRow | {"version": 3, "currentQuestionId": q2Id, "currentTurnNumber": 2}],  # sessionRow FOR UPDATE
                None,  # runningOp scalar
                [  # recentTurns DESC limit 2
                    {"turnId": uuid4(), "turnNumber": 2, "questionId": q2Id, "answerStatus": "pending", "answerText": None},
                    {"turnId": prevTurnId, "turnNumber": 1, "questionId": q1Id, "answerStatus": "answered", "answerText": "初版回答内容"},
                ],
                [],  # insert sessionOperations
                [],  # delete interviewTurns > 1
                [],  # update interviewTurns prevTurn -> pending
                [],  # update interviewSessions
                [],  # update sessionOperations -> succeeded
                [updatedRow],  # select updated interviewSessions
            ])

            view = await rewindPreviousTurn(
                engine,
                graph,
                userId=self.userId,
                sessionId=sessionId,
                payload=SessionRewindInput(expectedVersion=3, idempotencyKey="rewind-key-001"),
            )
            self.assertEqual(view.currentTurnNumber, 1)
            self.assertEqual(view.version, 4)
            self.assertEqual(view.pendingQuestion.questionId, q1Id)
            self.assertEqual(view.draftAnswerText, "初版回答内容")

            # 确认回溯后重新提交新回答，图使用修改后的内容并保留累计 modelCallsUsed
            await graph.ainvoke(Command(resume={"type": "answer", "answerText": "修改后的回答内容"}), cfg)
            afterEdit = await graph.aget_state(cfg)
            self.assertEqual(afterEdit.values["recentTurns"][-1]["answerText"], "修改后的回答内容")
            self.assertGreater(afterEdit.values["modelCallsUsed"], callsBeforeRewind)

        run(exercise())

    def testForceNewAbandonsPriorAwaitingSessionAndListFiltersAbandoned(self):
        """验证 forceNew=True 成功建单后会将同项目旧 awaitingAnswer 会话标为 abandoned，且 listSessions 过滤 abandoned。"""
        from asyncio import run
        from json import dumps
        from langgraph.checkpoint.memory import MemorySaver
        from app.interview.diagnosisGraph import buildDiagnosisGraph
        from app.interview.modelGateway import RawModelReply
        from app.interview.sessionModels import SessionCreateInput

        async def exercise():
            projectId = uuid4()
            now = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)

            async def stubInvoker(_inst, _payload, _draftType):
                return RawModelReply(
                    content=dumps({
                        "text": "请结合实际项目说明状态管理与渲染优化方案。",
                        "intent": "main",
                        "targetAngle": "状态管理",
                    }, ensure_ascii=False),
                    modelName="stub",
                )

            graph = buildDiagnosisGraph(MemorySaver(), rawInvoker=stubInvoker)
            projectRow = {
                "projectId": projectId,
                "userId": self.userId,
                "resumeId": None,
                "projectName": "即嗨比分网站",
                "projectDescription": "实时比分平台",
                "techStack": "Vue2",
                "workContent": "负责核心列表渲染与长连接推送",
                "workResults": "首屏渲染提速",
                "revision": 1,
            }
            newSessionRow = {
                "sessionId": uuid4(),
                "userId": self.userId,
                "projectId": projectId,
                "projectRevision": 1,
                "seniorityBand": "senior_5_10",
                "threadId": "diag-test",
                "snapshot": {"projectName": "即嗨比分网站"},
                "plan": {"limits": {"maxQuestions": 8, "maxModelCalls": 24}, "topics": []},
                "status": "awaitingAnswer",
                "currentQuestionId": None,
                "currentTurnNumber": 1,
                "version": 2,
                "stopReason": None,
                "createdAt": now,
                "updatedAt": now,
                "completedAt": None,
            }

            engine = FakeEngine([
                [projectRow],      # 预查 project
                [],                # preExistingStart
                projectId,         # Stage A lock project scalar
                [],                # Stage A existingStart
                [],                # insert interviewSessions
                [],                # insert sessionOperations
                [],                # Stage C insert interviewTurns
                [],                # Stage C abandon prior awaitingAnswer sessions
                [],                # Stage C update current interviewSessions
                [],                # Stage C recordUsageEvents
                [],                # Stage C update sessionOperations -> succeeded
                [],                # summarizeSessionUsage
                [newSessionRow],   # loadSessionView select
            ])
            with patch(
                "app.interview.sessionService.fetchProjectAndClaims",
                new=AsyncMock(return_value=(projectRow, [])),
            ), patch(
                "app.interview.sessionService.extractAndStoreProjectClaims",
                new=AsyncMock(return_value=(projectRow, [])),
            ):
                await sessionService.startOrResumeSession(
                    engine,
                    graph,
                    userId=self.userId,
                    payload=SessionCreateInput(
                        projectId=projectId,
                        seniorityBand="senior_5_10",
                        idempotencyKey=f"force-new-{uuid4().hex[:8]}",
                        forceNew=True,
                    ),
                )

            executedSql = [str(stmt) for stmt, _params in engine.executed]
            self.assertTrue(
                any(
                    'UPDATE "interviewSessions"' in sql and '"sessionId" !=' in sql and "status=" in sql.replace(" ", "")
                    for sql in executedSql
                ),
                f"Expected Stage C to abandon prior awaitingAnswer sessions, got: {executedSql}",
            )

            listEngine = FakeEngine([[]])
            await sessionService.listUserSessions(listEngine, userId=self.userId, projectId=projectId)
            listSql = str(listEngine.executed[0][0])
            self.assertIn("status !=", listSql)
            self.assertIn("answeredTurnCount", listSql)
            self.assertIn("answerStatus", listSql)

        run(exercise())
