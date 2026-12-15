"""校验简历版本分组接口的鉴权、聚合、重命名和批量保存元数据。"""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from secrets import token_hex
from unittest import TestCase
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth.authRoutes import appOrigin
from app.auth.authSessionStore import sessionCookie
from app.projects.projectWriteModels import ProjectBatchInput
from main import app


class FakeResult:
    """模拟 SQLAlchemy 结果集映射输出。"""

    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def one_or_none(self):
        return self._rows[0] if self._rows else None


class FakeEngine:
    """按顺序返回预置查询结果，验证接口聚合与写入契约。"""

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


class ResumeGroupHttpTests(TestCase):
    """验证 /api/v1/resumes 读取、重命名与批量保存简历元数据。"""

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

    def testBatchInputAcceptsOptionalResumeMetadata(self):
        """批量保存模型兼容旧负载，同时接受简历名称和来源类型。"""
        baseItem = {
            "projectName": "星桥平台",
            "projectDescription": "工单协作系统",
            "techStack": "Vue 3",
            "workContent": "负责筛选模块",
            "workResults": "筛选耗时降低 30%",
        }
        plain = ProjectBatchInput.model_validate({"projects": [baseItem]})
        self.assertIsNone(plain.resumeName)
        self.assertIsNone(plain.sourceType)
        grouped = ProjectBatchInput.model_validate({
            "projects": [baseItem],
            "resumeName": " 春招前端简历 ",
            "sourceType": "resumeImport",
        })
        self.assertEqual(grouped.resumeName, "春招前端简历")
        self.assertEqual(grouped.sourceType, "resumeImport")

    def testListResumesRequiresAuthAndGroupsProjects(self):
        """未登录返回 401；已登录按简历版本归类，未归属项目进入 manualProjects。"""
        unauth = self.client.get("/api/v1/resumes")
        self.assertEqual(unauth.status_code, 401)
        self.assertEqual(unauth.headers["cache-control"], "no-store")

        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        resumeId = uuid4()
        p1, p2, p3 = uuid4(), uuid4(), uuid4()
        engine = FakeEngine([
            [{
                "resumeId": resumeId,
                "resumeName": "前端简历",
                "sourceType": "resumeImport",
                "createdAt": now,
                "updatedAt": now,
            }],
            [
                {"projectId": p1, "resumeId": resumeId, "projectName": "星桥平台", "techStack": "Vue 3", "revision": 1, "updatedAt": now},
                {"projectId": p2, "resumeId": None, "projectName": "手动项目", "techStack": None, "revision": 1, "updatedAt": now},
                {"projectId": p3, "resumeId": None, "projectName": "历史项目", "techStack": "React", "revision": 2, "updatedAt": now},
            ],
            [
                {"projectId": p1, "projectRevision": 1},
            ],
            1,
            2,
        ])
        with (
            patch.object(app.state, "engine", engine, create=True),
            patch("app.projects.resumeGroupRoutes.isProjectExtracting", side_effect=lambda pid: pid == p2),
        ):
            response = self.client.get("/api/v1/resumes", headers={"Cookie": self.headers["Cookie"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.json()
        self.assertEqual(len(body["resumes"]), 1)
        self.assertEqual(body["resumes"][0]["resumeName"], "前端简历")
        self.assertEqual([item["projectId"] for item in body["resumes"][0]["projects"]], [str(p1)])
        self.assertEqual(body["resumes"][0]["projects"][0]["claimStatus"], "ready")
        self.assertEqual([item["projectId"] for item in body["manualProjects"]], [str(p2), str(p3)])
        self.assertEqual(
            [item["claimStatus"] for item in body["manualProjects"]],
            ["extracting", "empty"],
        )
        self.assertEqual(
            body["summary"],
            {
                "totalProjects": 3,
                "inProgressSessions": 1,
                "reportCount": 2,
            },
        )

    def testRenameResumeValidatesOriginInputAndOwnership(self):
        """重命名校验来源、空名称，支持更新成功与跨账号/不存在 404。"""
        resumeId = uuid4()
        noOrigin = self.client.patch(
            f"/api/v1/resumes/{resumeId}",
            json={"resumeName": "新名称"},
            headers={"Cookie": self.headers["Cookie"]},
        )
        self.assertEqual(noOrigin.status_code, 403)

        blankName = self.client.patch(
            f"/api/v1/resumes/{resumeId}",
            json={"resumeName": "   "},
            headers=self.headers,
        )
        self.assertEqual(blankName.status_code, 422)
        self.assertEqual(blankName.json()["code"], "INVALID_RESUME_INPUT")

        now = datetime(2026, 12, 1, 12, 5, tzinfo=timezone.utc)
        engine = FakeEngine([
            [{"resumeId": resumeId, "resumeName": "春招改版 v2", "updatedAt": now}],
            [],
        ])
        with patch.object(app.state, "engine", engine, create=True):
            updated = self.client.patch(
                f"/api/v1/resumes/{resumeId}",
                json={"resumeName": " 春招改版 v2 "},
                headers=self.headers,
            )
            missing = self.client.patch(
                f"/api/v1/resumes/{uuid4()}",
                json={"resumeName": "不存在"},
                headers=self.headers,
            )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["resumeName"], "春招改版 v2")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["code"], "RESUME_NOT_FOUND")

    def testDeleteResumeDeletesProjectsAndResumeInTransaction(self):
        """删除简历时校验来源与归属，存在时先删关联项目再删简历版本。"""
        resumeId = uuid4()
        noOrigin = self.client.delete(f"/api/v1/resumes/{resumeId}", headers={"Cookie": self.headers["Cookie"]})
        self.assertEqual(noOrigin.status_code, 403)

        engine = FakeEngine([resumeId, [], [], [], None])
        with patch.object(app.state, "engine", engine, create=True):
            deleted = self.client.delete(f"/api/v1/resumes/{resumeId}", headers=self.headers)
            missing = self.client.delete(f"/api/v1/resumes/{uuid4()}", headers=self.headers)
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(deleted.headers["cache-control"], "no-store")
        # 依次为：查简历存在性、查旗下项目 ID、删除关联项目、删除简历本身。
        self.assertEqual(engine.executed[2][0].table.name, "projects")
        self.assertEqual(engine.executed[3][0].table.name, "resumes")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["code"], "RESUME_NOT_FOUND")

    def testDeleteSingleProjectValidatesOriginAndOwnership(self):
        """删除单个项目校验来源与归属，不存在或跨账号返回 404。"""
        projectId = uuid4()
        noOrigin = self.client.delete(f"/api/v1/projects/{projectId}", headers={"Cookie": self.headers["Cookie"]})
        self.assertEqual(noOrigin.status_code, 403)

        engine = FakeEngine([[], projectId, [], None])
        with patch.object(app.state, "engine", engine, create=True):
            deleted = self.client.delete(f"/api/v1/projects/{projectId}", headers=self.headers)
            missing = self.client.delete(f"/api/v1/projects/{uuid4()}", headers=self.headers)
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(deleted.headers["cache-control"], "no-store")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["code"], "PROJECT_NOT_FOUND")
