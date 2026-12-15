"""对已经启动的独立测试实例验证用户认证行为。"""

from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from json import dumps, loads
from os import environ
from pathlib import Path
from secrets import token_hex
from subprocess import run
from time import monotonic, sleep
from unittest import TestCase, main, skipUnless
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener

baseUrl = environ.get("AUTH_TEST_URL", "http://127.0.0.1:4173").rstrip("/")


def requestApi(path, *, method="GET", payload=None, client=None, headers=None):
    """发送实际 HTTP 请求，返回状态码、响应头和解析后的正文。"""
    request = Request(
        f"{baseUrl}/api/v1{path}",
        data=dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json", "Origin": baseUrl, **(headers or {})},
        method=method,
    )
    try:
        response = (client or build_opener()).open(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        body = response.read()
        return response.code, response.headers, loads(body) if body else None


def makeCredentials():
    """生成独立测试账号和一次性测试密码。"""
    return {"username": f"tester{token_hex(5)}", "password": f"Test only {token_hex(12)}"}


class AuthFlowTests(TestCase):
    """从同源代理验证登录凭据、会话和失败分支。"""

    def testRegisterLoginReloadAndLogout(self):
        """8 字符密码能注册和登录，退出后旧会话失效。"""
        credentials = {**makeCredentials(), "password": f"a!{token_hex(3)}"}
        browser = build_opener(HTTPCookieProcessor(CookieJar()))
        status, headers, user = requestApi("/auth/register", method="POST", payload=credentials, client=browser)
        self.assertEqual(status, 201)
        self.assertEqual(set(user), {"userId", "username"})
        self.assertIsNone(headers.get("Set-Cookie"))
        self.assertEqual(requestApi("/me", client=browser)[0], 401)
        status, headers, loggedIn = requestApi("/auth/login", method="POST", payload=credentials, client=browser)
        self.assertEqual((status, loggedIn), (200, user))
        cookie = headers["Set-Cookie"]
        self.assertIn("httponly", cookie.lower())
        self.assertIn("samesite=lax", cookie.lower())
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        currentStatus, currentHeaders, currentUser = requestApi("/me", client=browser)
        self.assertEqual((currentStatus, currentUser), (200, user))
        self.assertIsNone(currentHeaders.get("Set-Cookie"), "只读请求不能重发旧会话 Cookie")
        self.assertEqual(requestApi("/auth/logout", method="POST", client=browser)[0], 204)
        self.assertEqual(requestApi("/auth/logout", method="POST", client=browser)[0], 204)
        self.assertEqual(requestApi("/me", client=browser)[0], 401)
        self.assertEqual(requestApi("/me", headers={"Cookie": cookie.split(";", 1)[0]})[0], 401)

    def testConcurrentDuplicateRegistration(self):
        """大小写不同的同名注册只有一个能成功。"""
        credentials = makeCredentials()
        variant = {**credentials, "username": credentials["username"].upper()}
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [
                pool.submit(requestApi, "/auth/register", method="POST", payload=payload)
                for payload in (credentials, variant)
            ]
            self.assertEqual(sorted(item.result()[0] for item in requests), [201, 409])

    def testRejectInvalidCredentialsAndOrigin(self):
        """错误凭证不区分账号是否存在，非法来源不能变更状态。"""
        credentials = makeCredentials()
        self.assertEqual(
            requestApi("/auth/register", method="POST", payload=credentials, headers={"Origin": "https://example.invalid"})[0],
            403,
        )
        tooShort = requestApi("/auth/register", method="POST", payload={**credentials, "password": "Ab1!xyz"})
        self.assertEqual((tooShort[0], tooShort[2]["code"]), (422, "INVALID_AUTH_INPUT"))
        for password in ("12345678", "123456789012345"):
            with self.subTest(passwordLength=len(password)):
                weak = requestApi("/auth/register", method="POST", payload={**credentials, "password": password})
                self.assertEqual((weak[0], weak[2]["code"]), (422, "WEAK_PASSWORD"))
        self.assertEqual(requestApi("/auth/register", method="POST", payload=credentials)[0], 201)
        unknown = requestApi("/auth/login", method="POST", payload=makeCredentials())
        wrong = requestApi("/auth/login", method="POST", payload={**credentials, "password": "不正确的测试密码"})
        self.assertEqual((unknown[0], wrong[0]), (401, 401))
        self.assertEqual(unknown[2]["code"], wrong[2]["code"])
        self.assertEqual(unknown[2]["message"], wrong[2]["message"])
        self.assertEqual(requestApi("/auth/logout", method="POST", headers={"Origin": "https://example.invalid"})[0], 403)

    def testLoginLimit(self):
        """同一登录名重复失败触发限流。"""
        credentials = makeCredentials()
        for _ in range(5):
            self.assertEqual(requestApi("/auth/login", method="POST", payload=credentials)[0], 401)
        result = requestApi("/auth/login", method="POST", payload=credentials)
        self.assertEqual(result[0], 429)
        self.assertGreater(int(result[1]["Retry-After"]), 0)

    @skipUnless(environ.get("AUTH_TEST_RESTART") == "1", "仅在允许重启后端的独立 Compose 项目运行")
    def testSessionSurvivesBackendRestart(self):
        """保持测试数据库，重启后端后仍可由原 Cookie 获取用户。"""
        credentials = makeCredentials()
        browser = build_opener(HTTPCookieProcessor(CookieJar()))
        self.assertEqual(requestApi("/auth/register", method="POST", payload=credentials)[0], 201)
        status, _, user = requestApi("/auth/login", method="POST", payload=credentials, client=browser)
        self.assertEqual(status, 200)
        run(["docker", "compose", "restart", "backend"], cwd=Path(__file__).resolve().parent, check=True)
        deadline = monotonic() + 45
        while monotonic() < deadline:
            try:
                result = requestApi("/me", client=browser)
                if result[0] == 200:
                    self.assertEqual(result[2], user)
                    return
            except (URLError, OSError, ValueError):
                pass
            sleep(1)
        self.fail("后端重启后没有恢复原认证会话。")


if __name__ == "__main__":
    main()
