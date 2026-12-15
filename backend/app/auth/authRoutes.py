"""用户名注册、登录、当前用户和退出接口。"""

from os import environ
from secrets import token_hex, token_urlsafe
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pwdlib import PasswordHash
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.auth.authLimits import consumeAuthBudget
from app.auth.authSessionStore import sessionCookie, sessionLifetime
from app.auth.authTables import users
from app.contracts import ErrorResponse
from app.points.pointService import initializeUserPointsInTx

localOrigin = "http://127.0.0.1:4173"


def parseAllowedOrigins(raw: str) -> tuple[str, ...]:
    """解析逗号分隔的可信前端来源列表，并校验协议与格式边界。"""
    origins: list[str] = []
    for item in raw.split(","):
        origin = item.strip().rstrip("/")
        if not origin:
            continue
        parsed = urlsplit(origin)
        if (
            not parsed.scheme
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
            or "*" in parsed.netloc
        ):
            raise ValueError("可信前端来源必须是完整的 scheme://host[:port]，不能包含路径或通配符。")
        isHttps = parsed.scheme == "https"
        isLocalHttp = parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")
        if not isHttps and not isLocalHttp:
            raise ValueError("认证页面必须使用 HTTPS；仅允许本机回环地址使用 HTTP。")
        if origin not in origins:
            origins.append(origin)
    if not origins:
        raise ValueError("至少需要配置一个可信前端来源。")
    if len({urlsplit(origin).scheme for origin in origins}) > 1:
        raise ValueError("可信前端来源不能同时混配 HTTP 与 HTTPS。")
    return tuple(origins)


allowedOrigins = parseAllowedOrigins(environ.get("AUTH_APP_ORIGIN", localOrigin))
appOrigin = allowedOrigins[0]
cookieSecure = all(urlsplit(origin).scheme == "https" for origin in allowedOrigins)

