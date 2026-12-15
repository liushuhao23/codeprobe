"""校验技术声明原文核对、待核推测降级、幂等复用、接口权限与异步调度背压。"""

from asyncio import run
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from json import dumps
from secrets import token_hex
from unittest import TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from langchain_core.runnables import RunnableLambda

from app.auth.authRoutes import appOrigin
from app.auth.authSessionStore import sessionCookie
from app.projects import claimExtractor
from app.projects.claimModels import ClaimModelDraft
from main import app


class FakeResult:
    """模拟 SQLAlchemy 结果集。"""

    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def one_or_none(self):
        return self._rows[0] if self._rows else None


class FakeEngine:
    """按顺序回放查询结果，记录写入语句。"""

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


class ClaimVerificationTests(TestCase):
    """验证声明逐字原文核对与待核推测降级逻辑。"""

    def testVerifyClaimDraftSeparatesGroundedAndInferredClaims(self):
        projectRow = {
            "projectName": "星桥工单平台",
            "projectDescription": "面向企业内部的多端工单协作平台。",
            "techStack": "Vue 3、TypeScript、Vite、Pinia",
            "workContent": "1. 基于 Vue-i18n 封装国际化访问方法，兼容 .vue 页面和普通 .js 文件。\n2. 拆分路由实现按需加载。",
            "workResults": "首屏加载耗时降低 40%。",
        }
        draft = ClaimModelDraft.model_validate({
            "claims": [
                {
                    "claimText": "基于 Vue-i18n 封装跨 .vue 和 .js 文件的国际化访问方案",
                    "sourceField": "workContent",
                    "evidenceQuote": "基于 Vue-i18n 封装国际化访问方法，兼容 .vue 页面和普通 .js 文件",
                    "knowledgePoints": ["Vue-i18n", "模块化封装", "vue-i18n"],
                },
                {
                    "claimText": "搭建了完整的微前端沙箱隔离体系",
                    "sourceField": "workContent",
                    "evidenceQuote": "独立搭建微前端沙箱并解决样式污染",
                    "knowledgePoints": ["微前端", "JS 沙箱"],
                },
                {
                    "claimText": "通过路由拆分将首屏加载耗时降低 40%",
                    "sourceField": "workResults",
                    "evidenceQuote": "首屏加载耗时降低40%",
                    "knowledgePoints": ["首屏性能优化", "指标验证"],
                },
            ]
        })
        verified = claimExtractor.verifyClaimDraft(projectRow, draft)
        self.assertEqual(len(verified), 3)
        # 原文提取项排在前面，且状态为 confirmed；知识关键词去重。
        self.assertEqual(verified[0]["sourceType"], "extracted")
        self.assertEqual(verified[0]["status"], "confirmed")
        self.assertEqual(verified[0]["knowledgePoints"], ["Vue-i18n", "模块化封装"])
        self.assertEqual(verified[1]["sourceType"], "extracted")
        self.assertEqual(verified[1]["evidenceQuote"], "首屏加载耗时降低 40%")
        # 编造引用被降级为 inferred + pending，并清空伪造原文。
        self.assertEqual(verified[2]["sourceType"], "inferred")
        self.assertEqual(verified[2]["status"], "pending")
        self.assertIsNone(verified[2]["sourceField"])
        self.assertIsNone(verified[2]["evidenceQuote"])

    def testScheduleClaimExtractionDeduplicatesAndRespectsQueueLimit(self):
        async def exercise():
            userId = uuid4()
            p1, p2 = uuid4(), uuid4()
            modelStub = RunnableLambda(AsyncMock(return_value='{"claims":[]}'))
            with patch.object(claimExtractor, "activeExtractions", set()), \
                patch.object(claimExtractor, "backgroundTasks", set()), \
                patch.object(claimExtractor, "claimQueueLimit", 1), \
                patch.object(claimExtractor, "getProjectModel", return_value=modelStub), \
                patch.object(claimExtractor, "runBackgroundExtraction", new=AsyncMock()):
                count = claimExtractor.scheduleClaimExtraction(
                    None, userId, [(p1, 1), (p1, 1), (p2, 1)],
                )
                self.assertEqual(count, 1)
                self.assertTrue(claimExtractor.isProjectExtracting(p1))
                self.assertFalse(claimExtractor.isProjectExtracting(p2))
        run(exercise())


