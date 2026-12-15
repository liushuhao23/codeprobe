"""支付宝 AI 网页应用收款与积分账本联动业务服务。

资金安全核心约束：
1. 下单按 (userId, idempotencyKey) 强幂等，金额与应得积分由服务端档位锁定。
2. 所有用户侧查询/同步/关单强制校验 userId 归属，退款与全站查单收口至运营后台并记录审计。
3. 支付成功确认（异步通知与主动查单）统一按 paymentOrders -> userPointAccounts 固定锁序，
   以 pointLedger.businessKey="recharge:{orderId}" 唯一键保证严格只发放 1 次购买积分。
4. 退款前校验无并发在途退款、剩余可退金额与用户剩余购买积分，先事务预扣购买积分再调支付宝；
   支付宝明确业务失败时同事务幂等冲正退回预扣积分，防止退款在途套利或重复扣分。
"""

from asyncio import Semaphore, TimeoutError as AsyncTimeoutError, to_thread, wait_for
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from logging import getLogger
from os import environ
from typing import Any, Callable
from uuid import UUID, uuid4

from sqlalchemy import desc, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pgInsert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.admin.adminAuth import PublicAdmin
from app.admin.adminService import writeAdminAuditInTx
from app.auth.authTables import users
from app.payments.alipayClient import (
    AlipayGatewayError,
    AlipayWebPayClient,
    mapTradeStatus,
    verifyAlipaySignature,
)
from app.payments.alipayConfig import (
    AlipayRuntimeConfig,
    findRuntimeConfigByAppId,
    isAlipayEnabled,
    loadAlipayRuntimeConfig,
)
from app.payments.paymentModels import (
    AdminPaymentOrderItem,
    AdminPaymentOrderListResponse,
    AdminPaymentSwitchView,
    AdminReconcileRefundResponse,
    CloseWebPayOrderResponse,
    CreateWebPayOrderResponse,
    PaymentOrderView,
    PaymentRefundRecordView,
    QueryWebPayOrderResponse,
    QueryWebPayRefundResponse,
    RechargePackageView,
    RechargePackagesResponse,
    RefundWebPayOrderResponse,
    customPackageCode,
    maxCustomPoints,
    minCustomPoints,
    normalizeYuanAmount,
    rechargePackageMap,
    rechargePackages,
)
from app.payments.paymentTables import paymentNotifyEvents, paymentOrders, paymentRefunds
from app.points.pointService import ensureUserPointAccountInTx, fixedPointsPerYuan
from app.points.pointTables import pointLedger, pointSettings, userPointAccounts

paymentLogger = getLogger("uvicorn.error.alipayPayments")
uncertainRefundSubCodes = {"ACQ.SYSTEM_ERROR", "AOP.SYSTEM_ERROR", ""}
alipayGatewaySlots = Semaphore(16)
notifyLogAllowKeys = ("notify_id", "out_trade_no", "trade_no", "trade_status", "total_amount", "app_id")


def getGatewayCallTimeoutSeconds() -> float:
    """读取支付宝网关调用总超时秒数（默认 18 秒，需略大于 SDK 底层 socket 超时）。"""
    try:
        return max(0.05, float(environ.get("ALIPAY_ASYNC_TIMEOUT_SECONDS", "18").strip() or "18"))
    except ValueError:
        return 18.0


async def runAlipayGatewayCall(
    fn: Callable[..., Any],
    *args: Any,
    timeoutSeconds: float | None = None,
    **kwargs: Any,
) -> Any:
    """将同步支付宝 SDK 网络调用移出主事件循环，施加并发槽位上限与总超时保护。"""
    limit = timeoutSeconds if timeoutSeconds is not None else getGatewayCallTimeoutSeconds()
    try:
        async def invokeWithSlot() -> Any:
            async with alipayGatewaySlots:
                return await to_thread(fn, *args, **kwargs)

        return await wait_for(invokeWithSlot(), timeout=limit)
    except AsyncTimeoutError as error:
        raise PaymentServiceError(504, "ALIPAY_GATEWAY_TIMEOUT", "支付宝网关响应超时，请稍后查询确认最终状态。") from error
    except AlipayGatewayError as error:
        raise PaymentServiceError(502, "ALIPAY_GATEWAY_ERROR", str(error)) from error


class PaymentServiceError(RuntimeError):
    """支付业务异常，携带明确 HTTP 状态码与错误码。"""

    def __init__(self, statusCode: int, code: str, message: str) -> None:
        super().__init__(message)
        self.statusCode = statusCode
        self.code = code
        self.message = message


def utcNow() -> datetime:
    """返回 UTC 当前时间。"""
    return datetime.now(timezone.utc)


def generateOutTradeNo() -> str:
    """生成商户侧唯一订单号。"""
    timestamp = utcNow().strftime("%Y%m%d%H%M%S")
    return f"CP{timestamp}{uuid4().hex[:10].upper()}"


def generateOutRequestNo() -> str:
    """生成唯一退款请求号。"""
    timestamp = utcNow().strftime("%Y%m%d%H%M%S")
    return f"RF{timestamp}{uuid4().hex[:10].upper()}"


def formatDecimalAmount(value: Any) -> str:
    """格式化数据库 Decimal 金额为两位小数字符串。"""
    return f"{Decimal(str(value)):.2f}"


def amountEquals(expected: Any, actual: Any) -> bool:
    """使用定点两位小数语义比较金额是否一致。"""
    try:
        return normalizeYuanAmount(expected) == normalizeYuanAmount(actual)
    except ValueError:
        return False


def calculateRefundPoints(refundAmount: Decimal) -> int:
    """按固定充值比例 1 元 = 10 积分计算退款应扣回积分，要求必须可精确换算为整数积分。"""
    rawPoints = refundAmount * Decimal(fixedPointsPerYuan)
    if rawPoints != rawPoints.to_integral_value():
        raise PaymentServiceError(
            422,
            "INVALID_REFUND_AMOUNT",
            "退款金额必须为 0.10 元的整数倍，以便与购买积分精确对应。",
        )
    return int(rawPoints)


def toOrderView(row: Any) -> PaymentOrderView:
    """将数据库订单行映射为公开订单视图。"""
    return PaymentOrderView(
        orderId=str(row.orderId),
        outTradeNo=row.outTradeNo,
        userId=str(row.userId) if row.userId is not None else None,
        packageCode=row.packageCode,
        pointsToGrant=int(row.pointsToGrant or 0),
        subject=row.subject,
        totalAmount=formatDecimalAmount(row.totalAmount),
        refundedAmount=formatDecimalAmount(row.refundedAmount),
        status=row.status,
        alipayTradeStatus=row.alipayTradeStatus,
        tradeNo=row.tradeNo,
        returnUrl=row.returnUrl,
        returnPath=row.returnPath,
        grantedLedgerId=str(row.grantedLedgerId) if row.grantedLedgerId is not None else None,
        creditedAt=row.creditedAt,
        paidAt=row.paidAt,
        closedAt=row.closedAt,
        createdAt=row.createdAt,
    )


def toRefundRecordView(row: Any) -> PaymentRefundRecordView:
    """将数据库退款记录映射为运营后台视图。"""
    return PaymentRefundRecordView(
        refundId=str(row.refundId),
        outRequestNo=row.outRequestNo,
        refundAmount=formatDecimalAmount(row.refundAmount),
        pointsDeducted=int(row.pointsDeducted or 0),
        refundReason=row.refundReason,
        status=row.status,
        fundChange=row.fundChange,
        deductLedgerId=str(row.deductLedgerId) if row.deductLedgerId is not None else None,
        revertLedgerId=str(row.revertLedgerId) if row.revertLedgerId is not None else None,
        createdAt=row.createdAt,
        updatedAt=row.updatedAt,
    )


def sanitizeNotifyParams(params: dict[str, str]) -> dict[str, str]:
    """脱敏异步通知参数（用于入库审计），绝不记录签名原文。"""
    safe = dict(params)
    safe.pop("sign", None)
    return safe


def notifyLogSummary(params: dict[str, str]) -> dict[str, str]:
    """仅提取排查所需的白名单字段写入日志，最小化日志敏感面。"""
    return {key: params[key] for key in notifyLogAllowKeys if key in params}


def expectedSellerMatches(config: AlipayRuntimeConfig, sellerId: str | None, sellerEmail: str | None) -> bool:
    """校验通知中的卖家身份与运行时支付配置一致。"""
    return bool(config.sellerId and sellerId == config.sellerId) or bool(
        config.sellerEmail and sellerEmail == config.sellerEmail
    )


