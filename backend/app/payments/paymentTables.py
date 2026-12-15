"""支付宝网页收款订单、异步通知幂等事件与退款记录的数据库表定义。"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.storage.database import metadata

paymentOrders = Table(
    "paymentOrders",
    metadata,
    Column("orderId", Uuid, primary_key=True),
    Column("outTradeNo", String(64), nullable=False, unique=True),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="SET NULL"), nullable=True),
    Column("packageCode", String(32), nullable=True),
    Column("pointsToGrant", Integer, nullable=False, server_default=text("0")),
    Column("idempotencyKey", String(128), nullable=True),
    Column("appId", String(32), nullable=False),
    Column("subject", String(256), nullable=False),
    Column("totalAmount", Numeric(12, 2), nullable=False),
    Column("refundedAmount", Numeric(12, 2), nullable=False, server_default=text("0.00")),
    Column("status", String(32), nullable=False),
    Column("alipayTradeStatus", String(32), nullable=True),
    Column("tradeNo", String(64), nullable=True),
    Column("buyerLogonId", String(128), nullable=True),
    Column("returnUrl", String(512), nullable=True),
    Column("returnPath", String(256), nullable=True),
    Column("notifyUrl", String(512), nullable=True),
    Column("grantedLedgerId", Uuid, ForeignKey("pointLedger.ledgerId", ondelete="SET NULL"), nullable=True),
    Column("creditedAt", DateTime(timezone=True), nullable=True),
    Column("paidAt", DateTime(timezone=True), nullable=True),
    Column("closedAt", DateTime(timezone=True), nullable=True),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint('"totalAmount" >= 0.01', name="ckPaymentOrdersTotalAmountPositive"),
    CheckConstraint('"refundedAmount" >= 0', name="ckPaymentOrdersRefundedNonNegative"),
    CheckConstraint('"refundedAmount" <= "totalAmount"', name="ckPaymentOrdersRefundedWithinTotal"),
    CheckConstraint('"pointsToGrant" >= 0', name="ckPaymentOrdersPointsNonNegative"),
)
Index("ixPaymentOrdersCreatedAt", paymentOrders.c.createdAt)
Index("ixPaymentOrdersTradeNo", paymentOrders.c.tradeNo)
Index("ixPaymentOrdersUserCreatedAt", paymentOrders.c.userId, paymentOrders.c.createdAt)
Index(
    "uxPaymentOrdersUserIdempotency",
    paymentOrders.c.userId,
    paymentOrders.c.idempotencyKey,
    unique=True,
)

paymentNotifyEvents = Table(
    "paymentNotifyEvents",
    metadata,
    Column("eventId", Uuid, primary_key=True),
    Column("notifyId", String(128), nullable=False, unique=True),
    Column("outTradeNo", String(64), nullable=False),
    Column("tradeNo", String(64), nullable=True),
    Column("tradeStatus", String(32), nullable=True),
    Column("eventType", String(32), nullable=False),
    Column("payloadJson", JSONB, nullable=False),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
Index("ixPaymentNotifyEventsOutTradeNo", paymentNotifyEvents.c.outTradeNo)

paymentRefunds = Table(
    "paymentRefunds",
    metadata,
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
    Column("pointsDeducted", Integer, nullable=False, server_default=text("0")),
    Column("deductLedgerId", Uuid, ForeignKey("pointLedger.ledgerId", ondelete="SET NULL"), nullable=True),
    Column("revertLedgerId", Uuid, ForeignKey("pointLedger.ledgerId", ondelete="SET NULL"), nullable=True),
    Column("operatorAdminId", Uuid, ForeignKey("adminAccounts.adminId", ondelete="SET NULL"), nullable=True),
    Column("refundReason", String(256), nullable=True),
    Column("status", String(32), nullable=False),
    Column("fundChange", String(8), nullable=True),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint('"refundAmount" >= 0.01', name="ckPaymentRefundsAmountPositive"),
    CheckConstraint('"pointsDeducted" >= 0', name="ckPaymentRefundsPointsNonNegative"),
)
Index("ixPaymentRefundsOutTradeNo", paymentRefunds.c.outTradeNo)
