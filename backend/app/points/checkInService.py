"""每日签到送积分（北京时间自然日 7 天循环连签、200 赠送积分封顶、并发强幂等）核心服务。"""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import desc, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pgInsert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.admin.adminAuth import PublicAdmin
from app.admin.adminModels import AdminCheckInSettingsUpdateInput, AdminCheckInSettingsView
from app.admin.adminService import writeAdminAuditInTx
from app.points.pointModels import (
    CheckInDayNode,
    DailyCheckInActionResult,
    DailyCheckInStatusView,
)
from app.points.pointService import PointError, ensureUserPointAccountInTx
from app.points.pointTables import dailyCheckIns, pointLedger, pointSettings, userPointAccounts

beijingTz = timezone(timedelta(hours=8))
defaultCheckInEnabled = True
defaultCheckInBasePoints = 1
defaultCheckInDay7Points = 4
defaultCheckInBonusCap = 200


def getBeijingToday(now: datetime | None = None) -> date:
    """返回当前北京时间（UTC+8）自然日。"""
    current = now if now is not None else datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(beijingTz).date()


async def readCheckInSettingsInTx(connection) -> dict:
    """在当前连接或事务内读取每日签到配置，未初始化时返回默认值。"""
    row = (
        await connection.execute(
            select(
                pointSettings.c.checkInEnabled,
                pointSettings.c.checkInBasePoints,
                pointSettings.c.checkInDay7Points,
                pointSettings.c.checkInBonusCap,
                pointSettings.c.updatedAt,
            ).where(pointSettings.c.settingId == 1)
        )
    ).mappings().one_or_none()
    if row is None:
        return {
            "enabled": defaultCheckInEnabled,
            "basePoints": defaultCheckInBasePoints,
            "day7Points": defaultCheckInDay7Points,
            "bonusCap": defaultCheckInBonusCap,
            "updatedAt": None,
        }
    return {
        "enabled": bool(row["checkInEnabled"]),
        "basePoints": int(row["checkInBasePoints"]),
        "day7Points": int(row["checkInDay7Points"]),
        "bonusCap": int(row["checkInBonusCap"]),
        "updatedAt": row["updatedAt"],
    }


def buildCheckInStatusView(
    *,
    settings: dict,
    todayDate: date,
    latestRow: dict | None,
    currentBonusBalance: int,
) -> DailyCheckInStatusView:
    """根据配置、用户最近一次签到记录与赠送积分余额组装 7 天连签视图。"""
    enabled = bool(settings["enabled"])
    basePoints = int(settings["basePoints"])
    day7Points = int(settings["day7Points"])
    bonusCap = int(settings["bonusCap"])
    weekTotalPoints = basePoints * 6 + day7Points
    yesterdayDate = todayDate - timedelta(days=1)

    signedToday = False
    todayCapped = False
    if latestRow is not None and latestRow["checkInDate"] == todayDate:
        signedToday = True
        streakDays = int(latestRow["streakDays"])
        cycleDay = int(latestRow["cycleDay"])
        todayCapped = bool(latestRow["capped"])
        todayPoints = int(latestRow["pointsGranted"])
    elif latestRow is not None and latestRow["checkInDate"] == yesterdayDate:
        streakDays = int(latestRow["streakDays"])
        cycleDay = (int(latestRow["cycleDay"]) % 7) + 1
        todayPoints = day7Points if cycleDay == 7 else basePoints
    else:
        streakDays = 0
        cycleDay = 1
        todayPoints = day7Points if cycleDay == 7 else basePoints

    isBonusCapped = bonusCap > 0 and currentBonusBalance >= bonusCap

    days: list[CheckInDayNode] = []
    for day in range(1, 8):
        reward = day7Points if day == 7 else basePoints
        if signedToday:
            nodeStatus = "done" if day <= cycleDay else "future"
        else:
            if day < cycleDay:
                nodeStatus = "done"
            elif day == cycleDay:
                nodeStatus = "today"
            else:
                nodeStatus = "future"
        days.append(CheckInDayNode(day=day, points=reward, status=nodeStatus, isGrand=(day == 7)))

    return DailyCheckInStatusView(
        enabled=enabled,
        todayDate=todayDate.isoformat(),
        signedToday=signedToday,
        streakDays=streakDays,
        cycleDay=cycleDay,
        todayPoints=todayPoints,
        weekTotalPoints=weekTotalPoints,
        basePoints=basePoints,
        day7Points=day7Points,
        bonusCap=bonusCap,
        currentBonusBalance=currentBonusBalance,
        isBonusCapped=isBonusCapped,
        todayCapped=todayCapped,
        days=days,
    )


