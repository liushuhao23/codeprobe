"""创建站点基础配置单例表 siteSettings，并幂等写入默认项目名称「项问」。"""

from alembic import op
from sqlalchemy import CheckConstraint, Column, DateTime, Integer, String, Uuid, func, text

revision = "createSiteSettings"
down_revision = "addMinCustomRechargePoints"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """建表并写入默认单例配置行。"""
    op.create_table(
        "siteSettings",
        Column("settingId", Integer, primary_key=True, server_default=text("1")),
        Column("siteName", String(32), nullable=False, server_default=text("'项问'")),
        Column("version", Integer, nullable=False, server_default=text("1")),
        Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updatedBy", Uuid, nullable=True),
        CheckConstraint('"settingId" = 1', name="ckSiteSettingsSingleton"),
        CheckConstraint('char_length(btrim("siteName")) >= 1', name="ckSiteSettingsSiteNameNonEmpty"),
    )
    op.execute(text(
        'INSERT INTO "siteSettings" ("settingId", "siteName", "version") '
        "VALUES (1, '项问', 1) ON CONFLICT (\"settingId\") DO NOTHING"
    ))


def downgrade() -> None:
    """回滚删除站点配置表。"""
    op.drop_table("siteSettings")
