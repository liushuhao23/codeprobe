"""站点基础配置读写服务：公开只读、后台乐观锁更新与原子审计日志。"""

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pgInsert

from app.admin.adminAuth import AdminError, PublicAdmin
from app.admin.adminService import writeAdminAuditInTx
from app.site.siteModels import (
    AdminSiteSettingsUpdateInput,
    AdminSiteSettingsView,
    PublicSiteSettingsView,
)
from app.site.siteTables import siteSettings

defaultSiteName = "项问"


async def getPublicSiteSettings(engine) -> PublicSiteSettingsView:
    """读取用户端展示用的站点项目名称；表内尚无配置行时回退默认值。"""
    async with engine.connect() as connection:
        row = (await connection.execute(
            select(siteSettings.c.siteName, siteSettings.c.updatedAt)
            .where(siteSettings.c.settingId == 1)
        )).mappings().one_or_none()
    if row is None:
        return PublicSiteSettingsView(siteName=defaultSiteName, updatedAt=None)
    return PublicSiteSettingsView(
        siteName=str(row["siteName"]),
        updatedAt=row["updatedAt"],
    )


async def getAdminSiteSettings(engine) -> AdminSiteSettingsView:
    """读取运营后台编辑用的站点配置（含乐观锁版本号）。"""
    async with engine.connect() as connection:
        row = (await connection.execute(
            select(siteSettings.c.siteName, siteSettings.c.version, siteSettings.c.updatedAt)
            .where(siteSettings.c.settingId == 1)
        )).mappings().one_or_none()
    if row is None:
        return AdminSiteSettingsView(siteName=defaultSiteName, version=1, updatedAt=None)
    return AdminSiteSettingsView(
        siteName=str(row["siteName"]),
        version=int(row["version"]),
        updatedAt=row["updatedAt"],
    )


async def updateAdminSiteSettings(
    engine,
    *,
    admin: PublicAdmin,
    payload: AdminSiteSettingsUpdateInput,
    requestId: str,
) -> AdminSiteSettingsView:
    """按乐观锁版本更新网页项目名称，并在同一事务内写入不可变运营审计日志。"""
    async with engine.begin() as connection:
        await connection.execute(
            pgInsert(siteSettings)
            .values(settingId=1, siteName=defaultSiteName, version=1)
            .on_conflict_do_nothing(index_elements=[siteSettings.c.settingId])
        )
        row = (await connection.execute(
            select(siteSettings).where(siteSettings.c.settingId == 1).with_for_update()
        )).mappings().one()
        currentVersion = int(row["version"])
        if currentVersion != payload.expectedVersion:
            raise AdminError(409, "SITE_SETTINGS_VERSION_CONFLICT", "站点配置已被其他管理员更新，请刷新后重试。")

        beforeSnapshot = {
            "siteName": str(row["siteName"]),
            "version": currentVersion,
        }
        nextVersion = currentVersion + 1
        updated = (await connection.execute(
            update(siteSettings)
            .where(siteSettings.c.settingId == 1, siteSettings.c.version == payload.expectedVersion)
            .values(
                siteName=payload.siteName,
                version=nextVersion,
                updatedAt=func.now(),
                updatedBy=admin.adminId,
            )
            .returning(siteSettings)
        )).mappings().one()

        await writeAdminAuditInTx(
            connection,
            admin=admin,
            action="siteSettingsUpdate",
            targetType="siteSettings",
            targetId="1",
            reason=payload.reason,
            beforeValue=beforeSnapshot,
            afterValue={
                "siteName": str(updated["siteName"]),
                "version": int(updated["version"]),
            },
            requestId=requestId,
        )

    return AdminSiteSettingsView(
        siteName=str(updated["siteName"]),
        version=int(updated["version"]),
        updatedAt=updated["updatedAt"],
    )
