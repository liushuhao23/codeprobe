"""诊断会话、问答记录、幂等操作租约与模型用量账本的业务表。"""

from sqlalchemy import (
    Column, DateTime, ForeignKey, Index, Integer, String, Table, UniqueConstraint, Uuid, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.storage.database import metadata

interviewSessions = Table(
    "interviewSessions",
    metadata,
    Column("sessionId", Uuid, primary_key=True),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("projectId", Uuid, ForeignKey("projects.projectId", ondelete="CASCADE"), nullable=False),
    Column("projectRevision", Integer, nullable=False),
    Column("role", String(32), nullable=False, server_default=text("'frontend'")),
    Column("seniorityBand", String(24), nullable=False, server_default=text("'mid_2_5'")),
    Column("threadId", String(64), nullable=False, unique=True),
    Column("snapshot", JSONB, nullable=False),
    Column("plan", JSONB, nullable=False),
    Column("status", String(24), nullable=False, server_default=text("'preparing'")),
    Column("currentQuestionId", Uuid, nullable=True),
    Column("currentTurnNumber", Integer, nullable=False, server_default=text("0")),
    Column("version", Integer, nullable=False, server_default=text("1")),
    Column("stopReason", String(32), nullable=True),
    Column("graphVersion", String(32), nullable=False, server_default=text("'m2-v1'")),
    Column("rubricVersion", String(32), nullable=False, server_default=text("'frontend-v1'")),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("completedAt", DateTime(timezone=True), nullable=True),
)
Index("ixInterviewSessionsUserCreatedAt", interviewSessions.c.userId, interviewSessions.c.createdAt)
Index("ixInterviewSessionsUserProject", interviewSessions.c.userId, interviewSessions.c.projectId)

interviewTurns = Table(
    "interviewTurns",
    metadata,
    Column("turnId", Uuid, primary_key=True),
    Column("sessionId", Uuid, ForeignKey("interviewSessions.sessionId", ondelete="CASCADE"), nullable=False),
    Column("turnNumber", Integer, nullable=False),
    Column("questionId", Uuid, nullable=False),
    Column("topicId", String(64), nullable=False),
    Column("claimId", Uuid, nullable=True),
    Column("criterionId", String(64), nullable=False),
    Column("questionIntent", String(32), nullable=False),
    Column("questionText", String(1200), nullable=False),
    Column("answerStatus", String(24), nullable=False, server_default=text("'pending'")),
    Column("answerText", String(6000), nullable=True),
    Column("evaluation", JSONB, nullable=True),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("answeredAt", DateTime(timezone=True), nullable=True),
    UniqueConstraint("sessionId", "turnNumber", name="uqInterviewTurnsSessionTurn"),
)
Index("ixInterviewTurnsSessionQuestion", interviewTurns.c.sessionId, interviewTurns.c.questionId)

sessionOperations = Table(
    "sessionOperations",
    metadata,
    Column("operationId", Uuid, primary_key=True),
    Column("sessionId", Uuid, ForeignKey("interviewSessions.sessionId", ondelete="CASCADE"), nullable=False),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("idempotencyKey", String(128), nullable=False),
    Column("commandType", String(24), nullable=False),
    Column("requestHash", String(64), nullable=False),
    Column("status", String(24), nullable=False, server_default=text("'running'")),
    Column("generation", Integer, nullable=False, server_default=text("1")),
    Column("leaseUntil", DateTime(timezone=True), nullable=True),
    Column("errorCode", String(64), nullable=True),
    Column("resultTurnNumber", Integer, nullable=True),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("userId", "sessionId", "idempotencyKey", name="uqSessionOperationsIdempotency"),
)
Index("ixSessionOperationsSessionStatus", sessionOperations.c.sessionId, sessionOperations.c.status)

usageRecords = Table(
    "usageRecords",
    metadata,
    Column("recordId", Uuid, primary_key=True),
    Column("operationId", Uuid, ForeignKey("sessionOperations.operationId", ondelete="SET NULL"), nullable=True),
    Column("sessionId", Uuid, ForeignKey("interviewSessions.sessionId", ondelete="SET NULL"), nullable=True),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("resumeId", Uuid, ForeignKey("resumes.resumeId", ondelete="SET NULL"), nullable=True),
    Column("projectId", Uuid, ForeignKey("projects.projectId", ondelete="SET NULL"), nullable=True),
    Column("nodeName", String(48), nullable=False),
    Column("attemptNumber", Integer, nullable=False, server_default=text("1")),
    Column("modelName", String(120), nullable=False),
    Column("promptTokens", Integer, nullable=True),
    Column("completionTokens", Integer, nullable=True),
    Column("totalTokens", Integer, nullable=True),
    Column("status", String(24), nullable=False),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
Index("ixUsageRecordsUserCreatedAt", usageRecords.c.userId, usageRecords.c.createdAt)
Index("ixUsageRecordsCreatedAt", usageRecords.c.createdAt)
Index("ixUsageRecordsProject", usageRecords.c.projectId)
Index("ixUsageRecordsSession", usageRecords.c.sessionId)

diagnosisReports = Table(
    "diagnosisReports",
    metadata,
    Column("reportId", Uuid, primary_key=True),
    Column("sessionId", Uuid, ForeignKey("interviewSessions.sessionId", ondelete="CASCADE"), nullable=False, unique=True),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("projectId", Uuid, ForeignKey("projects.projectId", ondelete="CASCADE"), nullable=False),
    Column("resumeId", Uuid, ForeignKey("resumes.resumeId", ondelete="SET NULL"), nullable=True),
    Column("projectRevision", Integer, nullable=False),
    Column("rubricVersion", String(32), nullable=False, server_default=text("'frontend-v1'")),
    Column("seniorityBand", String(24), nullable=False, server_default=text("'mid_2_5'")),
    Column("reportMode", String(24), nullable=False, server_default=text("'full'")),
    Column("coverageStatus", String(24), nullable=False, server_default=text("'adequate'")),
    Column("projectSnapshot", JSONB, nullable=False),
    Column("summary", JSONB, nullable=False),
    Column("findings", JSONB, nullable=False),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
Index("ixDiagnosisReportsUserCreatedAt", diagnosisReports.c.userId, diagnosisReports.c.createdAt)
Index("ixDiagnosisReportsProject", diagnosisReports.c.projectId)
