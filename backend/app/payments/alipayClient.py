"""支付宝官方 Python SDK 调用与验签适配器。

严格遵循 SDK 规则：
1. 页面下单 `alipay.trade.page.pay` 必须使用 `page_execute(request, http_method="POST")`。
2. 交易查询、退款、退款查询、关闭使用 `execute(request)`。
3. 异步通知与同步回跳验签直接封装 `alipay.aop.api.util.SignatureUtils` 的 `get_sign_content` 与 `verify_with_rsa`。
"""

from json import JSONDecodeError, loads
from os import environ
from typing import Any

from alipay.aop.api.AlipayClientConfig import AlipayClientConfig
from alipay.aop.api.DefaultAlipayClient import DefaultAlipayClient
from alipay.aop.api.domain.AlipayTradeCloseModel import AlipayTradeCloseModel
from alipay.aop.api.domain.AlipayTradeFastpayRefundQueryModel import AlipayTradeFastpayRefundQueryModel
from alipay.aop.api.domain.AlipayTradePagePayModel import AlipayTradePagePayModel
from alipay.aop.api.domain.AlipayTradeQueryModel import AlipayTradeQueryModel
from alipay.aop.api.domain.AlipayTradeRefundModel import AlipayTradeRefundModel
from alipay.aop.api.request.AlipayTradeCloseRequest import AlipayTradeCloseRequest
from alipay.aop.api.request.AlipayTradeFastpayRefundQueryRequest import AlipayTradeFastpayRefundQueryRequest
from alipay.aop.api.request.AlipayTradePagePayRequest import AlipayTradePagePayRequest
from alipay.aop.api.request.AlipayTradeQueryRequest import AlipayTradeQueryRequest
from alipay.aop.api.request.AlipayTradeRefundRequest import AlipayTradeRefundRequest
from alipay.aop.api.util.SignatureUtils import get_sign_content, verify_with_rsa

from app.payments.alipayConfig import AlipayRuntimeConfig

tradeStatusMap = {
    "TRADE_SUCCESS": "PAID",
    "TRADE_FINISHED": "PAID",
    "WAIT_BUYER_PAY": "PENDING_PAYMENT",
    "TRADE_CLOSED": "CLOSED",
}


class AlipayGatewayError(RuntimeError):
    """支付宝网关通信、验签或响应解析失败。"""


def mapTradeStatus(tradeStatus: str | None) -> str:
    """将支付宝 trade_status 显式映射为本地业务状态。"""
    if not tradeStatus:
        return "UNKNOWN"
    return tradeStatusMap.get(tradeStatus, "UNKNOWN")


def parseGatewayPayload(rawResponse: str, responseKey: str) -> dict[str, Any]:
    """解析 SDK execute 返回的 JSON 内容（兼容已解包与外层包裹两种结构）。"""
    try:
        parsed = loads(rawResponse)
    except (TypeError, JSONDecodeError) as error:
        raise AlipayGatewayError("支付宝网关返回了非法的 JSON 响应。") from error
    if not isinstance(parsed, dict):
        raise AlipayGatewayError("支付宝网关响应格式异常。")
    if responseKey in parsed and isinstance(parsed[responseKey], dict):
        return parsed[responseKey]
    return parsed


def verifyAlipaySignature(params: dict[str, str], alipayPublicKey: str, charset: str = "utf-8") -> bool:
    """使用官方 SDK SignatureUtils 校验支付宝 RSA2 签名。"""
    sign = params.get("sign")
    if not sign:
        return False
    signType = params.get("sign_type")
    if signType and signType != "RSA2":
        return False

    unsignedParams = {
        key: value
        for key, value in params.items()
        if key not in ("sign", "sign_type") and value is not None and value != ""
    }
    if not unsignedParams:
        return False

    signContent = get_sign_content(unsignedParams)
    try:
        return bool(verify_with_rsa(alipayPublicKey, signContent.encode(charset), sign))
    except Exception:
        return False


