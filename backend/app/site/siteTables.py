"""站点基础配置单例表定义（如网页项目名称）。"""

from sqlalchemy import CheckConstraint, Column, DateTime, Integer, String, Table, Uuid, func, text

from app.storage.database import metadata

siteSettings = Table(
    "siteSettings",
    metadata,
    Column("settingId", Integer, primary_key=True, server_default=text("1")),
    Column("siteName", String(32), nullable=False, server_default=text("'项问'")),
    Column("version", Integer, nullable=False, server_default=text("1")),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedBy", Uuid, nullable=True),
    CheckConstraint('"settingId" = 1', name="ckSiteSettingsSingleton"),
    CheckConstraint('char_length(btrim("siteName")) >= 1', name="ckSiteSettingsSiteNameNonEmpty"),
)
