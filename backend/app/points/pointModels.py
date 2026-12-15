"""积分账户、流水明细、优惠报价与报告解锁的公开 Pydantic 契约。"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

DiscountType = Literal["percent", "fixedOff", "fixedPrice"]
EntitlementSource = Literal["pointsUnlock", "legacyMigration"]
LedgerBizType = Literal[
    "registerBonus",
    "dailyCheckIn",
    "recharge",
    "rechargeRefund",
    "rechargeRefundRevert",
    "reportUnlock",
    "reportRefund",
    "adminAdjust",
]

PointIdempotencyKey = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=8, max_length=128, pattern=r"^[a-zA-Z0-9._:-]+$"),
]


class PointsAccountView(BaseModel):
    """当前用户的积分总余额、赠送/购买明细及平台基准配置。"""

    totalBalance: int
    bonusBalance: int
    purchasedBalance: int
    reportBasePoints: int
    pointsPerYuan: int
    settingsVersion: int


class PointLedgerItem(BaseModel):
    """单条不可变积分变动流水记录。"""

    ledgerId: UUID
    bonusDelta: int
    purchasedDelta: int
    totalDelta: int
    bonusBalanceAfter: int
    purchasedBalanceAfter: int
    totalBalanceAfter: int
    bizType: str
    refId: UUID | None = None
    campaignId: UUID | None = None
    remark: str
    createdAt: datetime


class PointLedgerResult(BaseModel):
    """游标分页的积分流水列表。"""

    items: list[PointLedgerItem]
    nextCursor: str | None = None


class ReportUnlockQuote(BaseModel):
    """报告解锁的实时报价快照，绑定用户、会话、配置版本与最优优惠活动。"""

    quoteToken: str
    expiresAt: datetime
    settingsVersion: int
    basePoints: int
    discountPoints: int
    paidPoints: int
    campaignId: UUID | None = None
    campaignName: str | None = None
    campaignDescription: str | None = None
    campaignVersion: int | None = None
    discountType: DiscountType | None = None
    discountValue: int | None = None
    totalBalance: int
    bonusBalance: int
    purchasedBalance: int
    canAfford: bool
    shortfallPoints: int


class ReportUnlockInput(BaseModel):
    """确认报价并解锁报告（或发起旧版免费生成）的请求体。"""

    model_config = ConfigDict(extra="forbid")
    idempotencyKey: PointIdempotencyKey
    quoteToken: str | None = None


class ReportRetryInput(BaseModel):
    """重试报告生成任务或升级降级简版报告的请求体。"""

    model_config = ConfigDict(extra="forbid")
    idempotencyKey: PointIdempotencyKey
    operationId: UUID | None = None


class ReportUnlockAck(BaseModel):
    """解锁或发起报告生成任务后的响应，包含操作 ID 与最新余额。"""

    status: Literal["generating", "ready"]
    operationId: UUID | None = None
    entitlementSource: EntitlementSource
    paidPoints: int
    remainingBalance: int
    bonusBalance: int
    purchasedBalance: int


class CheckInDayNode(BaseModel):
    """7 天连签进度中的单日节点视图。"""

    day: int
    points: int
    status: Literal["done", "today", "future"]
    isGrand: bool = False


class DailyCheckInStatusView(BaseModel):
    """用户端每日签到状态、7 天进度与风控封顶视图。"""

    enabled: bool
    todayDate: str
    signedToday: bool
    streakDays: int
    cycleDay: int
    todayPoints: int
    weekTotalPoints: int
    basePoints: int
    day7Points: int
    bonusCap: int
    currentBonusBalance: int
    isBonusCapped: bool
    todayCapped: bool = False
    days: list[CheckInDayNode]


class DailyCheckInActionResult(BaseModel):
    """执行每日签到后的结果响应（幂等，重复点击不双发积分）。"""

    alreadySignedToday: bool
    pointsGranted: int
    capped: bool
    bonusBalance: int
    purchasedBalance: int
    totalBalance: int
    status: DailyCheckInStatusView