def isPaidTradeNotification(params: dict[str, str]) -> bool:
    """仅当交易成功且排除退款、分账等非付款事件时认定为付款成功。"""
    tradeStatus = params.get("trade_status")
    paidStatus = tradeStatus in ("TRADE_SUCCESS", "TRADE_FINISHED")
    return paidStatus and not params.get("out_biz_no") and not params.get("gmt_refund") and not params.get("refund_fee")


def classifyNotifyEventType(params: dict[str, str]) -> str:
    """对异步通知事件分类，便于持久化审计与排查。"""
    if params.get("out_biz_no") or params.get("gmt_refund") or params.get("refund_fee"):
        return "REFUND"
    if isPaidTradeNotification(params):
        return "PAID"
    if params.get("trade_status") == "TRADE_CLOSED":
        return "CLOSED"
    return "NON_PAID"


def createDefaultAlipayClient() -> AlipayWebPayClient:
    """按当前运行配置构造支付宝客户端。"""
    return AlipayWebPayClient(loadAlipayRuntimeConfig())


def resolveAlipayEnvState(*, alipayClient: AlipayWebPayClient | None = None) -> tuple[bool, str]:
    """检测服务端支付宝环境变量与凭据是否就绪，并返回当前运行环境名称。"""
    if alipayClient is not None:
        return True, alipayClient.runtimeConfig.env
    if not isAlipayEnabled():
        envMode = (environ.get("ALIPAY_ENV", "sandbox") or "sandbox").strip().lower()
        return False, envMode
    try:
        config = loadAlipayRuntimeConfig()
        return True, config.env
    except Exception:
        envMode = (environ.get("ALIPAY_ENV", "sandbox") or "sandbox").strip().lower()
        return False, envMode


async def readPaymentRuntimeSettings(engine: AsyncEngine) -> tuple[bool, int, datetime | None]:
    """读取数据库中的在线支付总开关与自定义充值最低积分；未初始化时返回默认值。"""
    async with engine.connect() as connection:
        row = (
            await connection.execute(
                select(
                    pointSettings.c.paymentEnabled,
                    pointSettings.c.minCustomRechargePoints,
                    pointSettings.c.updatedAt,
                )
                .where(pointSettings.c.settingId == 1)
            )
        ).first()
    if row is None:
        return True, minCustomPoints, None
    configuredMin = max(1, min(maxCustomPoints, int(row.minCustomRechargePoints)))
    return bool(row.paymentEnabled), configuredMin, row.updatedAt


async def readPaymentSwitchState(engine: AsyncEngine) -> tuple[bool, datetime | None]:
    """读取数据库中的在线支付总开关状态；未初始化时默认开启。"""
    switchEnabled, _, updatedAt = await readPaymentRuntimeSettings(engine)
    return switchEnabled, updatedAt


async def getRechargePackagesConfig(
    engine: AsyncEngine,
    *,
    alipayClient: AlipayWebPayClient | None = None,
) -> RechargePackagesResponse:
    """返回在线充值实际开放状态（服务端配置与后台开关同时开启）、当前环境、最低自定义积分与档位列表。"""
    envConfigured, env = resolveAlipayEnvState(alipayClient=alipayClient)
    switchEnabled, configuredMinPoints, _ = await readPaymentRuntimeSettings(engine)
    return RechargePackagesResponse(
        enabled=envConfigured and switchEnabled,
        env=env,
        pointsPerYuan=fixedPointsPerYuan,
        minCustomPoints=configuredMinPoints,
        packages=[
            RechargePackageView(
                packageCode=item.packageCode,
                label=item.label,
                amountYuan=item.amountYuan,
                points=item.points,
                recommended=item.recommended,
            )
            for item in rechargePackages
        ],
    )


async def getAdminPaymentSwitch(
    engine: AsyncEngine,
    *,
    alipayClient: AlipayWebPayClient | None = None,
) -> AdminPaymentSwitchView:
    """运营后台查询当前在线支付开关、自定义最低充值积分与环境配置就绪状态。"""
    envConfigured, env = resolveAlipayEnvState(alipayClient=alipayClient)
    switchEnabled, configuredMinPoints, updatedAt = await readPaymentRuntimeSettings(engine)
    return AdminPaymentSwitchView(
        switchEnabled=switchEnabled,
        envConfigured=envConfigured,
        effectiveEnabled=envConfigured and switchEnabled,
        env=env,
        minCustomPoints=configuredMinPoints,
        updatedAt=updatedAt,
    )


async def updateAdminPaymentSwitch(
    engine: AsyncEngine,
    *,
    enabled: bool | None = None,
    minCustomRechargePoints: int | None = None,
    reason: str,
    admin: PublicAdmin,
    requestId: str,
    alipayClient: AlipayWebPayClient | None = None,
) -> AdminPaymentSwitchView:
    """运营后台实时更新在线支付开关或自定义充值最低积分，同事务写入审计日志。"""
    if enabled is None and minCustomRechargePoints is None:
        raise PaymentServiceError(422, "INVALID_PAYMENT_SETTINGS", "请至少提供一项需要更新的支付配置。")
    if minCustomRechargePoints is not None and (
        minCustomRechargePoints < 1 or minCustomRechargePoints > maxCustomPoints
    ):
        raise PaymentServiceError(
            422,
            "INVALID_MIN_CUSTOM_POINTS",
            f"自定义充值最低积分必须在 1 至 {maxCustomPoints} 之间。",
        )

    now = utcNow()
    async with engine.begin() as connection:
        await connection.execute(
            pgInsert(pointSettings)
            .values(
                settingId=1,
                paymentEnabled=True if enabled is None else enabled,
                minCustomRechargePoints=minCustomPoints if minCustomRechargePoints is None else minCustomRechargePoints,
                updatedAt=now,
                updatedBy=admin.adminId,
            )
            .on_conflict_do_nothing(index_elements=[pointSettings.c.settingId])
        )
        row = (
            await connection.execute(
                select(pointSettings).where(pointSettings.c.settingId == 1).with_for_update()
            )
        ).one()
        beforeEnabled = bool(row.paymentEnabled)
        beforeMinPoints = int(row.minCustomRechargePoints)
        nextEnabled = beforeEnabled if enabled is None else enabled
        nextMinPoints = beforeMinPoints if minCustomRechargePoints is None else int(minCustomRechargePoints)

        await connection.execute(
            update(pointSettings)
            .where(pointSettings.c.settingId == 1)
            .values(
                paymentEnabled=nextEnabled,
                minCustomRechargePoints=nextMinPoints,
                updatedAt=now,
                updatedBy=admin.adminId,
            )
        )
        await writeAdminAuditInTx(
            connection,
            admin=admin,
            action="paymentSwitchUpdate",
            targetType="pointSettings",
            targetId="1",
            reason=reason,
            beforeValue={
                "paymentEnabled": beforeEnabled,
                "minCustomRechargePoints": beforeMinPoints,
            },
            afterValue={
                "paymentEnabled": nextEnabled,
                "minCustomRechargePoints": nextMinPoints,
            },
            requestId=requestId,
        )

    envConfigured, env = resolveAlipayEnvState(alipayClient=alipayClient)
    return AdminPaymentSwitchView(
        switchEnabled=nextEnabled,
        envConfigured=envConfigured,
        effectiveEnabled=envConfigured and nextEnabled,
        env=env,
        minCustomPoints=nextMinPoints,
        updatedAt=now,
    )


async def creditRechargePointsInTx(
    connection,
    *,
    orderRow: Any,
    now: datetime,
) -> tuple[UUID | None, bool]:
    """在已锁订单行的事务内幂等发放购买积分并写入不可变 recharge 流水。

    固定锁序：调用前已锁 paymentOrders，本方法内再锁 userPointAccounts，彻底避免死锁。
    通过 pointLedger.businessKey="recharge:{orderId}" 唯一约束保证并发 notify/query 绝对只加 1 次分。
    """
    if orderRow.userId is None or int(orderRow.pointsToGrant or 0) <= 0:
        return orderRow.grantedLedgerId, False
    if orderRow.grantedLedgerId is not None:
        return orderRow.grantedLedgerId, False

    pointsToGrant = int(orderRow.pointsToGrant)
    account = await ensureUserPointAccountInTx(connection, userId=orderRow.userId, forUpdate=True)
    currentBonus = int(account["bonusBalance"])
    currentPurchased = int(account["purchasedBalance"])
    nextPurchased = currentPurchased + pointsToGrant
    businessKey = f"recharge:{orderRow.orderId}"

    insertedLedgerId = await connection.scalar(
        pgInsert(pointLedger)
        .values(
            ledgerId=uuid4(),
            userId=orderRow.userId,
            bonusDelta=0,
            purchasedDelta=pointsToGrant,
            bonusBalanceAfter=currentBonus,
            purchasedBalanceAfter=nextPurchased,
            bizType="recharge",
            refId=orderRow.orderId,
            campaignId=None,
            businessKey=businessKey,
            remark=f"支付宝充值入账（订单 {orderRow.outTradeNo}）",
            createdAt=now,
        )
        .on_conflict_do_nothing(index_elements=[pointLedger.c.businessKey])
        .returning(pointLedger.c.ledgerId)
    )
    if insertedLedgerId is not None:
        await connection.execute(
            update(userPointAccounts)
            .where(userPointAccounts.c.userId == orderRow.userId)
            .values(purchasedBalance=nextPurchased, updatedAt=now)
        )
        await connection.execute(
            update(paymentOrders)
            .where(paymentOrders.c.orderId == orderRow.orderId)
            .values(grantedLedgerId=insertedLedgerId, creditedAt=orderRow.creditedAt or now, updatedAt=now)
        )
        return insertedLedgerId, True

    existingLedgerId = await connection.scalar(
        select(pointLedger.c.ledgerId).where(pointLedger.c.businessKey == businessKey)
    )
    if existingLedgerId is not None:
        await connection.execute(
            update(paymentOrders)
            .where(paymentOrders.c.orderId == orderRow.orderId)
            .values(grantedLedgerId=existingLedgerId, creditedAt=orderRow.creditedAt or now, updatedAt=now)
        )
    return existingLedgerId, False


