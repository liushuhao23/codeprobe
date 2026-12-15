"""支付宝 AI 网页应用收款 HTTP 请求、充值档位与响应模型。"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from re import fullmatch
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

minCustomPoints = 10
maxCustomPoints = 100000
customPointsStep = 1
customPackageCode = "custom"

PaymentIdempotencyKey = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=8, max_length=128, pattern=r"^[a-zA-Z0-9._:-]+$"),
]


@dataclass(frozen=True, slots=True)
class RechargePackageSpec:
    """服务端锁定的积分充值档位定义（按 ¥1 = 10 积分换算）。"""

    packageCode: str
    label: str
    amountYuan: str
    points: int
    subject: str
    recommended: bool = False


rechargePackages: tuple[RechargePackageSpec, ...] = (
    RechargePackageSpec(
        packageCode="pack10",
        label="体验充值",
        amountYuan="1.00",
        points=10,
        subject="CodeProbe 10 积分充值",
    ),
    RechargePackageSpec(
        packageCode="pack100",
        label="标准充值",
        amountYuan="10.00",
        points=100,
        subject="CodeProbe 100 积分充值",
        recommended=True,
    ),
    RechargePackageSpec(
        packageCode="pack300",
        label="进阶充值",
        amountYuan="30.00",
        points=300,
        subject="CodeProbe 300 积分充值",
    ),
    RechargePackageSpec(
        packageCode="pack500",
        label="尊享充值",
        amountYuan="50.00",
        points=500,
        subject="CodeProbe 500 积分充值",
    ),
)
rechargePackageMap: dict[str, RechargePackageSpec] = {item.packageCode: item for item in rechargePackages}


def normalizeYuanAmount(value: str | Decimal | int | float) -> str:
    """将金额规范化为精确两位小数的字符串，禁止使用浮点直接运算。"""
    textValue = str(value).strip()
    if not fullmatch(r"\d+(?:\.\d{1,2})?", textValue):
        raise ValueError("金额格式必须为正数且最多保留两位小数。")
    try:
        amount = Decimal(textValue)
    except InvalidOperation as error:
        raise ValueError("金额格式无效。") from error
    if amount < Decimal("0.01") or amount > Decimal("100000000.00"):
        raise ValueError("金额必须在 0.01 至 100000000.00 元之间。")
    return f"{amount:.2f}"


def sanitizeReturnPath(value: str | None) -> str | None:
    """仅允许站内相对路径，防止开放重定向漏洞。"""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not cleaned.startswith("/") or cleaned.startswith("//") or "\\" in cleaned:
        raise ValueError("回跳路径必须为站内相对路径。")
    if len(cleaned) > 256:
        raise ValueError("回跳路径过长。")
    return cleaned


class RechargePackageView(BaseModel):
    """公开展示的充值档位信息。"""

    packageCode: str
    label: str
    amountYuan: str
    points: int
    recommended: bool = False


class RechargePackagesResponse(BaseModel):
    """在线充值配置与档位列表响应。"""

    enabled: bool
    env: str
    pointsPerYuan: int
    minCustomPoints: int = minCustomPoints
    maxCustomPoints: int = maxCustomPoints
    customPointsStep: int = customPointsStep
    packages: list[RechargePackageView]


class CreateWebPayOrderRequest(BaseModel):
    """用户端创建积分充值订单请求：固定档位或自定义整元积分，金额均由服务端锁定。"""

    model_config = ConfigDict(extra="forbid")
    packageCode: str = Field(min_length=2, max_length=32)
    customPoints: int | None = Field(default=None)
    idempotencyKey: PaymentIdempotencyKey
    returnPath: str | None = Field(default=None, max_length=256)

    @field_validator("packageCode")
    @classmethod
    def validatePackageCode(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned != customPackageCode and cleaned not in rechargePackageMap:
            raise ValueError("不支持的充值档位。")
        return cleaned

    @field_validator("returnPath")
    @classmethod
    def validateReturnPath(cls, value: str | None) -> str | None:
        return sanitizeReturnPath(value)

    @model_validator(mode="after")
    def validateCustomPoints(self) -> "CreateWebPayOrderRequest":
        if self.packageCode == customPackageCode:
            if self.customPoints is None:
                raise ValueError("自定义充值必须填写积分数量。")
            if self.customPoints < 1 or self.customPoints > maxCustomPoints:
                raise ValueError(f"自定义充值积分必须在 1 至 {maxCustomPoints} 之间。")
        elif self.customPoints is not None:
            raise ValueError("固定充值档位不需要传入自定义积分数量。")
        return self


class PaymentOrderView(BaseModel):
    """商户本地支付订单视图。"""

    orderId: str
    outTradeNo: str
    userId: str | None = None
    packageCode: str | None = None
    pointsToGrant: int = 0
    subject: str
    totalAmount: str
    refundedAmount: str
    status: str
    alipayTradeStatus: str | None = None
    tradeNo: str | None = None
    returnUrl: str | None = None
    returnPath: str | None = None
    grantedLedgerId: str | None = None
    creditedAt: datetime | None = None
    paidAt: datetime | None = None
    closedAt: datetime | None = None
    createdAt: datetime


class PaymentOrderListResponse(BaseModel):
    """用户本人充值订单列表。"""

    orders: list[PaymentOrderView]


class CreateWebPayOrderResponse(BaseModel):
    """创建网页支付订单响应，返回可渲染并自动提交的 HTML 支付表单。"""

    order: PaymentOrderView
    paymentHtml: str


class QueryWebPayOrderResponse(BaseModel):
    """交易查询结果响应。"""

    order: PaymentOrderView
    businessState: str
    alipayTradeStatus: str | None = None
    tradeNo: str | None = None
    totalAmount: str | None = None
    pointsCredited: bool = False
    subCode: str | None = None
    subMsg: str | None = None


class CloseWebPayOrderResponse(BaseModel):
    """关闭交易结果响应。"""

    order: PaymentOrderView
    closed: bool
    subCode: str | None = None
    subMsg: str | None = None


class RefundWebPayOrderRequest(BaseModel):
    """管理员发起整笔全额退款请求（退款金额由服务端锁定为原订单实付金额）。"""

    model_config = ConfigDict(extra="forbid")
    refundAmount: str | None = Field(default=None, description="可选校验字段；若传入必须等于原订单实付金额")
    outRequestNo: str | None = Field(default=None, min_length=6, max_length=64)
    refundReason: str = Field(default="管理员发起退款", min_length=2, max_length=200)

    @field_validator("refundAmount", mode="before")
    @classmethod
    def validateRefundAmount(cls, value: str | Decimal | int | float | None) -> str | None:
        if value is None or str(value).strip() == "":
            return None
        return normalizeYuanAmount(value)

    @field_validator("refundReason")
    @classmethod
    def trimRefundReason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("退款原因至少需要 2 个字符。")
        return cleaned


class RefundWebPayOrderResponse(BaseModel):
    """申请退款响应。"""

    outTradeNo: str
    outRequestNo: str
    refundAmount: str
    pointsDeducted: int = 0
    status: str
    fundChange: str | None = None
    needRefundQuery: bool
    subCode: str | None = None
    subMsg: str | None = None


class QueryWebPayRefundResponse(BaseModel):
    """退款查询响应。"""

    outTradeNo: str
    outRequestNo: str
    refundStatus: str
    refundAmount: str | None = None
    totalAmount: str | None = None
    pointsDeducted: int = 0
    subCode: str | None = None
    subMsg: str | None = None


class PaymentRefundRecordView(BaseModel):
    """单笔退款记录视图（运营后台查看）。"""

    refundId: str
    outRequestNo: str
    refundAmount: str
    pointsDeducted: int
    refundReason: str | None = None
    status: str
    fundChange: str | None = None
    deductLedgerId: str | None = None
    revertLedgerId: str | None = None
    createdAt: datetime
    updatedAt: datetime


class AdminPaymentOrderItem(BaseModel):
    """运营后台支付订单列表项，包含归属用户名与退款明细。"""

    order: PaymentOrderView
    username: str | None = None
    userPurchasedBalance: int | None = None
    refundableAmount: str
    hasProcessingRefund: bool
    refunds: list[PaymentRefundRecordView]


class AdminPaymentOrderListResponse(BaseModel):
    """运营后台支付订单列表响应。"""

    orders: list[AdminPaymentOrderItem]
    total: int
    page: int
    pageSize: int


class AdminReconcileRefundRequest(BaseModel):
    """管理员对异常退款单执行人工核对结单的请求。"""

    model_config = ConfigDict(extra="forbid")
    resolution: Literal["confirmSuccess", "confirmFailed"]
    reason: str = Field(min_length=2, max_length=200)

    @field_validator("reason")
    @classmethod
    def trimReason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("核对说明至少需要 2 个字符。")
        return cleaned


class AdminReconcileRefundResponse(BaseModel):
    """管理员人工核对结单响应。"""

    outTradeNo: str
    outRequestNo: str
    refundStatus: str
    orderStatus: str
    pointsReverted: int = 0
    note: str = ""


class AdminPaymentSwitchView(BaseModel):
    """运营后台在线支付开关与最低自定义充值配置视图。"""

    switchEnabled: bool
    envConfigured: bool
    effectiveEnabled: bool
    env: str
    minCustomPoints: int = minCustomPoints
    updatedAt: datetime | None = None


class AdminPaymentSwitchUpdateInput(BaseModel):
    """运营后台更新在线支付开关或自定义充值最低积分请求。"""

    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    minCustomPoints: int | None = Field(default=None, ge=1, le=maxCustomPoints)
    reason: str = Field(min_length=2, max_length=200)

    @field_validator("reason")
    @classmethod
    def trimReason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("变更原因至少需要 2 个字符。")
        return cleaned

    @model_validator(mode="after")
    def validateAtLeastOneField(self) -> "AdminPaymentSwitchUpdateInput":
        if self.enabled is None and self.minCustomPoints is None:
            raise ValueError("请至少提供支付开关或自定义充值最低积分中的一项配置。")
        return self
