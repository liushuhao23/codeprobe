from os import environ

from sqlalchemy import Column, MetaData, String, Table, Uuid

metadata = MetaData()
demoSessions = Table(
    "demoSessions",
    metadata,
    Column("sessionId", Uuid, primary_key=True),
    Column("threadId", String(36), unique=True, nullable=False),
)


def getBusinessUrl() -> str:
    return environ["BUSINESS_DATABASE_URL"]
