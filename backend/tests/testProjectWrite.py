"""验证项目保存、读取与更新接口的鉴权和真实数据库行为。"""

from asyncio import run
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from os import environ
from secrets import token_hex
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, insert, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.auth.authRoutes import appOrigin
from app.auth.authSessionStore import getTokenDigest, sessionCookie, sessionLifetime
from app.auth.authTables import authSessions, users
from app.projects.projectTables import projects
from app.storage.database import getBusinessUrl
from main import app

batchPath = "/api/v1/projects/batch"
projectsPath = "/api/v1/projects"
projectFields = {
    "projectName": " 订单管理平台 ",
    "projectDescription": "集中查询和处理订单",
    "workContent": "负责订单检索与筛选",
    "workResults": "支持在一个页面定位异常订单",
}


class ProjectWriteAuthTests(TestCase):
    """不连接数据库也能验证防跨源和无会话请求。"""

    def testWritesRequireTrustedOriginAndLogin(self):
        """两个写接口拒绝未登录与来源缺失的请求。"""
        client = TestClient(app)
        self.addCleanup(client.close)
        for method, path, body in [
            ("POST", batchPath, {"projects": [projectFields]}),
            ("PATCH", f"/api/v1/projects/{uuid4()}", {"expectedRevision": 1, "projectName": "新名称"}),
        ]:
            with self.subTest(method=method):
                response = client.request(method, path, json=body)
                self.assertEqual(response.status_code, 403)
                response = client.request(method, path, json=body, headers={"Origin": appOrigin})
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["Cache-Control"], "no-store")

    def testReadsRequireLogin(self):
        """列表和详情对访客返回统一的未登录错误，不缓存响应。"""
        client = TestClient(app)
        self.addCleanup(client.close)
        for path in (projectsPath, f"{projectsPath}/{uuid4()}"):
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json()["code"], "AUTH_REQUIRED")
                self.assertEqual(response.headers["Cache-Control"], "no-store")


