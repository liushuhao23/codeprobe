from json import loads
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock

from fastapi import Request
from psycopg.errors import UndefinedTable
from sqlalchemy.exc import SQLAlchemyError

from main import getHealth


class HealthTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.connection = AsyncMock()
        self.engine = MagicMock()
        self.engine.connect.return_value.__aenter__.return_value = self.connection
        self.graph = SimpleNamespace(aget_state=AsyncMock())
        self.request = Request(
            {"type": "http", "app": SimpleNamespace(state=SimpleNamespace(
                engine=self.engine, graph=self.graph
            ))}
        )

    async def testReadyWhenBothStoresAreReadable(self):
        self.assertEqual(await getHealth(self.request), {"ready": True})
        self.connection.execute.assert_awaited_once()
        self.graph.aget_state.assert_awaited_once()

    async def testNotReadyWhenCheckpointReadFails(self):
        self.graph.aget_state.side_effect = UndefinedTable()
        response = await getHealth(self.request)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(loads(response.body), {"ready": False})

    async def testNotReadyWhenBusinessReadFails(self):
        self.connection.execute.side_effect = SQLAlchemyError()
        response = await getHealth(self.request)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(loads(response.body), {"ready": False})
        self.graph.aget_state.assert_not_awaited()
