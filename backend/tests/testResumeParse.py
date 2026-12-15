"""使用合成 PDF 和模型替身校验简历接口，不发送真实简历。"""

from asyncio import Event, Semaphore, create_task, gather, run
from collections import deque
from io import BytesIO
from json import dumps, loads
from os import environ
from secrets import token_hex
from subprocess import TimeoutExpired
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch, sentinel
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from langchain_core.runnables import RunnableLambda
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.auth.authRoutes import appOrigin
from app.auth.authSessionStore import sessionCookie
from app.projects import resumeParseRoutes, resumeParser, resumePdfWorker
from app.projects.projectParser import ProjectModelError
from main import app

resumePath = "/api/v1/projects/resume/parse"


def makePdf(text: str = "", *, pages: int = 1, encrypted: bool = False) -> bytes:
    """完全在内存生成测试文档，正文使用内建 PDF 字体。"""
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(width=595, height=842)
        if not text:
            continue
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 14 Tf 50 790 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = stream
    if encrypted:
        writer.encrypt("synthetic")
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def pageText(page: int, text: str, layoutReview: bool = False) -> dict:
    return {"page": page, "text": text, "layoutReview": layoutReview}


class ResumePdfTests(TestCase):
    def testRepeatedFieldStopsAutomaticallyAssigningNewSection(self):
        blocks, titles = resumeParser.buildResumeBlocks([pageText(
            1, "项目名称：星桥平台\n具体工作：本人开发筛选\n无日期标题\n具体工作：本人开发报表\n项目成果：已发布",
        )])
        self.assertEqual(list(titles.values()), ["星桥平台"])
        blocksByText = {block.text: block for block in blocks.values()}
        self.assertEqual(blocksByText["本人开发筛选"].ownerId, 1)
        self.assertIsNone(blocksByText["本人开发报表"].ownerId)
        self.assertIsNone(blocksByText["已发布"].ownerId)

    def testMixedDocumentOnlyRunsOcrOnUnreadablePage(self):
        writer = PdfWriter()
        writer.append_pages_from_reader(PdfReader(BytesIO(makePdf("A readable synthetic project page"))))
        writer.add_blank_page(width=595, height=842)
        buffer = BytesIO()
        writer.write(buffer)
        with patch.object(resumePdfWorker, "readScan", return_value="这是用于本地识别测试的扫描页正文") as ocr:
            pages = resumePdfWorker.extractPdf(buffer.getvalue())["pages"]
        ocr.assert_called_once_with(buffer.getvalue(), 2)
        self.assertEqual([page["layoutReview"] for page in pages], [False, True])
        self.assertIn("扫描页正文", pages[1]["text"])

    def testSparseTextAndLargeImageTriggersLocalOcr(self):
        content = makePdf("Synthetic document header")
        with patch.object(resumePdfWorker, "hasLargeImage", return_value=True), patch.object(
            resumePdfWorker, "readScan", return_value="这是带有电子页眉的扫描正文识别样本",
        ) as ocr:
            page = resumePdfWorker.extractPdf(content)["pages"][0]
        ocr.assert_called_once_with(content, 1)
        self.assertTrue(page["layoutReview"])
        self.assertIn("扫描正文", page["text"])

    def testTextHeavyPageWithLargeImageStillNeedsLayoutReview(self):
        content = makePdf("Synthetic project description. " * 10)
        with patch.object(resumePdfWorker, "hasLargeImage", return_value=True), patch.object(
            resumePdfWorker, "readScan", return_value="",
        ) as ocr:
            page = resumePdfWorker.extractPdf(content)["pages"][0]
        ocr.assert_called_once_with(content, 1)
        self.assertTrue(page["layoutReview"])
        self.assertGreater(len(page["text"]), 200)

    def testLocalOcrTimeoutIsRecorded(self):
        with patch.object(resumePdfWorker, "readScan", side_effect=TimeoutExpired("tesseract", 6)):
            page = resumePdfWorker.extractPdf(makePdf())["pages"][0]
        self.assertTrue(page["ocrTimedOut"])

    def testOcrUsesPipesForPdfAndImage(self):
        with patch.object(resumePdfWorker, "which", return_value="/fixture/command"), patch.object(
            resumePdfWorker, "run", side_effect=[SimpleNamespace(stdout=b"image"), SimpleNamespace(stdout=b"OCR text")],
        ) as spawn:
            self.assertEqual(resumePdfWorker.readScan(b"%PDF-synthetic", 2), "OCR text")
        render, ocr = spawn.call_args_list
        self.assertEqual(render.args[0][-1], "-")
        self.assertEqual(render.kwargs["input"], b"%PDF-synthetic")
        self.assertEqual(ocr.args[0][1:3], ["stdin", "stdout"])
        self.assertEqual(ocr.kwargs["input"], b"image")

    def testSanitizeResumeTextMasksInlineSensitivePatternsWithoutHurtingTechTerms(self):
        source = (
            "使用 Vue 3.4.0 与 Node 20.11.0，峰值 QPS 10000，耗时降低 10.2%，流水号 998877665544332211；"
            "手机 138-0013-8000 / 139 0013 9000 / 13700137000，邮箱 dev@example.test，"
            "证件 11010519900307123X，内网 http://192.168.10.20:8080/admin 与 ops.corp.internal，"
            "凭证 https://bot:secret@git.example.test/repo、api_key=demo123456、Bearer abcdef123456、"
            "sk-synthetic1234567890、eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.signature123，"
            "以及微信：demoWechat01、QQ：12345678。"
        )
        sanitized = resumeParser.sanitizeResumeText(source)
        for leaked in (
            "138-0013-8000", "139 0013 9000", "13700137000", "dev@example.test",
            "11010519900307123X", "192.168.10.20", "ops.corp.internal",
            "bot:secret@", "demo123456", "abcdef123456", "sk-synthetic1234567890",
            "eyJhbGciOiJIUzI1NiJ9", "demoWechat01", "12345678",
        ):
            self.assertNotIn(leaked, sanitized)
        for placeholder in (
            "[已脱敏手机号]", "[已脱敏邮箱]", "[已脱敏证件号]",
            "[已脱敏内网地址]", "[已脱敏凭证]", "[已脱敏联系方式]",
        ):
            self.assertIn(placeholder, sanitized)
        for preserved in ("Vue 3.4.0", "Node 20.11.0", "QPS 10000", "10.2%", "998877665544332211"):
            self.assertIn(preserved, sanitized)

    def testInlineSensitiveContentIsMaskedWithoutBreakingProjectOwnership(self):
        blocks, titles = resumeParser.buildResumeBlocks([pageText(
            1,
            "项目名称：星桥平台\n"
            "具体工作：负责对接 http://10.0.1.25:8080/api 并通知 dev@example.test\n"
            "138-0013-8000\n"
            "项目成果：接口 P99 降低 40%",
        )])
        self.assertEqual(list(titles.values()), ["星桥平台"])
        texts = [block.text for block in blocks.values()]
        self.assertIn("负责对接 [已脱敏内网地址] 并通知 [已脱敏邮箱]", texts)
        self.assertIn("接口 P99 降低 40%", texts)
        self.assertNotIn("[已脱敏手机号]", texts)
        byText = {block.text: block for block in blocks.values()}
        self.assertEqual(byText["负责对接 [已脱敏内网地址] 并通知 [已脱敏邮箱]"].ownerId, 1)
        self.assertEqual(byText["接口 P99 降低 40%"].ownerId, 1)


