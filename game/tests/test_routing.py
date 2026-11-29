"""WebSocket routes use the shared connection access guard."""

from unittest.mock import AsyncMock, patch

from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.test import SimpleTestCase

from core.route_inventory import iter_patterns
from game.consumers import CLOSE_DENIED, ScopedWebsocketConsumer
from game.routing import websocket_urlpatterns


class DefaultDeniedConsumer(ScopedWebsocketConsumer):
    groups = ("routing-guard-test",)


class WebsocketRoutingTests(SimpleTestCase):
    def test_routed_consumers_use_the_access_guard(self):
        routes = list(iter_patterns(websocket_urlpatterns))
        self.assertTrue(routes)
        for route in routes:
            with self.subTest(route=route.route):
                consumer = getattr(route.pattern.callback, "consumer_class", None)
                self.assertIsInstance(consumer, type)
                self.assertTrue(issubclass(consumer, ScopedWebsocketConsumer))
                self.assertIs(consumer.websocket_connect, ScopedWebsocketConsumer.websocket_connect)
                self.assertIsNot(
                    consumer.authorize_connection, ScopedWebsocketConsumer.authorize_connection
                )

    async def test_missing_authorization_closes_before_automatic_group_join(self):
        socket = WebsocketCommunicator(DefaultDeniedConsumer.as_asgi(), "/ws/")
        with patch.object(get_channel_layer(), "group_add", new_callable=AsyncMock) as group_add:
            try:
                connected, _ = await socket.connect()
                self.assertTrue(connected)
                self.assertEqual(
                    await socket.receive_output(), {"type": "websocket.close", "code": CLOSE_DENIED}
                )
                await socket.wait()
            finally:
                await socket.disconnect()
            group_add.assert_not_awaited()