async def deductRefundPointsInTx(
    connection,
    *,
    orderRow: Any,
    refundId: UUID,
    outRequestNo: str,
    pointsToDeduct: int,
    reason: str,
    now: datetime,
) -> UUID | None:
    """在发起支付宝退款前同事务校验并预扣用户购买积分，防止退款在途期间消费套利。"""
    if orderRow.userId is None or pointsToDeduct <= 0:
        return None

    account = await ensureUserPointAccountInTx(connection, userId=orderRow.userId, forUpdate=True)
    currentBonus = int(account["bonusBalance"])
    currentPurchased = int(account["purchasedBalance"])
    if currentPurchased < pointsToDeduct:
        raise PaymentServiceError(
            409,
            "REFUND_POINTS_INSUFFICIENT",
            f"用户当前剩余购买积分为 {currentPurchased}，不足本次退款需扣回的 {pointsToDeduct} 积分，已拦截退款。",
        )

    nextPurchased = currentPurchased - pointsToDeduct
    businessKey = f"rechargeRefund:{refundId}"
    insertedLedgerId = await connection.scalar(
        pgInsert(pointLedger)
        .values(
            ledgerId=uuid4(),
            userId=orderRow.userId,
            bonusDelta=0,
            purchasedDelta=-pointsToDeduct,
            bonusBalanceAfter=currentBonus,
            purchasedBalanceAfter=nextPurchased,
            bizType="rechargeRefund",
            refId=refundId,
            campaignId=None,
            businessKey=businessKey,
            remark=f"充值退款扣回（订单 {orderRow.outTradeNo}，单号 {outRequestNo}：{reason[:60]}）",
            createdAt=now,
        )
        .on_conflict_do_nothing(index_elements=[pointLedger.c.businessKey])
        .returning(pointLedger.c.ledgerId)
    )
    if insertedLedgerId is not None:
        await connection.execute(
            update(userPointAccounts)
            .where(userPointAccounts.c.userId == orderRow.userId)
            .values(purchasedBalance=nextPurchased, updatedAt=now)
        )
        return insertedLedgerId

    return await connection.scalar(
        select(pointLedger.c.ledgerId).where(pointLedger.c.businessKey == businessKey)
    )


async def revertRefundPointsInTx(
    connection,
    *,
    orderRow: Any,
    refundRow: Any,
    reason: str,
    now: datetime,
) -> UUID | None:
    """支付宝明确拒绝退款时，同事务幂等冲正退回预扣的购买积分。"""
    pointsDeducted = int(refundRow.pointsDeducted or 0)
    if orderRow.userId is None or pointsDeducted <= 0 or refundRow.deductLedgerId is None:
        return None
    if refundRow.revertLedgerId is not None:
        return refundRow.revertLedgerId

    account = await ensureUserPointAccountInTx(connection, userId=orderRow.userId, forUpdate=True)
    currentBonus = int(account["bonusBalance"])
    currentPurchased = int(account["purchasedBalance"])
    nextPurchased = currentPurchased + pointsDeducted
    businessKey = f"rechargeRefundRevert:{refundRow.refundId}"

    insertedLedgerId = await connection.scalar(
        pgInsert(pointLedger)
        .values(
            ledgerId=uuid4(),
            userId=orderRow.userId,
            bonusDelta=0,
            purchasedDelta=pointsDeducted,
            bonusBalanceAfter=currentBonus,
            purchasedBalanceAfter=nextPurchased,
            bizType="rechargeRefundRevert",
            refId=refundRow.refundId,
            campaignId=None,
            businessKey=businessKey,
            remark=f"充值退款失败退回积分（订单 {orderRow.outTradeNo}：{reason[:60]}）",
            createdAt=now,
        )
        .on_conflict_do_nothing(index_elements=[pointLedger.c.businessKey])
        .returning(pointLedger.c.ledgerId)
    )
    if insertedLedgerId is not None:
        await connection.execute(
            update(userPointAccounts)
            .where(userPointAccounts.c.userId == orderRow.userId)
            .values(purchasedBalance=nextPurchased, updatedAt=now)
        )
        return insertedLedgerId

    return await connection.scalar(
        select(pointLedger.c.ledgerId).where(pointLedger.c.businessKey == businessKey)
    )


async def createRechargeOrder(
    engine: AsyncEngine,
    *,
    userId: UUID,
    packageCode: str,
    idempotencyKey: str,
    customPoints: int | None = None,
    returnPath: str | None = None,
    alipayClient: AlipayWebPayClient | None = None,
) -> CreateWebPayOrderResponse:
    """创建或幂等复用当前用户的充值订单，固定档位与自定义整元金额均由服务端严格锁定。"""
    if alipayClient is None and not isAlipayEnabled():
        raise PaymentServiceError(503, "ALIPAY_DISABLED", "在线充值暂未开放，请稍后再试。")
    switchEnabled, configuredMinPoints, _ = await readPaymentRuntimeSettings(engine)
    if not switchEnabled:
        raise PaymentServiceError(503, "ALIPAY_DISABLED", "在线充值功能已暂停开放，请稍后再试。")

    if packageCode == customPackageCode:
        if (
            customPoints is None
            or customPoints < configuredMinPoints
            or customPoints > maxCustomPoints
        ):
            raise PaymentServiceError(
                422,
                "INVALID_CUSTOM_POINTS",
                f"自定义充值积分必须为 {configuredMinPoints} 至 {maxCustomPoints} 之间的整数。",
            )
        resolvedPoints = int(customPoints)
        normalizedAmount = f"{(Decimal(resolvedPoints) / Decimal(fixedPointsPerYuan)):.2f}"
        resolvedSubject = f"CodeProbe {resolvedPoints} 积分充值"
    else:
        package = rechargePackageMap.get(packageCode)
        if package is None:
            raise PaymentServiceError(422, "INVALID_RECHARGE_PACKAGE", "不支持的充值档位。")
        resolvedPoints = package.points
        normalizedAmount = normalizeYuanAmount(package.amountYuan)
        resolvedSubject = package.subject

    client = alipayClient if alipayClient is not None else createDefaultAlipayClient()
    config = client.runtimeConfig

    async def handleExistingOrder(existingRow: Any) -> CreateWebPayOrderResponse:
        if existingRow.packageCode != packageCode or int(existingRow.pointsToGrant or 0) != resolvedPoints:
            raise PaymentServiceError(
                409,
                "IDEMPOTENCY_KEY_CONFLICT",
                "同一支付请求键已被其他充值档位或积分数量占用，请重新发起充值。",
            )
        if existingRow.status in ("PAID", "PARTIAL_REFUNDED", "REFUNDED"):
            raise PaymentServiceError(409, "ORDER_ALREADY_PAID", "该充值订单已完成支付，请勿重复付款。")
        if existingRow.status == "CLOSED":
            raise PaymentServiceError(409, "ORDER_CLOSED", "该待支付订单已关闭，请重新发起充值。")

        paymentHtml = client.createPagePayForm(
            outTradeNo=existingRow.outTradeNo,
            totalAmount=formatDecimalAmount(existingRow.totalAmount),
            subject=existingRow.subject,
            returnUrl=existingRow.returnUrl or config.returnUrl,
            notifyUrl=existingRow.notifyUrl,
        )
        return CreateWebPayOrderResponse(order=toOrderView(existingRow), paymentHtml=paymentHtml)

    try:
        async with engine.begin() as connection:
            existing = (
                await connection.execute(
                    select(paymentOrders)
                    .where(
                        paymentOrders.c.userId == userId,
                        paymentOrders.c.idempotencyKey == idempotencyKey,
                    )
                    .with_for_update()
                )
            ).first()
            if existing is not None:
                return await handleExistingOrder(existing)

            orderId = uuid4()
            orderNo = generateOutTradeNo()
            now = utcNow()
            await connection.execute(
                insert(paymentOrders).values(
                    orderId=orderId,
                    outTradeNo=orderNo,
                    userId=userId,
                    packageCode=packageCode,
                    pointsToGrant=resolvedPoints,
                    idempotencyKey=idempotencyKey,
                    appId=config.appId,
                    subject=resolvedSubject,
                    totalAmount=Decimal(normalizedAmount),
                    refundedAmount=Decimal("0.00"),
                    status="PENDING_PAYMENT",
                    returnUrl=config.returnUrl,
                    returnPath=returnPath,
                    notifyUrl=config.notifyUrl,
                    createdAt=now,
                    updatedAt=now,
                )
            )
            row = (
                await connection.execute(select(paymentOrders).where(paymentOrders.c.orderId == orderId))
            ).one()
    except IntegrityError:
        async with engine.connect() as connection:
            existing = (
                await connection.execute(
                    select(paymentOrders).where(
                        paymentOrders.c.userId == userId,
                        paymentOrders.c.idempotencyKey == idempotencyKey,
                    )
                )
            ).first()
        if existing is not None:
            return await handleExistingOrder(existing)
        raise

    paymentHtml = client.createPagePayForm(
        outTradeNo=row.outTradeNo,
        totalAmount=normalizedAmount,
        subject=row.subject,
        returnUrl=row.returnUrl or config.returnUrl,
        notifyUrl=row.notifyUrl,
    )
    return CreateWebPayOrderResponse(order=toOrderView(row), paymentHtml=paymentHtml)


