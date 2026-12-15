"""模型 Token 用量持久化账本、单场会话汇总与按天总量统计服务。"""

from datetime import date, datetime, time, timedelta, timezone
from logging import getLogger
from typing import Iterable
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pgInsert

from app.interview.interviewTables import usageRecords

usageLogger = getLogger("uvicorn.error.tokenUsage")
beijingTimezone = timezone(timedelta(hours=8))


def computeTotalTokens(promptTokens: int | None, completionTokens: int | None) -> int | None:
    """仅当输入与输出令牌均已知时计算总令牌数，避免把未知值伪造为 0。"""
    if promptTokens is None or completionTokens is None:
        return None
    return promptTokens + completionTokens


async def recordUsageEvents(
    connection,
    *,
    userId: UUID,
    events: Iterable[dict],
    operationId: UUID | None = None,
    sessionId: UUID | None = None,
    resumeId: UUID | None = None,
    projectId: UUID | None = None,
    createdAt: datetime | None = None,
) -> int:
    """将本次调用产生的模型用量明细持久化写入 usageRecords 表，支持补记时保留原始发生时间。"""
    rows = []
    for event in events:
        promptTokens = event.get("promptTokens")
        completionTokens = event.get("completionTokens")
        row = {
            "recordId": event.get("recordId") or uuid4(),
            "operationId": operationId,
            "sessionId": sessionId,
            "userId": userId,
            "resumeId": resumeId,
            "projectId": projectId,
            "nodeName": str(event.get("nodeName") or "unknown"),
            "attemptNumber": int(event.get("attemptNumber") or 1),
            "modelName": str(event.get("modelName") or "unknown"),
            "promptTokens": promptTokens if isinstance(promptTokens, int) else None,
            "completionTokens": completionTokens if isinstance(completionTokens, int) else None,
            "totalTokens": computeTotalTokens(
                promptTokens if isinstance(promptTokens, int) else None,
                completionTokens if isinstance(completionTokens, int) else None,
            ),
            "status": str(event.get("status") or "unknown"),
        }
        eventTime = createdAt or event.get("createdAt")
        if isinstance(eventTime, datetime):
            row["createdAt"] = eventTime
        rows.append(row)
    if not rows:
        return 0
    await connection.execute(
        pgInsert(usageRecords).on_conflict_do_nothing(index_elements=[usageRecords.c.recordId]),
        rows,
    )
    return len(rows)


def aggregateUsageRows(rows: Iterable[dict]) -> dict:
    """按明细行汇总已知令牌与未知调用次数，同时按模型聚合分布。"""
    promptTotal = 0
    completionTotal = 0
    knownTotal = 0
    totalCalls = 0
    unknownCalls = 0
    byModel: dict[str, dict] = {}
    for row in rows:
        totalCalls += 1
        prompt = row.get("promptTokens")
        completion = row.get("completionTokens")
        total = row.get("totalTokens")
        if total is None and isinstance(prompt, int) and isinstance(completion, int):
            total = prompt + completion
        modelName = str(row.get("modelName") or "unknown")
        bucket = byModel.setdefault(modelName, {
            "modelName": modelName,
            "calls": 0,
            "promptTokens": 0,
            "completionTokens": 0,
            "totalTokens": 0,
            "unknownCalls": 0,
        })
        bucket["calls"] += 1
        if isinstance(prompt, int) and isinstance(completion, int) and isinstance(total, int):
            promptTotal += prompt
            completionTotal += completion
            knownTotal += total
            bucket["promptTokens"] += prompt
            bucket["completionTokens"] += completion
            bucket["totalTokens"] += total
        else:
            unknownCalls += 1
            bucket["unknownCalls"] += 1
    return {
        "totalCalls": totalCalls,
        "promptTokens": promptTotal,
        "completionTokens": completionTotal,
        "totalTokens": knownTotal,
        "unknownCalls": unknownCalls,
        "byModel": list(byModel.values()),
    }


