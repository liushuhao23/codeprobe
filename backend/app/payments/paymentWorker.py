"""后台补查待支付充值和在途退款，复用支付服务的账务校验。"""

from asyncio import CancelledError, Task, create_task, sleep
from datetime import datetime, timedelta, timezone
from logging import getLogger

from pydantic import ValidationError
from sqlalchemy import select, tuple_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.payments.alipayClient import AlipayWebPayClient
from app.payments.alipayConfig import AlipayConfigError, isAlipayEnabled
from app.payments.paymentService import (
    PaymentServiceError,
    createDefaultAlipayClient,
    markRefundTimeoutPending,
    queryWebPayOrder,
    queryWebPayRefund,
)
from app.payments.paymentTables import paymentOrders, paymentRefunds

paymentWorkerLogger = getLogger("uvicorn.error.paymentWorker")
activePaymentTasks: set[Task] = set()
rechargeRecoveryBatchSize = 20


async def recoverPendingRechargeOrders(
    engine: AsyncEngine,
    *,
    after: tuple[datetime, str] | None = None,
    cutoff: datetime | None = None,
    alipayClient: AlipayWebPayClient | None = None,
) -> tuple[datetime, str] | None:
    """按创建时间和订单号补查一批待支付订单，返回下一批的游标。"""
    if alipayClient is None and not isAlipayEnabled():
        return None

    client = alipayClient if alipayClient is not None else createDefaultAlipayClient()
    cutoff = cutoff if cutoff is not None else datetime.now(timezone.utc) - timedelta(seconds=30)
    statement = (
        select(paymentOrders.c.createdAt, paymentOrders.c.outTradeNo)
        .where(
            paymentOrders.c.status == "PENDING_PAYMENT",
            paymentOrders.c.appId == client.runtimeConfig.appId,
            paymentOrders.c.createdAt <= cutoff,
        )
        .order_by(paymentOrders.c.createdAt, paymentOrders.c.outTradeNo)
        .limit(rechargeRecoveryBatchSize)
    )
    if after is not None:
        statement = statement.where(tuple_(paymentOrders.c.createdAt, paymentOrders.c.outTradeNo) > after)
    async with engine.connect() as connection:
        rows = (await connection.execute(statement)).all()

    for row in rows:
        try:
            await queryWebPayOrder(engine, outTradeNo=row.outTradeNo, alipayClient=client, creditPendingOnly=True)
        except (PaymentServiceError, SQLAlchemyError, ValidationError) as error:
            paymentWorkerLogger.warning("充值补查失败 outTradeNo=%s reason=%s", row.outTradeNo, type(error).__name__)

    if len(rows) < rechargeRecoveryBatchSize:
        return None
    return rows[-1].createdAt, rows[-1].outTradeNo


def startRechargeRecoveryLoop(engine: AsyncEngine, *, intervalSeconds: float = 60.0) -> Task:
    """独立补查待支付充值，不阻塞启动或改变退款巡检。"""
    async def loop() -> None:
        after = None
        cutoff = None
        while True:
            await sleep(intervalSeconds)
            if after is None:
                cutoff = datetime.now(timezone.utc) - timedelta(seconds=30)
            try:
                after = await recoverPendingRechargeOrders(engine, after=after, cutoff=cutoff)
            except (AlipayConfigError, SQLAlchemyError) as error:
                paymentWorkerLogger.warning("充值补查本轮跳过 reason=%s", type(error).__name__)

    return create_task(loop())


async def recoverPendingRefunds(
    engine: AsyncEngine,
    *,
    minAgeSeconds: int = 30,
    maxAgeSeconds: int = 900,
    alipayClient: AlipayWebPayClient | None = None,
) -> int:
    """巡检所有滞留的 PROCESSING 退款单：用原退款单号补查，超期未决转 RECONCILE_REQUIRED 人工核对。"""
    if alipayClient is None and not isAlipayEnabled():
        return 0

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=minAgeSeconds)
    async with engine.connect() as connection:
        rows = (
            await connection.execute(
                select(paymentRefunds)
                .where(
                    paymentRefunds.c.status == "PROCESSING",
                    paymentRefunds.c.createdAt <= cutoff,
                )
                .order_by(paymentRefunds.c.createdAt.asc())
                .limit(20)
            )
        ).all()

    processed = 0
    for row in rows:
        processed += 1
        try:
            res = await queryWebPayRefund(
                engine,
                outTradeNo=row.outTradeNo,
                outRequestNo=row.outRequestNo,
                alipayClient=alipayClient,
            )
            if res.refundStatus in ("REFUND_SUCCESS", "FAILED"):
                continue
        except (PaymentServiceError, AlipayConfigError) as error:
            paymentWorkerLogger.warning(
                "在途退款补查异常 outTradeNo=%s outRequestNo=%s reason=%s",
                row.outTradeNo,
                row.outRequestNo,
                error,
            )

        ageSeconds = (now - row.createdAt).total_seconds()
        if ageSeconds >= maxAgeSeconds:
            await markRefundTimeoutPending(
                engine,
                outTradeNo=row.outTradeNo,
                outRequestNo=row.outRequestNo,
                reason=f"在途退款超过 {maxAgeSeconds} 秒仍未确认终态",
            )
    return processed


def startPaymentRecoveryLoop(
    engine: AsyncEngine,
    *,
    initialDelaySeconds: float = 3.0,
    intervalSeconds: float = 60.0,
) -> Task:
    """启动非阻塞周期性在途退款恢复巡检任务：异常只记日志不退出循环。"""

    async def loop() -> None:
        try:
            await sleep(initialDelaySeconds)
            while True:
                try:
                    await recoverPendingRefunds(engine)
                except CancelledError:
                    raise
                except Exception as error:
                    paymentWorkerLogger.warning("在途退款周期巡检发生异常，将在下轮重试 reason=%s", type(error).__name__)
                await sleep(intervalSeconds)
        except CancelledError:
            return

    task = create_task(loop())
    activePaymentTasks.add(task)
    task.add_done_callback(activePaymentTasks.discard)
    return task
