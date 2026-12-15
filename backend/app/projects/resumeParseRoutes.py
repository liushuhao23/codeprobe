"""只接收内存 PDF，返回待确认项目，不写入项目表。"""

from asyncio import Semaphore, timeout
from logging import getLogger
from time import monotonic
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

from app.auth.authRoutes import AuthFailure, PublicUser, checkOrigin, requireCurrentUser
from app.contracts import ErrorResponse
from app.projects.projectParser import ProjectModelError, getProjectModel, persistCollectedUsage
from app.projects.resumeParseModels import ResumeModelDraft, ResumeParseResult
from app.projects.resumeParser import ResumePdfError, parseResumePages, readResumePdf, resumeInstruction
from app.projects.resumePdfWorker import resumePdfLimit

resumeLogger = getLogger("uvicorn.error.resumeParse")
resumeSlots = Semaphore(2)
pdfErrors = {
    "fileTooLarge": (413, "RESUME_FILE_TOO_LARGE", "PDF 不能超过 5 MiB。"),
    "invalidPdf": (422, "RESUME_INVALID_PDF", "无法读取这个 PDF，请重新导出后再试。"),
    "encryptedPdf": (422, "RESUME_ENCRYPTED_PDF", "暂不支持加密 PDF，请上传未加密版本。"),
    "tooManyPages": (422, "RESUME_TOO_MANY_PAGES", "一次最多识别 8 页。"),
    "textTooLong": (422, "RESUME_TEXT_TOO_LONG", "简历文字过多，请删减后再试。"),
    "tooManyProjects": (422, "RESUME_TOO_MANY_PROJECTS", "一次最多返回 30 个候选项目，请拆分简历后再试。"),
    "parseLimit": (422, "RESUME_PDF_PARSE_LIMIT", "PDF 过于复杂，请重新导出或减少页数。"),
    "parseTimeout": (504, "RESUME_PDF_TIMEOUT", "读取 PDF 超时，未保存任何内容。"),
    "busy": (503, "RESUME_PARSE_BUSY", "简历识别繁忙，请稍后再试。"),
    "rateLimited": (429, "RESUME_RATE_LIMITED", "简历识别请求过多，请稍后再试。"),
}
unavailable = (503, "RESUME_PARSE_UNAVAILABLE", "简历识别暂不可用，请稍后再试或手动填写。")


class ResumeParseRoute(APIRoute):
    """统一公开错误、禁用缓存和敏感内容日志。"""

    def get_route_handler(self):
        runRoute = super().get_route_handler()

        async def handleRequest(request: Request) -> Response:
            startedAt = monotonic()
            try:
                response = await runRoute(request)
            except AuthFailure as error:
                response = resumeError(error.statusCode, error.code, error.message)
            except (ResumePdfError, ProjectModelError, SQLAlchemyError, OSError) as error:
                reason, stage = "unavailable", "service"
                details = unavailable
                if isinstance(error, ResumePdfError):
                    reason, stage = str(error), "pdf"
                    details = pdfErrors.get(reason, unavailable)
                elif isinstance(error, ProjectModelError):
                    reason, stage = error.reason, error.stage
                    if reason in {"readTimeout", "transportTimeout", "totalTimeout"}:
                        details = (504, "RESUME_MODEL_TIMEOUT", "AI 识别超时，未保存任何内容。")
                requestId = str(uuid4())
                resumeLogger.warning(
                    "简历识别失败 requestId=%s stage=%s reason=%s elapsedMs=%d",
                    requestId, stage, reason, int((monotonic() - startedAt) * 1000),
                )
                response = resumeError(*details, requestId=requestId)
            response.headers["Cache-Control"] = "no-store"
            return response

        return handleRequest


def resumeError(statusCode: int, code: str, message: str, *, requestId: str | None = None) -> JSONResponse:
    """公开固定错误分类，不回传解析器、供应商或用户数据。"""
    body = ErrorResponse(code=code, message=message, requestId=requestId or str(uuid4()))
    return JSONResponse(status_code=statusCode, content=body.model_dump())


async def readPdfBody(request: Request) -> bytes:
    """不使用 multipart 文件对象；逐块限制字节数和上传时间。"""
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/pdf":
        raise AuthFailure(415, "RESUME_UNSUPPORTED_TYPE", "请上传 PDF 文件。")
    if request.headers.get("x-resume-processing-consent") != "1":
        raise AuthFailure(400, "RESUME_CONSENT_REQUIRED", "请先确认简历识别和外部模型数据处理说明。")
    if request.headers.get("content-encoding", "identity").lower() != "identity":
        raise AuthFailure(415, "RESUME_UNSUPPORTED_TYPE", "请直接发送未压缩编码的 PDF 文件。")
    body = bytearray()
    try:
        async with timeout(20):
            async for chunk in request.stream():
                if len(chunk) + len(body) > resumePdfLimit:
                    raise ResumePdfError("fileTooLarge")
                body.extend(chunk)
    except TimeoutError:
        raise AuthFailure(408, "RESUME_UPLOAD_TIMEOUT", "上传 PDF 超时，请重试。") from None
    except ClientDisconnect:
        raise AuthFailure(400, "RESUME_UPLOAD_INTERRUPTED", "上传已中断，请重试。") from None
    return bytes(body)


router = APIRouter(prefix="/api/v1/projects", route_class=ResumeParseRoute, tags=["简历识别"])


@router.post(
    "/resume/parse",
    dependencies=[Depends(checkOrigin)],
    responses={status: {"model": ErrorResponse} for status in (400, 401, 403, 408, 413, 415, 422, 429, 503, 504)},
    openapi_extra={
        "requestBody": {"required": True, "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}}},
        "parameters": [{
            "name": "X-Resume-Processing-Consent", "in": "header", "required": True,
            "schema": {"type": "string", "const": "1"},
        }],
    },
)
async def parseResume(
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ResumeParseResult:
    """提取完 PDF 后只保留文本；模型不会接触 PDF、图片和账号，且将模型消耗写入统一 Token 账本。"""
    if resumeSlots.locked():
        raise ResumePdfError("busy")
    usageCollector: list[dict] = []
    async with resumeSlots:
        pages = await readResumePdf(await readPdfBody(request))
        if not any(page["text"] for page in pages):
            if any(page.get("ocrTimedOut") for page in pages):
                raise ResumePdfError("parseTimeout")
            raise AuthFailure(422, "RESUME_NO_READABLE_TEXT", "未读到可用文字，请上传清晰或可复制文字的 PDF。")
        try:
            return await parseResumePages(
                pages,
                getProjectModel(
                    instruction=resumeInstruction,
                    draftType=ResumeModelDraft,
                    usageCollector=usageCollector,
                    usageNodeName="resumeParse",
                ),
            )
        finally:
            await persistCollectedUsage(
                getattr(request.app.state, "engine", None),
                userId=user.userId,
                events=usageCollector,
            )
