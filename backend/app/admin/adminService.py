"""运营后台核心服务：用户管理、积分管理（调分/定价/活动）、全站北京时间 Token 看板与原子审计日志。"""

from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pgInsert

from app.admin.adminAuth import AdminError, PublicAdmin
from app.admin.adminModels import (
    AdminAuditLogItem, AdminAuditLogListResult, AdminCampaignCreateInput, AdminCampaignItem,
    AdminCampaignListResult, AdminCampaignUpdateInput, AdminPointAccountItem,
    AdminPointAccountListResult, AdminPointAdjustInput, AdminPointAdjustResult,
    AdminPointSettingsUpdateInput, AdminPointSettingsView, AdminUsageBucket, AdminUsageSummary,
    AdminUserDetail, AdminUserListResult, AdminUserStatusUpdateInput, AdminUserSummary,
)
from app.admin.adminTables import adminAuditLogs
from app.auth.authTables import authSessions, users
from app.interview.interviewTables import interviewSessions, usageRecords
from app.interview.usageTracker import beijingTimezone
from app.points.pointModels import PointLedgerResult
from app.points.pointService import (
    ensureUserPointAccountInTx, listUserPointLedger, readPointSettings,
)
from app.points.pointTables import (
    pointCampaigns, pointLedger, pointSettings, reportUnlocks, userPointAccounts,
)
from app.projects.projectTables import projects


async def writeAdminAuditInTx(
    connection,
    *,
    admin: PublicAdmin,
    action: str,
    targetType: str,
    targetId: str,
    reason: str,
    beforeValue: dict | None,
    afterValue: dict | None,
    requestId: str,
) -> None:
    """在业务写入同一事务内落库不可变运营审计记录。"""
    await connection.execute(insert(adminAuditLogs).values(
        auditId=uuid4(),
        adminId=admin.adminId,
        adminUsername=admin.username,
        action=action,
        targetType=targetType,
        targetId=targetId,
        reason=reason,
        beforeValue=beforeValue,
        afterValue=afterValue,
        requestId=requestId,
    ))


# ==================== 一、用户管理服务（与积分管理职责分离） ====================

async def listAdminUsers(
    engine,
    *,
    keyword: str | None = None,
    isActive: bool | None = None,
    page: int = 1,
    pageSize: int = 20,
) -> AdminUserListResult:
    """分页查询普通用户基础资料与活动统计，绝不返回简历、项目或问答原文。"""
    safePage = max(1, page)
    safeSize = max(1, min(50, pageSize))
    filters = []
    if keyword and keyword.strip():
        filters.append(users.c.username.ilike(f"%{keyword.strip()}%"))
    if isActive is not None:
        filters.append(users.c.isActive.is_(isActive))

    async with engine.connect() as connection:
        totalQuery = select(func.count()).select_from(users)
        if filters:
            totalQuery = totalQuery.where(*filters)
        total = int(await connection.scalar(totalQuery) or 0)

        userQuery = (
            select(users.c.userId, users.c.username, users.c.isActive, users.c.createdAt)
            .order_by(users.c.createdAt.desc(), users.c.userId.desc())
            .offset((safePage - 1) * safeSize)
            .limit(safeSize)
        )
        if filters:
            userQuery = userQuery.where(*filters)
        userRows = (await connection.execute(userQuery)).mappings().all()

        userIds = [row["userId"] for row in userRows]
        projectMap: dict[UUID, int] = {}
        sessionMap: dict[UUID, int] = {}
        if userIds:
            pRows = (await connection.execute(
                select(projects.c.userId, func.count().label("cnt"))
                .where(projects.c.userId.in_(userIds))
                .group_by(projects.c.userId)
            )).mappings().all()
            projectMap = {r["userId"]: int(r["cnt"]) for r in pRows}

            sRows = (await connection.execute(
                select(interviewSessions.c.userId, func.count().label("cnt"))
                .where(interviewSessions.c.userId.in_(userIds))
                .group_by(interviewSessions.c.userId)
            )).mappings().all()
            sessionMap = {r["userId"]: int(r["cnt"]) for r in sRows}

    items = [
        AdminUserSummary(
            userId=row["userId"],
            username=str(row["username"]),
            isActive=bool(row["isActive"]),
            projectCount=projectMap.get(row["userId"], 0),
            sessionCount=sessionMap.get(row["userId"], 0),
            createdAt=row["createdAt"],
        )
        for row in userRows
    ]
    return AdminUserListResult(items=items, total=total, page=safePage, pageSize=safeSize)