async def listUserOrders(
    engine: AsyncEngine,
    *,
    userId: UUID,
    limit: int = 20,
) -> list[PaymentOrderView]:
    """按创建时间倒序查询当前登录用户的最近充值订单。"""
    safeLimit = max(1, min(limit, 50))
    async with engine.connect() as connection:
        rows = (
            await connection.execute(
                select(paymentOrders)
                .where(paymentOrders.c.userId == userId)
                .order_by(desc(paymentOrders.c.createdAt))
                .limit(safeLimit)
            )
        ).all()
    return [toOrderView(row) for row in rows]


async def getLocalOrder(
    engine: AsyncEngine,
    *,
    outTradeNo: str,
    userId: UUID | None = None,
) -> PaymentOrderView:
    """读取商户本地订单状态；用户侧调用强制校验归属。"""
    statement = select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo)
    if userId is not None:
        statement = statement.where(paymentOrders.c.userId == userId)
    async with engine.connect() as connection:
        row = (await connection.execute(statement)).first()
    if row is None:
        raise PaymentServiceError(404, "ORDER_NOT_FOUND", "支付订单不存在。")
    return toOrderView(row)


async def queryWebPayOrder(
    engine: AsyncEngine,
    *,
    outTradeNo: str,
    userId: UUID | None = None,
    alipayClient: AlipayWebPayClient | None = None,
    creditPendingOnly: bool = False,
) -> QueryWebPayOrderResponse:
    """主动查单并幂等入账；后台补账模式只确认仍待支付且已付款的订单。"""
    client = alipayClient if alipayClient is not None else createDefaultAlipayClient()

    statement = select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo)
    if userId is not None:
        statement = statement.where(paymentOrders.c.userId == userId)
    async with engine.connect() as connection:
        orderRow = (await connection.execute(statement)).first()
    if orderRow is None:
        raise PaymentServiceError(404, "ORDER_NOT_FOUND", "支付订单不存在。")

    result = await runAlipayGatewayCall(
        client.queryTrade,
        outTradeNo=orderRow.outTradeNo,
        tradeNo=orderRow.tradeNo,
    )

    code = result.get("code")
    if code != "10000":
        subCode = result.get("sub_code")
        subMsg = result.get("sub_msg")
        # 买家尚未进入收银台创建交易时，ACQ.TRADE_NOT_EXIST 属于待支付正常态，不得返回 500。
        businessState = "PENDING_PAYMENT" if subCode == "ACQ.TRADE_NOT_EXIST" else "UNKNOWN"
        return QueryWebPayOrderResponse(
            order=toOrderView(orderRow),
            businessState=businessState,
            alipayTradeStatus=orderRow.alipayTradeStatus,
            tradeNo=orderRow.tradeNo,
            totalAmount=formatDecimalAmount(orderRow.totalAmount),
            pointsCredited=orderRow.grantedLedgerId is not None,
            subCode=subCode,
            subMsg=subMsg,
        )

    alipayTradeStatus = result.get("trade_status")
    businessState = mapTradeStatus(alipayTradeStatus) if isinstance(alipayTradeStatus, str) else "UNKNOWN"
    returnedTradeNo = result.get("trade_no") or orderRow.tradeNo
    returnedTotalAmount = result.get("total_amount")
    returnedOutTradeNo = result.get("out_trade_no")

    async with engine.begin() as connection:
        lockedRow = (
            await connection.execute(
                select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo).with_for_update()
            )
        ).one()
        now = utcNow()

        if businessState == "PAID" and (not creditPendingOnly or lockedRow.status == "PENDING_PAYMENT"):
            if returnedOutTradeNo != lockedRow.outTradeNo or not amountEquals(lockedRow.totalAmount, returnedTotalAmount):
                raise PaymentServiceError(409, "ORDER_AMOUNT_MISMATCH", "支付宝查询结果的订单号或金额与本地订单不一致。")
            nextStatus = lockedRow.status if lockedRow.status in ("REFUNDED", "PARTIAL_REFUNDED") else "PAID"
            await connection.execute(
                update(paymentOrders)
                .where(paymentOrders.c.orderId == lockedRow.orderId)
                .values(
                    status=nextStatus,
                    alipayTradeStatus=alipayTradeStatus,
                    tradeNo=returnedTradeNo,
                    buyerLogonId=result.get("buyer_logon_id") or lockedRow.buyerLogonId,
                    paidAt=lockedRow.paidAt or now,
                    updatedAt=now,
                )
            )
            await creditRechargePointsInTx(connection, orderRow=lockedRow, now=now)
        elif not creditPendingOnly and businessState == "CLOSED" and lockedRow.status == "PENDING_PAYMENT":
            await connection.execute(
                update(paymentOrders)
                .where(paymentOrders.c.orderId == lockedRow.orderId)
                .values(
                    status="CLOSED",
                    alipayTradeStatus=alipayTradeStatus,
                    tradeNo=returnedTradeNo,
                    closedAt=lockedRow.closedAt or now,
                    updatedAt=now,
                )
            )
        elif not creditPendingOnly and alipayTradeStatus:
            await connection.execute(
                update(paymentOrders)
                .where(paymentOrders.c.orderId == lockedRow.orderId)
                .values(
                    alipayTradeStatus=alipayTradeStatus,
                    tradeNo=returnedTradeNo,
                    updatedAt=now,
                )
            )

        updatedRow = (
            await connection.execute(select(paymentOrders).where(paymentOrders.c.orderId == lockedRow.orderId))
        ).one()

    return QueryWebPayOrderResponse(
        order=toOrderView(updatedRow),
        businessState=businessState,
        alipayTradeStatus=alipayTradeStatus,
        tradeNo=returnedTradeNo,
        totalAmount=returnedTotalAmount,
        pointsCredited=updatedRow.grantedLedgerId is not None,
    )


