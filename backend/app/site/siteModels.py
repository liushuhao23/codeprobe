"""站点配置的公开响应模型与后台管理模型。"""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator


class PublicSiteSettingsView(BaseModel):
    """用户端公开读取的站点基础配置。"""

    siteName: str
    updatedAt: datetime | None = None


class AdminSiteSettingsView(BaseModel):
    """运营后台展示与编辑使用的站点基础配置（含乐观锁版本号）。"""

    siteName: str
    version: int
    updatedAt: datetime | None = None


class AdminSiteSettingsUpdateInput(BaseModel):
    """运营后台修改网页项目名称的请求体。"""

    model_config = ConfigDict(extra="forbid")
    expectedVersion: Annotated[int, Field(ge=1)]
    siteName: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=240)]

    @field_validator("siteName")
    @classmethod
    def checkSiteNameSingleLine(cls, value: str) -> str:
        """禁止控制字符与换行符，保证页面标题和导航栏单行显示安全。"""
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("项目名称不能包含换行或控制字符。")
        return value