async def getAdminUserDetail(engine, *, userId: UUID) -> AdminUserDetail:
    """查看单个普通用户的非正文统计详情与启停状态。"""
    async with engine.connect() as connection:
        row = (await connection.execute(
            select(users.c.userId, users.c.username, users.c.isActive, users.c.createdAt)
            .where(users.c.userId == userId)
        )).mappings().one_or_none()
        if row is None:
            raise AdminError(404, "USER_NOT_FOUND", "目标用户不存在。")
        projectCount = int(await connection.scalar(
            select(func.count()).select_from(projects).where(projects.c.userId == userId)
        ) or 0)
        sessionCount = int(await connection.scalar(
            select(func.count()).select_from(interviewSessions).where(interviewSessions.c.userId == userId)
        ) or 0)
        completedCount = int(await connection.scalar(
            select(func.count()).select_from(interviewSessions).where(
                interviewSessions.c.userId == userId,
                interviewSessions.c.status == "completed",
            )
        ) or 0)
        unlockedCount = int(await connection.scalar(
            select(func.count()).select_from(reportUnlocks).where(
                reportUnlocks.c.userId == userId,
                reportUnlocks.c.refundedAt.is_(None),
            )
        ) or 0)
    return AdminUserDetail(
        userId=row["userId"],
        username=str(row["username"]),
        isActive=bool(row["isActive"]),
        projectCount=projectCount,
        sessionCount=sessionCount,
        completedSessionCount=completedCount,
        unlockedReportCount=unlockedCount,
        createdAt=row["createdAt"],
    )


async def updateAdminUserStatus(
    engine,
    *,
    admin: PublicAdmin,
    userId: UUID,
    payload: AdminUserStatusUpdateInput,
    requestId: str,
) -> AdminUserDetail:
    """启用或停用普通用户；停用时同事务撤销该用户全部有效会话并写审计日志。"""
    async with engine.begin() as connection:
        row = (await connection.execute(
            select(users.c.userId, users.c.username, users.c.isActive)
            .where(users.c.userId == userId)
            .with_for_update()
        )).mappings().one_or_none()
        if row is None:
            raise AdminError(404, "USER_NOT_FOUND", "目标用户不存在。")
        beforeActive = bool(row["isActive"])
        if beforeActive != payload.isActive:
            await connection.execute(
                update(users).where(users.c.userId == userId).values(isActive=payload.isActive)
            )
            if not payload.isActive:
                await connection.execute(
                    update(authSessions)
                    .where(authSessions.c.userId == userId, authSessions.c.revokedAt.is_(None))
                    .values(revokedAt=func.now())
                )
            await writeAdminAuditInTx(
                connection,
                admin=admin,
                action="userStatusUpdate",
                targetType="user",
                targetId=str(userId),
                reason=payload.reason,
                beforeValue={"username": str(row["username"]), "isActive": beforeActive},
                afterValue={"username": str(row["username"]), "isActive": payload.isActive},
                requestId=requestId,
            )
    return await getAdminUserDetail(engine, userId=userId)


# ==================== 二、积分管理服务（账户与调分、定价配置、优惠活动） ====================

async def listAdminPointAccounts(
    engine,
    *,
    keyword: str | None = None,
    page: int = 1,
    pageSize: int = 20,
) -> AdminPointAccountListResult:
    """分页查询全部用户的双桶积分余额。"""
    safePage = max(1, page)
    safeSize = max(1, min(50, pageSize))
    filters = []
    if keyword and keyword.strip():
        filters.append(users.c.username.ilike(f"%{keyword.strip()}%"))

    async with engine.connect() as connection:
        totalQuery = select(func.count()).select_from(users)
        if filters:
            totalQuery = totalQuery.where(*filters)
        total = int(await connection.scalar(totalQuery) or 0)

        query = (
            select(
                users.c.userId,
                users.c.username,
                users.c.isActive,
                func.coalesce(userPointAccounts.c.bonusBalance, 0).label("bonusBalance"),
                func.coalesce(userPointAccounts.c.purchasedBalance, 0).label("purchasedBalance"),
                userPointAccounts.c.updatedAt.label("updatedAt"),
            )
            .select_from(users.outerjoin(userPointAccounts, userPointAccounts.c.userId == users.c.userId))
            .order_by(users.c.createdAt.desc(), users.c.userId.desc())
            .offset((safePage - 1) * safeSize)
            .limit(safeSize)
        )
        if filters:
            query = query.where(*filters)
        rows = (await connection.execute(query)).mappings().all()

    items = [
        AdminPointAccountItem(
            userId=row["userId"],
            username=str(row["username"]),
            isActive=bool(row["isActive"]),
            bonusBalance=int(row["bonusBalance"]),
            purchasedBalance=int(row["purchasedBalance"]),
            totalBalance=int(row["bonusBalance"]) + int(row["purchasedBalance"]),
            updatedAt=row["updatedAt"],
        )
        for row in rows
    ]
    return AdminPointAccountListResult(items=items, total=total, page=safePage, pageSize=safeSize)