async def summarizeSessionUsage(connection, *, sessionId: UUID, userId: UUID) -> dict:
    """汇总单场诊断会话累计的 Token 消耗。"""
    rows = (await connection.execute(
        select(
            usageRecords.c.modelName,
            usageRecords.c.promptTokens,
            usageRecords.c.completionTokens,
            usageRecords.c.totalTokens,
        ).where(
            usageRecords.c.sessionId == sessionId,
            usageRecords.c.userId == userId,
        )
    )).mappings().all()
    return aggregateUsageRows(rows)


async def summarizeDailyUsage(
    engine,
    *,
    targetDate: date | None = None,
    userId: UUID | None = None,
) -> dict:
    """按北京时间（UTC+8）自然日区间汇总 Agent Token 消耗总量，支持全站或按用户过滤。"""
    day = targetDate or datetime.now(beijingTimezone).date()
    startAt = datetime.combine(day, time.min, tzinfo=beijingTimezone)
    endAt = startAt + timedelta(days=1)
    query = select(
        usageRecords.c.userId,
        usageRecords.c.resumeId,
        usageRecords.c.projectId,
        usageRecords.c.sessionId,
        usageRecords.c.modelName,
        usageRecords.c.promptTokens,
        usageRecords.c.completionTokens,
        usageRecords.c.totalTokens,
    ).where(
        usageRecords.c.createdAt >= startAt,
        usageRecords.c.createdAt < endAt,
    )
    if userId is not None:
        query = query.where(usageRecords.c.userId == userId)
    async with engine.connect() as connection:
        rows = (await connection.execute(query)).mappings().all()

    summary = aggregateUsageRows(rows)
    byProject: dict[str, dict] = {}
    for row in rows:
        pid = str(row["projectId"]) if row["projectId"] is not None else "unassigned"
        rid = str(row["resumeId"]) if row["resumeId"] is not None else None
        bucket = byProject.setdefault(pid, {
            "projectId": None if pid == "unassigned" else pid,
            "resumeId": rid,
            "calls": 0,
            "promptTokens": 0,
            "completionTokens": 0,
            "totalTokens": 0,
            "unknownCalls": 0,
        })
        bucket["calls"] += 1
        prompt = row["promptTokens"]
        completion = row["completionTokens"]
        total = row["totalTokens"]
        if isinstance(prompt, int) and isinstance(completion, int) and isinstance(total, int):
            bucket["promptTokens"] += prompt
            bucket["completionTokens"] += completion
            bucket["totalTokens"] += total
        else:
            bucket["unknownCalls"] += 1

    return {
        "date": day.isoformat(),
        "scope": "user" if userId is not None else "global",
        **summary,
        "byProject": list(byProject.values()),
    }


def logSessionUsage(
    *,
    sessionId: UUID,
    userId: UUID,
    resumeId: UUID | None,
    projectId: UUID,
    status: str,
    summary: dict,
) -> None:
    """在控制台输出脱敏的单场会话 Token 消耗汇总。"""
    usageLogger.info(
        "[Token统计-会话] sessionId=%s userId=%s resumeId=%s projectId=%s status=%s calls=%d prompt=%d completion=%d total=%d unknownCalls=%d",
        sessionId, userId, resumeId, projectId, status,
        summary["totalCalls"], summary["promptTokens"], summary["completionTokens"],
        summary["totalTokens"], summary["unknownCalls"],
    )


def logDailyUsage(summary: dict) -> None:
    """在控制台输出当日 Agent Token 消耗总量汇总。"""
    usageLogger.info(
        "[Token统计-当日总量] date=%s scope=%s calls=%d prompt=%d completion=%d total=%d unknownCalls=%d",
        summary["date"], summary["scope"],
        summary["totalCalls"], summary["promptTokens"], summary["completionTokens"],
        summary["totalTokens"], summary["unknownCalls"],
    )
