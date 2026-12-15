"""简历候选项目和模型原文引用的接口契约。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

ResumeField = Literal["projectDescription", "techStack", "workContent", "workResults"]


class ResumeExcerpt(BaseModel):
    """模型只能引用本次输入中的一个文本块。"""

    model_config = ConfigDict(strict=True, extra="forbid")
    blockId: Annotated[int, Field(ge=1)]
    quote: Annotated[str, Field(min_length=1, max_length=3000)]


class ResumeProjectDraft(BaseModel):
    """候选标题定位项目，字段分别提供原文引用。"""

    model_config = ConfigDict(strict=True, extra="forbid")
    title: ResumeExcerpt
    projectDescription: Annotated[list[ResumeExcerpt], Field(max_length=40)]
    techStack: Annotated[list[ResumeExcerpt], Field(max_length=40)]
    workContent: Annotated[list[ResumeExcerpt], Field(max_length=40)]
    workResults: Annotated[list[ResumeExcerpt], Field(max_length=40)]


class ResumeModelDraft(BaseModel):
    """模型可返回零个或多个候选，不允许直接生成保存数据。"""

    model_config = ConfigDict(strict=True, extra="forbid")
    projects: Annotated[list[ResumeProjectDraft], Field(max_length=30)]


class ResumeReviewExcerpt(BaseModel):
    """能找到原文，但不能自动归属的片段；不绑定项目。"""

    page: int
    text: str


class ResumeProject(BaseModel):
    """前端可勾选和编辑的草稿；不包含入库标识。"""

    projectName: str
    projectDescription: str | None
    techStack: list[str]
    workContent: str | None
    workResults: str | None
    titlePage: int
    reviewFields: list[ResumeField]


class ResumeParseResult(BaseModel):
    """受限的识别结果；不返回整份简历。"""

    status: Literal["recognized", "partial", "noProject"]
    projects: list[ResumeProject]
    unreadablePages: list[int]
    ocrTimedOutPages: list[int]
    layoutReviewPages: list[int]
    unassigned: list[ResumeReviewExcerpt]