async def getAdminUserPointLedger(
    engine,
    *,
    userId: UUID,
    limit: int = 20,
    cursor: str | None = None,
) -> PointLedgerResult:
    """查看指定用户的不可变积分变动流水。"""
    async with engine.connect() as connection:
        exists = await connection.scalar(select(users.c.userId).where(users.c.userId == userId))
        if exists is None:
            raise AdminError(404, "USER_NOT_FOUND", "目标用户不存在。")
    return await listUserPointLedger(engine, userId=userId, limit=limit, cursor=cursor)


async def adjustUserPoints(
    engine,
    *,
    admin: PublicAdmin,
    userId: UUID,
    payload: AdminPointAdjustInput,
    requestId: str,
) -> AdminPointAdjustResult:
    """管理员幂等人工调分：严禁产生负余额，购买积分纠错强制关联订单号，同事务写流水与审计日志。"""
    if payload.bucket == "purchased" and not payload.relatedOrderId:
        raise AdminError(422, "ORDER_ID_REQUIRED", "调整购买积分必须提供原充值订单号用于财务对账。")

    businessKey = f"adminAdjust:{admin.adminId}:{payload.idempotencyKey}"
    bonusDelta = payload.delta if payload.bucket == "bonus" else 0
    purchasedDelta = payload.delta if payload.bucket == "purchased" else 0

    async with engine.begin() as connection:
        userRow = (await connection.execute(
            select(users.c.userId, users.c.username).where(users.c.userId == userId)
        )).mappings().one_or_none()
        if userRow is None:
            raise AdminError(404, "USER_NOT_FOUND", "目标用户不存在。")

        account = await ensureUserPointAccountInTx(connection, userId=userId, forUpdate=True)

        # 幂等重放校验（锁内执行，杜绝同幂等键并发重复调分）。
        existingLedger = (await connection.execute(
            select(pointLedger).where(pointLedger.c.businessKey == businessKey)
        )).mappings().one_or_none()
        if existingLedger is not None:
            if (
                existingLedger["userId"] != userId
                or int(existingLedger["bonusDelta"]) != bonusDelta
                or int(existingLedger["purchasedDelta"]) != purchasedDelta
            ):
                raise AdminError(409, "IDEMPOTENCY_CONFLICT", "同一幂等键不能提交不同的调分参数。")
            return AdminPointAdjustResult(
                ledgerId=existingLedger["ledgerId"],
                userId=userId,
                bucket=payload.bucket,
                delta=payload.delta,
                bonusBalance=int(existingLedger["bonusBalanceAfter"]),
                purchasedBalance=int(existingLedger["purchasedBalanceAfter"]),
                totalBalance=int(existingLedger["bonusBalanceAfter"]) + int(existingLedger["purchasedBalanceAfter"]),
                idempotentReplay=True,
            )

        beforeBonus = int(account["bonusBalance"])
        beforePurchased = int(account["purchasedBalance"])
        newBonus = beforeBonus + bonusDelta
        newPurchased = beforePurchased + purchasedDelta
        if newBonus < 0 or newPurchased < 0:
            raise AdminError(409, "INSUFFICIENT_BALANCE", "调分后该类积分余额不能小于 0。")

        orderSuffix = f"（关联单号：{payload.relatedOrderId}）" if payload.relatedOrderId else ""
        remark = f"运营人工调整：{payload.reason}{orderSuffix}"[:240]
        ledgerId = uuid4()

        await connection.execute(
            update(userPointAccounts)
            .where(userPointAccounts.c.userId == userId)
            .values(bonusBalance=newBonus, purchasedBalance=newPurchased, updatedAt=func.now())
        )
        await connection.execute(insert(pointLedger).values(
            ledgerId=ledgerId,
            userId=userId,
            bonusDelta=bonusDelta,
            purchasedDelta=purchasedDelta,
            bonusBalanceAfter=newBonus,
            purchasedBalanceAfter=newPurchased,
            bizType="adminAdjust",
            refId=None,
            campaignId=None,
            businessKey=businessKey,
            remark=remark,
        ))
        await writeAdminAuditInTx(
            connection,
            admin=admin,
            action="pointAdminAdjust",
            targetType="user",
            targetId=str(userId),
            reason=payload.reason,
            beforeValue={
                "username": str(userRow["username"]),
                "bonusBalance": beforeBonus,
                "purchasedBalance": beforePurchased,
            },
            afterValue={
                "bucket": payload.bucket,
                "delta": payload.delta,
                "relatedOrderId": payload.relatedOrderId,
                "bonusBalance": newBonus,
                "purchasedBalance": newPurchased,
                "ledgerId": str(ledgerId),
            },
            requestId=requestId,
        )

    return AdminPointAdjustResult(
        ledgerId=ledgerId,
        userId=userId,
        bucket=payload.bucket,
        delta=payload.delta,
        bonusBalance=newBonus,
        purchasedBalance=newPurchased,
        totalBalance=newBonus + newPurchased,
        idempotentReplay=False,
    )


