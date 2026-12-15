"""在 pointSettings 中新增后台可配置的自定义充值最低积分下限（默认 10 积分 = 1 元）。"""

from alembic import op
import sqlalchemy as sa

revision = "addMinCustomRechargePoints"
down_revision = "createDailyCheckIns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pointSettings",
        sa.Column(
            "minCustomRechargePoints",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("10"),
        ),
    )
    op.create_check_constraint(
        "ckPointSettingsMinCustomRechargeRange",
        "pointSettings",
        '"minCustomRechargePoints" >= 1 AND "minCustomRechargePoints" <= 100000',
    )


def downgrade() -> None:
    op.drop_constraint(
        "ckPointSettingsMinCustomRechargeRange",
        "pointSettings",
        type_="check",
    )
    op.drop_column("pointSettings", "minCustomRechargePoints")