@skipUnless(environ.get("AUTH_TEST_DATABASE") == "1", "仅在隔离的 PostgreSQL 上验证项目写入")
class ProjectWriteDatabaseTests(TestCase):
    """从真实 Cookie 到项目行验证保存、事务及账号隔离。"""

    def setUp(self):
        """创建相互隔离的测试账号与会话，服务端使用同一个独立数据库。"""
        self.engine = create_engine(getBusinessUrl())
        self.addCleanup(self.engine.dispose)
        self.userA, self.userB = uuid4(), uuid4()
        self.tokenA, self.tokenB = token_hex(32), token_hex(32)
        createdAt = datetime.now(timezone.utc)
        with self.engine.begin() as connection:
            for userId, token in [(self.userA, self.tokenA), (self.userB, self.tokenB)]:
                connection.execute(insert(users).values(
                    userId=userId, username=f"project{userId.hex[:16]}", passwordHash="仅测试项目写入",
                ))
                connection.execute(insert(authSessions).values(
                    tokenDigest=getTokenDigest(token), userId=userId,
                    createdAt=createdAt, expiresAt=createdAt + timedelta(seconds=sessionLifetime),
                ))
        self.addCleanup(self.removeUsers)
        # 不启动无关的问答检查点，异步连接不跨测试客户端线程复用。
        asyncEngine = create_async_engine(getBusinessUrl(), poolclass=NullPool)
        self.addCleanup(lambda: run(asyncEngine.dispose()))
        self.enterContext(patch.object(app.state, "engine", asyncEngine, create=True))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def removeUsers(self):
        """只清理测试账号及关联数据。"""
        with self.engine.begin() as connection:
            connection.execute(delete(users).where(users.c.userId.in_([self.userA, self.userB])))

    def requestWrite(self, method, path, body, token=None):
        """以指定账号通过实际 HTTP 路由提交业务数据。"""
        return self.client.request(method, path, json=body, headers={
            "Origin": appOrigin, "Cookie": f"{sessionCookie}={token or self.tokenA}",
        })

    def requestRead(self, path=projectsPath, *, token=None, params=None):
        """读取当前会话可见的数据，不依赖写请求的来源头。"""
        return self.client.get(path, params=params, headers={"Cookie": f"{sessionCookie}={token or self.tokenA}"})

    def testListPaginationIsStableAndIsolated(self):
        """时间相同时用项目标识分页，其他账号的数据不会出现。"""
        empty = self.requestRead()
        self.assertEqual(empty.json(), {"projects": [], "nextCursor": None})
        own = self.requestWrite("POST", batchPath, {"projects": [
            projectFields | {"projectName": f"项目 {index}"} for index in range(3)
        ]})
        foreign = self.requestWrite("POST", batchPath, {"projects": [projectFields]}, self.tokenB)
        ownIds = {item["projectId"] for item in own.json()["projects"]}
        foreignId = foreign.json()["projects"][0]["projectId"]
        first = self.requestRead(params={"limit": 2})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["Cache-Control"], "no-store")
        firstPage = first.json()
        second = self.requestRead(params={"limit": 2, "cursor": firstPage["nextCursor"]}).json()
        items = firstPage["projects"] + second["projects"]
        ids = [item["projectId"] for item in items]
        self.assertEqual(ids, sorted(ownIds, reverse=True))
        self.assertNotIn(foreignId, ids)
        self.assertIsNone(second["nextCursor"])
        self.assertEqual(set(items[0]), {"projectId", "projectName", "techStack", "updatedAt"})
        self.assertIsNone(items[0]["techStack"])
        for params in ({"limit": 0}, {"limit": 101}, {"cursor": "无效游标"}):
            with self.subTest(params=params):
                self.assertEqual(self.requestRead(params=params).status_code, 422)
        ownAfterUpdate = min(ownIds)
        self.assertEqual(self.requestWrite("PATCH", f"{projectsPath}/{ownAfterUpdate}", {
            "expectedRevision": 1, "projectName": "最近修改",
        }).status_code, 200)
        self.assertEqual(self.requestRead().json()["projects"][0]["projectId"], ownAfterUpdate)

    def testDetailReturnsFullProjectAndLatestRevisionOnlyToOwner(self):
        """完整项目能读回，更新后的修订号可见，其他账号与不存在同为 404。"""
        created = self.requestWrite("POST", batchPath, {"projects": [projectFields | {"techStack": "Vue 3"}]})
        projectId = created.json()["projects"][0]["projectId"]
        path = f"{projectsPath}/{projectId}"
        response = self.requestRead(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        detail = response.json()
        self.assertEqual(detail["projectId"], projectId)
        self.assertEqual(detail["revision"], 1)
        for key, value in (projectFields | {"techStack": "Vue 3"}).items():
            self.assertEqual(detail[key], value.strip())
        self.assertNotIn("userId", detail)
        self.assertIn("createdAt", detail)
        self.assertIn("updatedAt", detail)
        forbidden = self.requestRead(path, token=self.tokenB)
        missing = self.requestRead(f"{projectsPath}/{uuid4()}")
        self.assertEqual(forbidden.status_code, 404)
        self.assertEqual(forbidden.json()["code"], missing.json()["code"])
        self.assertEqual(self.requestRead(f"{projectsPath}/not-a-uuid").status_code, 422)
        updated = self.requestWrite("PATCH", path, {"expectedRevision": 1, "workResults": "修改后的成果"})
        self.assertEqual(updated.status_code, 200)
        saved = self.requestRead(path).json()
        self.assertEqual(saved["revision"], 2)
        self.assertEqual(saved["workResults"], "修改后的成果")
        self.assertEqual(saved["workContent"], detail["workContent"])

    def testBatchCreationAndInvalidBatchDoesNotPersist(self):
        """第二条无效时整批不落库；有效记录按输入顺序返回，归属来自会话。"""
        invalid = self.requestWrite("POST", batchPath, {"projects": [projectFields, projectFields | {"workResults": " "}]})
        self.assertEqual(invalid.status_code, 422)
        spoofed = self.requestWrite("POST", batchPath, {"projects": [projectFields | {"userId": str(self.userB)}]})
        self.assertEqual(spoofed.status_code, 422)
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(select(projects).where(projects.c.userId == self.userA)).all(), [])

        response = self.requestWrite("POST", batchPath, {
            "projects": [projectFields, projectFields | {"projectName": "第二个项目", "techStack": " Vue 3 "}],
        })
        self.assertEqual(response.status_code, 201)
        items = response.json()["projects"]
        self.assertEqual([item["revision"] for item in items], [1, 1])
        self.assertNotEqual(items[0]["projectId"], items[1]["projectId"])
        with self.engine.connect() as connection:
            rows = connection.execute(select(projects).where(projects.c.userId == self.userA)).mappings().all()
        byId = {str(row["projectId"]): row for row in rows}
        self.assertEqual([byId[item["projectId"]]["projectName"] for item in items], ["订单管理平台", "第二个项目"])
        self.assertEqual([byId[item["projectId"]]["techStack"] for item in items], [None, "Vue 3"])

    def testDatabaseConflictRollsBackTheWholeBatch(self):
        """模拟第二条主键冲突，验证事务失败不会留下第一条记录。"""
        duplicate = uuid4()
        with patch("app.projects.projectWriteRoutes.uuid4", return_value=duplicate):
            response = self.requestWrite("POST", batchPath, {"projects": [projectFields, projectFields]})
        self.assertEqual(response.status_code, 503)
        with self.engine.connect() as connection:
            self.assertIsNone(connection.scalar(select(projects.c.projectId).where(projects.c.projectId == duplicate)))

    def testUpdatesRespectOwnerAndRevision(self):
        """同修订并发更新仅一条成功，其他账号无法区分项目不存在或不属于他。"""
        created = self.requestWrite("POST", batchPath, {"projects": [projectFields | {"techStack": "Vue 3"}]})
        projectId = created.json()["projects"][0]["projectId"]
        path = f"/api/v1/projects/{projectId}"
        change = {"expectedRevision": 1, "projectName": "更新后的名称", "techStack": None}
        foreign = self.requestWrite("PATCH", path, change, self.tokenB)
        missing = self.requestWrite("PATCH", f"/api/v1/projects/{uuid4()}", change)
        self.assertEqual(foreign.status_code, 404)
        self.assertEqual(missing.json()["code"], foreign.json()["code"])
        for invalid in ({"expectedRevision": 1}, {"expectedRevision": 1, "projectName": None}):
            self.assertEqual(self.requestWrite("PATCH", path, invalid).status_code, 422)
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(self.requestWrite, "PATCH", path, change) for _ in range(2)]
            responses = {response.status_code: response.json() for response in (attempt.result() for attempt in attempts)}
        self.assertEqual(set(responses), {200, 409})
        self.assertEqual(responses[200]["revision"], 2)
        self.assertEqual(responses[409]["code"], "PROJECT_REVISION_CONFLICT")
        with self.engine.connect() as connection:
            row = connection.execute(select(projects).where(projects.c.projectId == UUID(projectId))).mappings().one()
        self.assertEqual(row["projectName"], "更新后的名称")
        self.assertEqual(row["workContent"], projectFields["workContent"])
        self.assertIsNone(row["techStack"])
        self.assertGreaterEqual(row["updatedAt"], row["createdAt"])