async def getAdminPointSettings(engine) -> AdminPointSettingsView:
    """读取单例积分基准定价配置。"""
    async with engine.connect() as connection:
        row = (await connection.execute(
            select(pointSettings).where(pointSettings.c.settingId == 1)
        )).mappings().one_or_none()
        if row is None:
            defaults = await readPointSettings(connection)
            return AdminPointSettingsView(
                registerBonusPoints=defaults["registerBonusPoints"],
                reportBasePoints=defaults["reportBasePoints"],
                pointsPerYuan=defaults["pointsPerYuan"],
                version=defaults["version"],
                updatedAt=None,
            )
    return AdminPointSettingsView(
        registerBonusPoints=int(row["registerBonusPoints"]),
        reportBasePoints=int(row["reportBasePoints"]),
        pointsPerYuan=int(row["pointsPerYuan"]),
        version=int(row["version"]),
        updatedAt=row["updatedAt"],
    )


async def updateAdminPointSettings(
    engine,
    *,
    admin: PublicAdmin,
    payload: AdminPointSettingsUpdateInput,
    requestId: str,
) -> AdminPointSettingsView:
    """按乐观锁版本更新注册赠分与报告基准原价（固定 ¥1=10 积分不可改），同步写审计日志。"""
    async with engine.begin() as connection:
        row = (await connection.execute(
            select(pointSettings).where(pointSettings.c.settingId == 1).with_for_update()
        )).mappings().one_or_none()
        if row is None:
            raise AdminError(404, "SETTINGS_NOT_FOUND", "积分配置尚未初始化。")
        if int(row["version"]) != payload.expectedVersion:
            raise AdminError(409, "SETTINGS_VERSION_CONFLICT", "积分配置已被其他管理员更新，请刷新后重试。")

        beforeSnapshot = {
            "registerBonusPoints": int(row["registerBonusPoints"]),
            "reportBasePoints": int(row["reportBasePoints"]),
            "version": int(row["version"]),
        }
        nextVersion = int(row["version"]) + 1
        updated = (await connection.execute(
            update(pointSettings)
            .where(pointSettings.c.settingId == 1, pointSettings.c.version == payload.expectedVersion)
            .values(
                registerBonusPoints=payload.registerBonusPoints,
                reportBasePoints=payload.reportBasePoints,
                version=nextVersion,
                updatedAt=func.now(),
                updatedBy=admin.adminId,
            )
            .returning(pointSettings)
        )).mappings().one()

        await writeAdminAuditInTx(
            connection,
            admin=admin,
            action="pointSettingsUpdate",
            targetType="pointSettings",
            targetId="1",
            reason=payload.reason,
            beforeValue=beforeSnapshot,
            afterValue={
                "registerBonusPoints": int(updated["registerBonusPoints"]),
                "reportBasePoints": int(updated["reportBasePoints"]),
                "version": int(updated["version"]),
            },
            requestId=requestId,
        )

    return AdminPointSettingsView(
        registerBonusPoints=int(updated["registerBonusPoints"]),
        reportBasePoints=int(updated["reportBasePoints"]),
        pointsPerYuan=int(updated["pointsPerYuan"]),
        version=int(updated["version"]),
        updatedAt=updated["updatedAt"],
    )


