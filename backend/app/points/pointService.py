"""积分账户、不可变流水、优惠择优报价、原子扣分与失败原路退款核心服务。"""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest, new as hmacNew
from json import dumps, loads
from logging import getLogger
from os import environ
from secrets import token_hex
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pgInsert

from app.interview.interviewTables import (
    diagnosisReports, interviewSessions, interviewTurns, sessionOperations,
)
from app.points.pointModels import (
    PointLedgerItem, PointLedgerResult, PointsAccountView, ReportUnlockAck, ReportUnlockQuote,
)
from app.points.pointTables import (
    pointCampaigns, pointLedger, pointSettings, reportUnlocks, userPointAccounts,
)

pointLogger = getLogger("uvicorn.error.points")
quoteLifetimeSeconds = 300
reportTaskLeaseSeconds = 240
reportCommandTypes = ("generateReport", "upgradeFallbackReport")
defaultRegisterBonus = 100
defaultReportBasePoints = 10
fixedPointsPerYuan = 10
def resolveQuoteSigningSecret() -> bytes:
    """读取多 Worker 共享的报价签名密钥；未显式配置时基于共享数据库配置派生并告警，避免多进程验签互拒。"""
    configured = (environ.get("POINTS_QUOTE_SECRET") or "").strip()
    if configured:
        return configured.encode("utf-8")
    sharedSeed = (environ.get("BUSINESS_DATABASE_URL") or "").strip()
    if sharedSeed:
        pointLogger.warning("未配置 POINTS_QUOTE_SECRET，已降级使用共享派生密钥；生产或多 Worker 部署请显式配置该环境变量。")
        return sha256(f"codeprobe-points-quote-v1:{sharedSeed}".encode("utf-8")).digest()
    return token_hex(32).encode("utf-8")


quoteSigningSecret = resolveQuoteSigningSecret()


class PointError(Exception):
    """积分与报告权益领域异常，支持携带最新报价或差额供前端直接展示。"""

    def __init__(self, statusCode: int, code: str, message: str, *, extra: dict | None = None):
        super().__init__(message)
        self.statusCode = statusCode
        self.code = code
        self.message = message
        self.extra = extra or {}


