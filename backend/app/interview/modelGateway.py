"""基于 LangChain Runnable 的企业级模型网关：受控重试、超时止损与真实用量计量。"""

from asyncio import timeout
from dataclasses import dataclass, field
from os import environ
from typing import Awaitable, Callable, Generic, TypeVar
from urllib.parse import urlsplit

from httpx import AsyncClient, ConnectError, HTTPError, HTTPStatusError, InvalidURL, ReadTimeout, Timeout, TimeoutException
from langchain_core.runnables import RunnableLambda
from langsmith import tracing_context
from pydantic import BaseModel, ValidationError

from app.projects.projectParser import buildVendorThinkingOptions, projectParseTimeoutSeconds

DraftT = TypeVar("DraftT", bound=BaseModel)
RawInvoker = Callable[[str, str, type[BaseModel]], Awaitable["RawModelReply"]]


@dataclass(frozen=True)
class RawModelReply:
    """单次上游模型返回的原始文本与可选令牌统计。"""

    content: str
    modelName: str
    promptTokens: int | None = None
    completionTokens: int | None = None


@dataclass(frozen=True)
class UsageEvent:
    """单次模型调用尝试的可落账记录，缺失令牌保持 None 标未知。"""

    nodeName: str
    attemptNumber: int
    modelName: str
    promptTokens: int | None
    completionTokens: int | None
    status: str


@dataclass(frozen=True)
class GatewayCallResult(Generic[DraftT]):
    """经网关校验后的结构化模型结果与完整尝试用量列表。"""

    parsed: DraftT
    usageEvents: list[UsageEvent] = field(default_factory=list)


class GatewayError(Exception):
    """模型网关统一异常，携带脱敏阶段、原因与已消耗的令牌明细（供调用方补齐失败账本）。"""

    def __init__(
        self,
        stage: str,
        reason: str,
        upstreamStatus: int | None = None,
        *,
        modelName: str | None = None,
        promptTokens: int | None = None,
        completionTokens: int | None = None,
        usageEvents: list[UsageEvent] | None = None,
    ):
        super().__init__(reason)
        self.stage = stage
        self.reason = reason
        self.upstreamStatus = upstreamStatus
        self.modelName = modelName
        self.promptTokens = promptTokens
        self.completionTokens = completionTokens
        self.usageEvents: list[UsageEvent] = list(usageEvents or [])


class TransientGatewayError(GatewayError):
    """允许受控自动重试 1 次的瞬时网络或 502/503/504 网关抖动。"""


class NonRetryableGatewayError(GatewayError):
    """禁止自动重试的错误：读取超时、总超时、鉴权或 4xx 业务错误。"""


def langsmithTracingContext():
    """仅当显式开启 LANGSMITH_TRACING_ENABLED=1 且配置密钥时启用 LangSmith 追踪。"""
    enabled = environ.get("LANGSMITH_TRACING_ENABLED") == "1" and bool(environ.get("LANGSMITH_API_KEY", "").strip())
    if not enabled:
        return tracing_context(enabled=False, parent=False)
    projectName = environ.get("LANGSMITH_PROJECT", "codeprobe-dev").strip() or "codeprobe-dev"
    return tracing_context(enabled=True, project_name=projectName)


def readGatewayConfig() -> tuple[str, str, str] | None:
    """复用项目统一模型配置，校验启用开关与 HTTPS 地址边界。"""
    if environ.get("PROJECT_PARSE_ENABLED") != "1":
        return None
    baseUrl = environ.get("SILICONFLOW_BASE_URL", "").strip().rstrip("/")
    modelName = environ.get("PROJECT_PARSE_MODEL", "").strip()
    apiKey = environ.get("SILICONFLOW_API_KEY", "").strip()
    if not baseUrl or not modelName or not apiKey:
        return None
    try:
        target = urlsplit(baseUrl)
        if target.scheme != "https" or not target.hostname or target.username is not None or target.query or target.fragment:
            return None
    except ValueError:
        return None
    return f"{baseUrl}/chat/completions", modelName, apiKey


