from io import BytesIO

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import resolve, reverse
from PIL import Image

from game.models import Chronicle, Gameline, STRelationship
from items.models.core import ItemModel, Material, Medium
from items.models.mage import SorcererArtifact
from items.models.wraith.artifact import WraithArtifact
from items.registry import registry
from items.views.core import GenericItemDetailView


class ItemRegistryTests(SimpleTestCase):
    def test_item_model_urls_use_the_canonical_detail_router(self):
        expected = reverse("items:item", kwargs={"pk": 42})
        for entry in registry:
            if issubclass(entry.model, ItemModel):
                with self.subTest(model=entry.model_label):
                    url = entry.model(pk=42).get_absolute_url()
                    self.assertEqual(url, expected)
                    self.assertIs(resolve(url).func.view_class, GenericItemDetailView)

    def test_standalone_reference_details_keep_their_own_routes(self):
        for model, route in ((Material, "items:material"), (Medium, "items:medium")):
            with self.subTest(model=model):
                url = model(pk=42).get_absolute_url()
                self.assertEqual(url, reverse(route, kwargs={"pk": 42}))
                self.assertIs(resolve(url).func.view_class, registry.view(model, "detail"))

    def test_ambiguous_type_labels_put_the_qualifier_first(self):
        labels = {
            "items.Artifact": "Artifact",
            "items.SorcererArtifact": "Sorcerer Artifact",
            "items.VampireArtifact": "Vampire Artifact",
            "items.WraithArtifact": "Wraith Artifact",
            "items.HunterRelic": "Hunter Relic",
            "items.MummyRelic": "Mummy Relic",
            "items.Relic": "Demon Relic",
            "items.WraithRelic": "Wraith Relic",
        }
        for model, expected in labels.items():
            with self.subTest(model=model):
                self.assertEqual(registry.entry(model).menu_label, expected)


class ItemDetailAliasTests(TestCase):
    def test_typed_alias_and_canonical_detail_share_visibility_and_template(self):
        owner = get_user_model().objects.create_user("artifact_owner")
        artifact = WraithArtifact.objects.create(
            name="Ashen Lantern",
            owner=owner,
            visibility="PRI",
            description="Full artifact description",
            public_info="A public artifact note",
        )
        kwargs = {"pk": artifact.pk}
        urls = (
            reverse("items:item", kwargs=kwargs),
            reverse("items:wraith:artifact", kwargs=kwargs),
        )

        self.client.force_login(owner)
        for url in urls:
            with self.subTest(url=url, viewer="owner"):
                response = self.client.get(url)
                self.assertTemplateUsed(response, "items/wraith/artifact/detail.html")
                self.assertEqual(response.context["object"], artifact)
                self.assertContains(response, artifact.description)

        self.client.logout()
        for url in urls:
            with self.subTest(url=url, viewer="anonymous", visibility="PRI"):
                self.assertNotContains(self.client.get(url), artifact.name, status_code=404)

        artifact.visibility = "PUB"
        artifact.save(update_fields=["visibility"])
        for url in urls:
            with self.subTest(url=url, viewer="anonymous", visibility="PUB"):
                response = self.client.get(url)
                self.assertTemplateUsed(response, "core/public_object_detail.html")
                self.assertContains(response, artifact.public_info)
                self.assertNotContains(response, artifact.description)


class SorcererArtifactUpdateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model()
        cls.owner = user.objects.create_user("sorcerer_owner")
        cls.mage_st = user.objects.create_user("mage_st")
        cls.vampire_st = user.objects.create_user("vampire_st")
        chronicle = Chronicle.objects.create(name="Artifact Chronicle")
        for storyteller, gameline in ((cls.mage_st, "mta"), (cls.vampire_st, "vtm")):
            line, _ = Gameline.objects.get_or_create(name=settings.GAMELINES[gameline]["name"])
            STRelationship.objects.create(user=storyteller, chronicle=chronicle, gameline=line)
        cls.artifact = SorcererArtifact.objects.create(
            name="Bone flute", owner=cls.owner, chronicle=chronicle, rank=2
        )

    def test_update_url_selects_the_specialized_view(self):
        url = self.artifact.get_update_url()
        self.assertEqual(
            url, reverse("items:mage:update:sorcerer_artifact", args=[self.artifact.pk])
        )
        self.assertIs(resolve(url).func.view_class, registry.view(SorcererArtifact, "update"))

    @override_settings(
        STORAGES={
            **settings.STORAGES,
            "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        }
    )
    def test_owner_can_edit_description_public_info_and_image_only(self):
        self.client.force_login(self.owner)
        url = self.artifact.get_update_url()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(response.context["form"].fields), {"description", "public_info", "image"}
        )
        self.assertContains(response, 'enctype="multipart/form-data"')
        for name in ("description", "public_info", "image"):
            self.assertContains(response, f'name="{name}"')

        image = BytesIO()
        Image.new("RGB", (1, 1)).save(image, format="PNG")
        response = self.client.post(
            url,
            {
                "description": "Repaired flute",
                "public_info": "Engraved initials",
                "image": SimpleUploadedFile(
                    "flute.png", image.getvalue(), content_type="image/png"
                ),
                "name": "Changed name",
                "rank": 5,
            },
        )
        self.assertRedirects(
            response, self.artifact.get_absolute_url(), fetch_redirect_response=False
        )
        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.description, "Repaired flute")
        self.assertEqual(self.artifact.public_info, "Engraved initials")
        self.assertTrue(self.artifact.image.storage.exists(self.artifact.image.name))
        self.assertEqual(self.artifact.name, "Bone flute")
        self.assertEqual(self.artifact.rank, 2)

    def test_scoped_mage_storyteller_can_edit_rank(self):
        self.client.force_login(self.mage_st)
        url = self.artifact.get_update_url()
        self.assertContains(self.client.get(url), 'name="rank"')
        response = self.client.post(
            url, {"name": "Bone flute", "description": "Refinished", "rank": 4}
        )
        self.assertRedirects(
            response, self.artifact.get_absolute_url(), fetch_redirect_response=False
        )
        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.rank, 4)

    def test_storyteller_for_another_line_in_same_chronicle_cannot_edit(self):
        self.client.force_login(self.vampire_st)
        response = self.client.post(
            self.artifact.get_update_url(), {"name": self.artifact.name, "rank": 5}
        )
        self.assertEqual(response.status_code, 403)
        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.rank, 2)