class ClaimHttpTests(TestCase):
    """验证 /api/v1/projects/{projectId}/claims 与 claim-extractions 路由契约。"""

    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.userId = uuid4()
        self.projectId = uuid4()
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

    def testGetClaimsRequiresAuthAndHandlesMissingProject(self):
        unauth = self.client.get(f"/api/v1/projects/{self.projectId}/claims")
        self.assertEqual(unauth.status_code, 401)

        engine = FakeEngine([[]])
        with patch.object(app.state, "engine", engine, create=True):
            missing = self.client.get(
                f"/api/v1/projects/{self.projectId}/claims",
                headers={"Cookie": self.headers["Cookie"]},
            )
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["code"], "PROJECT_NOT_FOUND")
        self.assertEqual(missing.headers["cache-control"], "no-store")

    def testExtractClaimsReusesExistingRevisionWithoutCallingModelAndRejectsStaleRevision(self):
        now = datetime(2026, 12, 1, 13, 40, tzinfo=timezone.utc)
        projectRow = {
            "projectId": self.projectId,
            "userId": self.userId,
            "projectName": "星桥平台",
            "projectDescription": "工单系统",
            "techStack": "Vue 3",
            "workContent": "封装通用表单组件",
            "workResults": "减少重复代码 50%",
            "revision": 2,
        }
        existingClaim = {
            "claimId": uuid4(),
            "projectRevision": 2,
            "claimText": "封装通用表单组件提升复用性",
            "sourceType": "extracted",
            "sourceField": "workContent",
            "evidenceQuote": "封装通用表单组件",
            "knowledgePoints": ["Vue 组件封装"],
            "status": "confirmed",
            "sortOrder": 0,
            "updatedAt": now,
        }

        noOrigin = self.client.post(
            f"/api/v1/projects/{self.projectId}/claim-extractions",
            headers={"Cookie": self.headers["Cookie"]},
        )
        self.assertEqual(noOrigin.status_code, 403)

        # 修订号冲突返回 409，不调用模型。
        conflictEngine = FakeEngine([[projectRow], [existingClaim]])
        with patch.object(app.state, "engine", conflictEngine, create=True), \
            patch.object(claimExtractor, "getProjectModel") as modelFactory:
            conflict = self.client.post(
                f"/api/v1/projects/{self.projectId}/claim-extractions",
                json={"expectedRevision": 1},
                headers=self.headers,
            )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["code"], "PROJECT_REVISION_CONFLICT")
        modelFactory.assert_not_called()

        # 同修订已有声明且 force=False 时直接复用，不调用模型。
        reuseEngine = FakeEngine([[projectRow], [existingClaim]])
        with patch.object(app.state, "engine", reuseEngine, create=True), \
            patch.object(claimExtractor, "getProjectModel") as modelFactory:
            reused = self.client.post(
                f"/api/v1/projects/{self.projectId}/claim-extractions",
                json={"expectedRevision": 2},
                headers=self.headers,
            )
        self.assertEqual(reused.status_code, 200)
        body = reused.json()
        self.assertEqual(body["status"], "ready")
        self.assertEqual(body["confirmedCount"], 1)
        self.assertEqual(body["claims"][0]["claimText"], "封装通用表单组件提升复用性")
        modelFactory.assert_not_called()

    def testExtractClaimsCallsModelVerifiesAndStoresWhenEmpty(self):
        now = datetime(2026, 12, 1, 13, 45, tzinfo=timezone.utc)
        projectRow = {
            "projectId": self.projectId,
            "userId": self.userId,
            "projectName": "星桥平台",
            "projectDescription": "工单系统",
            "techStack": "Vue 3",
            "workContent": "封装通用表单组件",
            "workResults": "减少重复代码 50%",
            "revision": 1,
        }
        storedClaim = {
            "claimId": uuid4(),
            "projectRevision": 1,
            "claimText": "封装通用表单组件",
            "sourceType": "extracted",
            "sourceField": "workContent",
            "evidenceQuote": "封装通用表单组件",
            "knowledgePoints": ["Vue 3", "表单抽象"],
            "status": "confirmed",
            "sortOrder": 0,
            "updatedAt": now,
        }
        invoke = AsyncMock(return_value=dumps({
            "claims": [{
                "claimText": "封装通用表单组件",
                "sourceField": "workContent",
                "evidenceQuote": "封装通用表单组件",
                "knowledgePoints": ["Vue 3", "表单抽象"],
            }]
        }, ensure_ascii=False))
        # 依次对应：初次读项目、初次读空声明、事务内复核修订号、查是否已有声明、插入声明、重读项目、重读已存声明。
        engine = FakeEngine([[projectRow], [], 1, None, [], [projectRow], [storedClaim]])
        with patch.object(app.state, "engine", engine, create=True), \
            patch.object(claimExtractor, "getProjectModel", return_value=RunnableLambda(invoke)):
            response = self.client.post(
                f"/api/v1/projects/{self.projectId}/claim-extractions",
                json={"expectedRevision": 1},
                headers=self.headers,
            )
        self.assertEqual(response.status_code, 200)
        invoke.assert_awaited_once()
        body = response.json()
        self.assertEqual(body["status"], "ready")
        self.assertEqual(body["confirmedCount"], 1)
        self.assertEqual(body["claims"][0]["evidenceQuote"], "封装通用表单组件")