def validateCampaignRule(discountType: str, discountValue: int, startsAt: datetime, endsAt: datetime) -> None:
    """校验优惠活动时间窗与折扣数值边界。"""
    if endsAt <= startsAt:
        raise AdminError(422, "INVALID_CAMPAIGN_WINDOW", "活动结束时间必须晚于开始时间。")
    if discountType == "percent" and not (0 <= discountValue <= 99):
        raise AdminError(422, "INVALID_DISCOUNT_VALUE", "百分比折扣取值范围为 0～99（如 50 表示 5 折，0 表示限免）。")


def rowToCampaignItem(row: dict) -> AdminCampaignItem:
    return AdminCampaignItem(
        campaignId=row["campaignId"],
        name=str(row["name"]),
        description=str(row["description"]),
        discountType=row["discountType"],
        discountValue=int(row["discountValue"]),
        startsAt=row["startsAt"],
        endsAt=row["endsAt"],
        isEnabled=bool(row["isEnabled"]),
        maxUsesPerUser=int(row["maxUsesPerUser"]) if row["maxUsesPerUser"] is not None else None,
        maxTotalUses=int(row["maxTotalUses"]) if row["maxTotalUses"] is not None else None,
        usedCount=int(row["usedCount"]),
        version=int(row["version"]),
        createdAt=row["createdAt"],
        updatedAt=row["updatedAt"],
    )


async def listAdminCampaigns(engine) -> AdminCampaignListResult:
    """按创建时间倒序返回全部优惠活动及当前名额使用量。"""
    async with engine.connect() as connection:
        rows = (await connection.execute(
            select(pointCampaigns).order_by(pointCampaigns.c.createdAt.desc(), pointCampaigns.c.campaignId.desc())
        )).mappings().all()
    return AdminCampaignListResult(items=[rowToCampaignItem(dict(row)) for row in rows])


async def createAdminCampaign(
    engine,
    *,
    admin: PublicAdmin,
    payload: AdminCampaignCreateInput,
    requestId: str,
) -> AdminCampaignItem:
    """新建优惠活动并记录审计日志。"""
    validateCampaignRule(payload.discountType, payload.discountValue, payload.startsAt, payload.endsAt)
    campaignId = uuid4()
    async with engine.begin() as connection:
        inserted = (await connection.execute(
            pgInsert(pointCampaigns).values(
                campaignId=campaignId,
                name=payload.name,
                description=payload.description,
                discountType=payload.discountType,
                discountValue=payload.discountValue,
                startsAt=payload.startsAt,
                endsAt=payload.endsAt,
                isEnabled=payload.isEnabled,
                maxUsesPerUser=payload.maxUsesPerUser,
                maxTotalUses=payload.maxTotalUses,
                usedCount=0,
                version=1,
            ).returning(pointCampaigns)
        )).mappings().one()
        await writeAdminAuditInTx(
            connection,
            admin=admin,
            action="campaignCreate",
            targetType="pointCampaign",
            targetId=str(campaignId),
            reason=payload.reason,
            beforeValue=None,
            afterValue={
                "name": payload.name,
                "discountType": payload.discountType,
                "discountValue": payload.discountValue,
                "isEnabled": payload.isEnabled,
                "maxUsesPerUser": payload.maxUsesPerUser,
                "maxTotalUses": payload.maxTotalUses,
            },
            requestId=requestId,
        )
    return rowToCampaignItem(dict(inserted))