async def getDailyCheckInStatus(
    engine: AsyncEngine,
    *,
    userId: UUID,
    now: datetime | None = None,
) -> DailyCheckInStatusView:
    """只读查询当前登录用户的今日签到状态、7 天进度与封顶状态。"""
    todayDate = getBeijingToday(now)
    async with engine.connect() as connection:
        settings = await readCheckInSettingsInTx(connection)
        accountRow = (
            await connection.execute(
                select(userPointAccounts.c.bonusBalance).where(userPointAccounts.c.userId == userId)
            )
        ).first()
        currentBonus = int(accountRow.bonusBalance) if accountRow is not None else 0
        latestRow = (
            await connection.execute(
                select(dailyCheckIns)
                .where(dailyCheckIns.c.userId == userId)
                .order_by(desc(dailyCheckIns.c.checkInDate))
                .limit(1)
            )
        ).mappings().first()

    return buildCheckInStatusView(
        settings=settings,
        todayDate=todayDate,
        latestRow=dict(latestRow) if latestRow is not None else None,
        currentBonusBalance=currentBonus,
    )


async def performDailyCheckIn(
    engine: AsyncEngine,
    *,
    userId: UUID,
    now: datetime | None = None,
) -> DailyCheckInActionResult:
    """执行北京时间自然日每日签到：锁账户行 + 联合唯一防双发 + 赠送积分封顶保连签。"""
    currentUtc = now if now is not None else datetime.now(timezone.utc)
    todayDate = getBeijingToday(currentUtc)
    yesterdayDate = todayDate - timedelta(days=1)

    async with engine.begin() as connection:
        settings = await readCheckInSettingsInTx(connection)
        if not settings["enabled"]:
            raise PointError(409, "CHECKIN_DISABLED", "每日签到活动暂未开放，请稍后再试。")

        account = await ensureUserPointAccountInTx(connection, userId=userId, forUpdate=True)
        currentBonus = int(account["bonusBalance"])
        currentPurchased = int(account["purchasedBalance"])

        latestRow = (
            await connection.execute(
                select(dailyCheckIns)
                .where(dailyCheckIns.c.userId == userId)
                .order_by(desc(dailyCheckIns.c.checkInDate))
                .limit(1)
            )
        ).mappings().first()

        # 同一自然日重复签到：严格幂等返回已签结果，绝不双发积分。
        if latestRow is not None and latestRow["checkInDate"] == todayDate:
            statusView = buildCheckInStatusView(
                settings=settings,
                todayDate=todayDate,
                latestRow=dict(latestRow),
                currentBonusBalance=currentBonus,
            )
            return DailyCheckInActionResult(
                alreadySignedToday=True,
                pointsGranted=int(latestRow["pointsGranted"]),
                capped=bool(latestRow["capped"]),
                bonusBalance=currentBonus,
                purchasedBalance=currentPurchased,
                totalBalance=currentBonus + currentPurchased,
                status=statusView,
            )

        if latestRow is not None and latestRow["checkInDate"] == yesterdayDate:
            nextStreakDays = int(latestRow["streakDays"]) + 1
            nextCycleDay = (int(latestRow["cycleDay"]) % 7) + 1
        else:
            nextStreakDays = 1
            nextCycleDay = 1

        basePoints = int(settings["basePoints"])
        day7Points = int(settings["day7Points"])
        bonusCap = int(settings["bonusCap"])
        plannedPoints = day7Points if nextCycleDay == 7 else basePoints

        isCapped = bonusCap > 0 and currentBonus >= bonusCap
        actualPoints = 0 if isCapped else plannedPoints
        insertedLedgerId = None
        newBonus = currentBonus

        if actualPoints > 0:
            newBonus = currentBonus + actualPoints
            businessKey = f"dailyCheckIn:{userId}:{todayDate.isoformat()}"
            remark = (
                f"每日签到满 7 天奖励（连续第 {nextStreakDays} 天）"
                if nextCycleDay == 7
                else f"每日签到奖励（第 {nextCycleDay}/7 天，连续第 {nextStreakDays} 天）"
            )
            insertedLedgerId = await connection.scalar(
                pgInsert(pointLedger)
                .values(
                    ledgerId=uuid4(),
                    userId=userId,
                    bonusDelta=actualPoints,
                    purchasedDelta=0,
                    bonusBalanceAfter=newBonus,
                    purchasedBalanceAfter=currentPurchased,
                    bizType="dailyCheckIn",
                    refId=None,
                    campaignId=None,
                    businessKey=businessKey,
                    remark=remark,
                    createdAt=currentUtc,
                )
                .on_conflict_do_nothing(index_elements=[pointLedger.c.businessKey])
                .returning(pointLedger.c.ledgerId)
            )
            if insertedLedgerId is not None:
                await connection.execute(
                    update(userPointAccounts)
                    .where(userPointAccounts.c.userId == userId)
                    .values(bonusBalance=newBonus, updatedAt=currentUtc)
                )
            else:
                newBonus = currentBonus

        checkInId = uuid4()
        await connection.execute(
            insert(dailyCheckIns).values(
                checkInId=checkInId,
                userId=userId,
                checkInDate=todayDate,
                streakDays=nextStreakDays,
                cycleDay=nextCycleDay,
                pointsGranted=actualPoints,
                capped=isCapped,
                ledgerId=insertedLedgerId,
                createdAt=currentUtc,
            )
        )
        createdRow = {
            "checkInDate": todayDate,
            "streakDays": nextStreakDays,
            "cycleDay": nextCycleDay,
            "pointsGranted": actualPoints,
            "capped": isCapped,
        }

    statusView = buildCheckInStatusView(
        settings=settings,
        todayDate=todayDate,
        latestRow=createdRow,
        currentBonusBalance=newBonus,
    )
    return DailyCheckInActionResult(
        alreadySignedToday=False,
        pointsGranted=actualPoints,
        capped=isCapped,
        bonusBalance=newBonus,
        purchasedBalance=currentPurchased,
        totalBalance=newBonus + currentPurchased,
        status=statusView,
    )