class ResumeParseHttpTests(TestCase):
    def testModelPayloadIsLoggedOnlyWhenExplicitlyEnabledInLocalDevelopment(self):
        logger = "uvicorn.error.resumePayload"
        pages = [pageText(1, "项目名称：合成调试项目\n具体工作：维护演示表单，可联系 demo@example.test")]
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(return_value=pages)):
            for localDev, debug in (("0", "0"), ("1", "0"), ("0", "1")):
                with self.subTest(localDev=localDev, debug=debug), patch.dict(
                    environ, {"CODEPROBE_LOCAL_DEV": localDev, "RESUME_DEBUG_PAYLOAD": debug},
                ), self.assertNoLogs(logger, level="INFO"):
                    self.assertEqual(self.postPdf().status_code, 200)

            with patch.dict(environ, {"CODEPROBE_LOCAL_DEV": "1", "RESUME_DEBUG_PAYLOAD": "1"}):
                with self.assertLogs(logger, level="INFO") as captured:
                    def receivePayload(payload):
                        self.assertEqual(len(captured.output), 1)
                        self.assertIn(payload, captured.output[0])
                        self.assertIn("合成调试项目", payload)
                        self.assertIn("[已脱敏邮箱]", payload)
                        self.assertNotIn("demo@example.test", payload)
                        return '{"projects":[]}'

                    self.invoke.side_effect = receivePayload
                    self.assertEqual(self.postPdf().status_code, 200)

    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        token = token_hex(32)
        self.headers = {
            "Origin": appOrigin, "Cookie": f"{sessionCookie}={token}",
            "Content-Type": "application/pdf", "X-Resume-Processing-Consent": "1",
        }
        self.enterContext(patch.object(
            app.state.authStore, "findUser", new=AsyncMock(
                side_effect={token: {"userId": uuid4(), "username": "testUser"}}.get,
            ),
        ))
        # 只读识别路径不得接触数据库连接。
        self.enterContext(patch.object(app.state, "engine", sentinel.noDatabase, create=True))
        self.enterContext(patch.object(resumeParser, "modelCalls", deque()))
        self.enterContext(patch.object(resumeParseRoutes, "resumeSlots", Semaphore(2)))
        self.invoke = AsyncMock(return_value='{"projects":[]}')
        self.enterContext(patch.object(resumeParseRoutes, "getProjectModel", return_value=RunnableLambda(self.invoke)))

    def postPdf(self, content=None, **headers):
        return self.client.post(resumePath, content=content if content is not None else makePdf(), headers=self.headers | headers)

    def testAuthenticationAndConsentBeforeParsing(self):
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock()) as parser:
            self.assertEqual(self.postPdf(Cookie="").status_code, 401)
            self.assertEqual(self.postPdf(Origin="http://wrong.example").status_code, 403)
            denied = self.postPdf(**{"X-Resume-Processing-Consent": "0"})
            self.assertEqual(denied.json()["code"], "RESUME_CONSENT_REQUIRED")
            parser.assert_not_awaited()
        self.invoke.assert_not_awaited()

    def testValidationErrorsDoNotCallModel(self):
        cases = [
            (b"wrong", {}, 422, "RESUME_INVALID_PDF"),
            (makePdf(encrypted=True), {}, 422, "RESUME_ENCRYPTED_PDF"),
            (makePdf(pages=9), {}, 422, "RESUME_TOO_MANY_PAGES"),
            (makePdf(), {}, 422, "RESUME_NO_READABLE_TEXT"),
            (b"x" * (5 * 1024 * 1024 + 1), {}, 413, "RESUME_FILE_TOO_LARGE"),
            (b"not a PDF", {"Content-Type": "text/plain"}, 415, "RESUME_UNSUPPORTED_TYPE"),
        ]
        for content, headers, status, code in cases:
            with self.subTest(code=code):
                response = self.postPdf(content, **headers)
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["code"], code)
                self.assertTrue(response.json()["requestId"])
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.invoke.assert_not_awaited()

    def testReadablePdfWithNoProjectUsesRealWorker(self):
        response = self.postPdf(makePdf("Synthetic resume without any project title"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "noProject")
        self.invoke.assert_not_awaited()

    def testOwnershipAcrossPagesAndRejectsOtherProjectsQuotes(self):
        pages = [
            pageText(1, "基本信息\n示例个人姓名\n联系方式：fixture@example.test\n项目经历\n星桥平台 2023.9 - 至今\n项目描述：负责工单协作\n技术栈：Vue 3\n具体工作：本人开发筛选"),
            pageText(2, "工作成果：实现状态筛选\n星桥平台管理端 2024.1 - 至今\n具体工作：本人开发权限模块"),
            pageText(3, ""),
        ]

        def takeDraft(payload):
            self.assertNotIn("fixture@example.test", payload)
            self.assertNotIn("示例个人姓名", payload)
            items = {entry["text"]: entry["blockId"] for entry in loads(payload)}

            def evidence(source, quote=None):
                return {"blockId": items[source], "quote": quote or source}

            return dumps({"projects": [
                {"title": evidence("星桥平台 2023.9 - 至今", "星桥平台"),
                 "projectDescription": [evidence("负责工单协作")], "techStack": [evidence("Vue 3")],
                 "workContent": [evidence("本人开发权限模块"), evidence("本人开发筛选")],
                 "workResults": [evidence("实现状态筛选"), evidence("实现状态筛选", "节省 80%")]},
                {"title": evidence("星桥平台管理端 2024.1 - 至今", "星桥平台管理端"),
                 "projectDescription": [], "techStack": [], "workContent": [evidence("本人开发权限模块")],
                 "workResults": []},
            ]}, ensure_ascii=False)

        self.invoke.side_effect = takeDraft
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(return_value=pages)):
            response = self.postPdf()
        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["status"], "partial")
        self.assertEqual(body["unreadablePages"], [3])
        first, second = body["projects"]
        self.assertEqual(first["workContent"], "本人开发筛选")
        self.assertEqual(first["workResults"], "实现状态筛选")
        self.assertEqual(first["reviewFields"], ["workContent", "workResults"])
        self.assertEqual(second["workContent"], "本人开发权限模块")
        self.assertEqual(second["titlePage"], 2)
        self.assertNotIn("projectId", first)

    def testScannedUnconfirmedBlocksAreReturnedWithoutExternalModel(self):
        pages = [pageText(1, "项目名称：星桥平台\n具体工作：本人开发表单", True)]
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(return_value=pages)):
            response = self.postPdf()
        body = response.json()
        self.assertEqual(body["layoutReviewPages"], [1])
        self.assertEqual(body["projects"], [])
        self.assertEqual(body["unassigned"], [
            {"page": 1, "text": "项目名称：星桥平台"}, {"page": 1, "text": "本人开发表单"},
        ])
        self.invoke.assert_not_awaited()

    def testNewUndatedTitleCutsOffPreviousProjectEvenWhenModelOmitsIt(self):
        pages = [
            pageText(1, "某个无标签姓名\n示例街道某号\n项目名称：甲平台\n技术栈：Vue"),
            pageText(2, "乙平台\n项目成果：发布独立报表"),
        ]
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(return_value=pages)):
            body = self.postPdf().json()
        sources = self.invoke.await_args.args[0]
        for text in ("某个无标签姓名", "示例街道某号", "乙平台", "发布独立报表"):
            self.assertNotIn(text, sources)
        self.assertIsNone(body["projects"][0]["workResults"])
        self.assertIn({"page": 2, "text": "发布独立报表"}, body["unassigned"])

    def testPreviousContinuationThenUndatedTitleAndMetadataDoesNotLeakAcrossProjects(self):
        pages = [
            pageText(1, "项目名称：甲平台\n技术栈：Vue"),
            pageText(2, "工作成果：甲已上线\n乙平台\n项目时间：近期\n项目介绍：独立报表系统\n教育背景：本科，主修统计学"),
        ]
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(return_value=pages)):
            body = self.postPdf().json()
        sources = self.invoke.await_args.args[0]
        self.assertIn("甲已上线", sources)
        for text in ("乙平台", "独立报表系统", "主修统计学"):
            self.assertNotIn(text, sources)
        self.assertIn({"page": 2, "text": "独立报表系统"}, body["unassigned"])
        self.assertNotIn("主修统计学", dumps(body, ensure_ascii=False))

    def testUnconfirmedProjectWithExplicitFieldsStillReturnsLocalClues(self):
        pages = [pageText(1, "报表平台\n技术栈：Vue\n个人职责：编写筛选组件")]
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(return_value=pages)):
            body = self.postPdf().json()
        self.assertEqual(body["status"], "partial")
        self.assertIn({"page": 1, "text": "编写筛选组件"}, body["unassigned"])
        self.invoke.assert_not_awaited()

    def testOverloadRejectsBeforeReadingAndReleasesSlots(self):
        async def exercise():
            started = [Event(), Event()]
            releases = Event()
            pages = [pageText(1, "项目名称：甲平台")]
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
                async def waitForModel(_):
                    next(event for event in started if not event.is_set()).set()
                    await releases.wait()
                    return '{"projects":[]}'

                self.invoke.side_effect = waitForModel
                with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(return_value=pages)) as parser:
                    calls = [create_task(client.post(resumePath, content=b"pdf", headers=self.headers)) for _ in range(2)]
                    await gather(*(event.wait() for event in started))
                    response = await client.post(resumePath, content=b"pdf", headers=self.headers)
                    self.assertEqual(response.json()["code"], "RESUME_PARSE_BUSY")
                    self.assertEqual(parser.await_count, 2)
                    calls[0].cancel()
                    releases.set()
                    await gather(*calls, return_exceptions=True)
                    self.invoke.side_effect = None
                    self.assertEqual((await client.post(resumePath, content=b"pdf", headers=self.headers)).status_code, 200)
        run(exercise())

    def testModelRequestRateLimitPreventsExternalCall(self):
        resumeParser.modelCalls.extend([resumeParser.monotonic()] * 12)
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(
            return_value=[pageText(1, "项目名称：甲平台")],
        )):
            response = self.postPdf()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["code"], "RESUME_RATE_LIMITED")
        self.invoke.assert_not_awaited()

    def testModelTimeoutAndInvalidStructureHaveDistinctErrors(self):
        self.enterContext(patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(
            return_value=[pageText(1, "项目名称：甲平台")],
        )))
        self.invoke.side_effect = ProjectModelError("upstream", "readTimeout")
        response = self.postPdf(makePdf("A readable synthetic project"))
        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.json()["code"], "RESUME_MODEL_TIMEOUT")
        self.invoke.side_effect = None
        self.invoke.return_value = '{"projects":"invalid"}'
        response = self.postPdf(makePdf("A readable synthetic project"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["code"], "RESUME_PARSE_UNAVAILABLE")

    def testAllPagesOcrTimeoutReturnsPdfTimeout(self):
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(
            return_value=[pageText(1, "") | {"ocrTimedOut": True}],
        )):
            response = self.postPdf()
        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.json()["code"], "RESUME_PDF_TIMEOUT")
        self.invoke.assert_not_awaited()

    def testInlineSensitiveDataIsRedactedBeforeExternalModelAndInDraftResponse(self):
        pages = [pageText(
            1,
            "项目经历\n"
            "星桥平台 2023.9 - 至今\n"
            "项目介绍：搭建内网监控平台 http://192.168.1.50:9000/metrics\n"
            "技术栈：Vue 3、TypeScript\n"
            "具体工作：1. 接入告警邮件 ops@example.test 与手机 138-0013-8000\n"
            "2. 清理硬编码 api_key=synthetic9988 并核验 11010519900307123X\n"
            "项目成果：告警触达延迟降低 60%",
        )]

        def takeDraft(payload):
            for leaked in (
                "192.168.1.50", "ops@example.test", "138-0013-8000", "synthetic9988", "11010519900307123X",
            ):
                self.assertNotIn(leaked, payload)
            items = {entry["text"]: entry["blockId"] for entry in loads(payload)}

            def evidence(source, quote=None):
                return {"blockId": items[source], "quote": quote or source}

            return dumps({"projects": [{
                "title": evidence("星桥平台 2023.9 - 至今", "星桥平台"),
                "projectDescription": [evidence("搭建内网监控平台 [已脱敏内网地址]")],
                "techStack": [evidence("Vue 3、TypeScript", "Vue 3"), evidence("Vue 3、TypeScript", "TypeScript")],
                "workContent": [
                    evidence("1. 接入告警邮件 [已脱敏邮箱] 与手机 [已脱敏手机号]"),
                    evidence("2. 清理硬编码 [已脱敏凭证] 并核验 [已脱敏证件号]"),
                ],
                "workResults": [evidence("告警触达延迟降低 60%")],
            }]}, ensure_ascii=False)

        self.invoke.side_effect = takeDraft
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(return_value=pages)):
            response = self.postPdf()
        self.assertEqual(response.status_code, 200)
        body = response.json()
        rawBody = dumps(body, ensure_ascii=False)
        for leaked in ("192.168.1.50", "ops@example.test", "138-0013-8000", "synthetic9988", "11010519900307123X"):
            self.assertNotIn(leaked, rawBody)
        project = body["projects"][0]
        self.assertEqual(body["status"], "recognized")
        self.assertEqual(project["projectDescription"], "搭建内网监控平台 [已脱敏内网地址]")
        self.assertEqual(project["techStack"], ["Vue 3", "TypeScript"])
        self.assertEqual(
            project["workContent"],
            "1. 接入告警邮件 [已脱敏邮箱] 与手机 [已脱敏手机号]\n2. 清理硬编码 [已脱敏凭证] 并核验 [已脱敏证件号]",
        )
        self.assertEqual(project["workResults"], "告警触达延迟降低 60%")
        self.assertEqual(project["reviewFields"], [])

    def testTechStackSupportsAliasHeadingsWholeLineQuotesAndSameProjectFields(self):
        pages = [pageText(
            1,
            "项目经历\n"
            "星桥平台 2023.9 - 至今\n"
            "核心技术：Vue 3 + TypeScript / Vite、C++、CI/CD\n"
            "具体工作：使用 Pinia 和 Element Plus 实现工单筛选\n"
            "数据看板 2024.1 - 至今\n"
            "项目介绍：基于 React 和 ECharts 搭建实时大屏\n"
            "具体工作：使用 React 封装指标卡片并接入 WebSocket",
        )]

        def takeDraft(payload):
            items = {entry["text"]: entry["blockId"] for entry in loads(payload)}

            def evidence(source, quote=None):
                return {"blockId": items[source], "quote": quote or source}

            return dumps({"projects": [
                {
                    "title": evidence("星桥平台 2023.9 - 至今", "星桥平台"),
                    "projectDescription": [],
                    "techStack": [
                        evidence("Vue 3 + TypeScript / Vite、C++、CI/CD"),
                        evidence("使用 Pinia 和 Element Plus 实现工单筛选", "Pinia"),
                        evidence("基于 React 和 ECharts 搭建实时大屏", "React"),
                    ],
                    "workContent": [evidence("使用 Pinia 和 Element Plus 实现工单筛选")],
                    "workResults": [],
                },
                {
                    "title": evidence("数据看板 2024.1 - 至今", "数据看板"),
                    "projectDescription": [evidence("基于 React 和 ECharts 搭建实时大屏")],
                    "techStack": [
                        evidence("基于 React 和 ECharts 搭建实时大屏", "React"),
                        evidence("基于 React 和 ECharts 搭建实时大屏", "ECharts"),
                        evidence("使用 React 封装指标卡片并接入 WebSocket", "React"),
                        evidence("使用 React 封装指标卡片并接入 WebSocket", "WebSocket"),
                    ],
                    "workContent": [evidence("使用 React 封装指标卡片并接入 WebSocket")],
                    "workResults": [],
                },
            ]}, ensure_ascii=False)

        self.invoke.side_effect = takeDraft
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(return_value=pages)):
            response = self.postPdf()
        self.assertEqual(response.status_code, 200)
        first, second = response.json()["projects"]
        self.assertEqual(first["techStack"], ["Vue 3", "TypeScript", "Vite", "C++", "CI/CD", "Pinia"])
        self.assertIn("techStack", first["reviewFields"])
        self.assertEqual(second["techStack"], ["React", "ECharts", "WebSocket"])
        self.assertNotIn("techStack", second["reviewFields"])

    def testTitleWithDateAndOmittedProjectFallbackToLocalAssignedBlocks(self):
        pages = [pageText(
            1,
            "项目经历\n"
            "星桥平台 2023.9 - 至今\n"
            "项目介绍：工单协作系统\n"
            "技术栈：Vue 3、TypeScript\n"
            "具体工作：1. 开发工单筛选页面\n"
            "项目成果：处理效率提升 30%\n"
            "数据看板 2024.1 - 至今\n"
            "项目介绍：实时监控大屏\n"
            "技术栈：React + ECharts\n"
            "具体工作：1. 封装指标卡片组件\n"
            "项目成果：大屏首屏耗时降低 45%",
        )]

        def takeDraft(payload):
            items = {entry["text"]: entry["blockId"] for entry in loads(payload)}

            def evidence(source, quote=None):
                return {"blockId": items[source], "quote": quote or source}

            # 第一个项目标题多带了日期，第二个项目被模型漏返。
            return dumps({"projects": [{
                "title": evidence("星桥平台 2023.9 - 至今"),
                "projectDescription": [evidence("工单协作系统")],
                "techStack": [evidence("Vue 3、TypeScript")],
                "workContent": [evidence("1. 开发工单筛选页面")],
                "workResults": [evidence("处理效率提升 30%")],
            }]}, ensure_ascii=False)

        self.invoke.side_effect = takeDraft
        with patch.object(resumeParseRoutes, "readResumePdf", new=AsyncMock(return_value=pages)):
            response = self.postPdf()
        self.assertEqual(response.status_code, 200)
        first, second = response.json()["projects"]
        self.assertEqual(first["projectName"], "星桥平台")
        self.assertEqual(first["projectDescription"], "工单协作系统")
        self.assertEqual(first["techStack"], ["Vue 3", "TypeScript"])
        self.assertEqual(first["workContent"], "1. 开发工单筛选页面")
        self.assertEqual(first["workResults"], "处理效率提升 30%")
        self.assertEqual(first["reviewFields"], [])

        self.assertEqual(second["projectName"], "数据看板")
        self.assertEqual(second["projectDescription"], "实时监控大屏")
        self.assertEqual(second["techStack"], ["React", "ECharts"])
        self.assertEqual(second["workContent"], "1. 封装指标卡片组件")
        self.assertEqual(second["workResults"], "大屏首屏耗时降低 45%")
        self.assertEqual(
            set(second["reviewFields"]),
            {"projectDescription", "techStack", "workContent", "workResults"},
        )