class AlipayWebPayClient:
    """封装支付宝 AI 网页应用收款全部服务端接口。"""

    def __init__(self, runtimeConfig: AlipayRuntimeConfig) -> None:
        self.runtimeConfig = runtimeConfig
        clientConfig = AlipayClientConfig()
        clientConfig.server_url = runtimeConfig.gatewayUrl
        clientConfig.app_id = runtimeConfig.appId
        clientConfig.app_private_key = runtimeConfig.appPrivateKey
        clientConfig.alipay_public_key = runtimeConfig.alipayPublicKey
        clientConfig.charset = runtimeConfig.charset
        clientConfig.sign_type = runtimeConfig.signType
        try:
            sdkTimeout = max(3, int(environ.get("ALIPAY_GATEWAY_TIMEOUT_SECONDS", "15").strip() or "15"))
        except ValueError:
            sdkTimeout = 15
        clientConfig.timeout = sdkTimeout
        self.sdkClient = DefaultAlipayClient(alipay_client_config=clientConfig)

    def createPagePayForm(
        self,
        *,
        outTradeNo: str,
        totalAmount: str,
        subject: str,
        returnUrl: str | None = None,
        notifyUrl: str | None = None,
    ) -> str:
        """调用 alipay.trade.page.pay 并返回可渲染自动提交的 HTML 表单。"""
        request = AlipayTradePagePayRequest()
        resolvedReturnUrl = returnUrl if returnUrl is not None else self.runtimeConfig.returnUrl
        if resolvedReturnUrl:
            request.return_url = resolvedReturnUrl
        resolvedNotifyUrl = notifyUrl if notifyUrl is not None else self.runtimeConfig.notifyUrl
        if resolvedNotifyUrl:
            request.notify_url = resolvedNotifyUrl

        model = AlipayTradePagePayModel()
        model.out_trade_no = outTradeNo
        model.total_amount = totalAmount
        model.subject = subject
        model.product_code = "FAST_INSTANT_TRADE_PAY"
        request.biz_model = model

        # 网站支付必须使用 page_execute，严禁使用 execute。
        return self.sdkClient.page_execute(request, http_method="POST")

    def queryTrade(self, *, outTradeNo: str | None = None, tradeNo: str | None = None) -> dict[str, Any]:
        """调用 alipay.trade.query 查询交易状态。"""
        request = AlipayTradeQueryRequest()
        model = AlipayTradeQueryModel()
        if tradeNo:
            model.trade_no = tradeNo
        elif outTradeNo:
            model.out_trade_no = outTradeNo
        request.biz_model = model
        try:
            raw = self.sdkClient.execute(request)
        except Exception as error:
            raise AlipayGatewayError(f"交易查询调用失败：{type(error).__name__}") from error
        return parseGatewayPayload(raw, "alipay_trade_query_response")

    def refundTrade(
        self,
        *,
        outTradeNo: str | None = None,
        tradeNo: str | None = None,
        refundAmount: str,
        outRequestNo: str,
        refundReason: str | None = None,
    ) -> dict[str, Any]:
        """调用 alipay.trade.refund 发起退款。"""
        request = AlipayTradeRefundRequest()
        model = AlipayTradeRefundModel()
        if tradeNo:
            model.trade_no = tradeNo
        elif outTradeNo:
            model.out_trade_no = outTradeNo
        model.refund_amount = refundAmount
        model.out_request_no = outRequestNo
        if refundReason:
            model.refund_reason = refundReason
        request.biz_model = model
        try:
            raw = self.sdkClient.execute(request)
        except Exception as error:
            raise AlipayGatewayError(f"退款接口调用失败：{type(error).__name__}") from error
        return parseGatewayPayload(raw, "alipay_trade_refund_response")

    def queryRefund(
        self,
        *,
        outRequestNo: str,
        outTradeNo: str | None = None,
        tradeNo: str | None = None,
    ) -> dict[str, Any]:
        """调用 alipay.trade.fastpay.refund.query 查询退款结果。"""
        request = AlipayTradeFastpayRefundQueryRequest()
        model = AlipayTradeFastpayRefundQueryModel()
        model.out_request_no = outRequestNo
        if tradeNo:
            model.trade_no = tradeNo
        elif outTradeNo:
            model.out_trade_no = outTradeNo
        request.biz_model = model
        try:
            raw = self.sdkClient.execute(request)
        except Exception as error:
            raise AlipayGatewayError(f"退款查询调用失败：{type(error).__name__}") from error
        return parseGatewayPayload(raw, "alipay_trade_fastpay_refund_query_response")

    def closeTrade(self, *, outTradeNo: str | None = None, tradeNo: str | None = None) -> dict[str, Any]:
        """调用 alipay.trade.close 关闭未支付交易。"""
        request = AlipayTradeCloseRequest()
        model = AlipayTradeCloseModel()
        if tradeNo:
            model.trade_no = tradeNo
        elif outTradeNo:
            model.out_trade_no = outTradeNo
        request.biz_model = model
        try:
            raw = self.sdkClient.execute(request)
        except Exception as error:
            raise AlipayGatewayError(f"关闭交易调用失败：{type(error).__name__}") from error
        return parseGatewayPayload(raw, "alipay_trade_close_response")

    def verifyNotifySignature(self, params: dict[str, str]) -> bool:
        """校验支付宝异步通知或同步回跳参数签名。"""
        return verifyAlipaySignature(params, self.runtimeConfig.alipayPublicKey, self.runtimeConfig.charset)
