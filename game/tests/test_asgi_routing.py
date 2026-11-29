"""Exercise the scene WebSocket through the project's ASGI application."""

from unittest.mock import patch

from channels.security.websocket import AllowedHostsOriginValidator, OriginValidator
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings

from characters.models.core.human import Human
from game.consumers import CLOSE_DENIED
from game.models import Chronicle, Post, Scene
from tg.asgi import application

# Pytest adds testserver to ALLOWED_HOSTS after collecting this module.
EXPECTED_ORIGINS = tuple(AllowedHostsOriginValidator(None).allowed_origins)


@override_settings(
    CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}},
    SESSION_ENGINE="django.contrib.sessions.backends.db",
)
class SceneASGIRoutingTests(TransactionTestCase):
    def setUp(self):
        owner = get_user_model().objects.create_user(username="scene_participant")
        chronicle = Chronicle.objects.create(name="Scene chronicle")
        character = Human.objects.create(name="Participant", owner=owner, chronicle=chronicle)
        scene = Scene.objects.create(
            name="Private scene", chronicle=chronicle, visibility=Scene.Visibility.PARTICIPANTS
        )
        scene.characters.add(character)
        self.post = Post.objects.create(
            scene=scene, character=character, message="A post for scene participants."
        )
        self.path = f"/ws/scene/{scene.pk}/?v=2"
        self.client.force_login(owner)
        cookie = self.client.cookies[settings.SESSION_COOKIE_NAME]
        self.cookie = f"{cookie.key}={cookie.coded_value}".encode("ascii")

    async def test_scene_route_enforces_origin_and_session(self):
        # The validator reads ALLOWED_HOSTS when tg.asgi is imported. Give this
        # test's validator a deterministic host after checking the app's wiring.
        validator = application.application_mapping["websocket"]
        self.assertIsInstance(validator, OriginValidator)
        self.assertEqual(tuple(validator.allowed_origins), EXPECTED_ORIGINS)

        origin = (b"origin", b"http://scene.test")
        cookie = (b"cookie", self.cookie)
        with patch.object(validator, "allowed_origins", ["scene.test"]):
            signed_in = WebsocketCommunicator(application, self.path, headers=[origin, cookie])
            try:
                connected, _ = await signed_in.connect()
                self.assertTrue(connected)
                await signed_in.send_json_to({"action": "sync", "after": 0})
                self.assertIn(self.post.message, await signed_in.receive_from())
            finally:
                await signed_in.disconnect()

            anonymous = WebsocketCommunicator(application, self.path, headers=[origin])
            try:
                connected, _ = await anonymous.connect()
                self.assertTrue(connected)
                self.assertEqual(
                    await anonymous.receive_output(),
                    {"type": "websocket.close", "code": CLOSE_DENIED},
                )
            finally:
                await anonymous.disconnect()

            foreign = WebsocketCommunicator(
                application, self.path, headers=[(b"origin", b"http://unrelated.test"), cookie]
            )
            try:
                connected, _ = await foreign.connect()
                self.assertFalse(connected)
            finally:
                await foreign.disconnect()
