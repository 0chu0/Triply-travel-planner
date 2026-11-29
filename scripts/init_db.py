"""
数据库初始化脚本（完整版）
"""
import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

if sys.platform.startswith("win"):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from psycopg_pool import AsyncConnectionPool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.postgres import AsyncPostgresStore
from app.config import settings
from app.utils.logger import app_logger


def prepare_schema() -> None:
    """Run Alembic migrations and adopt legacy create_all databases safely."""
    sync_url = settings.database_url.replace("postgresql://", "postgresql+psycopg://")
    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_config.set_main_option("sqlalchemy.url", sync_url)

    engine = create_engine(sync_url)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()

    if "alembic_version" in tables:
        command.upgrade(alembic_config, "head")
    elif "user" in tables:
        # Existing deployments were created by Base.metadata.create_all.
        # Their schema is equivalent to the initial migration, so record the
        # baseline before applying future revisions.
        command.stamp(alembic_config, "head")
    else:
        command.upgrade(alembic_config, "head")


async def init_database():
    """初始化所有数据库表"""

    db_url = settings.database_url
    app_logger.info(f"连接数据库: {settings.postgres_host}:{settings.postgres_port}/{settings.postgres_db}")

    try:
        # 1. 使用迁移初始化业务表，兼容旧版 create_all 数据库。
        app_logger.info("初始化业务表...")
        prepare_schema()
        app_logger.info("✅ 业务表迁移完成")

        # 2. 初始化 LangGraph Checkpointer 表
        async with AsyncConnectionPool(conninfo=db_url, min_size=2, max_size=10) as pool:
            app_logger.info("初始化 Checkpointer 表...")
            async with AsyncPostgresSaver.from_conn_string(db_url) as checkpointer:
                await checkpointer.setup()
            app_logger.info("✅ Checkpointer 表创建成功")

            # 3. 初始化 Store 表
            app_logger.info("初始化 Store 表...")
            async with AsyncPostgresStore.from_conn_string(db_url) as store:
                await store.setup()
            app_logger.info("✅ Store 表创建成功")

            # 4. 启用 pgvector 扩展
            app_logger.info("🔧 启用 pgvector 扩展...")
            async with pool.connection() as conn:
                async with conn.cursor() as cur:
                    try:
                        await cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
                        await conn.commit()
                    except Exception as exc:
                        await conn.rollback()
                        app_logger.warning(
                            f"⚠️ 当前数据库用户无权创建 pgvector，跳过扩展创建: {exc}"
                        )
            app_logger.info("✅ pgvector 扩展检查完成")

        app_logger.info("数据库初始化完成！")

    except Exception as e:
        app_logger.error(f"❌ 数据库初始化失败: {e}")
        raise


if __name__ == "__main__":
    asyncio.run(init_database())
