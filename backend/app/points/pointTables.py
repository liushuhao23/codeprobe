"""积分账户、不可变流水、积分配置、优惠活动与报告解锁权益的数据库表定义。"""

from sqlalchemy import (
    Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Index, Integer, String, Table,
    UniqueConstraint, Uuid, func, text, true, false,
)

from app.storage.database import metadata

userPointAccounts = Table(
    "userPointAccounts",
    metadata,
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), primary_key=True),
    Column("bonusBalance", Integer, nullable=False, server_default=text("0")),
    Column("purchasedBalance", Integer, nullable=False, server_default=text("0")),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint('"bonusBalance" >= 0', name="ckUserPointAccountsBonusNonNegative"),
    CheckConstraint('"purchasedBalance" >= 0', name="ckUserPointAccountsPurchasedNonNegative"),
)

pointSettings = Table(
    "pointSettings",
    metadata,
    Column("settingId", Integer, primary_key=True, server_default=text("1")),
    Column("registerBonusPoints", Integer, nullable=False, server_default=text("100")),
    Column("reportBasePoints", Integer, nullable=False, server_default=text("10")),
    Column("pointsPerYuan", Integer, nullable=False, server_default=text("10")),
    Column("paymentEnabled", Boolean, nullable=False, server_default=true()),
    Column("minCustomRechargePoints", Integer, nullable=False, server_default=text("10")),
    Column("checkInEnabled", Boolean, nullable=False, server_default=true()),
    Column("checkInBasePoints", Integer, nullable=False, server_default=text("1")),
    Column("checkInDay7Points", Integer, nullable=False, server_default=text("4")),
    Column("checkInBonusCap", Integer, nullable=False, server_default=text("200")),
    Column("version", Integer, nullable=False, server_default=text("1")),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedBy", Uuid, nullable=True),
    CheckConstraint('"settingId" = 1', name="ckPointSettingsSingleton"),
    CheckConstraint('"registerBonusPoints" >= 0', name="ckPointSettingsRegisterNonNegative"),
    CheckConstraint('"reportBasePoints" >= 0', name="ckPointSettingsReportBaseNonNegative"),
    CheckConstraint('"pointsPerYuan" = 10', name="ckPointSettingsFixedRatio"),
    CheckConstraint(
        '"minCustomRechargePoints" >= 1 AND "minCustomRechargePoints" <= 100000',
        name="ckPointSettingsMinCustomRechargeRange",
    ),
    CheckConstraint('"checkInBasePoints" >= 0', name="ckPointSettingsCheckInBaseNonNegative"),
    CheckConstraint('"checkInDay7Points" >= 0', name="ckPointSettingsCheckInDay7NonNegative"),
    CheckConstraint('"checkInBonusCap" >= 0', name="ckPointSettingsCheckInBonusCapNonNegative"),
)

pointCampaigns = Table(
    "pointCampaigns",
    metadata,
    Column("campaignId", Uuid, primary_key=True),
    Column("name", String(80), nullable=False),
    Column("description", String(240), nullable=False, server_default=text("''")),
    Column("discountType", String(24), nullable=False),
    Column("discountValue", Integer, nullable=False),
    Column("startsAt", DateTime(timezone=True), nullable=False),
    Column("endsAt", DateTime(timezone=True), nullable=False),
    Column("isEnabled", Boolean, nullable=False, server_default=true()),
    Column("maxUsesPerUser", Integer, nullable=True),
    Column("maxTotalUses", Integer, nullable=True),
    Column("usedCount", Integer, nullable=False, server_default=text("0")),
    Column("version", Integer, nullable=False, server_default=text("1")),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint('"discountValue" >= 0', name="ckPointCampaignsDiscountNonNegative"),
    CheckConstraint('"usedCount" >= 0', name="ckPointCampaignsUsedNonNegative"),
    CheckConstraint('"maxUsesPerUser" IS NULL OR "maxUsesPerUser" > 0', name="ckPointCampaignsPerUserPositive"),
    CheckConstraint('"maxTotalUses" IS NULL OR "maxTotalUses" > 0', name="ckPointCampaignsTotalPositive"),
    CheckConstraint('"maxTotalUses" IS NULL OR "usedCount" <= "maxTotalUses"', name="ckPointCampaignsUsedWithinCap"),
)
Index("ixPointCampaignsActiveWindow", pointCampaigns.c.isEnabled, pointCampaigns.c.startsAt, pointCampaigns.c.endsAt)

