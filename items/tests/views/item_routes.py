from django.contrib.auth import get_user_model
from django.urls import reverse


class ItemRouteChecks:
    """Shared checks for the typed CRUD routes of a registered item."""

    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user("item_owner")
        cls.outsider = users.objects.create_user("other_player")
        cls.staff = users.objects.create_user("item_staff", is_staff=True)
        cls.item = cls.model.objects.create(name="Owned item", owner=cls.owner)

    def test_owner_can_view_typed_and_canonical_details(self):
        self.client.force_login(self.owner)
        typed_url = reverse(f"items:{self.line}:{self.route}", kwargs={"pk": self.item.pk})
        for url in (typed_url, self.item.get_absolute_url()):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, self.item.name)
                self.assertEqual(response.context["object"], self.item)

    def test_player_can_create_an_owned_item(self):
        self.client.force_login(self.owner)
        url = reverse(f"items:{self.line}:create:{self.route}")
        response = self.client.post(url, {**self.create_fields, "name": "New item"})

        item = self.model.objects.get(name="New item")
        self.assertRedirects(response, item.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(item.owner, self.owner)

    def test_outsider_cannot_update_an_owned_item(self):
        self.client.force_login(self.outsider)
        url = reverse(f"items:{self.line}:update:{self.route}", kwargs={"pk": self.item.pk})
        item = self.model.objects.filter(pk=self.item.pk)
        before = item.values().get()

        response = self.client.post(
            url,
            {**self.create_fields, "name": "Changed name", "description": "Changed description"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(item.values().get(), before)

    def test_staff_can_view_typed_list_with_owned_row(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse(f"items:{self.line}:list:{self.route}"))

        self.assertContains(response, self.item.name)
        self.assertIn(self.item, response.context["object_list"])