async def closeWebPayOrder(
    engine: AsyncEngine,
    *,
    outTradeNo: str,
    userId: UUID | None = None,
    alipayClient: AlipayWebPayClient | None = None,
) -> CloseWebPayOrderResponse:
    """调用 alipay.trade.close 关闭未支付交易；买家未进入收银台时本地也可安全作废。"""
    client = alipayClient if alipayClient is not None else createDefaultAlipayClient()

    statement = select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo)
    if userId is not None:
        statement = statement.where(paymentOrders.c.userId == userId)
    async with engine.connect() as connection:
        orderRow = (await connection.execute(statement)).first()
    if orderRow is None:
        raise PaymentServiceError(404, "ORDER_NOT_FOUND", "支付订单不存在。")
    if orderRow.status in ("PAID", "REFUNDED", "PARTIAL_REFUNDED"):
        raise PaymentServiceError(409, "ORDER_ALREADY_PAID", "已支付订单不能关闭，请由管理员走退款流程。")
    if orderRow.status == "CLOSED":
        return CloseWebPayOrderResponse(order=toOrderView(orderRow), closed=True)

    result = await runAlipayGatewayCall(
        client.closeTrade,
        outTradeNo=orderRow.outTradeNo,
        tradeNo=orderRow.tradeNo,
    )

    subCode = result.get("sub_code")
    closed = result.get("code") == "10000" or subCode == "ACQ.TRADE_NOT_EXIST"
    async with engine.begin() as connection:
        if closed:
            now = utcNow()
            await connection.execute(
                update(paymentOrders)
                .where(paymentOrders.c.outTradeNo == outTradeNo, paymentOrders.c.status == "PENDING_PAYMENT")
                .values(
                    status="CLOSED",
                    alipayTradeStatus="TRADE_CLOSED",
                    tradeNo=result.get("trade_no") or orderRow.tradeNo,
                    closedAt=now,
                    updatedAt=now,
                )
            )
        updatedRow = (
            await connection.execute(select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo))
        ).one()

    return CloseWebPayOrderResponse(
        order=toOrderView(updatedRow),
        closed=closed,
        subCode=None if closed else subCode,
        subMsg=None if closed else result.get("sub_msg"),
    )


async def markRefundSucceeded(
    engine: AsyncEngine,
    *,
    outTradeNo: str,
    outRequestNo: str,
    fundChange: str | None = None,
) -> None:
    """幂等标记单笔退款成功并更新订单累计退款额；统一锁序 paymentOrders -> paymentRefunds，冲突先提交再抛 409。"""
    reconcileConflict = False
    conflictLocalStatus = ""
    conflictRevertLedgerId = None

    async with engine.begin() as connection:
        orderRow = (
            await connection.execute(
                select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo).with_for_update()
            )
        ).first()
        if orderRow is None:
            raise PaymentServiceError(404, "ORDER_NOT_FOUND", "支付订单不存在。")

        refundRow = (
            await connection.execute(
                select(paymentRefunds)
                .where(
                    paymentRefunds.c.outTradeNo == outTradeNo,
                    paymentRefunds.c.outRequestNo == outRequestNo,
                )
                .with_for_update()
            )
        ).first()
        if refundRow is None or refundRow.status == "REFUND_SUCCESS":
            return

        now = utcNow()
        if refundRow.status in ("FAILED", "RECONCILE_REQUIRED") or refundRow.revertLedgerId is not None:
            await connection.execute(
                update(paymentRefunds)
                .where(paymentRefunds.c.refundId == refundRow.refundId)
                .values(status="RECONCILE_REQUIRED", fundChange=fundChange or refundRow.fundChange, updatedAt=now)
            )
            reconcileConflict = True
            conflictLocalStatus = refundRow.status
            conflictRevertLedgerId = refundRow.revertLedgerId
        else:
            nextRefunded = Decimal(str(orderRow.refundedAmount)) + Decimal(str(refundRow.refundAmount))
            totalAmount = Decimal(str(orderRow.totalAmount))
            if nextRefunded > totalAmount:
                raise PaymentServiceError(
                    409,
                    "REFUND_AMOUNT_EXCEEDED",
                    "累计退款金额超出原订单实付金额，存在明细冲突，已拒绝结单。",
                )
            nextOrderStatus = "REFUNDED" if nextRefunded == totalAmount else "PARTIAL_REFUNDED"

            await connection.execute(
                update(paymentRefunds)
                .where(paymentRefunds.c.refundId == refundRow.refundId)
                .values(status="REFUND_SUCCESS", fundChange=fundChange or refundRow.fundChange, updatedAt=now)
            )
            await connection.execute(
                update(paymentOrders)
                .where(paymentOrders.c.orderId == orderRow.orderId)
                .values(refundedAmount=nextRefunded, status=nextOrderStatus, updatedAt=now)
            )

    if reconcileConflict:
        paymentLogger.error(
            "退款状态冲突需人工核对 outTradeNo=%s outRequestNo=%s localStatus=%s revertLedgerId=%s",
            outTradeNo,
            outRequestNo,
            conflictLocalStatus,
            conflictRevertLedgerId,
        )
        raise PaymentServiceError(
            409,
            "REFUND_RECONCILE_REQUIRED",
            "本地此前已判失败并退回积分，但支付宝返回退款成功，已标记为异常待人工核对。",
        )


async def markRefundTimeoutPending(
    engine: AsyncEngine,
    *,
    outTradeNo: str,
    outRequestNo: str,
    reason: str,
) -> bool:
    """将在途超期仍未确认终态的退款单标为 TIMEOUT_PENDING（积分仍预扣，可继续补查自动结单或退分）。"""
    marked = False
    async with engine.begin() as connection:
        orderRow = (
            await connection.execute(
                select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo).with_for_update()
            )
        ).first()
        if orderRow is None:
            return False
        refundRow = (
            await connection.execute(
                select(paymentRefunds)
                .where(
                    paymentRefunds.c.outTradeNo == outTradeNo,
                    paymentRefunds.c.outRequestNo == outRequestNo,
                )
                .with_for_update()
            )
        ).first()
        if refundRow is None or refundRow.status != "PROCESSING":
            return False
        await connection.execute(
            update(paymentRefunds)
            .where(paymentRefunds.c.refundId == refundRow.refundId)
            .values(status="TIMEOUT_PENDING", updatedAt=utcNow())
        )
        marked = True
    if marked:
        paymentLogger.warning(
            "在途退款超期未决已转待核查 outTradeNo=%s outRequestNo=%s reason=%s",
            outTradeNo,
            outRequestNo,
            reason,
        )
    return marked


async def markRefundFailedAndRevertPoints(
    engine: AsyncEngine,
    *,
    outTradeNo: str,
    outRequestNo: str,
    failureReason: str,
) -> None:
    """支付宝明确拒绝退款时，按统一锁序 paymentOrders -> paymentRefunds -> userPointAccounts 幂等冲正退分。"""
    async with engine.begin() as connection:
        orderRow = (
            await connection.execute(
                select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo).with_for_update()
            )
        ).first()
        if orderRow is None:
            return
        refundRow = (
            await connection.execute(
                select(paymentRefunds)
                .where(
                    paymentRefunds.c.outTradeNo == outTradeNo,
                    paymentRefunds.c.outRequestNo == outRequestNo,
                )
                .with_for_update()
            )
        ).first()
        if refundRow is None or refundRow.status in ("REFUND_SUCCESS", "FAILED", "RECONCILE_REQUIRED"):
            return

        now = utcNow()
        revertLedgerId = await revertRefundPointsInTx(
            connection,
            orderRow=orderRow,
            refundRow=refundRow,
            reason=failureReason,
            now=now,
        )
        await connection.execute(
            update(paymentRefunds)
            .where(paymentRefunds.c.refundId == refundRow.refundId)
            .values(status="FAILED", revertLedgerId=revertLedgerId or refundRow.revertLedgerId, updatedAt=now)
        )


