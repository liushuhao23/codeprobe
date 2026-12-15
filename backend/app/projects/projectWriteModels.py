"""批量新建与单条更新的公开请求和响应契约。"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

ProjectName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00]+$")]
ResumeName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00]+$")]
ProjectText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000, pattern=r"^[^\x00]+$")]


def normalizeTechStack(value: str) -> str | None:
    """把空技术栈转换成数据库空值。"""
    return value or None


TechStack = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=1000, pattern=r"^[^\x00]*$"),
    AfterValidator(normalizeTechStack),
]


class ProjectCreateInput(BaseModel):
    """只接受用户确认后的五项内容，拒绝客户端传入归属或原始粘贴文本。"""

    model_config = ConfigDict(extra="forbid")
    projectName: ProjectName
    projectDescription: ProjectText
    techStack: TechStack | None = None
    workContent: ProjectText
    workResults: ProjectText


class ProjectBatchInput(BaseModel):
    """限制单次批量体积，所有成员在写入前完成校验；可选附带简历版本元数据。"""

    model_config = ConfigDict(extra="forbid")
    projects: Annotated[list[ProjectCreateInput], Field(min_length=1, max_length=50)]
    resumeName: ResumeName | None = None
    sourceType: Literal["resumeImport", "manual"] | None = None


class ProjectUpdateInput(BaseModel):
    """省略字段保持不变；只有技术栈允许显式清空。"""

    model_config = ConfigDict(extra="forbid")
    expectedRevision: Annotated[int, Field(strict=True, ge=1, le=2147483647)]
    projectName: ProjectName | None = None
    projectDescription: ProjectText | None = None
    techStack: TechStack | None = None
    workContent: ProjectText | None = None
    workResults: ProjectText | None = None

    @model_validator(mode="after")
    def validateChanges(self):
        """拒绝空更新和必填字段的显式空值。"""
        fields = self.model_fields_set - {"expectedRevision"}
        if not fields:
            raise ValueError("请至少提交一个需要修改的字段。")
        if any(getattr(self, field) is None for field in fields - {"techStack"}):
            raise ValueError("必填字段不能清空。")
        return self


class ProjectWriteResult(BaseModel):
    """向客户端返回后续更新所需的项目标识与修订号。"""

    projectId: UUID
    revision: int


class ProjectBatchResult(BaseModel):
    """返回与提交顺序一致的新建项目标识及可选的新建简历版本标识。"""

    projects: list[ProjectWriteResult]
    resumeId: UUID | None = None
