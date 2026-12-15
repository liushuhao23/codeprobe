"""测试项目识别的输出校验、真实 HTTP 路由和账号隔离，不访问模型服务。"""

from concurrent.futures import ThreadPoolExecutor
from json import dumps, loads
from os import environ
from secrets import token_hex
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch, sentinel
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx import AsyncClient, MockTransport, ReadTimeout, Response
from langchain_core.runnables import RunnableLambda
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authRoutes import appOrigin
from app.auth.authSessionStore import sessionCookie
from app.projects import projectParseRoutes, projectParser
from main import app

parsePath = "/api/v1/projects/parse"
sourceA = "星河工单。给内部运营用。用 Vue 3。我负责筛选。运营可以按状态查。"
sourceB = "长桥组件库。多端复用。部署后团队人员可以重复使用。"


def makeDraft(**overrides):
    """生成格式合法的识别替身输出，允许测试覆盖具体字段。"""
    fields = {
        "status": "recognized", "projectName": None, "projectDescription": [],
        "techStack": [], "workContent": [], "workResults": [],
    }
    return dumps(fields | overrides, ensure_ascii=False)


class ProjectParserTests(IsolatedAsyncioTestCase):
    """测试不依赖原文标题的回填，以及模型返回内容的安全边界。"""

    async def testGroundsEveryFieldInCurrentText(self):
        """原文内容可回填，移除未出现的字段和重复技术。"""
        model = RunnableLambda(lambda _: makeDraft(
            projectName="星河工单", projectDescription=["给内部运营用"],
            techStack=["Vue 3", "Vue 3", "React"], workContent=["我负责筛选"],
            workResults=["首屏耗时降低 30%"],
        ))
        result = await projectParser.parseProjectText(sourceA, model)
        self.assertEqual(result.projectName, "星河工单")
        self.assertEqual(result.projectDescription, "给内部运营用")
        self.assertEqual(result.techStack, ["Vue 3"])
        self.assertEqual(result.workContent, "我负责筛选")
        self.assertIsNone(result.workResults)

    async def testKeepsMultipleGroundedExcerptsAcrossResumeFormats(self):
        """同样内容可来自带标题的分段简历，也可来自无标题、乱序文本。"""
        description = "为运营提供订单查\n询和处理，并支持 Web 端。"
        duties = ["完成注册流程和\n验证码组件。", "负责多语言工具。", "完成退款配置。", "负责次数计算。"]
        results = ["应用上线。", "工具由团队复用。", "完成相关模块交付。"]
        numberedDuties = [f"{index}. {item}" for index, item in enumerate(duties, 1)]
        numberedResults = [f"{index}. {item}" for index, item in enumerate(results, 1)]
        sources = [
            "\n".join(["星河工单", f"介绍：{description}", "技术：Vue 3",
                       "具体工作：", *numberedDuties, "项目成果：", *numberedResults]),
            " ".join(["星河工单使用 Vue 3。", *results, description, *duties]),
        ]
        for source, expectedDuties, expectedResults in (
            (sources[0], numberedDuties, numberedResults), (sources[1], duties, results),
        ):
            with self.subTest(numbered=source == sources[0]):
                snippets = [item.replace("\n", " ") for item in expectedDuties]
                model = RunnableLambda(lambda _: makeDraft(
                    projectName="星河工单", projectDescription=[description.replace("\n", " ")],
                    techStack=["Vue 3"], workContent=[*reversed(snippets), snippets[0], "团队获得了未提到的奖励"],
                    workResults=[*reversed(expectedResults), "缩短耗时 30%"],
                ))
                result = await projectParser.parseProjectText(source, model)
                self.assertEqual(result.projectDescription, description)
                self.assertEqual(result.workContent, "\n".join(expectedDuties))
                self.assertEqual(result.workResults, "\n".join(expectedResults))

    async def testAmbiguousDraftDoesNotAutofill(self):
        """多个项目或无项目时不回填任何字段。"""
        for status in ("multipleProjects", "noProject"):
            with self.subTest(status=status):
                model = RunnableLambda(lambda _: makeDraft(status=status, projectName="星河工单", techStack=["Vue 3"]))
                result = await projectParser.parseProjectText(sourceA, model)
                self.assertEqual(result.status, status)
                self.assertIsNone(result.projectName)
                self.assertEqual(result.techStack, [])

    async def testLabeledNumberedSectionsRecoverTitlesButNotUnverifiedLines(self):
        """只恢复明确区块的编号和细节，不把额外行或敏感内容顺带回填。"""
        duties = "1. 登录模块：负责实现登录。\n2. 订单模块：负责筛选。"
        draft = makeDraft(
            projectDescription=["为运营提供订单查询。"],
            workContent=["负责筛选。", "负责实现登录。"],
            workResults=["应用已上线。"],
        )
        source = f"星河工单\n介绍：为运营提供订单查询。\n技术：Vue 3\n具体工作：\n{duties}\n项目成果：\n1. 应用已上线。"
        model = RunnableLambda(lambda _: draft)
        result = await projectParser.parseProjectText(source, model)
        self.assertEqual(result.projectDescription, "为运营提供订单查询。")
        self.assertEqual(result.workContent, duties)
        self.assertEqual(result.workResults, "1. 应用已上线。")
        for extra in ("\n无关资料：测试账号信息", " 联系电话：13800000000"):
            with self.subTest(extra=extra):
                result = await projectParser.parseProjectText(source.replace(duties, duties + extra), model)
                self.assertEqual(result.workContent, "负责实现登录。\n负责筛选。")

    async def testProviderReceivesOnlyThisTextAndStrictSchema(self):
        """用 HTTP 替身验证供应商请求，不发送账号或会话信息。"""
        calls = []

        def supplyResponse(request):
            """捕获实际请求，并返回类似供应商的结构。"""
            calls.append((request, loads(request.content)))
            return Response(200, json={"choices": [{
                "finish_reason": "stop", "message": {"content": makeDraft(projectName="星河工单")},
            }]})

        client = AsyncClient(transport=MockTransport(supplyResponse))
        with patch.dict(environ, {
            "PROJECT_PARSE_ENABLED": "1",
            "SILICONFLOW_BASE_URL": "https://api.siliconflow.cn/v1/",
            "PROJECT_PARSE_MODEL": "zai-org/GLM-5.3-Flash",
            "SILICONFLOW_API_KEY": "only-test",
        }):
            with (
                patch.object(projectParser, "AsyncClient", return_value=client) as createClient,
                patch.object(projectParser, "timeout", wraps=projectParser.timeout) as totalTimeout,
            ):
                result = await projectParser.parseProjectText(sourceA, projectParser.getProjectModel())
        requestTimeout = createClient.call_args.kwargs["timeout"]
        self.assertEqual((requestTimeout.connect, requestTimeout.read, requestTimeout.write, requestTimeout.pool), (10, 180, 10, 10))
        totalTimeout.assert_called_once_with(180)
        self.assertEqual(result.projectName, "星河工单")
        self.assertEqual(len(calls), 1)
        request, body = calls[0]
        self.assertEqual(str(request.url), "https://api.siliconflow.cn/v1/chat/completions")
        self.assertEqual(request.headers["Authorization"], "Bearer only-test")
        self.assertNotIn("Cookie", request.headers)
        self.assertEqual(body["model"], "zai-org/GLM-5.3-Flash")
        self.assertEqual(body["messages"][1:], [{"role": "user", "content": sourceA}])
        self.assertEqual(body["max_tokens"], 8192)
        self.assertNotIn("max_completion_tokens", body)
        self.assertIs(body["enable_thinking"], False)
        self.assertEqual(body["response_format"]["type"], "json_schema")
        self.assertTrue(body["response_format"]["json_schema"]["strict"])
        self.assertEqual(
            body["response_format"]["json_schema"]["schema"]["properties"]["workContent"]["type"], "array",
        )

    async def testNonSiliconFlowGatewayUsesCompatibleThinkingOptions(self):
        """TokenPlus 使用 thinking.disabled 且不传 enable_thinking；其他通用网关均不附带专有字段。"""
        cases = (
            ("https://api.tokenplus.cn/v1", {"type": "disabled"}),
            ("https://api.example-gateway.test/v1", None),
        )
        for baseUrl, expectedThinking in cases:
            with self.subTest(baseUrl=baseUrl):
                calls = []

                def handleRequest(request):
                    """记录请求体并返回合法结构化结果。"""
                    body = loads(request.content)
                    calls.append((request, body))
                    return Response(200, json={"choices": [{
                        "finish_reason": "stop", "message": {"content": makeDraft(projectName="星河工单")},
                    }]})

                client = AsyncClient(transport=MockTransport(handleRequest))
                with patch.dict(environ, {
                    "PROJECT_PARSE_ENABLED": "1",
                    "SILICONFLOW_BASE_URL": baseUrl,
                    "PROJECT_PARSE_MODEL": "deepseek/deepseek-v4.1-flash-1017",
                    "SILICONFLOW_API_KEY": "only-test",
                }):
                    with patch.object(projectParser, "AsyncClient", return_value=client):
                        await projectParser.parseProjectText(sourceA, projectParser.getProjectModel())

                self.assertEqual(len(calls), 1)
                request, body = calls[0]
                self.assertEqual(str(request.url), f"{baseUrl}/chat/completions")
                self.assertNotIn("enable_thinking", body)
                if expectedThinking is None:
                    self.assertNotIn("thinking", body)
                else:
                    self.assertEqual(body["thinking"], expectedThinking)

    async def testProviderFailuresRetainOnlySafeCategories(self):
        """上游超时、拒绝和不完整响应分别带安全分类，不携带正文。"""
        privateText = "不应记录的上游正文"
        cases = (
            (ReadTimeout(privateText), ("upstream", "readTimeout", None)),
            (Response(429, text=privateText), ("upstream", "httpStatusError", 429)),
            (Response(200, text=privateText), ("upstreamResponse", "invalidResponse", 200)),
            (Response(200, json={"choices": [{
                "finish_reason": "length", "message": {"content": privateText},
            }]}), ("upstreamResponse", "incompleteResponse", 200)),
        )
        for outcome, expected in cases:
            with self.subTest(reason=expected[1]):
                def supplyFailure(_):
                    """模拟一个供应商失败，不发网络请求。"""
                    if isinstance(outcome, Exception):
                        raise outcome
                    return outcome

                client = AsyncClient(transport=MockTransport(supplyFailure))
                with (
                    patch.object(projectParser, "AsyncClient", return_value=client),
                    self.assertRaises(projectParser.ProjectModelError) as raised,
                ):
                    await projectParser.requestProjectDraft(
                        sourceA, modelUrl="https://example.invalid/v1/chat/completions",
                        modelName="only-test", apiKey="only-test",
                    )
                error = raised.exception
                self.assertEqual((error.stage, error.reason, error.upstreamStatus), expected)
                self.assertNotIn(privateText, str(error))

    def testMissingOrInvalidProviderSettingsKeepModelDisabled(self):
        """开关关闭、密钥缺失或地址不合法时不创建模型调用器。"""
        settings = {
            "PROJECT_PARSE_ENABLED": "1",
            "SILICONFLOW_BASE_URL": "https://api.siliconflow.cn/v1",
            "PROJECT_PARSE_MODEL": "zai-org/GLM-5.3-Flash",
            "SILICONFLOW_API_KEY": "only-test",
        }
        for key, value in (
            ("PROJECT_PARSE_ENABLED", "0"),
            ("SILICONFLOW_API_KEY", ""),
            ("PROJECT_PARSE_MODEL", ""),
            ("SILICONFLOW_BASE_URL", "http://api.siliconflow.cn/v1"),
        ):
            with self.subTest(key=key), patch.dict(environ, settings | {key: value}):
                self.assertIsNone(projectParser.getProjectModel())