async def refundWebPayOrder(
    engine: AsyncEngine,
    *,
    outTradeNo: str,
    refundAmount: str | None = None,
    outRequestNo: str | None = None,
    refundReason: str = "管理员发起退款",
    admin: PublicAdmin | None = None,
    requestId: str | None = None,
    alipayClient: AlipayWebPayClient | None = None,
) -> RefundWebPayOrderResponse:
    """发起整笔全额退款：锁死退款金额等于原实付金额、校验并预扣购买积分、失败明确时幂等冲正。"""
    client = alipayClient if alipayClient is not None else createDefaultAlipayClient()
    requestedAmount = Decimal(normalizeYuanAmount(refundAmount)) if refundAmount is not None else None
    requestNo = outRequestNo.strip() if outRequestNo else generateOutRequestNo()
    auditRequestId = requestId or str(uuid4())

    async with engine.begin() as connection:
        orderRow = (
            await connection.execute(
                select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo).with_for_update()
            )
        ).first()
        if orderRow is None:
            raise PaymentServiceError(404, "ORDER_NOT_FOUND", "支付订单不存在。")
        if orderRow.status != "PAID" or Decimal(str(orderRow.refundedAmount)) > Decimal("0.00"):
            raise PaymentServiceError(409, "ORDER_NOT_REFUNDABLE", "仅未退过款的已支付订单支持整笔全额退款。")

        totalOrderAmount = Decimal(str(orderRow.totalAmount))
        if requestedAmount is not None and requestedAmount != totalOrderAmount:
            raise PaymentServiceError(
                422,
                "FULL_REFUND_ONLY",
                f"仅支持整笔全额退款，退款金额必须等于原订单实付金额（¥{totalOrderAmount:.2f}）。",
            )
        normalizedRefund = totalOrderAmount
        pointsToDeduct = int(orderRow.pointsToGrant or 0) if int(orderRow.pointsToGrant or 0) > 0 else calculateRefundPoints(normalizedRefund)

        existingRefund = (
            await connection.execute(
                select(paymentRefunds).where(paymentRefunds.c.outRequestNo == requestNo).with_for_update()
            )
        ).first()
        if existingRefund is not None:
            if existingRefund.outTradeNo != outTradeNo or Decimal(str(existingRefund.refundAmount)) != normalizedRefund:
                raise PaymentServiceError(409, "REFUND_REQUEST_CONFLICT", "退款单号已被其他订单或不同金额占用。")
            if existingRefund.status == "REFUND_SUCCESS":
                return RefundWebPayOrderResponse(
                    outTradeNo=outTradeNo,
                    outRequestNo=requestNo,
                    refundAmount=f"{normalizedRefund:.2f}",
                    pointsDeducted=int(existingRefund.pointsDeducted or 0),
                    status="REFUND_SUCCESS",
                    fundChange=existingRefund.fundChange,
                    needRefundQuery=False,
                )
            if existingRefund.status == "FAILED":
                raise PaymentServiceError(409, "REFUND_ALREADY_FAILED", "该退款单号已失败冲正，请重新发起退款。")
            if existingRefund.status in ("RECONCILE_REQUIRED", "TIMEOUT_PENDING"):
                raise PaymentServiceError(
                    409,
                    "REFUND_RECONCILE_REQUIRED",
                    "该退款单处于异常待核查状态，请先查状态或人工核对结单后再处理。",
                )
            pointsToDeduct = int(existingRefund.pointsDeducted or 0)
        else:
            blockingRows = (
                await connection.execute(
                    select(paymentRefunds.c.status).where(
                        paymentRefunds.c.outTradeNo == outTradeNo,
                        paymentRefunds.c.status.in_(("PROCESSING", "TIMEOUT_PENDING", "RECONCILE_REQUIRED")),
                    )
                )
            ).scalars().all()
            if "RECONCILE_REQUIRED" in blockingRows or "TIMEOUT_PENDING" in blockingRows:
                raise PaymentServiceError(
                    409,
                    "REFUND_RECONCILE_REQUIRED",
                    "该订单存在超期未决或账务冲突退款记录，结单前禁止再次发起退款。",
                )
            if "PROCESSING" in blockingRows:
                raise PaymentServiceError(
                    409,
                    "REFUND_IN_PROGRESS",
                    "该订单存在处理中的退款，请先查询确认该笔退款状态后再发起新退款。",
                )

            now = utcNow()
            refundId = uuid4()
            actualPointsToDeduct = pointsToDeduct if (orderRow.userId is not None and int(orderRow.pointsToGrant or 0) > 0) else 0
            deductLedgerId = await deductRefundPointsInTx(
                connection,
                orderRow=orderRow,
                refundId=refundId,
                outRequestNo=requestNo,
                pointsToDeduct=actualPointsToDeduct,
                reason=refundReason,
                now=now,
            )
            await connection.execute(
                insert(paymentRefunds).values(
                    refundId=refundId,
                    outRequestNo=requestNo,
                    outTradeNo=outTradeNo,
                    tradeNo=orderRow.tradeNo,
                    refundAmount=normalizedRefund,
                    pointsDeducted=actualPointsToDeduct,
                    deductLedgerId=deductLedgerId,
                    operatorAdminId=admin.adminId if admin is not None else None,
                    refundReason=refundReason,
                    status="PROCESSING",
                    createdAt=now,
                    updatedAt=now,
                )
            )
            pointsToDeduct = actualPointsToDeduct
            if admin is not None:
                await writeAdminAuditInTx(
                    connection,
                    admin=admin,
                    action="paymentRefundCreate",
                    targetType="paymentOrder",
                    targetId=outTradeNo,
                    reason=refundReason,
                    beforeValue={
                        "status": orderRow.status,
                        "refundedAmount": formatDecimalAmount(orderRow.refundedAmount),
                    },
                    afterValue={
                        "outRequestNo": requestNo,
                        "refundAmount": f"{normalizedRefund:.2f}",
                        "pointsDeducted": actualPointsToDeduct,
                    },
                    requestId=auditRequestId,
                )

    result = await runAlipayGatewayCall(
        client.refundTrade,
        outTradeNo=orderRow.outTradeNo,
        tradeNo=orderRow.tradeNo,
        refundAmount=f"{normalizedRefund:.2f}",
        outRequestNo=requestNo,
        refundReason=refundReason,
    )

    code = result.get("code")
    fundChange = result.get("fund_change")
    subCode = result.get("sub_code")
    subMsg = result.get("sub_msg")

    if code == "10000" and fundChange == "Y":
        returnedOutTradeNo = result.get("out_trade_no")
        returnedRefundFee = result.get("refund_fee")
        if returnedOutTradeNo and returnedOutTradeNo != orderRow.outTradeNo:
            raise PaymentServiceError(409, "REFUND_DATA_MISMATCH", "支付宝退款响应订单号与本地订单不一致。")
        if returnedRefundFee is not None and not amountEquals(normalizedRefund, returnedRefundFee):
            raise PaymentServiceError(409, "REFUND_DATA_MISMATCH", "支付宝退款响应金额与本地退款金额不一致。")
        await markRefundSucceeded(engine, outTradeNo=outTradeNo, outRequestNo=requestNo, fundChange="Y")
        return RefundWebPayOrderResponse(
            outTradeNo=outTradeNo,
            outRequestNo=requestNo,
            refundAmount=f"{normalizedRefund:.2f}",
            pointsDeducted=pointsToDeduct,
            status="REFUND_SUCCESS",
            fundChange="Y",
            needRefundQuery=False,
        )
    if code == "10000":
        return RefundWebPayOrderResponse(
            outTradeNo=outTradeNo,
            outRequestNo=requestNo,
            refundAmount=f"{normalizedRefund:.2f}",
            pointsDeducted=pointsToDeduct,
            status="PROCESSING",
            fundChange=fundChange,
            needRefundQuery=True,
        )

    if subCode and subCode not in uncertainRefundSubCodes:
        await markRefundFailedAndRevertPoints(
            engine,
            outTradeNo=outTradeNo,
            outRequestNo=requestNo,
            failureReason=subMsg or subCode,
        )
        return RefundWebPayOrderResponse(
            outTradeNo=outTradeNo,
            outRequestNo=requestNo,
            refundAmount=f"{normalizedRefund:.2f}",
            pointsDeducted=0,
            status="FAILED",
            fundChange=fundChange,
            needRefundQuery=False,
            subCode=subCode,
            subMsg=subMsg,
        )

    return RefundWebPayOrderResponse(
        outTradeNo=outTradeNo,
        outRequestNo=requestNo,
        refundAmount=f"{normalizedRefund:.2f}",
        pointsDeducted=pointsToDeduct,
        status="PROCESSING",
        fundChange=fundChange,
        needRefundQuery=True,
        subCode=subCode,
        subMsg=subMsg,
    )