def hashUnlockRequest(data: dict) -> str:
    """计算规范化请求指纹，校验同幂等键不同负载冲突。"""
    return sha256(dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def calculateDiscountedPoints(basePoints: int, discountType: str, discountValue: int) -> int:
    """按产品规则计算优惠后实付积分：折扣向上取整，直减最低 0，一口价不高于原价。"""
    if basePoints <= 0:
        return 0
    if discountType == "percent":
        bounded = max(0, min(99, int(discountValue)))
        return (basePoints * bounded + 99) // 100
    if discountType == "fixedOff":
        return max(0, basePoints - max(0, int(discountValue)))
    if discountType == "fixedPrice":
        return min(basePoints, max(0, int(discountValue)))
    return basePoints


def signQuotePayload(payload: dict) -> str:
    """对报价核心字段进行 HMAC-SHA256 签名，防止客户端篡改原价、活动或实付积分。"""
    raw = dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sig = hmacNew(quoteSigningSecret, raw, sha256).hexdigest()
    encoded = urlsafe_b64encode(raw).decode("ascii")
    return f"{encoded}.{sig}"


def verifyQuoteToken(token: str | None) -> dict | None:
    """校验报价令牌签名与有效期；无效或过期返回 None。"""
    if not token or "." not in token:
        return None
    encoded, sig = token.rsplit(".", 1)
    try:
        raw = urlsafe_b64decode(encoded.encode("ascii"))
        expected = hmacNew(quoteSigningSecret, raw, sha256).hexdigest()
        if not compare_digest(sig, expected):
            return None
        data = loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return None
        exp = int(data.get("exp") or 0)
        if exp <= int(datetime.now(timezone.utc).timestamp()):
            return None
        return data
    except Exception:
        return None


async def readPointSettings(connection) -> dict:
    """读取单例积分配置；若尚未初始化则返回默认初值。"""
    row = (await connection.execute(
        select(pointSettings).where(pointSettings.c.settingId == 1)
    )).mappings().one_or_none()
    if row is None:
        return {
            "registerBonusPoints": defaultRegisterBonus,
            "reportBasePoints": defaultReportBasePoints,
            "pointsPerYuan": fixedPointsPerYuan,
            "version": 1,
        }
    return {
        "registerBonusPoints": int(row["registerBonusPoints"]),
        "reportBasePoints": int(row["reportBasePoints"]),
        "pointsPerYuan": int(row["pointsPerYuan"]),
        "version": int(row["version"]),
    }


async def ensureUserPointAccountInTx(connection, *, userId: UUID, forUpdate: bool = False) -> dict:
    """确保用户积分账户存在；写操作时通过 FOR UPDATE 串行化同一用户的余额变更。"""
    await connection.execute(
        pgInsert(userPointAccounts)
        .values(userId=userId, bonusBalance=0, purchasedBalance=0)
        .on_conflict_do_nothing(index_elements=[userPointAccounts.c.userId])
    )
    query = select(userPointAccounts).where(userPointAccounts.c.userId == userId)
    if forUpdate:
        query = query.with_for_update()
    row = (await connection.execute(query)).mappings().one()
    return dict(row)


async def initializeUserPointsInTx(connection, *, userId: UUID) -> int:
    """在新用户注册同一事务内建积分账户并按配置发放首次注册赠送积分（每用户严格一次）。"""
    settings = await readPointSettings(connection)
    bonusPoints = int(settings["registerBonusPoints"])
    account = await ensureUserPointAccountInTx(connection, userId=userId, forUpdate=True)
    if bonusPoints <= 0:
        return int(account["bonusBalance"])

    businessKey = f"registerBonus:{userId}"
    newBonus = int(account["bonusBalance"]) + bonusPoints
    purchased = int(account["purchasedBalance"])
    insertedLedgerId = await connection.scalar(
        pgInsert(pointLedger)
        .values(
            ledgerId=uuid4(),
            userId=userId,
            bonusDelta=bonusPoints,
            purchasedDelta=0,
            bonusBalanceAfter=newBonus,
            purchasedBalanceAfter=purchased,
            bizType="registerBonus",
            refId=userId,
            campaignId=None,
            businessKey=businessKey,
            remark=f"新用户首次注册赠送 {bonusPoints} 积分",
        )
        .on_conflict_do_nothing(index_elements=[pointLedger.c.businessKey])
        .returning(pointLedger.c.ledgerId)
    )
    if insertedLedgerId is not None:
        await connection.execute(
            update(userPointAccounts)
            .where(userPointAccounts.c.userId == userId)
            .values(bonusBalance=newBonus, updatedAt=func.now())
        )
        return newBonus
    return int(account["bonusBalance"])


async def getPointsAccountSummary(engine, *, userId: UUID) -> PointsAccountView:
    """查询本人两类积分余额、总余额及当前报告原价与固定充值比例。"""
    async with engine.connect() as connection:
        settings = await readPointSettings(connection)
        account = (await connection.execute(
            select(userPointAccounts).where(userPointAccounts.c.userId == userId)
        )).mappings().one_or_none()
    bonus = int(account["bonusBalance"]) if account else 0
    purchased = int(account["purchasedBalance"]) if account else 0
    return PointsAccountView(
        totalBalance=bonus + purchased,
        bonusBalance=bonus,
        purchasedBalance=purchased,
        reportBasePoints=settings["reportBasePoints"],
        pointsPerYuan=settings["pointsPerYuan"],
        settingsVersion=settings["version"],
    )


def encodeLedgerCursor(createdAt: datetime, ledgerId: UUID) -> str:
    """编码流水游标（createdAt + ledgerId），保证时间相同时分页顺序稳定。"""
    raw = f"{createdAt.isoformat()}|{ledgerId}".encode("utf-8")
    return urlsafe_b64encode(raw).decode("ascii")


def decodeLedgerCursor(cursor: str | None) -> tuple[datetime, UUID] | None:
    """解析游标；非法游标返回 None 并由调用方拒绝。"""
    if not cursor:
        return None
    try:
        raw = urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        tsPart, idPart = raw.split("|", 1)
        return datetime.fromisoformat(tsPart), UUID(idPart)
    except Exception:
        return None


async def listUserPointLedger(
    engine,
    *,
    userId: UUID,
    limit: int = 20,
    cursor: str | None = None,
) -> PointLedgerResult:
    """按时间倒序游标分页返回本人不可变积分流水。"""
    safeLimit = max(1, min(50, limit))
    query = select(pointLedger).where(pointLedger.c.userId == userId)
    if cursor:
        decoded = decodeLedgerCursor(cursor)
        if decoded is None:
            raise PointError(422, "INVALID_CURSOR", "流水游标格式无效。")
        cursorTime, cursorId = decoded
        query = query.where(
            or_(
                pointLedger.c.createdAt < cursorTime,
                and_(pointLedger.c.createdAt == cursorTime, pointLedger.c.ledgerId < cursorId),
            )
        )
    query = query.order_by(pointLedger.c.createdAt.desc(), pointLedger.c.ledgerId.desc()).limit(safeLimit + 1)

    async with engine.connect() as connection:
        rows = (await connection.execute(query)).mappings().all()

    hasMore = len(rows) > safeLimit
    pageRows = rows[:safeLimit]
    items = [
        PointLedgerItem(
            ledgerId=row["ledgerId"],
            bonusDelta=int(row["bonusDelta"]),
            purchasedDelta=int(row["purchasedDelta"]),
            totalDelta=int(row["bonusDelta"]) + int(row["purchasedDelta"]),
            bonusBalanceAfter=int(row["bonusBalanceAfter"]),
            purchasedBalanceAfter=int(row["purchasedBalanceAfter"]),
            totalBalanceAfter=int(row["bonusBalanceAfter"]) + int(row["purchasedBalanceAfter"]),
            bizType=str(row["bizType"]),
            refId=row["refId"],
            campaignId=row["campaignId"],
            remark=str(row["remark"]),
            createdAt=row["createdAt"],
        )
        for row in pageRows
    ]
    nextCursor = (
        encodeLedgerCursor(pageRows[-1]["createdAt"], pageRows[-1]["ledgerId"])
        if hasMore and pageRows
        else None
    )
    return PointLedgerResult(items=items, nextCursor=nextCursor)


async def selectBestActiveCampaign(
    connection,
    *,
    userId: UUID,
    basePoints: int,
    now: datetime,
) -> tuple[dict | None, int]:
    """筛选当前有效且真正降价的优惠活动：选实付最低，同价取结束最早，再按活动 ID 稳定排序。"""
    if basePoints <= 0:
        return None, 0

    candidates = (await connection.execute(
        select(pointCampaigns).where(
            pointCampaigns.c.isEnabled.is_(True),
            pointCampaigns.c.startsAt <= now,
            pointCampaigns.c.endsAt > now,
            or_(
                pointCampaigns.c.maxTotalUses.is_(None),
                pointCampaigns.c.usedCount < pointCampaigns.c.maxTotalUses,
            ),
        )
    )).mappings().all()
    if not candidates:
        return None, basePoints

    candidateIds = [row["campaignId"] for row in candidates]
    # 统计当前用户在各候选活动中未退款的有效占位次数。
    usageRows = (await connection.execute(
        select(reportUnlocks.c.campaignId, func.count().label("cnt"))
        .where(
            reportUnlocks.c.userId == userId,
            reportUnlocks.c.campaignId.in_(candidateIds),
            reportUnlocks.c.refundedAt.is_(None),
        )
        .group_by(reportUnlocks.c.campaignId)
    )).mappings().all()
    userUsageMap = {row["campaignId"]: int(row["cnt"]) for row in usageRows}

    eligible: list[tuple[int, datetime, str, dict]] = []
    for row in candidates:
        maxPerUser = row["maxUsesPerUser"]
        if maxPerUser is not None and userUsageMap.get(row["campaignId"], 0) >= int(maxPerUser):
            continue
        paid = calculateDiscountedPoints(basePoints, str(row["discountType"]), int(row["discountValue"]))
        # 仅考虑实际降低原价的活动。
        if paid >= basePoints:
            continue
        eligible.append((paid, row["endsAt"], str(row["campaignId"]), dict(row)))

    if not eligible:
        return None, basePoints
    eligible.sort(key=lambda item: (item[0], item[1], item[2]))
    bestPaid, _, _, bestCampaign = eligible[0]
    return bestCampaign, bestPaid


async def buildUnlockQuote(
    connection,
    *,
    userId: UUID,
    sessionId: UUID,
    now: datetime | None = None,
) -> ReportUnlockQuote:
    """生成只读解锁报价（不预占名额），附带服务端签名令牌供确认解锁时核对。"""
    currentTime = now or datetime.now(timezone.utc)
    settings = await readPointSettings(connection)
    basePoints = settings["reportBasePoints"]
    account = (await connection.execute(
        select(userPointAccounts).where(userPointAccounts.c.userId == userId)
    )).mappings().one_or_none()
    bonusBalance = int(account["bonusBalance"]) if account else 0
    purchasedBalance = int(account["purchasedBalance"]) if account else 0
    totalBalance = bonusBalance + purchasedBalance

    campaign, paidPoints = await selectBestActiveCampaign(
        connection, userId=userId, basePoints=basePoints, now=currentTime,
    )
    discountPoints = max(0, basePoints - paidPoints)
    expiresAt = currentTime + timedelta(seconds=quoteLifetimeSeconds)

    tokenPayload = {
        "u": str(userId),
        "s": str(sessionId),
        "sv": settings["version"],
        "bp": basePoints,
        "pp": paidPoints,
        "cid": str(campaign["campaignId"]) if campaign else None,
        "cv": int(campaign["version"]) if campaign else None,
        "exp": int(expiresAt.timestamp()),
    }
    quoteToken = signQuotePayload(tokenPayload)
    shortfall = max(0, paidPoints - totalBalance)

    return ReportUnlockQuote(
        quoteToken=quoteToken,
        expiresAt=expiresAt,
        settingsVersion=settings["version"],
        basePoints=basePoints,
        discountPoints=discountPoints,
        paidPoints=paidPoints,
        campaignId=campaign["campaignId"] if campaign else None,
        campaignName=campaign["name"] if campaign else None,
        campaignDescription=campaign["description"] if campaign else None,
        campaignVersion=int(campaign["version"]) if campaign else None,
        discountType=campaign["discountType"] if campaign else None,
        discountValue=int(campaign["discountValue"]) if campaign else None,
        totalBalance=totalBalance,
        bonusBalance=bonusBalance,
        purchasedBalance=purchasedBalance,
        canAfford=totalBalance >= paidPoints,
        shortfallPoints=shortfall,
    )


async def unlockSessionReportInTx(
    engine,
    *,
    userId: UUID,
    sessionId: UUID,
    quoteToken: str | None,
    idempotencyKey: str,
) -> tuple[ReportUnlockAck, bool]:
    """在同一 ACID 事务内完成：校验幂等与报价、锁账户与活动、扣分占名额、写权益及登记报告任务。

    返回 (ReportUnlockAck, shouldDispatchWorker)：
    - 若已解锁且报告就绪，返回 (ready, False)；
    - 若已有运行中任务或本次新登记了报告任务，返回 (generating, shouldDispatchWorker)。
    """
    now = datetime.now(timezone.utc)
    requestHash = hashUnlockRequest({
        "action": "reportUnlock",
        "sessionId": str(sessionId),
        "quoteToken": quoteToken,
    })

    async with engine.begin() as connection:
        # 1. 按全局固定锁序先锁 interviewSessions，确保同会话（含同幂等键并发）严格串行化。
        sessionRow = (await connection.execute(
            select(interviewSessions)
            .where(
                interviewSessions.c.sessionId == sessionId,
                interviewSessions.c.userId == userId,
            )
            .with_for_update()
        )).mappings().one_or_none()
        if sessionRow is None:
            raise PointError(404, "SESSION_NOT_FOUND", "诊断会话不存在。")

        # 2. 锁内幂等重放优先：同幂等键同负载直接返回原操作结果，不同负载返回 409，杜绝同键并发穿透唯一约束。
        existingOp = (await connection.execute(
            select(sessionOperations).where(
                sessionOperations.c.userId == userId,
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.idempotencyKey == idempotencyKey,
            )
        )).mappings().one_or_none()
        if existingOp is not None:
            if existingOp["requestHash"] != requestHash:
                raise PointError(409, "IDEMPOTENCY_CONFLICT", "同一幂等键不能提交不同的解锁请求。")
            # 优先返回原失败操作结果：即使后续新一轮解锁已成功交付，重放旧失败幂等键也绝不张冠李戴返回新一轮扣款结果。
            if existingOp["status"] == "failed":
                refundedRow = (await connection.execute(
                    select(reportUnlocks).where(
                        reportUnlocks.c.sessionId == sessionId,
                        reportUnlocks.c.userId == userId,
                    )
                )).mappings().one_or_none()
                refundedPoints = (
                    int(refundedRow["bonusUsed"]) + int(refundedRow["purchasedUsed"])
                    if (
                        refundedRow is not None
                        and refundedRow["refundedAt"] is not None
                        and existingOp["createdAt"] >= refundedRow["unlockedAt"]
                    )
                    else 0
                )
                freshQuote = await buildUnlockQuote(connection, userId=userId, sessionId=sessionId, now=now)
                raise PointError(
                    409,
                    "REPORT_DELIVERY_FAILED",
                    f"原解锁请求未能交付报告，已自动退回 {refundedPoints} 积分；如需重试请重新确认最新报价。"
                    if refundedPoints > 0
                    else "原报告生成请求未能交付，请发起新请求重试。",
                    extra={
                        "operationId": str(existingOp["operationId"]),
                        "refundedPoints": refundedPoints,
                        "quote": freshQuote.model_dump(mode="json"),
                    },
                )
            account = await ensureUserPointAccountInTx(connection, userId=userId, forUpdate=False)
            unlockRow = (await connection.execute(
                select(reportUnlocks).where(
                    reportUnlocks.c.sessionId == sessionId,
                    reportUnlocks.c.userId == userId,
                    reportUnlocks.c.refundedAt.is_(None),
                )
            )).mappings().one_or_none()
            hasReport = await connection.scalar(
                select(diagnosisReports.c.reportId).where(diagnosisReports.c.sessionId == sessionId)
            )
            if hasReport is not None and unlockRow is not None:
                return ReportUnlockAck(
                    status="ready",
                    operationId=existingOp["operationId"],
                    entitlementSource=unlockRow["entitlementSource"],
                    paidPoints=int(unlockRow["paidPoints"]),
                    remainingBalance=int(account["bonusBalance"]) + int(account["purchasedBalance"]),
                    bonusBalance=int(account["bonusBalance"]),
                    purchasedBalance=int(account["purchasedBalance"]),
                ), False
            if unlockRow is not None and existingOp["status"] == "running":
                return ReportUnlockAck(
                    status="generating",
                    operationId=existingOp["operationId"],
                    entitlementSource=unlockRow["entitlementSource"],
                    paidPoints=int(unlockRow["paidPoints"]),
                    remainingBalance=int(account["bonusBalance"]) + int(account["purchasedBalance"]),
                    bonusBalance=int(account["bonusBalance"]),
                    purchasedBalance=int(account["purchasedBalance"]),
                ), False

        if sessionRow["status"] != "completed":
            raise PointError(409, "SESSION_NOT_COMPLETED", "当前诊断尚未结束，完成后才能解锁报告。")

        answeredCount = int(await connection.scalar(
            select(func.count()).select_from(interviewTurns).where(
                interviewTurns.c.sessionId == sessionId,
                interviewTurns.c.answerStatus == "answered",
            )
        ) or 0)
        if answeredCount == 0:
            raise PointError(409, "INSUFFICIENT_COVERAGE", "本场无有效作答，免费展示覆盖不足说明，无需扣减积分。")

        # 3. 锁用户积分账户（固定锁序第 2 步），确保同用户多窗口并发串行化。
        account = await ensureUserPointAccountInTx(connection, userId=userId, forUpdate=True)
        bonusBalance = int(account["bonusBalance"])
        purchasedBalance = int(account["purchasedBalance"])

        # 4. 检查是否已存在有效权益（同场会话物理唯一，绝不二次扣分）。
        existingUnlock = (await connection.execute(
            select(reportUnlocks).where(
                reportUnlocks.c.sessionId == sessionId,
                reportUnlocks.c.userId == userId,
            )
        )).mappings().one_or_none()
        if existingUnlock is not None and existingUnlock["refundedAt"] is None:
            hasReport = await connection.scalar(
                select(diagnosisReports.c.reportId).where(diagnosisReports.c.sessionId == sessionId)
            )
            if hasReport is not None:
                return ReportUnlockAck(
                    status="ready",
                    operationId=None,
                    entitlementSource=existingUnlock["entitlementSource"],
                    paidPoints=int(existingUnlock["paidPoints"]),
                    remainingBalance=bonusBalance + purchasedBalance,
                    bonusBalance=bonusBalance,
                    purchasedBalance=purchasedBalance,
                ), False

            activeOp = (await connection.execute(
                select(sessionOperations).where(
                    sessionOperations.c.sessionId == sessionId,
                    sessionOperations.c.commandType.in_(reportCommandTypes),
                    sessionOperations.c.status == "running",
                    sessionOperations.c.leaseUntil > now,
                ).order_by(sessionOperations.c.createdAt.desc()).limit(1)
            )).mappings().one_or_none()
            if activeOp is not None:
                return ReportUnlockAck(
                    status="generating",
                    operationId=activeOp["operationId"],
                    entitlementSource=existingUnlock["entitlementSource"],
                    paidPoints=int(existingUnlock["paidPoints"]),
                    remainingBalance=bonusBalance + purchasedBalance,
                    bonusBalance=bonusBalance,
                    purchasedBalance=purchasedBalance,
                ), False

            # 旧版免费权益或已解锁但尚未生成报告：免费登记报告生成任务。
            maxGen = int(await connection.scalar(
                select(func.coalesce(func.max(sessionOperations.c.generation), 0)).where(
                    sessionOperations.c.sessionId == sessionId,
                    sessionOperations.c.commandType.in_(reportCommandTypes),
                )
            ) or 0)
            opId = uuid4()
            await connection.execute(pgInsert(sessionOperations).values(
                operationId=opId,
                sessionId=sessionId,
                userId=userId,
                idempotencyKey=idempotencyKey,
                commandType="generateReport",
                requestHash=requestHash,
                status="running",
                generation=maxGen + 1,
                leaseUntil=now + timedelta(seconds=reportTaskLeaseSeconds),
            ))
            return ReportUnlockAck(
                status="generating",
                operationId=opId,
                entitlementSource=existingUnlock["entitlementSource"],
                paidPoints=int(existingUnlock["paidPoints"]),
                remainingBalance=bonusBalance + purchasedBalance,
                bonusBalance=bonusBalance,
                purchasedBalance=purchasedBalance,
            ), True

        # 5. 尚未解锁（或之前曾退款重新发起）：重新计算最新报价并严格核对 quoteToken。
        freshQuote = await buildUnlockQuote(connection, userId=userId, sessionId=sessionId, now=now)
        verifiedToken = verifyQuoteToken(quoteToken)
        quoteMatched = (
            verifiedToken is not None
            and verifiedToken.get("u") == str(userId)
            and verifiedToken.get("s") == str(sessionId)
            and verifiedToken.get("sv") == freshQuote.settingsVersion
            and verifiedToken.get("bp") == freshQuote.basePoints
            and verifiedToken.get("pp") == freshQuote.paidPoints
            and verifiedToken.get("cid") == (str(freshQuote.campaignId) if freshQuote.campaignId else None)
            and verifiedToken.get("cv") == freshQuote.campaignVersion
        )
        if not quoteMatched:
            raise PointError(
                409,
                "QUOTE_CHANGED",
                "当前报告价格或优惠活动已更新，请确认最新报价后再解锁。",
                extra={"quote": freshQuote.model_dump(mode="json")},
            )

        # 6. 若命中活动，按固定锁序第 3 步锁活动行，原子复核名额并占 1 个名额（防最后一个名额超发）。
        if freshQuote.campaignId is not None:
            lockedCampaign = (await connection.execute(
                select(pointCampaigns)
                .where(pointCampaigns.c.campaignId == freshQuote.campaignId)
                .with_for_update()
            )).mappings().one_or_none()
            # 拿到活动行锁后按实时时钟复核活动窗口，防止排队等锁跨过活动截止时间。
            campaignCheckTime = datetime.now(timezone.utc)
            if (
                lockedCampaign is None
                or not lockedCampaign["isEnabled"]
                or lockedCampaign["startsAt"] > campaignCheckTime
                or lockedCampaign["endsAt"] <= campaignCheckTime
                or int(lockedCampaign["version"]) != freshQuote.campaignVersion
                or (
                    lockedCampaign["maxTotalUses"] is not None
                    and int(lockedCampaign["usedCount"]) >= int(lockedCampaign["maxTotalUses"])
                )
            ):
                refreshed = await buildUnlockQuote(connection, userId=userId, sessionId=sessionId, now=campaignCheckTime)
                raise PointError(
                    409,
                    "QUOTE_CHANGED",
                    "优惠活动名额已满或已变更，请按最新报价重新确认。",
                    extra={"quote": refreshed.model_dump(mode="json")},
                )
            if lockedCampaign["maxUsesPerUser"] is not None:
                userUsed = int(await connection.scalar(
                    select(func.count()).select_from(reportUnlocks).where(
                        reportUnlocks.c.userId == userId,
                        reportUnlocks.c.campaignId == freshQuote.campaignId,
                        reportUnlocks.c.refundedAt.is_(None),
                    )
                ) or 0)
                if userUsed >= int(lockedCampaign["maxUsesPerUser"]):
                    refreshed = await buildUnlockQuote(connection, userId=userId, sessionId=sessionId, now=now)
                    raise PointError(
                        409,
                        "QUOTE_CHANGED",
                        "你已用完该优惠活动的个人参与次数，请按最新报价重新确认。",
                        extra={"quote": refreshed.model_dump(mode="json")},
                    )
            await connection.execute(
                update(pointCampaigns)
                .where(pointCampaigns.c.campaignId == freshQuote.campaignId)
                .values(usedCount=pointCampaigns.c.usedCount + 1, updatedAt=func.now())
            )

        # 7. 余额核验与「先购后赠」扣减。
        paidPoints = freshQuote.paidPoints
        if bonusBalance + purchasedBalance < paidPoints:
            raise PointError(
                409,
                "INSUFFICIENT_POINTS",
                f"当前积分不足，还差 {paidPoints - (bonusBalance + purchasedBalance)} 积分。",
                extra={"quote": freshQuote.model_dump(mode="json"), "shortfallPoints": paidPoints - (bonusBalance + purchasedBalance)},
            )

        purchasedUsed = min(purchasedBalance, paidPoints)
        bonusUsed = paidPoints - purchasedUsed
        newBonus = bonusBalance - bonusUsed
        newPurchased = purchasedBalance - purchasedUsed

        chargeLedgerId: UUID | None = None
        if paidPoints > 0:
            chargeLedgerId = uuid4()
            projectName = str((sessionRow["snapshot"] or {}).get("projectName") or "项目诊断")
            # 唯一业务键兜底：若曾退款重解，带入版本号防冲突；首次解锁固定 reportUnlock:{sessionId}。
            unlockAttemptSuffix = "" if existingUnlock is None else f":retry:{uuid4().hex[:8]}"
            await connection.execute(
                update(userPointAccounts)
                .where(userPointAccounts.c.userId == userId)
                .values(bonusBalance=newBonus, purchasedBalance=newPurchased, updatedAt=func.now())
            )
            await connection.execute(pgInsert(pointLedger).values(
                ledgerId=chargeLedgerId,
                userId=userId,
                bonusDelta=-bonusUsed,
                purchasedDelta=-purchasedUsed,
                bonusBalanceAfter=newBonus,
                purchasedBalanceAfter=newPurchased,
                bizType="reportUnlock",
                refId=sessionId,
                campaignId=freshQuote.campaignId,
                businessKey=f"reportUnlock:{sessionId}{unlockAttemptSuffix}",
                remark=f"解锁「{projectName}」深度诊断报告（实付 {paidPoints} 积分）",
            ))

        # 8. 写入/刷新会话唯一权益（0 积分解锁同样落库保留权益与活动占位）。
        if existingUnlock is None:
            await connection.execute(pgInsert(reportUnlocks).values(
                unlockId=uuid4(),
                sessionId=sessionId,
                userId=userId,
                entitlementSource="pointsUnlock",
                basePoints=freshQuote.basePoints,
                discountPoints=freshQuote.discountPoints,
                paidPoints=paidPoints,
                bonusUsed=bonusUsed,
                purchasedUsed=purchasedUsed,
                campaignId=freshQuote.campaignId,
                campaignName=freshQuote.campaignName,
                campaignVersion=freshQuote.campaignVersion,
                chargeLedgerId=chargeLedgerId,
                refundLedgerId=None,
                unlockedAt=func.now(),
                refundedAt=None,
            ))
        else:
            await connection.execute(
                update(reportUnlocks)
                .where(reportUnlocks.c.unlockId == existingUnlock["unlockId"])
                .values(
                    entitlementSource="pointsUnlock",
                    basePoints=freshQuote.basePoints,
                    discountPoints=freshQuote.discountPoints,
                    paidPoints=paidPoints,
                    bonusUsed=bonusUsed,
                    purchasedUsed=purchasedUsed,
                    campaignId=freshQuote.campaignId,
                    campaignName=freshQuote.campaignName,
                    campaignVersion=freshQuote.campaignVersion,
                    chargeLedgerId=chargeLedgerId,
                    refundLedgerId=None,
                    unlockedAt=func.now(),
                    refundedAt=None,
                )
            )

        # 9. 同事务登记报告生成任务，保证提交后即便进程重启也能被执行器恢复。
        maxGen = int(await connection.scalar(
            select(func.coalesce(func.max(sessionOperations.c.generation), 0)).where(
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.commandType.in_(reportCommandTypes),
            )
        ) or 0)
        operationId = uuid4()
        await connection.execute(pgInsert(sessionOperations).values(
            operationId=operationId,
            sessionId=sessionId,
            userId=userId,
            idempotencyKey=idempotencyKey,
            commandType="generateReport",
            requestHash=requestHash,
            status="running",
            generation=maxGen + 1,
            leaseUntil=now + timedelta(seconds=reportTaskLeaseSeconds),
        ))

    return ReportUnlockAck(
        status="generating",
        operationId=operationId,
        entitlementSource="pointsUnlock",
        paidPoints=paidPoints,
        remainingBalance=newBonus + newPurchased,
        bonusBalance=newBonus,
        purchasedBalance=newPurchased,
    ), True


async def refundUnlockedSessionInTx(
    connection,
    *,
    userId: UUID,
    sessionId: UUID,
    operationId: UUID | None = None,
    errorCode: str = "REPORT_DELIVERY_FAILED",
    remarkPrefix: str = "报告交付失败自动退回",
    lockSession: bool = True,
) -> bool:
    """在调用方已开启的事务内核查未交付报告：按全局锁序核对操作代次，仅对当前轮积分解锁执行原路退分与还名额。"""
    now = datetime.now(timezone.utc)
    if lockSession:
        # 全局锁序第 1 步：先锁 interviewSessions，与解锁/删除链路保持一致，杜绝 AB-BA 死锁。
        await connection.execute(
            select(interviewSessions.c.sessionId)
            .where(
                interviewSessions.c.sessionId == sessionId,
                interviewSessions.c.userId == userId,
            )
            .with_for_update()
        )

    opRow = None
    if operationId is not None:
        opRow = (await connection.execute(
            select(sessionOperations)
            .where(
                sessionOperations.c.operationId == operationId,
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.userId == userId,
            )
            .with_for_update()
        )).mappings().one_or_none()
        # 仅运行中的操作允许触发本次失败收敛；已结束的旧任务绝不重复触发退分。
        if opRow is None or opRow["status"] != "running":
            return False
        await connection.execute(
            update(sessionOperations)
            .where(sessionOperations.c.operationId == operationId)
            .values(status="failed", errorCode=errorCode, leaseUntil=None, updatedAt=func.now())
        )

    # 只要已有报告（含简版）可读，就绝不退款（简版升级失败时上方已将其任务标 failed）。
    existingReport = await connection.scalar(
        select(diagnosisReports.c.reportId).where(diagnosisReports.c.sessionId == sessionId)
    )
    if existingReport is not None:
        return False

    # 校验发起退分的 operationId 必须属于本会话最新代次，杜绝旧任务延迟报错误退新一轮解锁积分。
    if opRow is not None:
        latestGen = int(await connection.scalar(
            select(func.coalesce(func.max(sessionOperations.c.generation), 0)).where(
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.commandType.in_(reportCommandTypes),
            )
        ) or 0)
        if int(opRow["generation"]) < latestGen:
            return False

    # 全局锁序第 2 步：若存在需退分的权益，先锁 userPointAccounts 再锁 reportUnlocks / pointCampaigns。
    unlockPreview = (await connection.execute(
        select(reportUnlocks).where(
            reportUnlocks.c.sessionId == sessionId,
            reportUnlocks.c.userId == userId,
        )
    )).mappings().one_or_none()
    if (
        unlockPreview is not None
        and unlockPreview["refundedAt"] is None
        and unlockPreview["entitlementSource"] != "legacyMigration"
        and (opRow is None or opRow["createdAt"] >= unlockPreview["unlockedAt"])
        and (int(unlockPreview["bonusUsed"]) > 0 or int(unlockPreview["purchasedUsed"]) > 0)
    ):
        await ensureUserPointAccountInTx(connection, userId=userId, forUpdate=True)

    unlockRow = (await connection.execute(
        select(reportUnlocks)
        .where(
            reportUnlocks.c.sessionId == sessionId,
            reportUnlocks.c.userId == userId,
        )
        .with_for_update()
    )).mappings().one_or_none()

    if unlockRow is None or unlockRow["refundedAt"] is not None:
        return False

    # 双重防线：早于当前解锁时间创建的旧任务，绝不能撤销新一轮权益。
    if opRow is not None and opRow["createdAt"] < unlockRow["unlockedAt"]:
        return False

    # P1 保护：旧版免费权益（legacyMigration）生成失败只终止任务，绝不注销其免费权益，避免退化为付费报告。
    if unlockRow["entitlementSource"] == "legacyMigration":
        return False

    bonusUsed = int(unlockRow["bonusUsed"])
    purchasedUsed = int(unlockRow["purchasedUsed"])
    refundLedgerId: UUID | None = None

    if bonusUsed > 0 or purchasedUsed > 0:
        account = await ensureUserPointAccountInTx(connection, userId=userId, forUpdate=True)
        newBonus = int(account["bonusBalance"]) + bonusUsed
        newPurchased = int(account["purchasedBalance"]) + purchasedUsed
        refundKey = f"reportRefund:{sessionId}:{unlockRow['chargeLedgerId'] or unlockRow['unlockId']}"
        refundLedgerId = await connection.scalar(
            pgInsert(pointLedger)
            .values(
                ledgerId=uuid4(),
                userId=userId,
                bonusDelta=bonusUsed,
                purchasedDelta=purchasedUsed,
                bonusBalanceAfter=newBonus,
                purchasedBalanceAfter=newPurchased,
                bizType="reportRefund",
                refId=sessionId,
                campaignId=unlockRow["campaignId"],
                businessKey=refundKey,
                remark=f"{remarkPrefix} {bonusUsed + purchasedUsed} 积分",
            )
            .on_conflict_do_nothing(index_elements=[pointLedger.c.businessKey])
            .returning(pointLedger.c.ledgerId)
        )
        if refundLedgerId is not None:
            await connection.execute(
                update(userPointAccounts)
                .where(userPointAccounts.c.userId == userId)
                .values(bonusBalance=newBonus, purchasedBalance=newPurchased, updatedAt=func.now())
            )

    # 返还当次占用的优惠活动名额 1 次（含 0 积分活动解锁）。
    if unlockRow["campaignId"] is not None:
        campaignRow = (await connection.execute(
            select(pointCampaigns)
            .where(pointCampaigns.c.campaignId == unlockRow["campaignId"])
            .with_for_update()
        )).mappings().one_or_none()
        if campaignRow is not None and int(campaignRow["usedCount"]) > 0:
            await connection.execute(
                update(pointCampaigns)
                .where(pointCampaigns.c.campaignId == unlockRow["campaignId"])
                .values(usedCount=pointCampaigns.c.usedCount - 1, updatedAt=func.now())
            )

    await connection.execute(
        update(reportUnlocks)
        .where(reportUnlocks.c.unlockId == unlockRow["unlockId"])
        .values(refundedAt=now, refundLedgerId=refundLedgerId)
    )
    return True


async def refundUndeliveredReportsForProjectsInTx(
    connection,
    *,
    userId: UUID,
    projectIds: list[UUID],
) -> int:
    """删除项目或简历前，按全局固定锁序在同一事务退回所有已扣分但尚未交付报告的未完成解锁积分并归还活动名额。"""
    if not projectIds:
        return 0
    # 全局锁序第 1 步：按 sessionId 升序一次性锁住待删项目下的全部会话，防止与并发解锁产生 AB-BA 死锁。
    sessionRows = (await connection.execute(
        select(interviewSessions.c.sessionId)
        .where(
            interviewSessions.c.userId == userId,
            interviewSessions.c.projectId.in_(projectIds),
        )
        .order_by(interviewSessions.c.sessionId.asc())
        .with_for_update()
    )).mappings().all()
    sessionIds = [row["sessionId"] for row in sessionRows]
    if not sessionIds:
        return 0
    # 全局锁序第 2 步：有待检查会话时先统一锁用户积分账户，再按 campaignId 升序一次性锁涉及活动，杜绝批量退分活动行 AB-BA 死锁。
    await ensureUserPointAccountInTx(connection, userId=userId, forUpdate=True)
    campaignRows = (await connection.execute(
        select(reportUnlocks.c.campaignId)
        .where(
            reportUnlocks.c.userId == userId,
            reportUnlocks.c.sessionId.in_(sessionIds),
            reportUnlocks.c.refundedAt.is_(None),
            reportUnlocks.c.campaignId.is_not(None),
        )
        .distinct()
        .order_by(reportUnlocks.c.campaignId.asc())
    )).mappings().all()
    campaignIds = [row["campaignId"] for row in campaignRows]
    if campaignIds:
        await connection.execute(
            select(pointCampaigns.c.campaignId)
            .where(pointCampaigns.c.campaignId.in_(campaignIds))
            .order_by(pointCampaigns.c.campaignId.asc())
            .with_for_update()
        )
    refundedCount = 0
    for sid in sessionIds:
        if await refundUnlockedSessionInTx(
            connection,
            userId=userId,
            sessionId=sid,
            errorCode="PROJECT_DELETED_BEFORE_DELIVERY",
            remarkPrefix="删除项目退回未交付报告",
            lockSession=False,
        ):
            refundedCount += 1
    return refundedCount


async def refundFailedReportDelivery(
    engine,
    *,
    userId: UUID,
    sessionId: UUID,
    operationId: UUID | None = None,
    errorCode: str = "REPORT_DELIVERY_FAILED",
) -> bool:
    """确认无任何可交付报告时，在同一事务原路退回两类积分、释放当次活动名额并终止原任务。"""
    async with engine.begin() as connection:
        return await refundUnlockedSessionInTx(
            connection,
            userId=userId,
            sessionId=sessionId,
            operationId=operationId,
            errorCode=errorCode,
        )
