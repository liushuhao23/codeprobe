"""运营后台请求与响应 Pydantic 模型（严格分离用户管理与积分管理，绝不返回用户正文内容）。"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.points.pointModels import DiscountType, PointIdempotencyKey

AdminBucket = Literal["bonus", "purchased"]


class AdminLoginInput(BaseModel):
    """管理员登录请求体。"""

    model_config = ConfigDict(extra="forbid")
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=32)]
    password: Annotated[str, StringConstraints(min_length=8, max_length=128)]


# ---------- 一、用户管理模型（不含积分写操作，不含简历/项目/问答正文） ----------

class AdminUserSummary(BaseModel):
    """用户管理列表中的单条普通用户基础信息。"""

    userId: UUID
    username: str
    isActive: bool
    projectCount: int
    sessionCount: int
    createdAt: datetime


class AdminUserListResult(BaseModel):
    """分页用户管理列表。"""

    items: list[AdminUserSummary]
    total: int
    page: int
    pageSize: int


class AdminUserDetail(BaseModel):
    """单个普通用户管理详情（只含统计元数据与状态，不含正文）。"""

    userId: UUID
    username: str
    isActive: bool
    projectCount: int
    sessionCount: int
    completedSessionCount: int
    unlockedReportCount: int
    createdAt: datetime


class AdminUserStatusUpdateInput(BaseModel):
    """管理员启用或停用普通用户账号。"""

    model_config = ConfigDict(extra="forbid")
    isActive: bool
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=240)]


# ---------- 二、积分管理模型（账户与调分、定价配置、优惠活动） ----------

class AdminPointAccountItem(BaseModel):
    """积分管理视图下的用户双桶余额汇总。"""

    userId: UUID
    username: str
    isActive: bool
    totalBalance: int
    bonusBalance: int
    purchasedBalance: int
    updatedAt: datetime | None = None


class AdminPointAccountListResult(BaseModel):
    """分页积分账户列表。"""

    items: list[AdminPointAccountItem]
    total: int
    page: int
    pageSize: int


class AdminPointAdjustInput(BaseModel):
    """管理员人工发分或扣分（必填原因与幂等键，购买积分纠错必填关联订单号）。"""

    model_config = ConfigDict(extra="forbid")
    bucket: AdminBucket
    delta: int
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=240)]
    idempotencyKey: PointIdempotencyKey
    relatedOrderId: Annotated[str | None, StringConstraints(strip_whitespace=True, min_length=2, max_length=64)] = None

    @field_validator("delta")
    @classmethod
    def checkNonZeroDelta(cls, value: int) -> int:
        if value == 0:
            raise ValueError("调分变动值不能为 0。")
        if abs(value) > 100000:
            raise ValueError("单次调分幅度不能超过 100000 积分。")
        return value


class AdminPointAdjustResult(BaseModel):
    """人工调分结果。"""

    ledgerId: UUID
    userId: UUID
    bucket: AdminBucket
    delta: int
    bonusBalance: int
    purchasedBalance: int
    totalBalance: int
    idempotentReplay: bool = False


class AdminPointSettingsView(BaseModel):
    """积分基准定价配置视图。"""

    registerBonusPoints: int
    reportBasePoints: int
    pointsPerYuan: int
    version: int
    updatedAt: datetime | None = None


class AdminPointSettingsUpdateInput(BaseModel):
    """修改积分基准定价（带乐观锁 version；固定 ¥1=10 积分不可修改）。"""

    model_config = ConfigDict(extra="forbid")
    expectedVersion: Annotated[int, Field(ge=1)]
    registerBonusPoints: Annotated[int, Field(ge=0, le=100000)]
    reportBasePoints: Annotated[int, Field(ge=0, le=10000)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=240)]


class AdminCheckInSettingsView(BaseModel):
    """每日签到活动配置视图。"""

    checkInEnabled: bool
    checkInBasePoints: int
    checkInDay7Points: int
    checkInBonusCap: int
    weekTotalPoints: int
    updatedAt: datetime | None = None


class AdminCheckInSettingsUpdateInput(BaseModel):
    """修改每日签到开关、梯度分值与赠送积分封顶上限。"""

    model_config = ConfigDict(extra="forbid")
    checkInEnabled: bool
    checkInBasePoints: Annotated[int, Field(ge=0, le=100)]
    checkInDay7Points: Annotated[int, Field(ge=0, le=500)]
    checkInBonusCap: Annotated[int, Field(ge=0, le=100000)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=240)]


class AdminCampaignItem(BaseModel):
    """优惠活动视图。"""

    campaignId: UUID
    name: str
    description: str
    discountType: DiscountType
    discountValue: int
    startsAt: datetime
    endsAt: datetime
    isEnabled: bool
    maxUsesPerUser: int | None = None
    maxTotalUses: int | None = None
    usedCount: int
    version: int
    createdAt: datetime
    updatedAt: datetime


class AdminCampaignListResult(BaseModel):
    """优惠活动列表。"""

    items: list[AdminCampaignItem]


class AdminCampaignCreateInput(BaseModel):
    """新建优惠活动。"""

    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=240)] = ""
    discountType: DiscountType
    discountValue: Annotated[int, Field(ge=0, le=10000)]
    startsAt: datetime
    endsAt: datetime
    isEnabled: bool = True
    maxUsesPerUser: Annotated[int | None, Field(ge=1, le=10000)] = None
    maxTotalUses: Annotated[int | None, Field(ge=1, le=1000000)] = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=240)] = "创建优惠活动"


class AdminCampaignUpdateInput(BaseModel):
    """编辑或启停优惠活动（带乐观锁 version）。"""

    model_config = ConfigDict(extra="forbid")
    expectedVersion: Annotated[int, Field(ge=1)]
    name: Annotated[str | None, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)] = None
    description: Annotated[str | None, StringConstraints(strip_whitespace=True, max_length=240)] = None
    discountType: DiscountType | None = None
    discountValue: Annotated[int | None, Field(ge=0, le=10000)] = None
    startsAt: datetime | None = None
    endsAt: datetime | None = None
    isEnabled: bool | None = None
    maxUsesPerUser: Annotated[int | None, Field(ge=1, le=10000)] = None
    clearMaxUsesPerUser: bool = False
    maxTotalUses: Annotated[int | None, Field(ge=1, le=1000000)] = None
    clearMaxTotalUses: bool = False
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=240)]


# ---------- 三、全站 Token 看板与审计日志模型 ----------

class AdminUsageBucket(BaseModel):
    """按天、模型或业务环节聚合的 Token 统计桶。"""

    key: str
    calls: int
    promptTokens: int
    completionTokens: int
    totalTokens: int
    unknownCalls: int


class AdminUsageSummary(BaseModel):
    """全站北京时间 Token 消耗汇总视图。"""

    startDate: str
    endDate: str
    timezone: str = "Asia/Shanghai"
    totalCalls: int
    promptTokens: int
    completionTokens: int
    totalTokens: int
    unknownCalls: int
    byDay: list[AdminUsageBucket]
    byModel: list[AdminUsageBucket]
    byNode: list[AdminUsageBucket]


class AdminAuditLogItem(BaseModel):
    """单条运营操作审计日志。"""

    auditId: UUID
    adminId: UUID | None = None
    adminUsername: str
    action: str
    targetType: str
    targetId: str
    reason: str
    beforeValue: dict | None = None
    afterValue: dict | None = None
    requestId: str
    createdAt: datetime


class AdminAuditLogListResult(BaseModel):
    """分页审计日志列表。"""

    items: list[AdminAuditLogItem]
    total: int
    page: int
    pageSize: int
