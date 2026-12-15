"""为 pointSettings 增加运营后台实时支付总开关 paymentEnabled。"""

from alembic import op
from sqlalchemy import Boolean, Column, true

revision = "addPaymentEnabledSwitch"
down_revision = "bindPaymentOrdersToUsers"


def upgrade():
    """在 pointSettings 新增 paymentEnabled 列，默认开启（仍受服务端凭据与环境变量约束）。"""
    op.add_column(
        "pointSettings",
        Column("paymentEnabled", Boolean, nullable=False, server_default=true()),
    )


def downgrade():
    """移除 paymentEnabled 列。"""
    op.drop_column("pointSettings", "paymentEnabled")
