"""为支付宝支付订单与退款表补充用户归属、幂等键、积分入账与退款扣回关联字段。"""

from alembic import op
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Uuid, text

revision = "bindPaymentOrdersToUsers"
down_revision = "createAlipayPayments"


def upgrade():
    """扩展 paymentOrders 与 paymentRefunds 字段、约束与索引。"""
    op.add_column(
        "paymentOrders",
        Column("userId", Uuid, ForeignKey("users.userId", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("paymentOrders", Column("packageCode", String(32), nullable=True))
    op.add_column(
        "paymentOrders",
        Column("pointsToGrant", Integer, nullable=False, server_default=text("0")),
    )
    op.add_column("paymentOrders", Column("idempotencyKey", String(128), nullable=True))
    op.add_column("paymentOrders", Column("returnPath", String(256), nullable=True))
    op.add_column(
        "paymentOrders",
        Column("grantedLedgerId", Uuid, ForeignKey("pointLedger.ledgerId", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("paymentOrders", Column("creditedAt", DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ckPaymentOrdersPointsNonNegative",
        "paymentOrders",
        '"pointsToGrant" >= 0',
    )
    op.create_index("ixPaymentOrdersUserCreatedAt", "paymentOrders", ["userId", "createdAt"])
    op.create_index(
        "uxPaymentOrdersUserIdempotency",
        "paymentOrders",
        ["userId", "idempotencyKey"],
        unique=True,
    )

    op.add_column(
        "paymentRefunds",
        Column("pointsDeducted", Integer, nullable=False, server_default=text("0")),
    )
    op.add_column(
        "paymentRefunds",
        Column("deductLedgerId", Uuid, ForeignKey("pointLedger.ledgerId", ondelete="SET NULL"), nullable=True),
    )
    op.add_column(
        "paymentRefunds",
        Column("revertLedgerId", Uuid, ForeignKey("pointLedger.ledgerId", ondelete="SET NULL"), nullable=True),
    )
    op.add_column(
        "paymentRefunds",
        Column("operatorAdminId", Uuid, ForeignKey("adminAccounts.adminId", ondelete="SET NULL"), nullable=True),
    )
    op.create_check_constraint(
        "ckPaymentRefundsPointsNonNegative",
        "paymentRefunds",
        '"pointsDeducted" >= 0',
    )


def downgrade():
    """回滚支付订单与退款扩展字段。"""
    op.drop_constraint("ckPaymentRefundsPointsNonNegative", "paymentRefunds", type_="check")
    op.drop_column("paymentRefunds", "operatorAdminId")
    op.drop_column("paymentRefunds", "revertLedgerId")
    op.drop_column("paymentRefunds", "deductLedgerId")
    op.drop_column("paymentRefunds", "pointsDeducted")

    op.drop_index("uxPaymentOrdersUserIdempotency", table_name="paymentOrders")
    op.drop_index("ixPaymentOrdersUserCreatedAt", table_name="paymentOrders")
    op.drop_constraint("ckPaymentOrdersPointsNonNegative", "paymentOrders", type_="check")
    op.drop_column("paymentOrders", "creditedAt")
    op.drop_column("paymentOrders", "grantedLedgerId")
    op.drop_column("paymentOrders", "returnPath")
    op.drop_column("paymentOrders", "idempotencyKey")
    op.drop_column("paymentOrders", "pointsToGrant")
    op.drop_column("paymentOrders", "packageCode")
    op.drop_column("paymentOrders", "userId")