async def queryWebPayRefund(
    engine: AsyncEngine,
    *,
    outTradeNo: str,
    outRequestNo: str,
    alipayClient: AlipayWebPayClient | None = None,
) -> QueryWebPayRefundResponse:
    """调用 alipay.trade.fastpay.refund.query 查询退款状态，仅 REFUND_SUCCESS 认定退款成功。"""
    client = alipayClient if alipayClient is not None else createDefaultAlipayClient()

    async with engine.connect() as connection:
        orderRow = (
            await connection.execute(select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo))
        ).first()
        refundRow = (
            await connection.execute(
                select(paymentRefunds).where(
                    paymentRefunds.c.outTradeNo == outTradeNo,
                    paymentRefunds.c.outRequestNo == outRequestNo,
                )
            )
        ).first()
    if orderRow is None:
        raise PaymentServiceError(404, "ORDER_NOT_FOUND", "支付订单不存在。")
    if refundRow is None:
        raise PaymentServiceError(404, "REFUND_NOT_FOUND", "退款记录不存在。")

    result = await runAlipayGatewayCall(
        client.queryRefund,
        outTradeNo=orderRow.outTradeNo,
        tradeNo=orderRow.tradeNo,
        outRequestNo=outRequestNo,
    )

    pointsDeducted = int(refundRow.pointsDeducted or 0)
    if result.get("code") != "10000":
        return QueryWebPayRefundResponse(
            outTradeNo=outTradeNo,
            outRequestNo=outRequestNo,
            refundStatus="UNKNOWN",
            pointsDeducted=pointsDeducted,
            subCode=result.get("sub_code"),
            subMsg=result.get("sub_msg"),
        )

    refundStatus = result.get("refund_status") or "UNKNOWN"
    returnedOutTradeNo = result.get("out_trade_no")
    returnedOutRequestNo = result.get("out_request_no")
    returnedRefundAmount = result.get("refund_amount")

    if refundStatus == "REFUND_SUCCESS":
        if returnedOutTradeNo and returnedOutTradeNo != orderRow.outTradeNo:
            raise PaymentServiceError(409, "REFUND_DATA_MISMATCH", "支付宝返回的原订单号与本地退款记录不一致。")
        if returnedOutRequestNo and returnedOutRequestNo != refundRow.outRequestNo:
            raise PaymentServiceError(409, "REFUND_DATA_MISMATCH", "支付宝返回的退款单号与本地退款记录不一致。")
        if returnedRefundAmount is None or not amountEquals(refundRow.refundAmount, returnedRefundAmount):
            raise PaymentServiceError(409, "REFUND_DATA_MISMATCH", "支付宝返回的退款金额与本地退款记录不一致。")
        await markRefundSucceeded(engine, outTradeNo=outTradeNo, outRequestNo=outRequestNo)
    elif refundStatus == "REFUND_FAIL":
        await markRefundFailedAndRevertPoints(
            engine,
            outTradeNo=outTradeNo,
            outRequestNo=outRequestNo,
            failureReason=result.get("sub_msg") or "支付宝查单确认退款失败",
        )

    # 严格回读数据库最新退款行返回，避免状态未变更时对外返回失真的失败/扣分信息。
    async with engine.connect() as connection:
        latestRefund = (
            await connection.execute(
                select(paymentRefunds).where(
                    paymentRefunds.c.outTradeNo == outTradeNo,
                    paymentRefunds.c.outRequestNo == outRequestNo,
                )
            )
        ).one()
    actualStatus = latestRefund.status
    actualPointsDeducted = 0 if (actualStatus == "FAILED" and latestRefund.revertLedgerId is not None) else int(latestRefund.pointsDeducted or 0)

    return QueryWebPayRefundResponse(
        outTradeNo=outTradeNo,
        outRequestNo=outRequestNo,
        refundStatus=actualStatus if refundStatus in ("REFUND_SUCCESS", "REFUND_FAIL") else refundStatus,
        refundAmount=returnedRefundAmount,
        totalAmount=result.get("total_amount"),
        pointsDeducted=actualPointsDeducted,
    )


async def reconcileAdminRefund(
    engine: AsyncEngine,
    *,
    outTradeNo: str,
    outRequestNo: str,
    resolution: str,
    reason: str,
    admin: PublicAdmin,
    requestId: str,
) -> AdminReconcileRefundResponse:
    """管理员对 TIMEOUT_PENDING 或 RECONCILE_REQUIRED 退款单执行人工核对结单并写入审计日志。"""
    async with engine.begin() as connection:
        orderRow = (
            await connection.execute(
                select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo).with_for_update()
            )
        ).first()
        if orderRow is None:
            raise PaymentServiceError(404, "ORDER_NOT_FOUND", "支付订单不存在。")

        refundRow = (
            await connection.execute(
                select(paymentRefunds)
                .where(
                    paymentRefunds.c.outTradeNo == outTradeNo,
                    paymentRefunds.c.outRequestNo == outRequestNo,
                )
                .with_for_update()
            )
        ).first()
        if refundRow is None:
            raise PaymentServiceError(404, "REFUND_NOT_FOUND", "退款记录不存在。")
        if refundRow.status not in ("TIMEOUT_PENDING", "RECONCILE_REQUIRED"):
            raise PaymentServiceError(
                409,
                "REFUND_NOT_RECONCILABLE",
                f"当前退款状态为 {refundRow.status}，仅超期未决或账务冲突记录支持人工核对结单。",
            )

        now = utcNow()
        beforeState = {
            "refundStatus": refundRow.status,
            "orderStatus": orderRow.status,
            "revertLedgerId": str(refundRow.revertLedgerId) if refundRow.revertLedgerId else None,
        }
        pointsReverted = 0
        note = ""

        if resolution == "confirmSuccess":
            nextRefunded = Decimal(str(orderRow.refundedAmount)) + Decimal(str(refundRow.refundAmount))
            totalAmount = Decimal(str(orderRow.totalAmount))
            if nextRefunded > totalAmount:
                raise PaymentServiceError(
                    409,
                    "REFUND_AMOUNT_EXCEEDED",
                    "累计退款金额超出原订单实付金额，存在明细冲突，已禁止人工结单。",
                )
            reconcileDeductLedgerId = None
            pointsToRecover = int(refundRow.pointsDeducted or 0)
            if refundRow.revertLedgerId is not None and orderRow.userId is not None and pointsToRecover > 0:
                account = await ensureUserPointAccountInTx(connection, userId=orderRow.userId, forUpdate=True)
                currentBonus = int(account["bonusBalance"])
                currentPurchased = int(account["purchasedBalance"])
                if currentPurchased < pointsToRecover:
                    raise PaymentServiceError(
                        409,
                        "REFUND_POINTS_INSUFFICIENT",
                        f"该笔退款此前已退回积分，用户当前购买积分仅剩 {currentPurchased}，不足扣回 {pointsToRecover} 积分，积分未调平前禁止结单。",
                    )
                nextPurchased = currentPurchased - pointsToRecover
                reconcileBizKey = f"rechargeRefundReconcile:{refundRow.refundId}"
                insertedLedgerId = await connection.scalar(
                    pgInsert(pointLedger)
                    .values(
                        ledgerId=uuid4(),
                        userId=orderRow.userId,
                        bonusDelta=0,
                        purchasedDelta=-pointsToRecover,
                        bonusBalanceAfter=currentBonus,
                        purchasedBalanceAfter=nextPurchased,
                        bizType="rechargeRefund",
                        refId=refundRow.refundId,
                        campaignId=None,
                        businessKey=reconcileBizKey,
                        remark=f"人工核对确认退款成功补扣积分（订单 {outTradeNo}：{reason[:60]}）",
                        createdAt=now,
                    )
                    .on_conflict_do_nothing(index_elements=[pointLedger.c.businessKey])
                    .returning(pointLedger.c.ledgerId)
                )
                if insertedLedgerId is not None:
                    await connection.execute(
                        update(userPointAccounts)
                        .where(userPointAccounts.c.userId == orderRow.userId)
                        .values(purchasedBalance=nextPurchased, updatedAt=now)
                    )
                    reconcileDeductLedgerId = insertedLedgerId
                else:
                    reconcileDeductLedgerId = await connection.scalar(
                        select(pointLedger.c.ledgerId).where(pointLedger.c.businessKey == reconcileBizKey)
                    )

            nextOrderStatus = "REFUNDED" if nextRefunded == totalAmount else "PARTIAL_REFUNDED"
            await connection.execute(
                update(paymentRefunds)
                .where(paymentRefunds.c.refundId == refundRow.refundId)
                .values(status="REFUND_SUCCESS", updatedAt=now)
            )
            await connection.execute(
                update(paymentOrders)
                .where(paymentOrders.c.orderId == orderRow.orderId)
                .values(refundedAmount=nextRefunded, status=nextOrderStatus, updatedAt=now)
            )
            nextRefundStatus = "REFUND_SUCCESS"
            if reconcileDeductLedgerId is not None:
                note = f"已确认退款成功并同事务补扣购买积分 {pointsToRecover} 分。"
            else:
                note = "已确认退款成功并结单，预扣购买积分已生效。"
        else:
            revertLedgerId = await revertRefundPointsInTx(
                connection,
                orderRow=orderRow,
                refundRow=refundRow,
                reason=f"人工核对确认未退款：{reason}",
                now=now,
            )
            if revertLedgerId is not None and refundRow.revertLedgerId is None:
                pointsReverted = int(refundRow.pointsDeducted or 0)
            await connection.execute(
                update(paymentRefunds)
                .where(paymentRefunds.c.refundId == refundRow.refundId)
                .values(status="FAILED", revertLedgerId=revertLedgerId or refundRow.revertLedgerId, updatedAt=now)
            )
            nextRefundStatus = "FAILED"
            nextOrderStatus = orderRow.status
            note = f"已确认未退款并结单，退回预扣购买积分 {pointsReverted} 分。" if pointsReverted > 0 else "已确认未退款并结单。"

        await writeAdminAuditInTx(
            connection,
            admin=admin,
            action="paymentRefundReconcile",
            targetType="paymentRefund",
            targetId=outRequestNo,
            reason=reason,
            beforeValue=beforeState,
            afterValue={
                "outTradeNo": outTradeNo,
                "resolution": resolution,
                "refundStatus": nextRefundStatus,
                "orderStatus": nextOrderStatus,
                "pointsReverted": pointsReverted,
            },
            requestId=requestId,
        )

    return AdminReconcileRefundResponse(
        outTradeNo=outTradeNo,
        outRequestNo=outRequestNo,
        refundStatus=nextRefundStatus,
        orderStatus=nextOrderStatus,
        pointsReverted=pointsReverted,
        note=note,
    )


