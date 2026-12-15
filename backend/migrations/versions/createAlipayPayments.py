"""创建支付宝网页收款订单、异步通知幂等事件与退款记录表。"""

from alembic import op
from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

revision = "createAlipayPayments"
down_revision = "createAdminSystem"


def upgrade():
    """建表并建立订单、通知幂等与退款索引。"""
    op.create_table(
        "paymentOrders",
        Column("orderId", Uuid, primary_key=True),
        Column("outTradeNo", String(64), nullable=False, unique=True),
        Column("appId", String(32), nullable=False),
        Column("subject", String(256), nullable=False),
        Column("totalAmount", Numeric(12, 2), nullable=False),
        Column("refundedAmount", Numeric(12, 2), nullable=False, server_default=text("0.00")),
        Column("status", String(32), nullable=False),
        Column("alipayTradeStatus", String(32), nullable=True),
        Column("tradeNo", String(64), nullable=True),
        Column("buyerLogonId", String(128), nullable=True),
        Column("returnUrl", String(512), nullable=True),
        Column("notifyUrl", String(512), nullable=True),
        Column("paidAt", DateTime(timezone=True), nullable=True),
        Column("closedAt", DateTime(timezone=True), nullable=True),
        Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        CheckConstraint('"totalAmount" >= 0.01', name="ckPaymentOrdersTotalAmountPositive"),
        CheckConstraint('"refundedAmount" >= 0', name="ckPaymentOrdersRefundedNonNegative"),
        CheckConstraint('"refundedAmount" <= "totalAmount"', name="ckPaymentOrdersRefundedWithinTotal"),
    )
    op.create_index("ixPaymentOrdersCreatedAt", "paymentOrders", ["createdAt"])
    op.create_index("ixPaymentOrdersTradeNo", "paymentOrders", ["tradeNo"])

    op.create_table(
        "paymentNotifyEvents",
        Column("eventId", Uuid, primary_key=True),
        Column("notifyId", String(128), nullable=False, unique=True),
        Column("outTradeNo", String(64), nullable=False),
        Column("tradeNo", String(64), nullable=True),
        Column("tradeStatus", String(32), nullable=True),
        Column("eventType", String(32), nullable=False),
        Column("payloadJson", JSONB, nullable=False),
        Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    op.create_index("ixPaymentNotifyEventsOutTradeNo", "paymentNotifyEvents", ["outTradeNo"])

    op.create_table(
        "paymentRefunds",
        Column("refundId", Uuid, primary_key=True),
        Column("outRequestNo", String(64), nullable=False, unique=True),
        Column(
            "outTradeNo",
            String(64),
            ForeignKey("paymentOrders.outTradeNo", ondelete="CASCADE"),
            nullable=False,
        ),
        Column("tradeNo", String(64), nullable=True),
        Column("refundAmount", Numeric(12, 2), nullable=False),
        Column("refundReason", String(256), nullable=True),
        Column("status", String(32), nullable=False),
        Column("fundChange", String(8), nullable=True),
        Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        CheckConstraint('"refundAmount" >= 0.01', name="ckPaymentRefundsAmountPositive"),
    )
    op.create_index("ixPaymentRefundsOutTradeNo", "paymentRefunds", ["outTradeNo"])


def downgrade():
    """按外键依赖逆序删除支付宝支付相关表。"""
    op.drop_index("ixPaymentRefundsOutTradeNo", table_name="paymentRefunds")
    op.drop_table("paymentRefunds")
    op.drop_index("ixPaymentNotifyEventsOutTradeNo", table_name="paymentNotifyEvents")
    op.drop_table("paymentNotifyEvents")
    op.drop_index("ixPaymentOrdersTradeNo", table_name="paymentOrders")
    op.drop_index("ixPaymentOrdersCreatedAt", table_name="paymentOrders")
    op.drop_table("paymentOrders")