class ProjectParseHttpTests(TestCase):
    """通过实际路由验证鉴权、输入限制与不同账号不会共用请求结果。"""

    def setUp(self):
        """使用独立的两个登录会话和可记录调用的识别替身。"""
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.tokenA, self.tokenB = token_hex(32), token_hex(32)
        self.userA, self.userB = uuid4(), uuid4()
        users = {
            self.tokenA: {"userId": self.userA, "username": "testA"},
            self.tokenB: {"userId": self.userB, "username": "testB"},
        }
        self.lookup = self.enterContext(patch.object(app.state.authStore, "findUser", new=AsyncMock(side_effect=users.get)))
        self.enterContext(patch.object(app.state, "engine", sentinel.engine, create=True))

        def takeDraft(text):
            """模拟本次输入对应的模型结果，故意给 B 混入 A 的不存在原文。"""
            if text == sourceA:
                return makeDraft(projectName="星河工单", workContent=["我负责筛选"])
            return makeDraft(projectName="长桥组件库", workContent=["我负责筛选"])

        self.invoke = AsyncMock(side_effect=takeDraft)
        self.model = self.enterContext(patch.object(
            projectParseRoutes, "getProjectModel", return_value=RunnableLambda(self.invoke)
        ))

    def postText(self, token, payload):
        """发送指定账号的请求，不共用浏览器 Cookie。"""
        headers = {"Origin": appOrigin}
        if token:
            headers["Cookie"] = f"{sessionCookie}={token}"
        return self.client.post(parsePath, json=payload, headers=headers)

    def testRoutesUseSessionIdentityAndDoNotMixResponses(self):
        """确认两个账号并发识别时输入和回填相互独立。"""
        with ThreadPoolExecutor(max_workers=2) as pool:
            taskA = pool.submit(self.postText, self.tokenA, {"text": sourceA})
            taskB = pool.submit(self.postText, self.tokenB, {"text": sourceB})
            resultA, resultB = taskA.result(), taskB.result()
        self.assertEqual(resultA.status_code, 200)
        self.assertEqual(resultB.status_code, 200)
        self.assertEqual(resultA.json()["projectName"], "星河工单")
        self.assertEqual(resultA.json()["workContent"], "我负责筛选")
        self.assertEqual(resultB.json()["projectName"], "长桥组件库")
        self.assertIsNone(resultB.json()["workContent"])
        self.assertNotIn("星河工单", resultB.text)
        self.assertNotIn("长桥组件库", resultA.text)
        self.assertEqual(resultA.headers["Cache-Control"], "no-store")
        self.assertEqual(resultB.headers["Cache-Control"], "no-store")
        self.assertNotIn("Set-Cookie", resultB.headers)
        self.assertCountEqual([call.args for call in self.invoke.await_args_list], [(sourceA,), (sourceB,)])

    def testRecognitionDoesNotApplyAccountOrSiteQuota(self):
        """连续请求超过原账号与站点上限，仍可识别且不访问额度数据库。"""
        for _ in range(101):
            response = self.postText(self.tokenA, {"text": sourceA})
            self.assertEqual(response.status_code, 200)
        self.assertEqual(self.invoke.await_count, 101)
        self.assertNotIn("429", app.openapi()["paths"][parsePath]["post"]["responses"])

    def testRejectsUnauthenticatedWrongOriginAndSpoofedIdentity(self):
        """未登录、来源不明、额外用户 ID 和非法文本均不能调用模型。"""
        for response, status in [
            (self.postText(None, {"text": sourceA}), 401),
            (self.postText(token_hex(32), {"text": sourceA}), 401),
            (self.client.post(parsePath, json={"text": sourceA}), 403),
            (self.postText(self.tokenA, {"text": sourceA, "userId": str(self.userB)}), 422),
            (self.postText(self.tokenA, {"text": "  "}), 422),
            (self.postText(self.tokenA, {"text": "字" * 6001}), 422),
        ]:
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertNotIn(sourceA, response.text)
        self.model.assert_not_called()
        self.invoke.assert_not_awaited()

    def testDisabledNeverInvokesModel(self):
        """功能关闭时不调用供应商。"""
        self.model.return_value = None
        self.assertSafeFailure("configuration", "modelUnavailable")
        self.invoke.assert_not_awaited()

    def assertSafeFailure(
        self, stage, reason, upstreamStatus="-", *, statusCode=503, errorCode="PROJECT_PARSE_UNAVAILABLE",
    ):
        """确认日志与前端请求编号一致，且不含原文、凭证和供应商详情。"""
        with self.assertLogs(projectParseRoutes.parseLogger, level="WARNING") as captured:
            response = self.postText(self.tokenA, {"text": sourceA})
        self.assertEqual(response.status_code, statusCode)
        self.assertEqual(response.json()["code"], errorCode)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(len(captured.records), 1)
        record = captured.records[0]
        message = record.getMessage()
        self.assertIn(f'requestId={response.json()["requestId"]} ', message)
        self.assertIn(f"stage={stage} reason={reason} ", message)
        self.assertIn(f"upstreamStatus={upstreamStatus}", message)
        self.assertRegex(message, r"elapsedMs=\d+")
        self.assertIsNone(record.exc_info)
        for privateText in (sourceA, self.tokenA, "供应商异常内容"):
            self.assertNotIn(privateText, message)
            self.assertNotIn(privateText, response.text)
        return response.json()

    def testTimeoutHasDedicatedResponse(self):
        """读取、传输和总超时统一返回 504 及专用错误码。"""
        cases = (
            ("upstream", "readTimeout", projectParser.ProjectModelError("upstream", "readTimeout")),
            ("upstream", "transportTimeout", projectParser.ProjectModelError("upstream", "transportTimeout")),
            ("model", "totalTimeout", TimeoutError(sourceA)),
        )
        for stage, reason, error in cases:
            with self.subTest(reason=reason):
                self.invoke.side_effect = error
                body = self.assertSafeFailure(stage, reason, statusCode=504, errorCode="PROJECT_PARSE_TIMEOUT")
                self.assertEqual(body["message"], "项目识别超时，未保存任何内容。请稍后重试，或继续手动填写。")
        self.assertIn("504", app.openapi()["paths"][parsePath]["post"]["responses"])

    def testUnavailableResponseDoesNotLeakRawData(self):
        """非超时故障维持 503，且公开响应与日志都不泄露原始内容。"""
        self.invoke.side_effect = lambda _: "供应商异常内容" + sourceA
        self.assertSafeFailure("modelOutput", "schemaValidation")

        self.invoke.side_effect = projectParser.ProjectModelError("upstream", "httpStatusError", 429)
        self.assertSafeFailure("upstream", "httpStatusError", 429)

        self.lookup.side_effect = SQLAlchemyError(sourceA)
        self.assertSafeFailure("database", "queryFailed")