async def callUpstreamModel(instruction: str, payload: str, draftType: type[BaseModel]) -> RawModelReply:
    """向配置好的供应商发起单次 HTTPS JSON Schema 调用，不透传系统代理或账号信息。"""
    config = readGatewayConfig()
    if config is None:
        raise NonRetryableGatewayError("configuration", "modelUnavailable")
    modelUrl, modelName, apiKey = config
    try:
        async with AsyncClient(timeout=Timeout(10, read=projectParseTimeoutSeconds), trust_env=False) as client:
            response = await client.post(
                modelUrl,
                headers={"Authorization": f"Bearer {apiKey}"},
                json={
                    "model": modelName,
                    "messages": [
                        {"role": "system", "content": instruction},
                        {"role": "user", "content": payload},
                    ],
                    **buildVendorThinkingOptions(modelUrl),
                    "max_tokens": 4096,
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": draftType.__name__,
                            "strict": True,
                            "schema": draftType.model_json_schema(),
                        },
                    },
                },
            )
            response.raise_for_status()
    except HTTPStatusError as error:
        statusCode = error.response.status_code
        if statusCode in {502, 503}:
            raise TransientGatewayError("upstream", "upstreamGatewayError", statusCode) from None
        raise NonRetryableGatewayError("upstream", "httpStatusError", statusCode) from None
    except ConnectError:
        raise TransientGatewayError("upstream", "connectError") from None
    except ReadTimeout:
        raise NonRetryableGatewayError("upstream", "readTimeout") from None
    except TimeoutException:
        raise NonRetryableGatewayError("upstream", "transportTimeout") from None
    except (HTTPError, InvalidURL, ValueError):
        raise NonRetryableGatewayError("upstream", "transportError") from None

    try:
        data = response.json()
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        promptTokens = usage.get("prompt_tokens") if isinstance(usage.get("prompt_tokens"), int) else None
        completionTokens = usage.get("completion_tokens") if isinstance(usage.get("completion_tokens"), int) else None
        choice = data["choices"][0]
        content = choice["message"]["content"]
        if choice.get("finish_reason") != "stop" or not isinstance(content, str):
            raise NonRetryableGatewayError(
                "upstreamResponse",
                "incompleteResponse",
                response.status_code,
                modelName=modelName,
                promptTokens=promptTokens,
                completionTokens=completionTokens,
            )
        return RawModelReply(
            content=content,
            modelName=modelName,
            promptTokens=promptTokens,
            completionTokens=completionTokens,
        )
    except GatewayError:
        raise
    except (ValueError, KeyError, IndexError, TypeError):
        raise NonRetryableGatewayError("upstreamResponse", "invalidResponse", response.status_code, modelName=modelName) from None


async def invokeStructuredModel(
    *,
    nodeName: str,
    instruction: str,
    payload: str,
    draftType: type[DraftT],
    rawInvoker: RawInvoker | None = None,
    timeoutSeconds: float = projectParseTimeoutSeconds,
    maxAttempts: int = 2,
) -> GatewayCallResult[DraftT]:
    """执行受控结构化调用：瞬时抖动或结构非法最多自动重试 1 次（受剩余预算 maxAttempts 硬约束），超时绝不重试。"""
    invoker = rawInvoker or callUpstreamModel
    usageEvents: list[UsageEvent] = []
    attempt = 0
    safeAttempts = max(1, min(2, int(maxAttempts)))

    async def executeAttempt(currentPayload: str) -> DraftT:
        """执行单次上游模型调用、严格结构校验，并记录本次尝试的令牌与结果。"""
        nonlocal attempt
        attempt += 1
        modelName = "unknown"
        promptTokens: int | None = None
        completionTokens: int | None = None
        try:
            async with timeout(timeoutSeconds):
                reply = await invoker(instruction, currentPayload, draftType)
            modelName = reply.modelName
            promptTokens = reply.promptTokens
            completionTokens = reply.completionTokens
            parsed = draftType.model_validate_json(reply.content)
            usageEvents.append(UsageEvent(
                nodeName=nodeName,
                attemptNumber=attempt,
                modelName=modelName,
                promptTokens=promptTokens,
                completionTokens=completionTokens,
                status="succeeded",
            ))
            return parsed
        except TimeoutError:
            usageEvents.append(UsageEvent(
                nodeName=nodeName,
                attemptNumber=attempt,
                modelName=modelName,
                promptTokens=promptTokens,
                completionTokens=completionTokens,
                status="timeout",
            ))
            raise NonRetryableGatewayError("model", "totalTimeout") from None
        except ValidationError:
            usageEvents.append(UsageEvent(
                nodeName=nodeName,
                attemptNumber=attempt,
                modelName=modelName,
                promptTokens=promptTokens,
                completionTokens=completionTokens,
                status="schemaValidation",
            ))
            raise
        except GatewayError as error:
            usageEvents.append(UsageEvent(
                nodeName=nodeName,
                attemptNumber=attempt,
                modelName=error.modelName or modelName,
                promptTokens=error.promptTokens if error.promptTokens is not None else promptTokens,
                completionTokens=error.completionTokens if error.completionTokens is not None else completionTokens,
                status=error.reason,
            ))
            raise

    chain = RunnableLambda(executeAttempt).with_retry(
        retry_if_exception_type=(TransientGatewayError, ValidationError),
        stop_after_attempt=safeAttempts,
        wait_exponential_jitter=False,
    )
    try:
        with langsmithTracingContext():
            parsed = await chain.ainvoke(payload)
        return GatewayCallResult(parsed=parsed, usageEvents=usageEvents)
    except GatewayError as error:
        error.usageEvents = list(usageEvents)
        raise
    except ValidationError:
        raise NonRetryableGatewayError(
            "modelOutput", "schemaValidation", usageEvents=list(usageEvents),
        ) from None
