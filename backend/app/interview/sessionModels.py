"""诊断会话接口与按天 Token 统计接口的公开请求/响应契约。"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.interview.frontendRubric import SeniorityBand

IdempotencyKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=128, pattern=r"^[a-zA-Z0-9._:-]+$")]
AnswerText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000, pattern=r"^[^\x00]+$")]


class SessionCreateInput(BaseModel):
    """发起或自动恢复项目深度诊断的请求体。"""

    model_config = ConfigDict(extra="forbid")
    projectId: UUID
    seniorityBand: SeniorityBand = "mid_2_5"
    idempotencyKey: IdempotencyKey
    forceNew: bool = False


class SessionActionInput(BaseModel):
    """提交回答、跳过本题或提前结束的请求体。"""

    model_config = ConfigDict(extra="forbid")
    action: Literal["answer", "skip", "finish"]
    expectedVersion: Annotated[int, Field(strict=True, ge=1, le=2147483647)]
    idempotencyKey: IdempotencyKey
    questionId: UUID | None = None
    answerText: AnswerText | None = None

    @model_validator(mode="after")
    def validateActionPayload(self):
        """答题必须带题号与非空回答；跳过必须带题号。"""
        if self.action == "answer":
            if self.questionId is None or not self.answerText:
                raise ValueError("提交回答时必须提供 questionId 和非空 answerText。")
        elif self.action == "skip":
            if self.questionId is None:
                raise ValueError("跳过题目时必须提供 questionId。")
        return self


class SessionRewindInput(BaseModel):
    """返回上一题重新编辑作答的请求体，带乐观锁版本与幂等键。"""

    model_config = ConfigDict(extra="forbid")
    expectedVersion: Annotated[int, Field(strict=True, ge=1, le=2147483647)]
    idempotencyKey: IdempotencyKey


class SessionTopicSummary(BaseModel):
    """前端左侧脉络展示的单个考察主题状态。"""

    topicId: str
    criterionId: str
    criterionName: str
    claimText: str
    status: str
    depth: int
    coveredAngles: list[str]
    openGaps: list[str]


class PendingQuestionView(BaseModel):
    """当前等待作答的一道题目。"""

    questionId: UUID
    turnNumber: int
    topicId: str
    topicName: str
    criterionId: str
    intent: str
    targetAngle: str
    effectiveBand: SeniorityBand
    text: str


class UsageModelBreakdown(BaseModel):
    """单个模型的 Token 消耗明细。"""

    modelName: str
    calls: int
    promptTokens: int
    completionTokens: int
    totalTokens: int
    unknownCalls: int


class UsageSummaryView(BaseModel):
    """单场会话或当日汇总的 Token 统计。"""

    totalCalls: int
    promptTokens: int
    completionTokens: int
    totalTokens: int
    unknownCalls: int
    byModel: list[UsageModelBreakdown] = []


class DailyProjectUsageItem(BaseModel):
    """按项目与简历维度汇总的当日 Token 消耗。"""

    projectId: UUID | None
    resumeId: UUID | None
    calls: int
    promptTokens: int
    completionTokens: int
    totalTokens: int
    unknownCalls: int


class DailyUsageResult(UsageSummaryView):
    """按天统计的 Agent 总 Token 消耗（供后续管理端看板直接消费）。"""

    date: str
    scope: Literal["user", "global"]
    byProject: list[DailyProjectUsageItem] = []


class SessionView(BaseModel):
    """诊断会话公开视图，绝不暴露内部 threadId 或模型 Token 账单统计。"""

    sessionId: UUID
    projectId: UUID
    projectName: str
    projectRevision: int
    seniorityBand: SeniorityBand
    status: str
    version: int
    currentTurnNumber: int
    maxQuestions: int
    stopReason: str | None
    topicSummaryNote: str | None = None
    topics: list[SessionTopicSummary]
    pendingQuestion: PendingQuestionView | None
    draftAnswerText: str | None = None
    createdAt: datetime
    updatedAt: datetime
    completedAt: datetime | None


class SessionListItem(BaseModel):
    """历史诊断会话列表摘要。"""

    sessionId: UUID
    projectId: UUID
    projectName: str
    seniorityBand: SeniorityBand
    status: str
    currentTurnNumber: int
    stopReason: str | None
    answeredTurnCount: int = 0
    hasReport: bool = False
    reportMode: str | None = None
    createdAt: datetime
    updatedAt: datetime
    completedAt: datetime | None


class SessionListResult(BaseModel):
    """当前账号的历史诊断会话列表。"""

    sessions: list[SessionListItem]


class SessionTurnItem(BaseModel):
    """单轮问答记录，供前端回看历史对话。"""

    turnId: UUID
    turnNumber: int
    questionId: UUID
    topicId: str
    criterionId: str
    questionIntent: str
    questionText: str
    answerStatus: str
    answerText: str | None
    evaluation: dict | None
    createdAt: datetime
    answeredAt: datetime | None


class SessionTurnsResult(BaseModel):
    """会话问答历史集合。"""

    sessionId: UUID
    turns: list[SessionTurnItem]
