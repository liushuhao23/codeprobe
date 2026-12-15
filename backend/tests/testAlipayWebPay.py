"""支付宝网页收款、用户归属绑定、积分并发防双加分、退款预扣冲正与后台审计测试。"""

import asyncio
import base64
import time
from datetime import datetime, timedelta, timezone
from os import environ
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import rsa
from alipay.aop.api.util.SignatureUtils import get_sign_content
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from app.admin.adminTables import adminAccounts, adminAuditLogs, adminSessions
from app.auth.authTables import authSessions, users
from app.payments.alipayClient import AlipayWebPayClient
from app.payments.alipayConfig import (
    AlipayRuntimeConfig,
    backendRootDir,
    loadSandboxConfig,
    sandboxGatewayUrl,
)
from app.payments.paymentService import (
    PaymentServiceError,
    createRechargeOrder,
    handleAlipayNotify,
    queryWebPayOrder,
    queryWebPayRefund,
    refundWebPayOrder,
)
from app.payments.paymentWorker import recoverPendingRechargeOrders, recoverPendingRefunds, startRechargeRecoveryLoop
from app.payments.paymentTables import paymentNotifyEvents, paymentOrders, paymentRefunds
from app.points.pointTables import pointLedger, userPointAccounts
from main import app

userOrigin = {"Origin": "http://127.0.0.1:5173"}
adminOrigin = {"Origin": "http://127.0.0.1:5174"}


def generateTestRsaKeypair() -> tuple[str, str]:
    """生成仅供本测试使用的 RSA 2048 密钥对（不含 PEM 头尾）。"""
    publicKey, privateKey = rsa.newkeys(2048)
    privPem = privateKey.save_pkcs1(format="PEM").decode("utf-8")
    from Crypto.PublicKey import RSA as CryptoRSA

    cryptoKey = CryptoRSA.import_key(privPem)
    pubDer = cryptoKey.publickey().export_key(format="DER")
    privDer = cryptoKey.export_key(format="DER", pkcs=1)
    return (
        base64.b64encode(pubDer).decode("ascii"),
        base64.b64encode(privDer).decode("ascii"),
    )


def signTestParams(params: dict[str, str], privateKeyPkcs1B64: str) -> str:
    """使用测试私钥按支付宝 RSA2 规则生成签名。"""
    unsigned = {
        key: value
        for key, value in params.items()
        if key not in ("sign", "sign_type") and value is not None and value != ""
    }
    content = get_sign_content(unsigned).encode("utf-8")
    privPem = (
        "-----BEGIN RSA PRIVATE KEY-----\n"
        + privateKeyPkcs1B64
        + "\n-----END RSA PRIVATE KEY-----\n"
    )
    privateKey = rsa.PrivateKey.load_pkcs1(privPem.encode("utf-8"))
    signature = rsa.sign(content, privateKey, "SHA-256")
    return base64.b64encode(signature).decode("ascii")


class FakeAlipayClient(AlipayWebPayClient):
    """隔离外网网关调用的测试桩，保留真实的 page_execute 与验签逻辑。"""

    def __init__(self, runtimeConfig: AlipayRuntimeConfig) -> None:
        super().__init__(runtimeConfig)
        self.queryPayload: dict = {"code": "10000", "trade_status": "WAIT_BUYER_PAY"}
        self.refundPayload: dict = {"code": "10000", "fund_change": "Y", "refund_fee": "1.00"}
        self.refundQueryPayload: dict = {"code": "10000", "refund_status": "REFUND_SUCCESS", "refund_amount": "1.00"}
        self.closePayload: dict = {"code": "10000"}

    def queryTrade(self, *, outTradeNo: str | None = None, tradeNo: str | None = None) -> dict:
        return dict(self.queryPayload)

    def refundTrade(
        self,
        *,
        outTradeNo: str | None = None,
        tradeNo: str | None = None,
        refundAmount: str,
        outRequestNo: str,
        refundReason: str | None = None,
    ) -> dict:
        return dict(self.refundPayload)

    def queryRefund(
        self,
        *,
        outRequestNo: str,
        outTradeNo: str | None = None,
        tradeNo: str | None = None,
    ) -> dict:
        return dict(self.refundQueryPayload)

    def closeTrade(self, *, outTradeNo: str | None = None, tradeNo: str | None = None) -> dict:
        return dict(self.closePayload)


