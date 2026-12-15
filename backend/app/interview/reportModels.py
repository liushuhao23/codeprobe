"""证据诊断报告的公开响应契约与模型汇总结构定义。"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.interview.frontendRubric import SeniorityBand
from app.points.pointModels import ReportUnlockQuote

ReportMode = Literal["full", "fallback", "insufficient"]
CoverageStatus = Literal["adequate", "partial", "insufficient"]
FindingStatus = Literal["supported", "partial", "misconception", "unverified"]
# 确定性证据四档评级 + 覆盖不足中性档（对应前端展示：优 / 良 / 中 / 差 / 未验证）。
ReportGrade = Literal["excellent", "good", "fair", "poor", "unverified"]
ActionPriority = Literal["high", "medium", "consolidate"]
ReportAccessStatus = Literal[
    "notCompleted",
    "locked",
    "legacyReadyToGenerate",
    "generating",
    "ready",
    "insufficientCoverage",
    "deliveryFailed",
]


class ReportEvidenceItem(BaseModel):
    """经后端逐字核对通过的本场原始回答引证及字符位置。"""

    turnId: UUID
    turnNumber: int
    quote: str
    startOffset: int
    endOffset: int


class ReportAdviceDetail(BaseModel):
    """单主题结构化针对性提升建议：明确当前短板、补齐动作与复盘验证方式。"""

    gapDetail: str = ""
    actionStep: str = ""
    verifyMethod: str = ""


class ReportFindingItem(BaseModel):
    """单个考察主题的诊断结论、确定性评级、逐字证据与针对性建议。"""

    topicId: str
    criterionId: str
    criterionName: str
    claimText: str
    status: FindingStatus
    grade: ReportGrade = "unverified"
    rationale: str
    evidence: list[ReportEvidenceItem] = []
    missingReason: str | None = None
    openGaps: list[str] = []
    suggestion: str
    adviceDetail: ReportAdviceDetail = Field(default_factory=ReportAdviceDetail)


class ReportActionPlanItem(BaseModel):
    """带优先级的下一步针对性提升动作卡片。"""

    priority: ActionPriority
    title: str
    description: str


class ReportQuestionFinding(BaseModel):
    """单题的题干、已提交回答、评价与已核对引证。"""

    turnId: UUID
    turnNumber: int
    questionText: str
    answerText: str | None = None
    criterionName: str | None = None
    targetAngle: str | None = None
    status: FindingStatus
    rationale: str
    evidenceQuote: str | None = None
    gap: str | None = None
    gapResolvedByTurnNumber: int | None = None
    missingReason: Literal["skipped", "unanswered", "insufficientEvidence"] | None = None


class ReportSummaryBlock(BaseModel):
    """整场诊断的综合摘要与确定性四档评级，严禁使用主观百分制打分。"""

    overallGrade: ReportGrade = "unverified"
    gradeReason: str = ""
    headline: str
    overallSummary: str
    coverageNote: str
    strengths: list[str] = []
    riskGaps: list[str] = []
    nextActions: list[str] = []
    actionPlan: list[ReportActionPlanItem] = []


class ReportProjectSnapshot(BaseModel):
    """报告生成时锁定的项目与作答统计快照，不随项目后续修订变化。"""

    projectName: str
    techStack: str = ""
    stopReason: str | None = None
    answeredCount: int
    skippedCount: int
    totalTurns: int


class DiagnosisReportView(BaseModel):
    """面向前端展示的不可变证据诊断报告完整视图。"""

    reportId: UUID
    sessionId: UUID
    projectId: UUID
    resumeId: UUID | None = None
    projectRevision: int
    rubricVersion: str
    seniorityBand: SeniorityBand
    reportMode: ReportMode
    coverageStatus: CoverageStatus
    projectSnapshot: ReportProjectSnapshot
    summary: ReportSummaryBlock
    findings: list[ReportFindingItem]
    questionFindings: list[ReportQuestionFinding] = Field(default_factory=list)
    createdAt: datetime
    updatedAt: datetime


class ReportPreviewTopic(BaseModel):
    """未解锁态允许展示的考察主题摘要（不含评级、结论或建议）。"""

    topicId: str
    criterionName: str
    claimText: str


class ReportLockedPreview(BaseModel):
    """未解锁、生成中或失败态展示的受限基础信息。"""

    projectId: UUID
    projectName: str
    techStack: str = ""
    seniorityBand: SeniorityBand
    answeredCount: int
    skippedCount: int
    totalTurns: int
    topics: list[ReportPreviewTopic] = []


class ReportStatusResponse(BaseModel):
    """GET /api/v1/sessions/{sessionId}/report 严格只读状态契约（7 种状态）。"""

    sessionId: UUID
    status: ReportAccessStatus
    preview: ReportLockedPreview | None = None
    quote: ReportUnlockQuote | None = None
    operationId: UUID | None = None
    refundedPoints: int | None = None
    report: DiagnosisReportView | None = None


class ReportActionPlanDraft(BaseModel):
    """报告汇总模型生成的单条优先级提升路线建议。"""

    model_config = ConfigDict(strict=True, extra="forbid")
    priority: ActionPriority
    title: Annotated[str, Field(min_length=4, max_length=80)]
    description: Annotated[str, Field(min_length=8, max_length=260)]


class ReportTopicSynthesisItem(BaseModel):
    """报告汇总模型对单个已验证主题润色的理由与三段式针对性建议（无权修改状态或评级）。"""

    model_config = ConfigDict(strict=True, extra="forbid")
    topicId: Annotated[str, Field(min_length=1, max_length=64)]
    rationale: Annotated[str, Field(min_length=6, max_length=600)]
    suggestion: Annotated[str, Field(min_length=6, max_length=400)]
    gapDetail: Annotated[str, Field(min_length=4, max_length=240)]
    actionStep: Annotated[str, Field(min_length=6, max_length=300)]
    verifyMethod: Annotated[str, Field(min_length=6, max_length=260)]


class ReportSynthesisDraft(BaseModel):
    """报告汇总模型严格结构化输出；所有结论必须基于已核对的 findings，不得输出百分制评分。"""

    model_config = ConfigDict(strict=True, extra="forbid")
    headline: Annotated[str, Field(min_length=4, max_length=120)]
    overallSummary: Annotated[str, Field(min_length=12, max_length=800)]
    strengths: Annotated[list[Annotated[str, Field(min_length=4, max_length=200)]], Field(max_length=5)]
    riskGaps: Annotated[list[Annotated[str, Field(min_length=4, max_length=200)]], Field(max_length=5)]
    nextActions: Annotated[list[Annotated[str, Field(min_length=4, max_length=240)]], Field(min_length=1, max_length=5)]
    actionPlan: Annotated[list[ReportActionPlanDraft], Field(min_length=1, max_length=4)]
    topicNotes: Annotated[list[ReportTopicSynthesisItem], Field(max_length=8)]
