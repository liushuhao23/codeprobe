from os import environ

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


def openCheckpointPool() -> AsyncConnectionPool:
    return AsyncConnectionPool(
        environ["CHECKPOINT_DATABASE_URL"],
        kwargs={"autocommit": True, "row_factory": dict_row},
        open=False,
    )


async def initializeCheckpoint() -> None:
    async with openCheckpointPool() as pool:
        await AsyncPostgresSaver(pool).setup()
