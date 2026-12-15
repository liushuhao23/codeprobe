"""独立运营后台管理员会话存储、来源校验与鉴权依赖（与普通用户身份物理隔离）。"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from os import environ
from secrets import token_hex
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Request, Response
from pwdlib import PasswordHash
from pydantic import BaseModel
from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.concurrency import run_in_threadpool

from app.admin.adminTables import adminAccounts, adminSessions
from app.auth.authRoutes import parseAllowedOrigins
from app.auth.authSessionStore import getTokenDigest

adminSessionCookie = "codeprobeAdminSession"
adminSessionLifetime = 12 * 60 * 60
defaultAdminOrigins = "http://127.0.0.1:5174,http://localhost:5174"
adminAllowedOrigins = parseAllowedOrigins(environ.get("ADMIN_APP_ORIGIN") or defaultAdminOrigins)
adminSecureCookie = all(urlsplit(origin).scheme == "https" for origin in adminAllowedOrigins)
adminPasswordHasher = PasswordHash.recommended()
dummyAdminHash = adminPasswordHasher.hash("codeprobe-admin-timing-guard")


class AdminError(Exception):
    """运营后台领域异常，映射为脱敏公开错误响应。"""

    def __init__(self, statusCode: int, code: str, message: str):
        super().__init__(message)
        self.statusCode = statusCode
        self.code = code
        self.message = message


class PublicAdmin(BaseModel):
    """当前已登录管理员的安全公开视图。"""

    adminId: UUID
    username: str
    displayName: str


class AdminSessionStore:
    """管理员会话仅存储在 adminSessions，绝不复用普通用户会话表。"""

    def __init__(self, getEngine: Callable[[], AsyncEngine]):
        self.getEngine = getEngine

    async def issue(self, sessionId: str, adminId: UUID, previousId: str | None) -> None:
        """原子创建新管理员会话并撤销本浏览器之前的管理员会话。"""
        createdAt = datetime.now(timezone.utc)
        previousDigest = getTokenDigest(previousId)
        async with self.getEngine().begin() as connection:
            if previousDigest is not None:
                await connection.execute(
                    update(adminSessions)
                    .where(adminSessions.c.tokenDigest == previousDigest, adminSessions.c.revokedAt.is_(None))
                    .values(revokedAt=func.now())
                )
            await connection.execute(
                insert(adminSessions).values(
                    tokenDigest=getTokenDigest(sessionId),
                    adminId=adminId,
                    createdAt=createdAt,
                    expiresAt=createdAt + timedelta(seconds=adminSessionLifetime),
                )
            )

    async def findAdmin(self, sessionId: str | None) -> RowMapping | None:
        """只读校验管理员会话与启用状态；普通用户凭证或已停用管理员一律返回空。"""
        digest = getTokenDigest(sessionId)
        if digest is None:
            return None
        async with self.getEngine().connect() as connection:
            return (await connection.execute(
                select(adminAccounts.c.adminId, adminAccounts.c.username, adminAccounts.c.displayName)
                .join(adminSessions, adminSessions.c.adminId == adminAccounts.c.adminId)
                .where(
                    adminSessions.c.tokenDigest == digest,
                    adminSessions.c.revokedAt.is_(None),
                    adminSessions.c.expiresAt > func.now(),
                    adminAccounts.c.isActive.is_(True),
                )
            )).mappings().one_or_none()

    async def revoke(self, sessionId: str | None) -> None:
        """撤销当前管理员会话。"""
        digest = getTokenDigest(sessionId)
        if digest is None:
            return
        async with self.getEngine().begin() as connection:
            await connection.execute(
                update(adminSessions)
                .where(adminSessions.c.tokenDigest == digest, adminSessions.c.revokedAt.is_(None))
                .values(revokedAt=func.now())
            )


def checkAdminOrigin(request: Request) -> None:
    """校验管理端写请求来源，防止跨站请求伪造。"""
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if not origin:
        referer = (request.headers.get("referer") or "").strip()
        if referer:
            parsed = urlsplit(referer)
            if parsed.scheme and parsed.netloc:
                origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin not in adminAllowedOrigins:
        raise AdminError(403, "ADMIN_INVALID_ORIGIN", "管理后台请求来源不受信任。")


async def requireCurrentAdmin(request: Request) -> PublicAdmin:
    """强制要求有效管理员登录态；普通用户登录 Cookie 无法通过此校验。"""
    store: AdminSessionStore = request.app.state.adminStore
    row = await store.findAdmin(request.cookies.get(adminSessionCookie))
    if row is None:
        raise AdminError(401, "ADMIN_AUTH_REQUIRED", "请先使用管理员账号登录运营后台。")
    return PublicAdmin(
        adminId=row["adminId"],
        username=str(row["username"]),
        displayName=str(row["displayName"]),
    )


def setAdminCookie(response: Response, sessionId: str) -> None:
    """写入独立作用域的管理员 HttpOnly Cookie。"""
    response.set_cookie(
        key=adminSessionCookie,
        value=sessionId,
        max_age=adminSessionLifetime,
        httponly=True,
        samesite="lax",
        secure=adminSecureCookie,
        path="/api/v1/admin",
    )


def clearAdminCookie(response: Response) -> None:
    """清除管理员会话 Cookie。"""
    response.delete_cookie(
        key=adminSessionCookie,
        httponly=True,
        samesite="lax",
        secure=adminSecureCookie,
        path="/api/v1/admin",
    )


async def verifyAdminCredentials(engine, *, username: str, password: str) -> PublicAdmin:
    """校验管理员用户名、启用状态与密码（含恒定时间防枚举保护）。"""
    normalized = username.strip()
    async with engine.connect() as connection:
        row = (await connection.execute(
            select(
                adminAccounts.c.adminId,
                adminAccounts.c.username,
                adminAccounts.c.displayName,
                adminAccounts.c.passwordHash,
                adminAccounts.c.isActive,
            ).where(adminAccounts.c.username == normalized)
        )).mappings().one_or_none()

    if row is None:
        await run_in_threadpool(adminPasswordHasher.verify, password, dummyAdminHash)
        raise AdminError(401, "ADMIN_INVALID_CREDENTIALS", "管理员用户名或密码不正确。")

    matched = await run_in_threadpool(adminPasswordHasher.verify, password, str(row["passwordHash"]))
    if not matched:
        raise AdminError(401, "ADMIN_INVALID_CREDENTIALS", "管理员用户名或密码不正确。")
    if not row["isActive"]:
        raise AdminError(403, "ADMIN_ACCOUNT_DISABLED", "该管理员账号已停用。")

    return PublicAdmin(
        adminId=row["adminId"],
        username=str(row["username"]),
        displayName=str(row["displayName"]),
    )


def generateAdminSessionToken() -> str:
    """签发 32 字节密码学随机管理员会话令牌。"""
    return token_hex(32)
