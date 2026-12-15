"""项目经历、简历版本分组与技术声明的业务表。"""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Table, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB

from app.storage.database import metadata

resumes = Table(
    "resumes",
    metadata,
    Column("resumeId", Uuid, primary_key=True),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("resumeName", String(120), nullable=False),
    Column("sourceType", String(20), nullable=False, server_default=text("'resumeImport'")),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
Index("ixResumesUserCreatedAt", resumes.c.userId, resumes.c.createdAt)

projects = Table(
    "projects",
    metadata,
    Column("projectId", Uuid, primary_key=True),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("resumeId", Uuid, ForeignKey("resumes.resumeId", ondelete="SET NULL"), nullable=True),
    Column("projectName", String(120), nullable=False),
    Column("projectDescription", String(3000), nullable=False),
    Column("techStack", String(1000)),
    Column("workContent", String(3000), nullable=False),
    Column("workResults", String(3000), nullable=False),
    Column("revision", Integer, nullable=False, server_default=text("1")),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
Index("ixProjectsUserUpdatedAt", projects.c.userId, projects.c.updatedAt)
Index("ixProjectsUserResumeId", projects.c.userId, projects.c.resumeId)

projectClaims = Table(
    "projectClaims",
    metadata,
    Column("claimId", Uuid, primary_key=True),
    Column("projectId", Uuid, ForeignKey("projects.projectId", ondelete="CASCADE"), nullable=False),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("projectRevision", Integer, nullable=False),
    Column("claimText", String(300), nullable=False),
    Column("sourceType", String(20), nullable=False),
    Column("sourceField", String(32), nullable=True),
    Column("evidenceQuote", String(1000), nullable=True),
    Column("knowledgePoints", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("status", String(20), nullable=False, server_default=text("'pending'")),
    Column("sortOrder", Integer, nullable=False, server_default=text("0")),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
Index("ixProjectClaimsProjectRevision", projectClaims.c.projectId, projectClaims.c.projectRevision)
Index("ixProjectClaimsUserProject", projectClaims.c.userId, projectClaims.c.projectId)