pointLedger = Table(
    "pointLedger",
    metadata,
    Column("ledgerId", Uuid, primary_key=True),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("bonusDelta", Integer, nullable=False, server_default=text("0")),
    Column("purchasedDelta", Integer, nullable=False, server_default=text("0")),
    Column("bonusBalanceAfter", Integer, nullable=False),
    Column("purchasedBalanceAfter", Integer, nullable=False),
    Column("bizType", String(32), nullable=False),
    Column("refId", Uuid, nullable=True),
    Column("campaignId", Uuid, ForeignKey("pointCampaigns.campaignId", ondelete="SET NULL"), nullable=True),
    Column("businessKey", String(128), nullable=False, unique=True),
    Column("remark", String(240), nullable=False),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint('"bonusBalanceAfter" >= 0', name="ckPointLedgerBonusAfterNonNegative"),
    CheckConstraint('"purchasedBalanceAfter" >= 0', name="ckPointLedgerPurchasedAfterNonNegative"),
)
Index("ixPointLedgerUserCreatedAt", pointLedger.c.userId, pointLedger.c.createdAt)
Index("ixPointLedgerCampaignUser", pointLedger.c.campaignId, pointLedger.c.userId)

reportUnlocks = Table(
    "reportUnlocks",
    metadata,
    Column("unlockId", Uuid, primary_key=True),
    Column(
        "sessionId",
        Uuid,
        ForeignKey("interviewSessions.sessionId", ondelete="SET NULL", name="fkReportUnlocksSessionId"),
        nullable=True,
        unique=True,
    ),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("entitlementSource", String(24), nullable=False),
    Column("basePoints", Integer, nullable=False, server_default=text("0")),
    Column("discountPoints", Integer, nullable=False, server_default=text("0")),
    Column("paidPoints", Integer, nullable=False, server_default=text("0")),
    Column("bonusUsed", Integer, nullable=False, server_default=text("0")),
    Column("purchasedUsed", Integer, nullable=False, server_default=text("0")),
    Column("campaignId", Uuid, ForeignKey("pointCampaigns.campaignId", ondelete="SET NULL"), nullable=True),
    Column("campaignName", String(80), nullable=True),
    Column("campaignVersion", Integer, nullable=True),
    Column("chargeLedgerId", Uuid, ForeignKey("pointLedger.ledgerId", ondelete="SET NULL"), nullable=True),
    Column("refundLedgerId", Uuid, ForeignKey("pointLedger.ledgerId", ondelete="SET NULL"), nullable=True),
    Column("unlockedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("refundedAt", DateTime(timezone=True), nullable=True),
    CheckConstraint('"basePoints" >= 0 AND "discountPoints" >= 0 AND "paidPoints" >= 0', name="ckReportUnlocksPointsNonNegative"),
    CheckConstraint('"bonusUsed" >= 0 AND "purchasedUsed" >= 0', name="ckReportUnlocksUsedNonNegative"),
)
Index("ixReportUnlocksUserUnlockedAt", reportUnlocks.c.userId, reportUnlocks.c.unlockedAt)
Index("ixReportUnlocksCampaignUser", reportUnlocks.c.campaignId, reportUnlocks.c.userId)

dailyCheckIns = Table(
    "dailyCheckIns",
    metadata,
    Column("checkInId", Uuid, primary_key=True),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("checkInDate", Date, nullable=False),
    Column("streakDays", Integer, nullable=False),
    Column("cycleDay", Integer, nullable=False),
    Column("pointsGranted", Integer, nullable=False, server_default=text("0")),
    Column("capped", Boolean, nullable=False, server_default=false()),
    Column("ledgerId", Uuid, ForeignKey("pointLedger.ledgerId", ondelete="SET NULL"), nullable=True),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("userId", "checkInDate", name="uxDailyCheckInsUserDate"),
    CheckConstraint('"streakDays" >= 1', name="ckDailyCheckInsStreakPositive"),
    CheckConstraint('"cycleDay" >= 1 AND "cycleDay" <= 7', name="ckDailyCheckInsCycleDayRange"),
    CheckConstraint('"pointsGranted" >= 0', name="ckDailyCheckInsPointsNonNegative"),
)
Index("ixDailyCheckInsUserDateDesc", dailyCheckIns.c.userId, dailyCheckIns.c.checkInDate)
