"""项目技术声明提取与读取的公开契约与模型输出结构。"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ClaimSourceField = Literal["projectDescription", "techStack", "workContent", "workResults"]
ClaimSourceType = Literal["extracted", "inferred", "userAdded"]
ClaimStatus = Literal["pending", "confirmed", "excluded"]

ClaimText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=300, pattern=r"^[^\x00]+$")]
KnowledgePoint = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[^\x00]+$")]


class ClaimDraftItem(BaseModel):
    """单条候选声明的模型结构化输出，要求提供来源字段和逐字原文片段。"""

    model_config = ConfigDict(strict=True, extra="forbid")
    claimText: Annotated[str, Field(min_length=4, max_length=300)]
    sourceField: ClaimSourceField
    evidenceQuote: Annotated[str, Field(min_length=2, max_length=1000)]
    knowledgePoints: Annotated[list[Annotated[str, Field(min_length=1, max_length=60)]], Field(min_length=1, max_length=5)]


class ClaimModelDraft(BaseModel):
    """单次项目声明提取返回的最小可考察声明集合。"""

    model_config = ConfigDict(strict=True, extra="forbid")
    claims: Annotated[list[ClaimDraftItem], Field(max_length=8)]


class ProjectClaimItem(BaseModel):
    """面向前端与会话计划的单条持久化技术声明。"""

    claimId: UUID
    projectRevision: int
    claimText: str
    sourceType: ClaimSourceType
    sourceField: ClaimSourceField | None
    evidenceQuote: str | None
    knowledgePoints: list[str]
    status: ClaimStatus
    sortOrder: int
    updatedAt: datetime


class ProjectClaimsResult(BaseModel):
    """项目当前修订下的技术声明列表与就绪摘要。"""

    projectId: UUID
    projectRevision: int
    status: Literal["ready", "extracting", "empty"]
    confirmedCount: int
    claims: list[ProjectClaimItem]


class ClaimExtractionInput(BaseModel):
    """显式触发声明提取时的请求参数。"""

    model_config = ConfigDict(extra="forbid")
    expectedRevision: Annotated[int, Field(strict=True, ge=1, le=2147483647)] | None = None
    force: bool = False
