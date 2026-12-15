"""回归认证接口的真实 HTTP 响应契约。"""

from secrets import token_hex
from unittest import TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.auth import authRoutes
from app.auth.authRoutes import RegisterInput, parseAllowedOrigins
from app.auth.authSessionStore import sessionCookie
from main import app


class AuthHttpTests(TestCase):
    """以 FastAPI 实际路由和响应处理验证查询边界。"""

    def testRegistrationPasswordLengthBoundaries(self):
        """按字符数校验注册密码，允许 8 到 128 个字符。"""
        for password in ("七个字符测试呀", "Ab1!" * 32 + "x"):
            with self.subTest(length=len(password)), self.assertRaises(ValidationError):
                RegisterInput(username="tester", password=password)
        for password in ("八个字符测试一下", "Ab1!" * 32):
            with self.subTest(length=len(password)):
                self.assertEqual(RegisterInput(username="tester", password=password).password, password)

    def testSessionLookupFailureIsNotCached(self):
        """模拟会话读取失败，客户端仍能收到安全的 503。"""
        with patch.object(app.state.authStore, "findUser", new=AsyncMock(side_effect=SQLAlchemyError("内部测试异常"))):
            response = TestClient(app).get("/api/v1/me", headers={"Cookie": f"{sessionCookie}={token_hex(32)}"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertNotIn("Set-Cookie", response.headers)
        self.assertEqual(response.json()["code"], "AUTH_UNAVAILABLE")
        self.assertNotIn("内部测试异常", response.text)

    def testReadOnlyIdentityResponseDoesNotRewriteCookie(self):
        """查询成功也不发送 Cookie，迟到的响应不能覆盖重签或退出。"""
        userId = uuid4()
        with patch.object(app.state.authStore, "findUser", new=AsyncMock(
            return_value={"userId": userId, "username": "testUser"},
        )):
            response = TestClient(app).get("/api/v1/me", headers={"Cookie": f"{sessionCookie}={token_hex(32)}"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"userId": str(userId), "username": "testUser"})
        self.assertNotIn("Set-Cookie", response.headers)

    def testWriteRequestsWithoutOriginAreRejected(self):
        """缺少可信来源时，三个写入口均拒绝请求。"""
        client = TestClient(app)
        for path in ("register", "login", "logout"):
            with self.subTest(path=path):
                response = client.post(f"/api/v1/auth/{path}", json={
                    "username": "tester", "password": "仅供测试的有效长密码一二三四五六七八",
                })
                self.assertEqual(response.status_code, 403)
                self.assertNotIn("Set-Cookie", response.headers)

    def testParseAllowedOriginsSupportsMultipleAndValidatesSecurity(self):
        """支持逗号分隔多来源并去重，同时拒绝非法格式、非本机 HTTP 与协议混配。"""
        self.assertEqual(
            parseAllowedOrigins(" http://127.0.0.1:5173/ , http://localhost:5173 , http://127.0.0.1:5173 "),
            ("http://127.0.0.1:5173", "http://localhost:5173"),
        )
        self.assertEqual(
            parseAllowedOrigins("https://codeprobe.example.com,https://www.codeprobe.example.com/"),
            ("https://codeprobe.example.com", "https://www.codeprobe.example.com"),
        )
        for invalid in (
            "",
            " , ",
            "http://example.com",
            "https://*.example.com",
            "https://example.com/app",
            "https://codeprobe.example.com,http://127.0.0.1:5173",
        ):
            with self.subTest(raw=invalid), self.assertRaises(ValueError):
                parseAllowedOrigins(invalid)

    def testWriteRequestsAllowAnyConfiguredOrigin(self):
        """配置多个可信来源时，列表内任意来源都可通过来源校验，列表外仍返回 403。"""
        client = TestClient(app)
        with patch.object(
            authRoutes,
            "allowedOrigins",
            ("http://127.0.0.1:5173", "http://localhost:5173"),
        ), patch.object(app.state.authStore, "revoke", new=AsyncMock()):
            for origin in ("http://127.0.0.1:5173", "http://localhost:5173"):
                with self.subTest(origin=origin):
                    response = client.post("/api/v1/auth/logout", headers={"Origin": origin})
                    self.assertEqual(response.status_code, 204)
            denied = client.post("/api/v1/auth/logout", headers={"Origin": "http://127.0.0.1:4173"})
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(denied.json()["code"], "AUTH_ORIGIN_FORBIDDEN")