async def updateAdminCampaign(
    engine,
    *,
    admin: PublicAdmin,
    campaignId: UUID,
    payload: AdminCampaignUpdateInput,
    requestId: str,
) -> AdminCampaignItem:
    """按乐观锁版本修改或启停优惠活动（自动递增 version 使旧报价令牌失效）。"""
    async with engine.begin() as connection:
        row = (await connection.execute(
            select(pointCampaigns).where(pointCampaigns.c.campaignId == campaignId).with_for_update()
        )).mappings().one_or_none()
        if row is None:
            raise AdminError(404, "CAMPAIGN_NOT_FOUND", "优惠活动不存在。")
        if int(row["version"]) != payload.expectedVersion:
            raise AdminError(409, "CAMPAIGN_VERSION_CONFLICT", "优惠活动已被其他管理员修改，请刷新后重试。")

        nextName = payload.name if payload.name is not None else str(row["name"])
        nextDesc = payload.description if payload.description is not None else str(row["description"])
        nextType = payload.discountType if payload.discountType is not None else str(row["discountType"])
        nextValue = payload.discountValue if payload.discountValue is not None else int(row["discountValue"])
        nextStarts = payload.startsAt if payload.startsAt is not None else row["startsAt"]
        nextEnds = payload.endsAt if payload.endsAt is not None else row["endsAt"]
        nextEnabled = payload.isEnabled if payload.isEnabled is not None else bool(row["isEnabled"])
        nextPerUser = None if payload.clearMaxUsesPerUser else (
            payload.maxUsesPerUser if payload.maxUsesPerUser is not None else row["maxUsesPerUser"]
        )
        nextTotal = None if payload.clearMaxTotalUses else (
            payload.maxTotalUses if payload.maxTotalUses is not None else row["maxTotalUses"]
        )

        validateCampaignRule(nextType, nextValue, nextStarts, nextEnds)
        if nextTotal is not None and nextTotal < int(row["usedCount"]):
            raise AdminError(409, "CAMPAIGN_CAP_BELOW_USED", f"总名额上限不能小于已使用次数（{row['usedCount']}）。")

        beforeSnapshot = {
            "name": str(row["name"]),
            "discountType": str(row["discountType"]),
            "discountValue": int(row["discountValue"]),
            "isEnabled": bool(row["isEnabled"]),
            "maxUsesPerUser": row["maxUsesPerUser"],
            "maxTotalUses": row["maxTotalUses"],
            "version": int(row["version"]),
        }
        updated = (await connection.execute(
            update(pointCampaigns)
            .where(pointCampaigns.c.campaignId == campaignId, pointCampaigns.c.version == payload.expectedVersion)
            .values(
                name=nextName,
                description=nextDesc,
                discountType=nextType,
                discountValue=nextValue,
                startsAt=nextStarts,
                endsAt=nextEnds,
                isEnabled=nextEnabled,
                maxUsesPerUser=nextPerUser,
                maxTotalUses=nextTotal,
                version=int(row["version"]) + 1,
                updatedAt=func.now(),
            )
            .returning(pointCampaigns)
        )).mappings().one()

        await writeAdminAuditInTx(
            connection,
            admin=admin,
            action="campaignUpdate",
            targetType="pointCampaign",
            targetId=str(campaignId),
            reason=payload.reason,
            beforeValue=beforeSnapshot,
            afterValue={
                "name": nextName,
                "discountType": nextType,
                "discountValue": nextValue,
                "isEnabled": nextEnabled,
                "maxUsesPerUser": nextPerUser,
                "maxTotalUses": nextTotal,
                "version": int(updated["version"]),
            },
            requestId=requestId,
        )
    return rowToCampaignItem(dict(updated))


# ==================== 三、全站北京时间 Token 看板与审计日志 ====================