passwordHasher = PasswordHash.recommended()
dummyPasswordHash = passwordHasher.hash(token_urlsafe(32))
weakPasswords = {
    "12345678", "123456789", "1234567890", "password", "password1", "qwertyui", "qwerty123",
    "123456789012345", "1234567890123456", "12345678901234567890",
    "passwordpassword", "password12345678", "qwertyuiopasdfgh", "qwertyuiopasdfghjkl",
}
Username = Annotated[str, StringConstraints(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")]


class LoginInput(BaseModel):
    """只接受用户名和密码；登录不施加注册时的密码规则。"""

    model_config = ConfigDict(extra="forbid")
    username: Username
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]

    @field_validator("username")
    @classmethod
    def normalizeUsername(cls, value: str) -> str:
        """保存及查找都使用同一小写用户名。"""
        return value.lower()


class RegisterInput(LoginInput):
    """新账号需使用 8～128 个字符的密码。"""

    password: Annotated[str, StringConstraints(min_length=8, max_length=128)]


class PublicUser(BaseModel):
    """只返回界面需要的账号信息。"""

    userId: UUID
    username: str


class AuthFailure(Exception):
    """携带可安全返回给客户端的认证失败信息。"""

    def __init__(self, statusCode: int, code: str, message: str, retryAfter: int | None = None):
        """保留状态、中文消息和可选的重试秒数。"""
        super().__init__(message)
        self.statusCode = statusCode
        self.code = code
        self.message = message
        self.retryAfter = retryAfter


class AuthRoute(APIRoute):
    """统一认证错误形状及缓存策略，不改变 M0 路由的响应。"""

    def get_route_handler(self):
        """包装认证接口，将输入或数据库错误映射到固定契约。"""
        runRoute = super().get_route_handler()

        async def handleAuthRequest(request: Request) -> Response:
            """执行原路由并禁止缓存认证响应。"""
            try:
                response = await runRoute(request)
            except (AuthFailure, RequestValidationError, SQLAlchemyError) as error:
                if isinstance(error, AuthFailure):
                    failure = error
                elif isinstance(error, RequestValidationError):
                    failure = AuthFailure(422, "INVALID_AUTH_INPUT", "用户名或密码格式不正确。")
                else:
                    failure = AuthFailure(503, "AUTH_UNAVAILABLE", "认证服务暂时不可用，请稍后重试。")
                response = JSONResponse(
                    status_code=failure.statusCode,
                    content=ErrorResponse(
                        code=failure.code, message=failure.message, requestId=str(uuid4())
                    ).model_dump(),
                )
                if failure.retryAfter is not None:
                    response.headers["Retry-After"] = str(failure.retryAfter)
            response.headers["Cache-Control"] = "no-store"
            return response

        return handleAuthRequest


router = APIRouter(prefix="/api/v1", route_class=AuthRoute, tags=["账号认证"])


def checkOrigin(request: Request) -> None:
    """写请求必须来自配置的可信前端来源列表；缺失或不匹配一律拒绝。"""
    if request.headers.get("origin") not in allowedOrigins:
        raise AuthFailure(403, "AUTH_ORIGIN_FORBIDDEN", "请求来源不受信任。")


async def limitAttempts(request: Request, *, username: str | None = None) -> None:
    """可信连接地址用于来源限流；登录额外限制规范化后的用户名。"""
    source = request.client.host if request.client is not None else "unknown"
    buckets = (
        [(f"register:{source}", 20)] if username is None
        else [(f"login:{source}", 60), (f"loginName:{username}", 5)]
    )
    retryAfter = await consumeAuthBudget(request.app.state.engine, buckets)
    if retryAfter is not None:
        raise AuthFailure(429, "AUTH_RATE_LIMIT", "尝试次数过多，请稍后重试。", retryAfter)


async def requireCurrentUser(request: Request) -> PublicUser:
    """从当前有效会话取得身份；后续业务路由复用此依赖。"""
    user = await request.app.state.authStore.findUser(request.cookies.get(sessionCookie))
    if user is None:
        raise AuthFailure(401, "AUTH_REQUIRED", "请先登录。")
    return PublicUser.model_validate(user)


@router.post(
    "/auth/register", status_code=201, dependencies=[Depends(checkOrigin)],
    responses={code: {"model": ErrorResponse} for code in (403, 409, 422, 429, 503)},
)
async def registerUser(payload: RegisterInput, request: Request) -> PublicUser:
    """限流、散列密码并创建账号；用户名冲突由数据库原子判定。"""
    await limitAttempts(request)
    password = payload.password.casefold().strip()
    if password == payload.username or password in weakPasswords or len(set(password)) <= 1:
        raise AuthFailure(422, "WEAK_PASSWORD", "请换一个不容易猜到的密码。")
    passwordHash = await run_in_threadpool(passwordHasher.hash, payload.password)
    user = PublicUser(userId=uuid4(), username=payload.username)
    async with request.app.state.engine.begin() as connection:
        userId = await connection.scalar(
            insert(users).values(userId=user.userId, username=user.username, passwordHash=passwordHash)
            .on_conflict_do_nothing(index_elements=[users.c.username]).returning(users.c.userId)
        )
        if userId is not None:
            # 建账号、建积分账户与首次注册赠分严格在同一 PostgreSQL 事务中提交。
            await initializeUserPointsInTx(connection, userId=userId)
    if userId is None:
        raise AuthFailure(409, "USERNAME_UNAVAILABLE", "该用户名不可用。")
    return user


@router.post(
    "/auth/login", dependencies=[Depends(checkOrigin)],
    responses={code: {"model": ErrorResponse} for code in (401, 403, 422, 429, 503)},
)
async def loginUser(payload: LoginInput, request: Request, response: Response) -> PublicUser:
    """校验凭证后签发新会话，替换当前浏览器的旧会话。"""
    await limitAttempts(request, username=payload.username)
    async with request.app.state.engine.connect() as connection:
        row = (await connection.execute(
            select(users).where(users.c.username == payload.username)
        )).one_or_none()
    passwordHash = row.passwordHash if row is not None else dummyPasswordHash
    matches = await run_in_threadpool(passwordHasher.verify, payload.password, passwordHash)
    if not matches or row is None or not row.isActive:
        raise AuthFailure(401, "INVALID_CREDENTIALS", "用户名或密码错误。")

    sessionId = token_hex(32)
    await request.app.state.authStore.issue(sessionId, row.userId, request.cookies.get(sessionCookie))
    response.set_cookie(
        sessionCookie, sessionId, max_age=sessionLifetime, path="/",
        secure=cookieSecure, httponly=True, samesite="lax",
    )
    return PublicUser(userId=row.userId, username=row.username)


@router.get("/me", responses={code: {"model": ErrorResponse} for code in (401, 503)})
async def getCurrentUser(user: Annotated[PublicUser, Depends(requireCurrentUser)]) -> PublicUser:
    """返回鉴权层已经确认的最小用户信息。"""
    return user


@router.post(
    "/auth/logout", status_code=204, dependencies=[Depends(checkOrigin)],
    responses={code: {"model": ErrorResponse} for code in (403, 503)},
)
async def logoutUser(request: Request) -> Response:
    """先撤销数据库会话，再清除浏览器 Cookie；不加载或写回会话。"""
    await request.app.state.authStore.revoke(request.cookies.get(sessionCookie))
    response = Response(status_code=204)
    response.delete_cookie(sessionCookie, path="/", secure=cookieSecure, httponly=True, samesite="lax")
    return response