class AlipayWebPayTests(IsolatedAsyncioTestCase):
    """覆盖配置加载、用户强绑定、下单幂等、并发防双加分、退款预扣冲正与后台审计。"""

    def setUp(self) -> None:
        self.createdUserIds: list[UUID] = []
        self.createdAdminIds: list[UUID] = []
        self.createdOrders: list[str] = []
        self.createdNotifyIds: list[str] = []
        self.testPublicKey, self.testPrivateKey = generateTestRsaKeypair()
        self.testConfig = AlipayRuntimeConfig(
            env="sandbox",
            appId="9021000100000001",
            appPrivateKey=self.testPrivateKey,
            alipayPublicKey=self.testPublicKey,
            gatewayUrl=sandboxGatewayUrl,
            sellerId="2088102100000001",
            sellerEmail="sandbox_seller@alipay.com",
            returnUrl="http://127.0.0.1:5173/payments/alipay/return",
            notifyUrl=None,
            configSource="unit_test",
        )
        self.fakeClient = FakeAlipayClient(self.testConfig)

    async def asyncTearDown(self) -> None:
        if not (self.createdOrders or self.createdNotifyIds or self.createdUserIds or self.createdAdminIds):
            return
        engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
        try:
            async with engine.begin() as connection:
                if self.createdNotifyIds:
                    await connection.execute(
                        delete(paymentNotifyEvents).where(paymentNotifyEvents.c.notifyId.in_(self.createdNotifyIds))
                    )
                if self.createdOrders:
                    await connection.execute(
                        delete(paymentRefunds).where(paymentRefunds.c.outTradeNo.in_(self.createdOrders))
                    )
                    await connection.execute(
                        delete(paymentOrders).where(paymentOrders.c.outTradeNo.in_(self.createdOrders))
                    )
                if self.createdUserIds:
                    await connection.execute(
                        delete(authSessions).where(authSessions.c.userId.in_(self.createdUserIds))
                    )
                    await connection.execute(
                        delete(pointLedger).where(pointLedger.c.userId.in_(self.createdUserIds))
                    )
                    await connection.execute(
                        delete(userPointAccounts).where(userPointAccounts.c.userId.in_(self.createdUserIds))
                    )
                    await connection.execute(
                        delete(users).where(users.c.userId.in_(self.createdUserIds))
                    )
                if self.createdAdminIds:
                    await connection.execute(
                        delete(adminAuditLogs).where(adminAuditLogs.c.adminId.in_(self.createdAdminIds))
                    )
                    await connection.execute(
                        delete(adminSessions).where(adminSessions.c.adminId.in_(self.createdAdminIds))
                    )
                    await connection.execute(
                        delete(adminAccounts).where(adminAccounts.c.adminId.in_(self.createdAdminIds))
                    )
        finally:
            await engine.dispose()

    def registerUser(self, client: TestClient, tag: str) -> tuple[UUID, dict[str, str]]:
        username = f"pay_{tag}_{uuid4().hex[:8]}"
        password = "Password123!"
        res = client.post(
            "/api/v1/auth/register",
            headers=userOrigin,
            json={"username": username, "password": password},
        )
        self.assertEqual(res.status_code, 201, res.text)
        userId = UUID(res.json()["userId"])
        self.createdUserIds.append(userId)
        loginRes = client.post(
            "/api/v1/auth/login",
            headers=userOrigin,
            json={"username": username, "password": password},
        )
        self.assertEqual(loginRes.status_code, 200, loginRes.text)
        cookies = dict(loginRes.cookies)
        client.cookies.clear()
        return userId, cookies

    async def seedAdminAccount(self) -> tuple[str, str]:
        username = f"payadm{uuid4().hex[:8]}"
        password = "AdminPassword123!"
        adminId = uuid4()
        self.createdAdminIds.append(adminId)
        passwordHash = PasswordHash.recommended().hash(password)
        engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    insert(adminAccounts).values(
                        adminId=adminId,
                        username=username,
                        passwordHash=passwordHash,
                        displayName="支付测试管理员",
                        isActive=True,
                    )
                )
        finally:
            await engine.dispose()
        return username, password

    def testSandboxConfigLoaderReadsProjectRootFile(self) -> None:
        sandboxFile = backendRootDir / ".alipay-sandbox.json"
        if not sandboxFile.is_file():
            self.skipTest("当前环境无本地沙箱配置文件")
        config = loadSandboxConfig()
        self.assertEqual(config.env, "sandbox")
        self.assertEqual(config.gatewayUrl, sandboxGatewayUrl)
        self.assertTrue(config.returnUrl.endswith("/payments/alipay/return"))
        self.assertTrue(config.appId)
        self.assertNotIn("BEGIN ", config.appPrivateKey)
        self.assertNotIn("BEGIN ", config.alipayPublicKey)
        realClient = AlipayWebPayClient(config)
        formHtml = realClient.createPagePayForm(
            outTradeNo=f"TESTCFG{uuid4().hex[:10]}",
            totalAmount="1.00",
            subject="CodeProbe 10 积分充值",
        )
        self.assertIn("<form", formHtml)
        self.assertIn("openapi-sandbox.dl.alipaydev.com/gateway.do", formHtml)
        self.assertIn("alipay.trade.page.pay", formHtml)
        self.assertIn("FAST_INSTANT_TRADE_PAY", formHtml)

    async def testUserIsolationIdempotencyCreditAndAdminRefund(self) -> None:
        adminUser, adminPass = await self.seedAdminAccount()

        with TestClient(app) as client:
            app.state.alipayClient = self.fakeClient
            try:
                # 0. 未登录下单被拒 401
                anonRes = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    json={"packageCode": "pack100", "idempotencyKey": f"idem-{uuid4().hex[:12]}"},
                )
                self.assertEqual(anonRes.status_code, 401)

                # 注册并登录用户 A 与用户 B（各自持有独立 Cookie）
                userAId, cookiesA = self.registerUser(client, "a")
                _, cookiesB = self.registerUser(client, "b")

                # 1. 查询充值档位
                pkgRes = client.get("/api/v1/payments/alipay/packages")
                self.assertEqual(pkgRes.status_code, 200)
                self.assertTrue(pkgRes.json()["enabled"])
                self.assertEqual(pkgRes.json()["pointsPerYuan"], 10)
                self.assertEqual([p["packageCode"] for p in pkgRes.json()["packages"]], ["pack10", "pack100", "pack300", "pack500"])

                # 2. 用户 A 下单与同幂等键防重复建单
                idemKey = f"recharge-{uuid4().hex[:16]}"
                createRes1 = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    cookies=cookiesA,
                    json={"packageCode": "pack100", "idempotencyKey": idemKey, "returnPath": "/sessions/demo/report"},
                )
                self.assertEqual(createRes1.status_code, 201, createRes1.text)
                order1 = createRes1.json()["order"]
                outTradeNo = order1["outTradeNo"]
                self.createdOrders.append(outTradeNo)
                self.assertEqual(order1["userId"], str(userAId))
                self.assertEqual(order1["totalAmount"], "10.00")
                self.assertEqual(order1["pointsToGrant"], 100)
                self.assertEqual(order1["returnPath"], "/sessions/demo/report")
                self.assertIn("<form", createRes1.json()["paymentHtml"])

                # 同幂等键同档位重放 -> 复用原订单号
                createRes2 = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    cookies=cookiesA,
                    json={"packageCode": "pack100", "idempotencyKey": idemKey},
                )
                self.assertEqual(createRes2.status_code, 201)
                self.assertEqual(createRes2.json()["order"]["outTradeNo"], outTradeNo)

                # 同幂等键换档位 -> 409 冲突
                conflictRes = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    cookies=cookiesA,
                    json={"packageCode": "pack300", "idempotencyKey": idemKey},
                )
                self.assertEqual(conflictRes.status_code, 409)

                # 3. 跨用户越权隔离：用户 B 查单、同步、关单全部 404
                self.assertEqual(client.get(f"/api/v1/payments/alipay/orders/{outTradeNo}", cookies=cookiesB).status_code, 404)
                self.assertEqual(
                    client.post(f"/api/v1/payments/alipay/orders/{outTradeNo}/query", headers=userOrigin, cookies=cookiesB).status_code,
                    404,
                )
                self.assertEqual(
                    client.post(f"/api/v1/payments/alipay/orders/{outTradeNo}/close", headers=userOrigin, cookies=cookiesB).status_code,
                    404,
                )
                # 普通用户调管理端退款接口 -> 401
                self.assertEqual(
                    client.post(
                        f"/api/v1/admin/payments/orders/{outTradeNo}/refund",
                        headers=adminOrigin,
                        cookies=cookiesA,
                        json={"refundAmount": "1.00", "refundReason": "越权测试"},
                    ).status_code,
                    401,
                )

                # 4. 异步通知验签失败 & 金额篡改均返回 fail 且不加分
                badNotify = {
                    "notify_id": f"bad_{uuid4().hex}",
                    "app_id": self.testConfig.appId,
                    "out_trade_no": outTradeNo,
                    "trade_no": "2026120800000001",
                    "trade_status": "TRADE_SUCCESS",
                    "total_amount": "10.00",
                    "seller_id": self.testConfig.sellerId,
                    "sign_type": "RSA2",
                    "sign": "invalid_signature",
                }
                self.assertEqual(client.post("/api/v1/payments/alipay/notify", data=badNotify).text, "fail")

                tamperedAmount = {
                    "notify_id": f"tamper_{uuid4().hex}",
                    "app_id": self.testConfig.appId,
                    "out_trade_no": outTradeNo,
                    "trade_no": "2026120800000001",
                    "trade_status": "TRADE_SUCCESS",
                    "total_amount": "0.01",
                    "seller_id": self.testConfig.sellerId,
                    "sign_type": "RSA2",
                }
                tamperedAmount["sign"] = signTestParams(tamperedAmount, self.testPrivateKey)
                self.assertEqual(client.post("/api/v1/payments/alipay/notify", data=tamperedAmount).text, "fail")
                self.assertEqual(client.get("/api/v1/points/me", cookies=cookiesA).json()["purchasedBalance"], 0)

                # 5. 合法异步通知支付成功 -> 订单 PAID 且 purchasedBalance 自动 +100
                paidNotifyId = f"paid_{uuid4().hex}"
                self.createdNotifyIds.append(paidNotifyId)
                paidParams = {
                    "notify_id": paidNotifyId,
                    "notify_type": "trade_status_sync",
                    "app_id": self.testConfig.appId,
                    "out_trade_no": outTradeNo,
                    "trade_no": "2026120800000001",
                    "trade_status": "TRADE_SUCCESS",
                    "total_amount": "10.00",
                    "seller_id": self.testConfig.sellerId,
                    "sign_type": "RSA2",
                }
                paidParams["sign"] = signTestParams(paidParams, self.testPrivateKey)
                self.assertEqual(client.post("/api/v1/payments/alipay/notify", data=paidParams).text, "success")
                # 重复通知 + 主动查单重放绝不重复加分
                self.assertEqual(client.post("/api/v1/payments/alipay/notify", data=paidParams).text, "success")
                self.fakeClient.queryPayload = {
                    "code": "10000",
                    "out_trade_no": outTradeNo,
                    "trade_no": "2026120800000001",
                    "trade_status": "TRADE_SUCCESS",
                    "total_amount": "10.00",
                }
                qRes = client.post(f"/api/v1/payments/alipay/orders/{outTradeNo}/query", headers=userOrigin, cookies=cookiesA)
                self.assertEqual(qRes.status_code, 200)
                self.assertTrue(qRes.json()["pointsCredited"])

                pointsAfterPaid = client.get("/api/v1/points/me", cookies=cookiesA).json()
                self.assertEqual(pointsAfterPaid["purchasedBalance"], 100)

                # 已支付订单再次使用同一幂等键下单 -> 409 ORDER_ALREADY_PAID
                paidDupRes = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    cookies=cookiesA,
                    json={"packageCode": "pack100", "idempotencyKey": idemKey},
                )
                self.assertEqual(paidDupRes.status_code, 409)

                # 6. 管理员登录并测试退款防线
                loginRes = client.post(
                    "/api/v1/admin/auth/login",
                    headers=adminOrigin,
                    json={"username": adminUser, "password": adminPass},
                )
                self.assertEqual(loginRes.status_code, 200, loginRes.text)
                adminCookies = dict(loginRes.cookies)
                client.cookies.clear()

                # 6.1 仅允许整笔全额退款：传入部分金额 4.00 -> 422 FULL_REFUND_ONLY
                partialAmtRes = client.post(
                    f"/api/v1/admin/payments/orders/{outTradeNo}/refund",
                    headers=adminOrigin,
                    cookies=adminCookies,
                    json={"refundAmount": "4.00", "refundReason": "部分退款拦截测试"},
                )
                self.assertEqual(partialAmtRes.status_code, 422)
                self.assertEqual(partialAmtRes.json()["code"], "FULL_REFUND_ONLY")

                # 6.2 支付宝明确拒绝全额退款 -> 标记 FAILED 并自动冲正退回预扣的 100 积分
                reqNoFail = f"RFFAIL{uuid4().hex[:10].upper()}"
                self.fakeClient.refundPayload = {
                    "code": "40004",
                    "sub_code": "ACQ.TRADE_HAS_FINISHED",
                    "sub_msg": "交易已完结不可退款",
                }
                failRfRes = client.post(
                    f"/api/v1/admin/payments/orders/{outTradeNo}/refund",
                    headers=adminOrigin,
                    cookies=adminCookies,
                    json={"outRequestNo": reqNoFail, "refundReason": "明确失败冲正测试"},
                )
                self.assertEqual(failRfRes.status_code, 200, failRfRes.text)
                self.assertEqual(failRfRes.json()["status"], "FAILED")
                self.assertEqual(client.get("/api/v1/points/me", cookies=cookiesA).json()["purchasedBalance"], 100)

                # 6.3 模拟用户购买积分已消耗至 50，尝试全额退 10.00 元（需扣 100 积分）-> 409 REFUND_POINTS_INSUFFICIENT
                engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
                try:
                    async with engine.begin() as connection:
                        await connection.execute(
                            update(userPointAccounts)
                            .where(userPointAccounts.c.userId == userAId)
                            .values(purchasedBalance=50)
                        )
                finally:
                    await engine.dispose()

                insufficientRfRes = client.post(
                    f"/api/v1/admin/payments/orders/{outTradeNo}/refund",
                    headers=adminOrigin,
                    cookies=adminCookies,
                    json={"refundReason": "余额不足拦截测试"},
                )
                self.assertEqual(insufficientRfRes.status_code, 409)
                self.assertEqual(insufficientRfRes.json()["code"], "REFUND_POINTS_INSUFFICIENT")

                # 恢复购买积分至 100，测试全额退款处理中 + 并发拦截 + 查退款确认 REFUND_SUCCESS
                engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
                try:
                    async with engine.begin() as connection:
                        await connection.execute(
                            update(userPointAccounts)
                            .where(userPointAccounts.c.userId == userAId)
                            .values(purchasedBalance=100)
                        )
                finally:
                    await engine.dispose()

                reqNo1 = f"RFREQ{uuid4().hex[:10].upper()}"
                self.fakeClient.refundPayload = {"code": "10000", "fund_change": "N", "refund_fee": "10.00"}
                rfRes1 = client.post(
                    f"/api/v1/admin/payments/orders/{outTradeNo}/refund",
                    headers=adminOrigin,
                    cookies=adminCookies,
                    json={"outRequestNo": reqNo1, "refundReason": "整笔全额退款测试"},
                )
                self.assertEqual(rfRes1.status_code, 200, rfRes1.text)
                self.assertEqual(rfRes1.json()["status"], "PROCESSING")
                self.assertEqual(rfRes1.json()["pointsDeducted"], 100)
                self.assertEqual(client.get("/api/v1/points/me", cookies=cookiesA).json()["purchasedBalance"], 0)

                # 6.4 存在在途 PROCESSING 退款时发起新退款 -> 409 REFUND_IN_PROGRESS
                concurrentRfRes = client.post(
                    f"/api/v1/admin/payments/orders/{outTradeNo}/refund",
                    headers=adminOrigin,
                    cookies=adminCookies,
                    json={"refundReason": "并发退款拦截"},
                )
                self.assertEqual(concurrentRfRes.status_code, 409)
                self.assertEqual(concurrentRfRes.json()["code"], "REFUND_IN_PROGRESS")

                # 6.5 查退款确认前核对单号/金额：金额不符被拒 409 REFUND_DATA_MISMATCH（POST + Origin 校验）
                self.fakeClient.refundQueryPayload = {
                    "code": "10000",
                    "out_trade_no": outTradeNo,
                    "out_request_no": reqNo1,
                    "refund_status": "REFUND_SUCCESS",
                    "refund_amount": "5.00",
                    "total_amount": "10.00",
                }
                mismatchRes = client.post(
                    f"/api/v1/admin/payments/orders/{outTradeNo}/refunds/{reqNo1}/query",
                    headers=adminOrigin,
                    cookies=adminCookies,
                )
                self.assertEqual(mismatchRes.status_code, 409)
                self.assertEqual(mismatchRes.json()["code"], "REFUND_DATA_MISMATCH")

                # 查退款核对通过确认 REFUND_SUCCESS -> 更新订单为 REFUNDED 且不重复扣分
                self.fakeClient.refundQueryPayload = {
                    "code": "10000",
                    "out_trade_no": outTradeNo,
                    "out_request_no": reqNo1,
                    "refund_status": "REFUND_SUCCESS",
                    "refund_amount": "10.00",
                    "total_amount": "10.00",
                }
                qRfRes = client.post(
                    f"/api/v1/admin/payments/orders/{outTradeNo}/refunds/{reqNo1}/query",
                    headers=adminOrigin,
                    cookies=adminCookies,
                )
                self.assertEqual(qRfRes.status_code, 200)
                self.assertEqual(qRfRes.json()["refundStatus"], "REFUND_SUCCESS")
                self.assertEqual(client.get("/api/v1/points/me", cookies=cookiesA).json()["purchasedBalance"], 0)

                # 本地已判 FAILED 并退回积分的 reqNoFail，若后续再查到 REFUND_SUCCESS -> 先提交 RECONCILE_REQUIRED 再返回 409
                self.fakeClient.refundQueryPayload = {
                    "code": "10000",
                    "out_trade_no": outTradeNo,
                    "out_request_no": reqNoFail,
                    "refund_status": "REFUND_SUCCESS",
                    "refund_amount": "10.00",
                    "total_amount": "10.00",
                }
                reconcileRes = client.post(
                    f"/api/v1/admin/payments/orders/{outTradeNo}/refunds/{reqNoFail}/query",
                    headers=adminOrigin,
                    cookies=adminCookies,
                )
                self.assertEqual(reconcileRes.status_code, 409)
                self.assertEqual(reconcileRes.json()["code"], "REFUND_RECONCILE_REQUIRED")

                # 重读数据库确认 RECONCILE_REQUIRED 真正落库，且管理员可通过 /reconcile 人工核对结单
                engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
                try:
                    async with engine.connect() as connection:
                        reconcileRow = (
                            await connection.execute(
                                select(paymentRefunds).where(paymentRefunds.c.outRequestNo == reqNoFail)
                            )
                        ).one()
                        self.assertEqual(reconcileRow.status, "RECONCILE_REQUIRED")
                finally:
                    await engine.dispose()

                # 对已全额退款的订单，人工 confirmSuccess 会导致累计退款超原金额 -> 409 REFUND_AMOUNT_EXCEEDED 禁止结单
                overManualRes = client.post(
                    f"/api/v1/admin/payments/orders/{outTradeNo}/refunds/{reqNoFail}/reconcile",
                    headers=adminOrigin,
                    cookies=adminCookies,
                    json={"resolution": "confirmSuccess", "reason": "校验累计超额禁止结单"},
                )
                self.assertEqual(overManualRes.status_code, 409)
                self.assertEqual(overManualRes.json()["code"], "REFUND_AMOUNT_EXCEEDED")

                manualCloseRes = client.post(
                    f"/api/v1/admin/payments/orders/{outTradeNo}/refunds/{reqNoFail}/reconcile",
                    headers=adminOrigin,
                    cookies=adminCookies,
                    json={"resolution": "confirmFailed", "reason": "已在支付宝后台核实该笔未退款"},
                )
                self.assertEqual(manualCloseRes.status_code, 200, manualCloseRes.text)
                self.assertEqual(manualCloseRes.json()["refundStatus"], "FAILED")

                # 6.6 后台订单列表可查到归属用户名与退款记录
                adminListRes = client.get(
                    "/api/v1/admin/payments/orders",
                    cookies=adminCookies,
                    params={"keyword": outTradeNo},
                )
                self.assertEqual(adminListRes.status_code, 200)
                listItems = adminListRes.json()["orders"]
                self.assertEqual(len(listItems), 1)
                self.assertEqual(listItems[0]["order"]["status"], "REFUNDED")
                self.assertEqual(len(listItems[0]["refunds"]), 2)

                # 7. 未支付订单关闭（买家未进收银台 ACQ.TRADE_NOT_EXIST 也能安全作废）
                closeIdem = f"close-{uuid4().hex[:14]}"
                closeCreate = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    cookies=cookiesA,
                    json={"packageCode": "pack10", "idempotencyKey": closeIdem},
                )
                closeOrderNo = closeCreate.json()["order"]["outTradeNo"]
                self.createdOrders.append(closeOrderNo)
                self.fakeClient.closePayload = {"code": "40004", "sub_code": "ACQ.TRADE_NOT_EXIST", "sub_msg": "交易不存在"}
                closeRes = client.post(f"/api/v1/payments/alipay/orders/{closeOrderNo}/close", headers=userOrigin, cookies=cookiesA)
                self.assertEqual(closeRes.status_code, 200)
                self.assertTrue(closeRes.json()["closed"])
                self.assertEqual(closeRes.json()["order"]["status"], "CLOSED")

                # 8. 自定义整数积分充值校验：小于 10 或小数被拒 422；15 积分锁定 ¥1.50 且同幂等键改数量报 409
                tooSmallRes = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    cookies=cookiesA,
                    json={"packageCode": "custom", "customPoints": 5, "idempotencyKey": f"c-small-{uuid4().hex[:10]}"},
                )
                self.assertEqual(tooSmallRes.status_code, 422)

                decimalPointsRes = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    cookies=cookiesA,
                    json={"packageCode": "custom", "customPoints": 10.5, "idempotencyKey": f"c-dec-{uuid4().hex[:10]}"},
                )
                self.assertEqual(decimalPointsRes.status_code, 422)

                customIdem = f"c-ok-{uuid4().hex[:12]}"
                customRes = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    cookies=cookiesA,
                    json={"packageCode": "custom", "customPoints": 15, "idempotencyKey": customIdem},
                )
                self.assertEqual(customRes.status_code, 201, customRes.text)
                customOrder = customRes.json()["order"]
                self.createdOrders.append(customOrder["outTradeNo"])
                self.assertEqual(customOrder["totalAmount"], "1.50")
                self.assertEqual(customOrder["pointsToGrant"], 15)

                customConflict = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    cookies=cookiesA,
                    json={"packageCode": "custom", "customPoints": 20, "idempotencyKey": customIdem},
                )
                self.assertEqual(customConflict.status_code, 409)

                # 10. 运营后台支付总开关：关闭后 /packages 返回 enabled=False 且新下单返回 503，重新开启恢复
                closeSwitchRes = client.patch(
                    "/api/v1/admin/payments/switch",
                    headers=adminOrigin,
                    cookies=adminCookies,
                    json={"enabled": False, "reason": "维护期暂停支付"},
                )
                self.assertEqual(closeSwitchRes.status_code, 200, closeSwitchRes.text)
                self.assertFalse(closeSwitchRes.json()["effectiveEnabled"])

                self.assertFalse(client.get("/api/v1/payments/alipay/packages").json()["enabled"])
                blockedOrderRes = client.post(
                    "/api/v1/payments/alipay/orders",
                    headers=userOrigin,
                    cookies=cookiesA,
                    json={"packageCode": "pack10", "idempotencyKey": f"sw-blk-{uuid4().hex[:10]}"},
                )
                self.assertEqual(blockedOrderRes.status_code, 503)
                self.assertEqual(blockedOrderRes.json()["code"], "ALIPAY_DISABLED")

                openSwitchRes = client.patch(
                    "/api/v1/admin/payments/switch",
                    headers=adminOrigin,
                    cookies=adminCookies,
                    json={"enabled": True, "reason": "恢复开放支付"},
                )
                self.assertEqual(openSwitchRes.status_code, 200, openSwitchRes.text)
                self.assertTrue(openSwitchRes.json()["effectiveEnabled"])
                self.assertTrue(client.get("/api/v1/payments/alipay/packages").json()["enabled"])

                # 11. 旧后端回跳地址 302 转发至前端 Vue 确认页
                legacyReturn = client.get(
                    "/payments/alipay/return",
                    params={"out_trade_no": outTradeNo},
                    follow_redirects=False,
                )
                self.assertEqual(legacyReturn.status_code, 302)
                self.assertIn("/payments/alipay/return?out_trade_no=", legacyReturn.headers["location"])
            finally:
                if hasattr(app.state, "alipayClient"):
                    delattr(app.state, "alipayClient")

    async def testRechargeRecoveryKeepsCutoffUntilNextScan(self) -> None:
        """多批扫描共享同一个时间边界，扫描完成后回到起点。"""
        nextAfter = (datetime.now(timezone.utc), "下一批游标")
        recover = AsyncMock(side_effect=[nextAfter, None, asyncio.CancelledError()])
        engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
        try:
            with patch("app.payments.paymentWorker.recoverPendingRechargeOrders", recover):
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(startRechargeRecoveryLoop(engine, intervalSeconds=0), timeout=1)
            first, second, third = [call.kwargs for call in recover.await_args_list]
            self.assertIsNone(first["after"])
            self.assertEqual(second["after"], nextAfter)
            self.assertEqual(second["cutoff"], first["cutoff"])
            self.assertIsNone(third["after"])
        finally:
            await engine.dispose()

    async def testRechargeRecoveryCreditsOnlyConfirmedPaymentWithoutNotify(self) -> None:
        """验证未付款旧单不阻塞后续补查、已付款无通知也只入账一次。"""
        with TestClient(app) as client:
            userId, _ = self.registerUser(client, "recover")

        engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
        try:
            orderNumbers = []
            for _ in range(2):
                created = await createRechargeOrder(
                    engine,
                    userId=userId,
                    packageCode="pack100",
                    idempotencyKey=f"recover-{uuid4().hex[:16]}",
                    alipayClient=self.fakeClient,
                )
                orderNumbers.append(created.order.outTradeNo)
                self.createdOrders.append(created.order.outTradeNo)
            unpaidNo, paidNo = orderNumbers
            now = datetime.now(timezone.utc)
            async with engine.begin() as connection:
                for orderNo, age in ((unpaidNo, 120), (paidNo, 90)):
                    await connection.execute(
                        update(paymentOrders)
                        .where(paymentOrders.c.outTradeNo == orderNo)
                        .values(createdAt=now - timedelta(seconds=age))
                    )

            with patch("app.payments.paymentWorker.rechargeRecoveryBatchSize", 1):
                self.fakeClient.queryPayload = {
                    "code": "10000",
                    "out_trade_no": unpaidNo,
                    "trade_status": "TRADE_CLOSED",
                }
                after = await recoverPendingRechargeOrders(engine, alipayClient=self.fakeClient)
                self.assertIsNotNone(after)
                self.assertEqual(after, (now - timedelta(seconds=120), unpaidNo))
            with patch("app.payments.paymentWorker.rechargeRecoveryBatchSize", 2):
                # 第一笔渠道金额类型异常，不能打断同一批第二笔正常入账。
                queryResults = [
                    {"code": "10000", "trade_status": "WAIT_BUYER_PAY", "total_amount": 10.0},
                    {
                        "code": "10000",
                        "out_trade_no": paidNo,
                        "trade_no": "2026120899999998",
                        "trade_status": "TRADE_SUCCESS",
                        "total_amount": "10.00",
                    },
                ]
                with (
                    patch.object(self.fakeClient, "queryTrade", side_effect=queryResults) as query,
                    self.assertLogs("uvicorn.error.paymentWorker", level="WARNING") as logs,
                ):
                    await recoverPendingRechargeOrders(engine, alipayClient=self.fakeClient)
                    self.assertEqual(query.call_count, 2)
                    self.assertTrue(any("ValidationError" in message for message in logs.output))
                # 再补查同一已支付订单时，待支付扫描不会再次选中它。
                with patch.object(self.fakeClient, "queryTrade", wraps=self.fakeClient.queryTrade) as query:
                    await recoverPendingRechargeOrders(engine, after=after, alipayClient=self.fakeClient)
                    query.assert_not_called()

            async with engine.connect() as connection:
                rows = (
                    await connection.execute(select(paymentOrders).where(paymentOrders.c.outTradeNo.in_(orderNumbers)))
                ).all()
                orders = {row.outTradeNo: row for row in rows}
                self.assertEqual(orders[unpaidNo].status, "PENDING_PAYMENT")
                self.assertIsNone(orders[unpaidNo].grantedLedgerId)
                self.assertEqual(orders[paidNo].status, "PAID")
                self.assertIsNotNone(orders[paidNo].grantedLedgerId)
                ledgerRows = (
                    await connection.execute(
                        select(pointLedger.c.purchasedDelta)
                        .where(pointLedger.c.userId == userId, pointLedger.c.bizType == "recharge")
                    )
                ).scalars().all()
                self.assertEqual(ledgerRows, [100])
        finally:
            await engine.dispose()

    async def testConcurrentNotifyAndQueryNeverDoubleCredit(self) -> None:
        """真实 PostgreSQL 上 5 路并发 notify + query 同时确认同一笔订单，严格只发放 1 次积分。"""
        with TestClient(app) as client:
            userId, _ = self.registerUser(client, "conc")

        engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
        try:
            created = await createRechargeOrder(
                engine,
                userId=userId,
                packageCode="pack100",
                idempotencyKey=f"conc-{uuid4().hex[:16]}",
                alipayClient=self.fakeClient,
            )
            outTradeNo = created.order.outTradeNo
            self.createdOrders.append(outTradeNo)

            self.fakeClient.queryPayload = {
                "code": "10000",
                "out_trade_no": outTradeNo,
                "trade_no": "2026120899999999",
                "trade_status": "TRADE_SUCCESS",
                "total_amount": "10.00",
            }

            tasks = []
            for idx in range(3):
                nid = f"conc_notify_{idx}_{uuid4().hex[:10]}"
                self.createdNotifyIds.append(nid)
                params = {
                    "notify_id": nid,
                    "notify_type": "trade_status_sync",
                    "app_id": self.testConfig.appId,
                    "out_trade_no": outTradeNo,
                    "trade_no": "2026120899999999",
                    "trade_status": "TRADE_SUCCESS",
                    "total_amount": "10.00",
                    "seller_id": self.testConfig.sellerId,
                    "sign_type": "RSA2",
                }
                params["sign"] = signTestParams(params, self.testPrivateKey)
                tasks.append(handleAlipayNotify(engine, params, runtimeConfig=self.testConfig))
            for _ in range(2):
                tasks.append(queryWebPayOrder(engine, outTradeNo=outTradeNo, userId=userId, alipayClient=self.fakeClient))

            results = await asyncio.gather(*tasks)
            self.assertEqual(results[:3], ["success", "success", "success"])

            async with engine.connect() as connection:
                account = (
                    await connection.execute(select(userPointAccounts).where(userPointAccounts.c.userId == userId))
                ).mappings().one()
                ledgers = (
                    await connection.execute(
                        select(pointLedger).where(
                            pointLedger.c.userId == userId,
                            pointLedger.c.bizType == "recharge",
                        )
                    )
                ).all()
                self.assertEqual(int(account["purchasedBalance"]), 100)
                self.assertEqual(len(ledgers), 1)
        finally:
            await engine.dispose()

    async def testRefundQueryFailureRevertAndNonBlockingGatewayTimeout(self) -> None:
        """验证查单 REFUND_FAIL 自动退回预扣积分、慢网关不阻塞主事件循环且超时返回 504。"""
        with TestClient(app) as client:
            userId, _ = self.registerUser(client, "slow")

        class SlowAlipayClient(FakeAlipayClient):
            def __init__(self, runtimeConfig: AlipayRuntimeConfig, delaySeconds: float) -> None:
                super().__init__(runtimeConfig)
                self.delaySeconds = delaySeconds

            def queryTrade(self, *, outTradeNo: str | None = None, tradeNo: str | None = None) -> dict:
                time.sleep(self.delaySeconds)
                return super().queryTrade(outTradeNo=outTradeNo, tradeNo=tradeNo)

        engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
        try:
            created = await createRechargeOrder(
                engine,
                userId=userId,
                packageCode="pack10",
                idempotencyKey=f"slow-{uuid4().hex[:14]}",
                alipayClient=self.fakeClient,
            )
            outTradeNo = created.order.outTradeNo
            self.createdOrders.append(outTradeNo)

            # 1. 慢网关（0.35s）运行在独立线程，不阻塞并发异步任务（应在 0.1s 内完成）
            slowClient = SlowAlipayClient(self.testConfig, delaySeconds=0.35)
            slowClient.queryPayload = {
                "code": "10000",
                "out_trade_no": outTradeNo,
                "trade_no": "2026120811111111",
                "trade_status": "TRADE_SUCCESS",
                "total_amount": "1.00",
            }
            fastElapsed: list[float] = []

            async def fastProbe() -> None:
                t0 = time.monotonic()
                await asyncio.sleep(0.02)
                fastElapsed.append(time.monotonic() - t0)

            await asyncio.gather(
                queryWebPayOrder(engine, outTradeNo=outTradeNo, userId=userId, alipayClient=slowClient),
                fastProbe(),
            )
            self.assertLess(fastElapsed[0], 0.15)

            # 2. 超时映射为 504 ALIPAY_GATEWAY_TIMEOUT
            verySlowClient = SlowAlipayClient(self.testConfig, delaySeconds=0.4)
            prevTimeout = environ.get("ALIPAY_ASYNC_TIMEOUT_SECONDS")
            environ["ALIPAY_ASYNC_TIMEOUT_SECONDS"] = "0.1"
            try:
                with self.assertRaises(PaymentServiceError) as ctx:
                    await queryWebPayOrder(engine, outTradeNo=outTradeNo, userId=userId, alipayClient=verySlowClient)
                self.assertEqual(ctx.exception.statusCode, 504)
                self.assertEqual(ctx.exception.code, "ALIPAY_GATEWAY_TIMEOUT")
            finally:
                if prevTimeout is None:
                    environ.pop("ALIPAY_ASYNC_TIMEOUT_SECONDS", None)
                else:
                    environ["ALIPAY_ASYNC_TIMEOUT_SECONDS"] = prevTimeout

            # 3. 退款进入 PROCESSING 预扣 10 积分，后续补查确认 REFUND_FAIL 自动冲正退回 10 积分
            reqNo = f"RFFAILQ{uuid4().hex[:8].upper()}"
            self.fakeClient.refundPayload = {"code": "10000", "fund_change": "N", "refund_fee": "1.00"}
            rfRes = await refundWebPayOrder(
                engine,
                outTradeNo=outTradeNo,
                outRequestNo=reqNo,
                refundReason="查单失败退分测试",
                alipayClient=self.fakeClient,
            )
            self.assertEqual(rfRes.status, "PROCESSING")

            self.fakeClient.refundQueryPayload = {
                "code": "10000",
                "out_trade_no": outTradeNo,
                "out_request_no": reqNo,
                "refund_status": "REFUND_FAIL",
                "sub_msg": "通道退款失败",
            }
            qFailRes = await queryWebPayRefund(
                engine,
                outTradeNo=outTradeNo,
                outRequestNo=reqNo,
                alipayClient=self.fakeClient,
            )
            self.assertEqual(qFailRes.refundStatus, "FAILED")
            self.assertEqual(qFailRes.pointsDeducted, 0)

            async with engine.connect() as connection:
                account = (
                    await connection.execute(select(userPointAccounts).where(userPointAccounts.c.userId == userId))
                ).mappings().one()
                self.assertEqual(int(account["purchasedBalance"]), 10)

            # 4. 在途退款超期未决（状态不明）-> 巡检转 RECONCILE_REQUIRED（不盲目退分）且阻止再发新退款
            reqStuck = f"RFSTUCK{uuid4().hex[:8].upper()}"
            self.fakeClient.refundPayload = {"code": "10000", "fund_change": "N", "refund_fee": "1.00"}
            stuckRes = await refundWebPayOrder(
                engine,
                outTradeNo=outTradeNo,
                outRequestNo=reqStuck,
                refundReason="超期未决巡检测试",
                alipayClient=self.fakeClient,
            )
            self.assertEqual(stuckRes.status, "PROCESSING")

            # 并发调用同单重试与查退款（统一锁序不死锁）
            self.fakeClient.refundQueryPayload = {"code": "10000"}
            await asyncio.gather(
                refundWebPayOrder(
                    engine,
                    outTradeNo=outTradeNo,
                    outRequestNo=reqStuck,
                    refundReason="并发重试测试",
                    alipayClient=self.fakeClient,
                ),
                queryWebPayRefund(
                    engine,
                    outTradeNo=outTradeNo,
                    outRequestNo=reqStuck,
                    alipayClient=self.fakeClient,
                ),
            )

            # 巡检发现超期且状态不明 -> 转 TIMEOUT_PENDING（积分仍预扣），且阻止同一订单再发新退款
            await recoverPendingRefunds(
                engine,
                minAgeSeconds=0,
                maxAgeSeconds=0,
                alipayClient=self.fakeClient,
            )
            async with engine.connect() as connection:
                stuckRow = (
                    await connection.execute(select(paymentRefunds).where(paymentRefunds.c.outRequestNo == reqStuck))
                ).one()
                self.assertEqual(stuckRow.status, "TIMEOUT_PENDING")
                accAfterStuck = (
                    await connection.execute(select(userPointAccounts).where(userPointAccounts.c.userId == userId))
                ).mappings().one()
                self.assertEqual(int(accAfterStuck["purchasedBalance"]), 0)

            with self.assertRaises(PaymentServiceError) as blockCtx:
                await refundWebPayOrder(
                    engine,
                    outTradeNo=outTradeNo,
                    refundReason="超期未决期间禁止重复退款",
                    alipayClient=self.fakeClient,
                )
            self.assertEqual(blockCtx.exception.statusCode, 409)
            self.assertEqual(blockCtx.exception.code, "REFUND_RECONCILE_REQUIRED")

            # TIMEOUT_PENDING 后续查到明确 REFUND_FAIL -> 正常退回预扣的 10 积分，且返回体与数据库完全一致
            self.fakeClient.refundQueryPayload = {
                "code": "10000",
                "out_trade_no": outTradeNo,
                "out_request_no": reqStuck,
                "refund_status": "REFUND_FAIL",
                "sub_msg": "通道最终失败",
            }
            timeoutFailRes = await queryWebPayRefund(
                engine,
                outTradeNo=outTradeNo,
                outRequestNo=reqStuck,
                alipayClient=self.fakeClient,
            )
            self.assertEqual(timeoutFailRes.refundStatus, "FAILED")
            self.assertEqual(timeoutFailRes.pointsDeducted, 0)
            async with engine.connect() as connection:
                accAfterTimeoutFail = (
                    await connection.execute(select(userPointAccounts).where(userPointAccounts.c.userId == userId))
                ).mappings().one()
                self.assertEqual(int(accAfterTimeoutFail["purchasedBalance"]), 10)
        finally:
            await engine.dispose()

    async def testAdminDynamicMinCustomRechargePoints(self) -> None:
        """后台动态调整自定义充值最低积分后，套餐接口与建单校验立即生效并记录审计日志。"""
        from app.admin.adminAuth import PublicAdmin, adminPasswordHasher
        from app.admin.adminTables import adminAccounts, adminAuditLogs
        from app.points.pointService import initializeUserPointsInTx
        from app.payments.paymentService import (
            getAdminPaymentSwitch,
            getRechargePackagesConfig,
            updateAdminPaymentSwitch,
        )

        engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
        adminId = uuid4()
        userId = uuid4()
        admin = PublicAdmin(adminId=adminId, username=f"adm_min_{adminId.hex[:8]}", displayName="最低充值测试管理员")
        originalView = None
        try:
            originalView = await getAdminPaymentSwitch(engine, alipayClient=self.fakeClient)
            async with engine.begin() as connection:
                await connection.execute(insert(adminAccounts).values(
                    adminId=adminId,
                    username=admin.username,
                    passwordHash=adminPasswordHasher.hash("AdminPass123!"),
                    displayName=admin.displayName,
                    isActive=True,
                ))
                await connection.execute(insert(users).values(
                    userId=userId,
                    username=f"usr_min_{userId.hex[:8]}",
                    passwordHash="x",
                    isActive=True,
                ))
                await initializeUserPointsInTx(connection, userId=userId)

            # 管理员将自定义充值最低积分调为 2 积分（¥0.20）并确保支付开关开启
            updated = await updateAdminPaymentSwitch(
                engine,
                enabled=True,
                minCustomRechargePoints=2,
                reason="联调阶段将自定义最低充值调整为2积分",
                admin=admin,
                requestId=str(uuid4()),
                alipayClient=self.fakeClient,
            )
            self.assertEqual(updated.minCustomPoints, 2)

            packages = await getRechargePackagesConfig(engine, alipayClient=self.fakeClient)
            self.assertEqual(packages.minCustomPoints, 2)

            # 低于新下限（1 积分）必须被 422 拒绝
            with self.assertRaises(PaymentServiceError) as lowCtx:
                await createRechargeOrder(
                    engine,
                    userId=userId,
                    packageCode="custom",
                    customPoints=1,
                    idempotencyKey=f"min-low-{uuid4().hex[:8]}",
                    alipayClient=self.fakeClient,
                )
            self.assertEqual(lowCtx.exception.statusCode, 422)
            self.assertEqual(lowCtx.exception.code, "INVALID_CUSTOM_POINTS")

            # 等于新下限（2 积分 = ¥0.20）正常建单
            created = await createRechargeOrder(
                engine,
                userId=userId,
                packageCode="custom",
                customPoints=2,
                idempotencyKey=f"min-ok-{uuid4().hex[:8]}",
                alipayClient=self.fakeClient,
            )
            self.assertEqual(created.order.pointsToGrant, 2)
            self.assertEqual(created.order.totalAmount, "0.20")

            async with engine.connect() as connection:
                auditRow = (await connection.execute(
                    select(adminAuditLogs)
                    .where(
                        adminAuditLogs.c.adminId == adminId,
                        adminAuditLogs.c.action == "paymentSwitchUpdate",
                    )
                    .order_by(adminAuditLogs.c.createdAt.desc())
                )).mappings().first()
                self.assertIsNotNone(auditRow)
                self.assertEqual(auditRow["afterValue"]["minCustomRechargePoints"], 2)
        finally:
            if originalView is not None:
                await updateAdminPaymentSwitch(
                    engine,
                    enabled=originalView.switchEnabled,
                    minCustomRechargePoints=originalView.minCustomPoints,
                    reason="测试结束恢复原始支付配置",
                    admin=admin,
                    requestId=str(uuid4()),
                    alipayClient=self.fakeClient,
                )
            async with engine.begin() as connection:
                await connection.execute(delete(paymentOrders).where(paymentOrders.c.userId == userId))
                await connection.execute(delete(userPointAccounts).where(userPointAccounts.c.userId == userId))
                await connection.execute(delete(users).where(users.c.userId == userId))
                await connection.execute(delete(adminAuditLogs).where(adminAuditLogs.c.adminId == adminId))
                await connection.execute(delete(adminAccounts).where(adminAccounts.c.adminId == adminId))
            await engine.dispose()
