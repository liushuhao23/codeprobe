"""为 pointSettings 增加每日签到配置字段并创建 dailyCheckIns 每日签到记录表。"""

from alembic import op
from sqlalchemy import (
    Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, UniqueConstraint, Uuid,
    false, func, text, true,
)

revision = "createDailyCheckIns"
down_revision = "addPaymentEnabledSwitch"


def upgrade():
    """扩展 pointSettings 签到配置列，并创建每日签到幂等表 dailyCheckIns。"""
    op.add_column("pointSettings", Column("checkInEnabled", Boolean, nullable=False, server_default=true()))
    op.add_column("pointSettings", Column("checkInBasePoints", Integer, nullable=False, server_default=text("1")))
    op.add_column("pointSettings", Column("checkInDay7Points", Integer, nullable=False, server_default=text("4")))
    op.add_column("pointSettings", Column("checkInBonusCap", Integer, nullable=False, server_default=text("200")))
    op.create_check_constraint("ckPointSettingsCheckInBaseNonNegative", "pointSettings", '"checkInBasePoints" >= 0')
    op.create_check_constraint("ckPointSettingsCheckInDay7NonNegative", "pointSettings", '"checkInDay7Points" >= 0')
    op.create_check_constraint("ckPointSettingsCheckInBonusCapNonNegative", "pointSettings", '"checkInBonusCap" >= 0')

    op.create_table(
        "dailyCheckIns",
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
    op.create_index("ixDailyCheckInsUserDateDesc", "dailyCheckIns", ["userId", "checkInDate"])


def downgrade():
    """回滚每日签到表与配置列。"""
    op.drop_index("ixDailyCheckInsUserDateDesc", table_name="dailyCheckIns")
    op.drop_table("dailyCheckIns")
    op.drop_constraint("ckPointSettingsCheckInBonusCapNonNegative", "pointSettings", type_="check")
    op.drop_constraint("ckPointSettingsCheckInDay7NonNegative", "pointSettings", type_="check")
    op.drop_constraint("ckPointSettingsCheckInBaseNonNegative", "pointSettings", type_="check")
    op.drop_column("pointSettings", "checkInBonusCap")
    op.drop_column("pointSettings", "checkInDay7Points")
    op.drop_column("pointSettings", "checkInBasePoints")
    op.drop_column("pointSettings", "checkInEnabled")