async def getAdminCheckInSettings(engine: AsyncEngine) -> AdminCheckInSettingsView:
    """运营后台读取每日签到开关、分值梯度与赠送积分封顶配置。"""
    async with engine.connect() as connection:
        settings = await readCheckInSettingsInTx(connection)
    return AdminCheckInSettingsView(
        checkInEnabled=settings["enabled"],
        checkInBasePoints=settings["basePoints"],
        checkInDay7Points=settings["day7Points"],
        checkInBonusCap=settings["bonusCap"],
        weekTotalPoints=settings["basePoints"] * 6 + settings["day7Points"],
        updatedAt=settings["updatedAt"],
    )


async def updateAdminCheckInSettings(
    engine: AsyncEngine,
    *,
    admin: PublicAdmin,
    payload: AdminCheckInSettingsUpdateInput,
    requestId: str,
) -> AdminCheckInSettingsView:
    """运营后台更新每日签到配置，实时生效并写入不可变审计日志。"""
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        await connection.execute(
            pgInsert(pointSettings)
            .values(
                settingId=1,
                checkInEnabled=payload.checkInEnabled,
                checkInBasePoints=payload.checkInBasePoints,
                checkInDay7Points=payload.checkInDay7Points,
                checkInBonusCap=payload.checkInBonusCap,
                updatedAt=now,
                updatedBy=admin.adminId,
            )
            .on_conflict_do_nothing(index_elements=[pointSettings.c.settingId])
        )
        row = (
            await connection.execute(
                select(pointSettings).where(pointSettings.c.settingId == 1).with_for_update()
            )
        ).mappings().one()
        beforeSnapshot = {
            "checkInEnabled": bool(row["checkInEnabled"]),
            "checkInBasePoints": int(row["checkInBasePoints"]),
            "checkInDay7Points": int(row["checkInDay7Points"]),
            "checkInBonusCap": int(row["checkInBonusCap"]),
        }
        await connection.execute(
            update(pointSettings)
            .where(pointSettings.c.settingId == 1)
            .values(
                checkInEnabled=payload.checkInEnabled,
                checkInBasePoints=payload.checkInBasePoints,
                checkInDay7Points=payload.checkInDay7Points,
                checkInBonusCap=payload.checkInBonusCap,
                updatedAt=now,
                updatedBy=admin.adminId,
            )
        )
        await writeAdminAuditInTx(
            connection,
            admin=admin,
            action="checkInSettingsUpdate",
            targetType="pointSettings",
            targetId="1",
            reason=payload.reason,
            beforeValue=beforeSnapshot,
            afterValue={
                "checkInEnabled": payload.checkInEnabled,
                "checkInBasePoints": payload.checkInBasePoints,
                "checkInDay7Points": payload.checkInDay7Points,
                "checkInBonusCap": payload.checkInBonusCap,
            },
            requestId=requestId,
        )

    return AdminCheckInSettingsView(
        checkInEnabled=payload.checkInEnabled,
        checkInBasePoints=payload.checkInBasePoints,
        checkInDay7Points=payload.checkInDay7Points,
        checkInBonusCap=payload.checkInBonusCap,
        weekTotalPoints=payload.checkInBasePoints * 6 + payload.checkInDay7Points,
        updatedAt=now,
    )
