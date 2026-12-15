"""项目识别请求和原文候选字段。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

ProjectParseStatus = Literal["recognized", "noProject", "multipleProjects"]


class ProjectParseInput(BaseModel):
    """只接受本次粘贴文本，不接受账号或项目 ID。"""

    model_config = ConfigDict(strict=True, extra="forbid")

    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]


class ProjectParseResult(BaseModel):
    """待用户确认的原文片段，不表示项目已保存或成果已验证。"""

    model_config = ConfigDict(strict=True, extra="forbid")

    status: ProjectParseStatus
    projectName: str | None
    projectDescription: str | None
    techStack: list[str]
    workContent: str | None
    workResults: str | None


class ProjectExcerptDraft(BaseModel):
    """模型内部契约：长字段允许提供多段可分别核对的原文证据。"""

    model_config = ConfigDict(strict=True, extra="forbid")

    status: ProjectParseStatus
    projectName: str | None
    projectDescription: list[str]
    techStack: list[str]
    workContent: list[str]
    workResults: list[str]
