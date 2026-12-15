from alembic import context
from sqlalchemy import create_engine

from app.auth import authTables  # 注册认证表元数据，供 Alembic 检查模型差异。
from app.payments import paymentTables  # 注册支付宝支付表元数据。
from app.projects import projectTables  # 注册项目经历表元数据。
from app.site import siteTables  # 注册站点基础配置表元数据。
from app.storage.database import getBusinessUrl, metadata

with create_engine(getBusinessUrl()).connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