async def listAdminPaymentOrders(
    engine: AsyncEngine,
    *,
    status: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    pageSize: int = 20,
) -> AdminPaymentOrderListResponse:
    """分页查询全站充值订单、归属用户邮箱、剩余购买积分与退款记录（运营后台）。"""
    safePage = max(1, page)
    safeSize = max(1, min(pageSize, 100))
    offset = (safePage - 1) * safeSize

    filters = []
    if status and status.strip():
        filters.append(paymentOrders.c.status == status.strip())
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        filters.append(
            or_(
                paymentOrders.c.outTradeNo.ilike(pattern),
                paymentOrders.c.tradeNo.ilike(pattern),
                users.c.username.ilike(pattern),
            )
        )

    baseJoin = (
        paymentOrders.outerjoin(users, paymentOrders.c.userId == users.c.userId)
        .outerjoin(userPointAccounts, paymentOrders.c.userId == userPointAccounts.c.userId)
    )

    async with engine.connect() as connection:
        countQuery = select(func.count()).select_from(baseJoin)
        if filters:
            countQuery = countQuery.where(*filters)
        total = int((await connection.scalar(countQuery)) or 0)

        rowsQuery = (
            select(
                paymentOrders,
                users.c.username.label("username"),
                userPointAccounts.c.purchasedBalance.label("userPurchasedBalance"),
            )
            .select_from(baseJoin)
            .order_by(desc(paymentOrders.c.createdAt))
            .offset(offset)
            .limit(safeSize)
        )
        if filters:
            rowsQuery = rowsQuery.where(*filters)
        orderRows = (await connection.execute(rowsQuery)).all()

        orderNos = [row.outTradeNo for row in orderRows]
        refundMap: dict[str, list[PaymentRefundRecordView]] = {no: [] for no in orderNos}
        if orderNos:
            refundRows = (
                await connection.execute(
                    select(paymentRefunds)
                    .where(paymentRefunds.c.outTradeNo.in_(orderNos))
                    .order_by(desc(paymentRefunds.c.createdAt))
                )
            ).all()
            for rRow in refundRows:
                refundMap.setdefault(rRow.outTradeNo, []).append(toRefundRecordView(rRow))

    items: list[AdminPaymentOrderItem] = []
    for row in orderRows:
        refunds = refundMap.get(row.outTradeNo, [])
        hasProcessing = any(item.status in ("PROCESSING", "TIMEOUT_PENDING", "RECONCILE_REQUIRED") for item in refunds)
        refundable = max(Decimal("0.00"), Decimal(str(row.totalAmount)) - Decimal(str(row.refundedAmount)))
        items.append(
            AdminPaymentOrderItem(
                order=toOrderView(row),
                username=row.username,
                userPurchasedBalance=int(row.userPurchasedBalance) if row.userPurchasedBalance is not None else None,
                refundableAmount=f"{refundable:.2f}",
                hasProcessingRefund=hasProcessing,
                refunds=refunds,
            )
        )

    return AdminPaymentOrderListResponse(
        orders=items,
        total=total,
        page=safePage,
        pageSize=safeSize,
    )


async def handleAlipayNotify(
    engine: AsyncEngine,
    formParams: dict[str, str],
    *,
    runtimeConfig: AlipayRuntimeConfig | None = None,
) -> str:
    """处理支付宝异步通知 POST 表单，严格验签、核对业务字段、幂等落库并同事务发放购买积分。"""
    try:
        appId = formParams.get("app_id")
        config = runtimeConfig
        if config is None:
            config = findRuntimeConfigByAppId(appId)
        elif appId != config.appId:
            config = None
        if config is None:
            paymentLogger.warning("支付宝异步通知配置不匹配 summary=%s", notifyLogSummary(formParams))
            return "fail"

        if not verifyAlipaySignature(formParams, config.alipayPublicKey, config.charset):
            paymentLogger.warning("支付宝异步通知验签失败 summary=%s", notifyLogSummary(formParams))
            return "fail"

        outTradeNo = formParams.get("out_trade_no")
        notifyId = formParams.get("notify_id")
        if not outTradeNo or not notifyId:
            paymentLogger.warning("支付宝异步通知缺少必填标识 summary=%s", notifyLogSummary(formParams))
            return "fail"

        async with engine.begin() as connection:
            orderRow = (
                await connection.execute(
                    select(paymentOrders).where(paymentOrders.c.outTradeNo == outTradeNo).with_for_update()
                )
            ).first()
            if orderRow is None:
                paymentLogger.warning("支付宝异步通知未找到本地订单 outTradeNo=%s", outTradeNo)
                return "fail"

            businessMatched = (
                formParams.get("app_id") == config.appId
                and outTradeNo == orderRow.outTradeNo
                and amountEquals(orderRow.totalAmount, formParams.get("total_amount"))
                and expectedSellerMatches(config, formParams.get("seller_id"), formParams.get("seller_email"))
            )
            if not businessMatched:
                paymentLogger.warning("支付宝异步通知业务字段核对失败 summary=%s", notifyLogSummary(formParams))
                return "fail"

            eventType = classifyNotifyEventType(formParams)
            insertResult = await connection.execute(
                pgInsert(paymentNotifyEvents)
                .values(
                    eventId=uuid4(),
                    notifyId=notifyId,
                    outTradeNo=outTradeNo,
                    tradeNo=formParams.get("trade_no"),
                    tradeStatus=formParams.get("trade_status"),
                    eventType=eventType,
                    payloadJson=sanitizeNotifyParams(formParams),
                    createdAt=utcNow(),
                )
                .on_conflict_do_nothing(index_elements=[paymentNotifyEvents.c.notifyId])
                .returning(paymentNotifyEvents.c.eventId)
            )
            if insertResult.first() is None:
                # 即使通知本身重复，也做一次幂等补账检查（若已入账会直接跳过）。
                if isPaidTradeNotification(formParams) and orderRow.grantedLedgerId is None:
                    await creditRechargePointsInTx(connection, orderRow=orderRow, now=utcNow())
                return "success"

            now = utcNow()
            if isPaidTradeNotification(formParams):
                nextStatus = orderRow.status if orderRow.status in ("REFUNDED", "PARTIAL_REFUNDED") else "PAID"
                await connection.execute(
                    update(paymentOrders)
                    .where(paymentOrders.c.orderId == orderRow.orderId)
                    .values(
                        status=nextStatus,
                        alipayTradeStatus=formParams.get("trade_status"),
                        tradeNo=formParams.get("trade_no") or orderRow.tradeNo,
                        buyerLogonId=formParams.get("buyer_logon_id") or orderRow.buyerLogonId,
                        paidAt=orderRow.paidAt or now,
                        updatedAt=now,
                    )
                )
                await creditRechargePointsInTx(connection, orderRow=orderRow, now=now)
            elif formParams.get("trade_status") == "TRADE_CLOSED" and orderRow.status == "PENDING_PAYMENT":
                await connection.execute(
                    update(paymentOrders)
                    .where(paymentOrders.c.orderId == orderRow.orderId)
                    .values(
                        status="CLOSED",
                        alipayTradeStatus="TRADE_CLOSED",
                        tradeNo=formParams.get("trade_no") or orderRow.tradeNo,
                        closedAt=orderRow.closedAt or now,
                        updatedAt=now,
                    )
                )
            elif eventType == "REFUND":
                outBizNo = (formParams.get("out_biz_no") or "").strip()
                matchedRefund = None
                if outBizNo:
                    matchedRefund = (
                        await connection.execute(
                            select(paymentRefunds.c.refundId).where(
                                paymentRefunds.c.outTradeNo == outTradeNo,
                                paymentRefunds.c.outRequestNo == outBizNo,
                            )
                        )
                    ).first()
                if matchedRefund is None:
                    paymentLogger.error(
                        "检测到绕过管理后台的外部支付宝退款通知，请立即核对用户积分 outTradeNo=%s outBizNo=%s refundFee=%s",
                        outTradeNo,
                        outBizNo or "-",
                        formParams.get("refund_fee") or "-",
                    )

        return "success"
    except Exception as error:
        paymentLogger.warning(
            "支付宝异步通知处理异常 reason=%s summary=%s",
            type(error).__name__,
            notifyLogSummary(formParams),
        )
        return "fail"