async def summarizeAdminUsage(
    engine,
    *,
    startDate: date | None = None,
    endDate: date | None = None,
) -> AdminUsageSummary:
    """按北京时间（UTC+8）日期区间聚合全站 Token 消耗，拆分按天、按模型、按业务环节与未知用量次数。"""
    todayBj = datetime.now(beijingTimezone).date()
    endDay = endDate or todayBj
    startDay = startDate or (endDay - timedelta(days=6))
    if endDay < startDay:
        raise AdminError(422, "INVALID_DATE_RANGE", "结束日期不能早于开始日期。")
    if (endDay - startDay).days > 90:
        raise AdminError(422, "DATE_RANGE_TOO_LARGE", "单次查询日期跨度不能超过 90 天。")

    startAt = datetime.combine(startDay, time.min, tzinfo=beijingTimezone)
    endAt = datetime.combine(endDay + timedelta(days=1), time.min, tzinfo=beijingTimezone)

    async with engine.connect() as connection:
        rows = (await connection.execute(
            select(
                usageRecords.c.nodeName,
                usageRecords.c.modelName,
                usageRecords.c.promptTokens,
                usageRecords.c.completionTokens,
                usageRecords.c.totalTokens,
                usageRecords.c.createdAt,
            ).where(
                usageRecords.c.createdAt >= startAt,
                usageRecords.c.createdAt < endAt,
            )
        )).mappings().all()

    totalCalls = 0
    promptTotal = 0
    completionTotal = 0
    knownTotal = 0
    unknownCalls = 0

    dayMap: dict[str, dict] = {}
    modelMap: dict[str, dict] = {}
    nodeMap: dict[str, dict] = {}

    def addToBucket(bucketMap: dict[str, dict], key: str, p: int | None, c: int | None, t: int | None):
        item = bucketMap.setdefault(key, {
            "key": key, "calls": 0, "promptTokens": 0, "completionTokens": 0, "totalTokens": 0, "unknownCalls": 0,
        })
        item["calls"] += 1
        if isinstance(p, int) and isinstance(c, int) and isinstance(t, int):
            item["promptTokens"] += p
            item["completionTokens"] += c
            item["totalTokens"] += t
        else:
            item["unknownCalls"] += 1

    for row in rows:
        totalCalls += 1
        p = row["promptTokens"]
        c = row["completionTokens"]
        t = row["totalTokens"]
        if t is None and isinstance(p, int) and isinstance(c, int):
            t = p + c
        if isinstance(p, int) and isinstance(c, int) and isinstance(t, int):
            promptTotal += p
            completionTotal += c
            knownTotal += t
        else:
            unknownCalls += 1

        createdAt: datetime = row["createdAt"]
        dayKey = createdAt.astimezone(beijingTimezone).date().isoformat()
        addToBucket(dayMap, dayKey, p, c, t)
        addToBucket(modelMap, str(row["modelName"] or "unknown"), p, c, t)
        addToBucket(nodeMap, str(row["nodeName"] or "unknown"), p, c, t)

    byDay = [AdminUsageBucket(**dayMap[k]) for k in sorted(dayMap.keys())]
    byModel = [AdminUsageBucket(**v) for v in sorted(modelMap.values(), key=lambda x: x["totalTokens"], reverse=True)]
    byNode = [AdminUsageBucket(**v) for v in sorted(nodeMap.values(), key=lambda x: x["totalTokens"], reverse=True)]

    return AdminUsageSummary(
        startDate=startDay.isoformat(),
        endDate=endDay.isoformat(),
        totalCalls=totalCalls,
        promptTokens=promptTotal,
        completionTokens=completionTotal,
        totalTokens=knownTotal,
        unknownCalls=unknownCalls,
        byDay=byDay,
        byModel=byModel,
        byNode=byNode,
    )


async def listAdminAuditLogs(
    engine,
    *,
    action: str | None = None,
    page: int = 1,
    pageSize: int = 20,
) -> AdminAuditLogListResult:
    """分页查询运营后台写操作审计日志。"""
    safePage = max(1, page)
    safeSize = max(1, min(50, pageSize))
    filters = []
    if action and action.strip():
        filters.append(adminAuditLogs.c.action == action.strip())

    async with engine.connect() as connection:
        totalQuery = select(func.count()).select_from(adminAuditLogs)
        if filters:
            totalQuery = totalQuery.where(*filters)
        total = int(await connection.scalar(totalQuery) or 0)

        query = (
            select(adminAuditLogs)
            .order_by(adminAuditLogs.c.createdAt.desc(), adminAuditLogs.c.auditId.desc())
            .offset((safePage - 1) * safeSize)
            .limit(safeSize)
        )
        if filters:
            query = query.where(*filters)
        rows = (await connection.execute(query)).mappings().all()

    items = [
        AdminAuditLogItem(
            auditId=row["auditId"],
            adminId=row["adminId"],
            adminUsername=str(row["adminUsername"]),
            action=str(row["action"]),
            targetType=str(row["targetType"]),
            targetId=str(row["targetId"]),
            reason=str(row["reason"]),
            beforeValue=row["beforeValue"],
            afterValue=row["afterValue"],
            requestId=str(row["requestId"]),
            createdAt=row["createdAt"],
        )
        for row in rows
    ]
    return AdminAuditLogListResult(items=items, total=total, page=safePage, pageSize=safeSize)
