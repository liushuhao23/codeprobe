"""受控运维脚本：在 PostgreSQL 业务库中创建或重置独立运营后台管理员账号。"""

from asyncio import run
from getpass import getpass
from sys import argv, exit, stdin
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pgInsert
from sqlalchemy.ext.asyncio import create_async_engine

from app.admin.adminAuth import adminPasswordHasher
from app.admin.adminTables import adminAccounts
from app.storage.database import getBusinessUrl


async def upsertAdmin(username: str, password: str, displayName: str) -> None:
    """按用户名幂等创建管理员或更新密码与启用状态。"""
    engine = create_async_engine(getBusinessUrl())
    passwordHash = adminPasswordHasher.hash(password)
    try:
        async with engine.begin() as connection:
            existingId = await connection.scalar(
                select(adminAccounts.c.adminId).where(adminAccounts.c.username == username)
            )
            if existingId is None:
                adminId = uuid4()
                await connection.execute(
                    pgInsert(adminAccounts).values(
                        adminId=adminId,
                        username=username,
                        passwordHash=passwordHash,
                        displayName=displayName,
                        isActive=True,
                    )
                )
                print(f"已创建管理员账号：{username}（{displayName}）")
            else:
                await connection.execute(
                    update(adminAccounts)
                    .where(adminAccounts.c.adminId == existingId)
                    .values(
                        passwordHash=passwordHash,
                        displayName=displayName,
                        isActive=True,
                        updatedAt=func.now(),
                    )
                )
                print(f"已更新管理员账号密码并启用：{username}（{displayName}）")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    if len(argv) < 2:
        print("用法：python createAdmin.py <用户名>（交互输入密码）")
        exit(1)
    userArg = argv[1].strip()
    if len(argv) >= 3:
        passArg = argv[2]
    else:
        if not stdin.isatty():
            print("请在交互式终端输入管理员密码。")
            exit(1)
        passArg = getpass("管理员密码：")
        if passArg != getpass("再次输入管理员密码："):
            print("两次输入的密码不一致。")
            exit(1)
    nameArg = argv[3].strip() if len(argv) >= 4 and argv[3].strip() else userArg
    if len(userArg) < 2 or len(passArg) < 8:
        print("用户名至少 2 位，密码至少 8 位。")
        exit(1)
    run(upsertAdmin(userArg, passArg, nameArg))
