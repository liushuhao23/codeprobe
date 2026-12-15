"""创建积分账户、不可变流水、配置、优惠活动与报告权益表，并幂等迁移存量账户与旧版报告权益。"""

from alembic import op
from sqlalchemy import (
    Boolean, CheckConstraint, Column, DateTime, ForeignKey, Integer, String, Uuid, func, text, true,
)

revision = "createPointSystem"
down_revision = "createDiagnosisReports"


def upgrade():
    """建表、初始化默认积分配置，并为存量用户建账户、为上线前已完成/已有报告会话写入旧版免费权益。"""
    op.create_table(
        "userPointAccounts",
        Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), primary_key=True),
        Column("bonusBalance", Integer, nullable=False, server_default=text("0")),
        Column("purchasedBalance", Integer, nullable=False, server_default=text("0")),
        Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        CheckConstraint('"bonusBalance" >= 0', name="ckUserPointAccountsBonusNonNegative"),
        CheckConstraint('"purchasedBalance" >= 0', name="ckUserPointAccountsPurchasedNonNegative"),
    )

    op.create_table(
        "pointSettings",
        Column("settingId", Integer, primary_key=True, server_default=text("1")),
        Column("registerBonusPoints", Integer, nullable=False, server_default=text("100")),
        Column("reportBasePoints", Integer, nullable=False, server_default=text("10")),
        Column("pointsPerYuan", Integer, nullable=False, server_default=text("10")),
        Column("version", Integer, nullable=False, server_default=text("1")),
        Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updatedBy", Uuid, nullable=True),
        CheckConstraint('"settingId" = 1', name="ckPointSettingsSingleton"),
        CheckConstraint('"registerBonusPoints" >= 0', name="ckPointSettingsRegisterNonNegative"),
        CheckConstraint('"reportBasePoints" >= 0', name="ckPointSettingsReportBaseNonNegative"),
        CheckConstraint('"pointsPerYuan" = 10', name="ckPointSettingsFixedRatio"),
    )

    op.create_table(
        "pointCampaigns",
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
    op.create_index("ixPointCampaignsActiveWindow", "pointCampaigns", ["isEnabled", "startsAt", "endsAt"])

    op.create_table(
        "pointLedger",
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
    op.create_index("ixPointLedgerUserCreatedAt", "pointLedger", ["userId", "createdAt"])
    op.create_index("ixPointLedgerCampaignUser", "pointLedger", ["campaignId", "userId"])

    op.create_table(
        "reportUnlocks",
        Column("unlockId", Uuid, primary_key=True),
        Column("sessionId", Uuid, ForeignKey("interviewSessions.sessionId", ondelete="CASCADE"), nullable=False, unique=True),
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
    op.create_index("ixReportUnlocksUserUnlockedAt", "reportUnlocks", ["userId", "unlockedAt"])
    op.create_index("ixReportUnlocksCampaignUser", "reportUnlocks", ["campaignId", "userId"])

    # 幂等写入默认积分配置（注册赠 100、报告原价 10、固定 ¥1=10 积分）。
    op.execute(text(
        'INSERT INTO "pointSettings" ("settingId", "registerBonusPoints", "reportBasePoints", "pointsPerYuan", "version") '
        'VALUES (1, 100, 10, 10, 1) ON CONFLICT ("settingId") DO NOTHING'
    ))
    # 为存量账号幂等补建积分账户。
    op.execute(text(
        'INSERT INTO "userPointAccounts" ("userId", "bonusBalance", "purchasedBalance") '
        'SELECT "userId", 0, 0 FROM "users" ON CONFLICT ("userId") DO NOTHING'
    ))
    # 为上线前已有报告或已完成的旧会话写入明确的 legacyMigration 免费权益标记。
    op.execute(text(
        'INSERT INTO "reportUnlocks" ("unlockId", "sessionId", "userId", "entitlementSource", '
        '"basePoints", "discountPoints", "paidPoints", "bonusUsed", "purchasedUsed") '
        'SELECT gen_random_uuid(), s."sessionId", s."userId", \'legacyMigration\', 0, 0, 0, 0, 0 '
        'FROM "interviewSessions" s '
        'WHERE s."status" = \'completed\' '
        '   OR EXISTS (SELECT 1 FROM "diagnosisReports" r WHERE r."sessionId" = s."sessionId") '
        'ON CONFLICT ("sessionId") DO NOTHING'
    ))


def downgrade():
    """按外键依赖逆序清理积分与报告权益表。"""
    op.drop_index("ixReportUnlocksCampaignUser", table_name="reportUnlocks")
    op.drop_index("ixReportUnlocksUserUnlockedAt", table_name="reportUnlocks")
    op.drop_table("reportUnlocks")
    op.drop_index("ixPointLedgerCampaignUser", table_name="pointLedger")
    op.drop_index("ixPointLedgerUserCreatedAt", table_name="pointLedger")
    op.drop_table("pointLedger")
    op.drop_index("ixPointCampaignsActiveWindow", table_name="pointCampaigns")
    op.drop_table("pointCampaigns")
    op.drop_table("pointSettings")
    op.drop_table("userPointAccounts")
