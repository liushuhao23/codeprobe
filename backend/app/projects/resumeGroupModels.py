"""简历版本分组列表与重命名的公开契约。"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.projects.projectReadModels import ProjectListItem
from app.projects.projectWriteModels import ResumeName


class ResumeGroupItem(BaseModel):
    """单份简历版本及其旗下项目摘要，不包含原 PDF 或个人身份信息。"""

    resumeId: UUID
    resumeName: str
    sourceType: Literal["resumeImport", "manual"]
    createdAt: datetime
    updatedAt: datetime
    projects: list[ProjectListItem]


class ResumeWorkspaceSummary(BaseModel):
    """当前账号跨全部简历版本与手动项目的全局工作台统计。"""

    totalProjects: int
    inProgressSessions: int
    reportCount: int


class ResumeWorkspaceResult(BaseModel):
    """按简历版本聚合的工作台视图；未归属历史与手动项目归入 manualProjects。"""

    resumes: list[ResumeGroupItem]
    manualProjects: list[ProjectListItem]
    summary: ResumeWorkspaceSummary


class ResumeRenameInput(BaseModel):
    """只允许更新简历版本显示名称。"""

    model_config = ConfigDict(extra="forbid")
    resumeName: ResumeName


class ResumeRenameResult(BaseModel):
    """返回重命名后的版本标识、名称与更新时间。"""

    resumeId: UUID
    resumeName: str
    updatedAt: datetime
