"""项目列表与详情的公开响应，不包含所属用户或其他内部字段。"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

ProjectClaimStatus = Literal["ready", "extracting", "empty"]


class ProjectListItem(BaseModel):
    """列表只展示识别和定位项目所需的信息。"""

    projectId: UUID
    projectName: str
    techStack: str | None
    updatedAt: datetime
    claimStatus: ProjectClaimStatus = "empty"


class ProjectListResult(BaseModel):
    """返回当前页与下一页游标，没有下一页时游标为空。"""

    projects: list[ProjectListItem]
    nextCursor: str | None


class ProjectDetail(ProjectListItem):
    """返回完整已保存字段及下次更新需要的修订号。"""

    projectDescription: str
    workContent: str
    workResults: str
    revision: int
    createdAt: datetime
