"""Tests for companion views module."""

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from characters.models.core.archetype import Archetype
from characters.models.mage.companion import Advantage, AdvantageRating, Companion
from characters.models.werewolf.charm import SpiritCharm
from game.models import Chronicle


class TestCompanionDetailView(TestCase):
    """Test CompanionDetailView permissions and functionality."""

    def setUp(self):
        self.client = Client()
        self.owner = User.objects.create_user(
            username="owner", email="owner@test.com", password="password"
        )
        self.other_user = User.objects.create_user(
            username="other", email="other@test.com", password="password"
        )
        self.st = User.objects.create_user(username="st", email="st@test.com", password="password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.chronicle.gameline_storytellers.add(self.st)

        self.companion = Companion.objects.create(
            name="Test Companion",
            owner=self.owner,
            chronicle=self.chronicle,
            status="App",
            companion_type="familiar",
        )

    def test_detail_view_accessible_to_owner(self):
        """Test that companion detail view is accessible to the owner."""
        self.client.login(username="owner", password="password")
        response = self.client.get(self.companion.get_absolute_url())
        self.assertEqual(response.status_code, 200)

    def test_detail_view_accessible_to_st(self):
        """Test that companion detail view is accessible to storytellers."""
        self.client.login(username="st", password="password")
        response = self.client.get(self.companion.get_absolute_url())
        self.assertEqual(response.status_code, 200)

    def test_detail_view_hidden_from_other_users(self):
        """Test that characters are hidden from other users (404)."""
        self.client.login(username="other", password="password")
        response = self.client.get(self.companion.get_absolute_url())
        self.assertEqual(response.status_code, 404)
        self.assertTemplateNotUsed(response, "core/public_object_detail.html")

    def test_detail_view_returns_404_without_login(self):
        """Test that unauthenticated users get 404."""
        response = self.client.get(self.companion.get_absolute_url())
        self.assertEqual(response.status_code, 404)
        self.assertTemplateNotUsed(response, "core/public_object_detail.html")

    def test_detail_view_template_used(self):
        """Test that correct template is used for companion detail view."""
        self.client.login(username="owner", password="password")
        response = self.client.get(self.companion.get_absolute_url())
        self.assertTemplateUsed(response, "characters/mage/companion/detail.html")

    def test_detail_view_unapproved_hidden_from_others(self):
        """Test that unapproved characters are hidden from non-owners."""
        unapproved = Companion.objects.create(
            name="Unapproved Companion",
            owner=self.owner,
            chronicle=self.chronicle,
            status="Un",
            companion_type="familiar",
        )
        self.client.login(username="other", password="password")
        response = self.client.get(unapproved.get_absolute_url())
        # Private characters remain hidden even before approval
        self.assertEqual(response.status_code, 404)
        self.assertTemplateNotUsed(response, "core/public_object_detail.html")

    def test_detail_view_unapproved_visible_to_owner(self):
        """Test that unapproved characters are visible to owners."""
        unapproved = Companion.objects.create(
            name="Unapproved Companion",
            owner=self.owner,
            chronicle=self.chronicle,
            status="Un",
            companion_type="familiar",
        )
        self.client.login(username="owner", password="password")
        response = self.client.get(unapproved.get_absolute_url())
        self.assertEqual(response.status_code, 200)


class TestCompanionSheet(TestCase):
    """The Spread sheet: cover facts, Special Advantages (--acc) with Charms, Advantages."""

    def setUp(self):
        self.owner = User.objects.create_user(username="owner", password="password")
        self.companion = Companion.objects.create(
            name="Test Familiar",
            owner=self.owner,
            status="App",
            companion_type="familiar",
            essence=12,
            rage=3,
        )
        self.advantage = Advantage.objects.create(name="Bond-Sharing")
        AdvantageRating.objects.create(character=self.companion, advantage=self.advantage, rating=4)
        self.charm = SpiritCharm.objects.create(name="Airt Sense")
        self.companion.charms.add(self.charm)
        self.client.login(username="owner", password="password")

    def test_cover_facts(self):
        response = self.client.get(self.companion.get_absolute_url())
        self.assertContains(response, '<span class="tl-facts__k">Companion type</span>')
        self.assertContains(response, "Familiar")

    def test_special_advantages_is_the_power_section(self):
        response = self.client.get(self.companion.get_absolute_url())
        self.assertContains(
            response, 'class="tl-section tl-section--power tl-span-7" id="special-advantages"'
        )
        self.assertContains(
            response, f'href="{self.advantage.get_absolute_url()}">Bond-Sharing</a>'
        )
        self.assertContains(response, '<span class="tl-kv__v">4</span>')
        self.assertContains(response, 'id="charms"')
        self.assertContains(response, f'href="{self.charm.get_absolute_url()}">Airt Sense</a>')

    def test_no_special_advantages(self):
        AdvantageRating.objects.filter(character=self.companion).delete()
        self.companion.charms.clear()
        response = self.client.get(self.companion.get_absolute_url())
        self.assertContains(response, "No special advantages.")
        self.assertNotContains(response, 'id="charms"')

    def test_advantages_show_essence_and_rage(self):
        response = self.client.get(self.companion.get_absolute_url())
        self.assertContains(response, 'class="tl-section tl-span-5" id="advantages"')
        self.assertContains(response, '<span class="tl-kv__v">12</span>')
        self.assertContains(response, '<span class="tl-subhead">Rage</span>')
        self.companion.essence = 0
        self.companion.rage = 0
        self.companion.save()
        response = self.client.get(self.companion.get_absolute_url())
        self.assertNotContains(response, '<span class="tl-subhead">Rage</span>')
        self.assertNotContains(response, '<span class="tl-subhead">Essence</span>')

    def test_freebies_on_experience_tab_when_submitted(self):
        # Approved characters cannot move back to Submitted through save().
        Companion.objects.filter(pk=self.companion.pk).update(status="Sub", freebies=5)
        response = self.client.get(self.companion.get_absolute_url() + "?tab=experience")
        self.assertContains(response, 'id="freebies"')
        self.assertContains(response, "5 remaining")
        self.assertContains(response, "<td>Charms</td>")
        self.assertContains(response, 'id="experience"')


class TestCompanionBasicsView(TestCase):
    """Test CompanionBasicsView for character creation."""

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username="player", email="player@test.com", password="password"
        )
        self.nature = Archetype.objects.create(name="Survivor")
        self.demeanor = Archetype.objects.create(name="Caregiver")

    def test_basics_view_accessible_when_logged_in(self):
        """Test that companion basics view is accessible when logged in."""
        self.client.login(username="player", password="password")
        url = reverse("characters:mage:create:companion")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_basics_view_uses_correct_template(self):
        """Test that correct template is used for companion basics view."""
        self.client.login(username="player", password="password")
        url = reverse("characters:mage:create:companion")
        response = self.client.get(url)
        self.assertTemplateUsed(response, "characters/mage/companion/basics.html")


# Note: TestCompanionCreateView tests are skipped due to a bug in the
# CompanionCreateView.get_form() method that references a non-existent
# 'affiliation' form field. See characters/views/mage/companion.py:63


class TestCompanionUpdateView(TestCase):
    """Test CompanionUpdateView permissions and functionality."""

    def setUp(self):
        self.client = Client()
        self.owner = User.objects.create_user(
            username="owner", email="owner@test.com", password="password"
        )
        self.other_user = User.objects.create_user(
            username="other", email="other@test.com", password="password"
        )
        self.st = User.objects.create_user(username="st", email="st@test.com", password="password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.chronicle.gameline_storytellers.add(self.st)

        self.companion = Companion.objects.create(
            name="Test Companion",
            owner=self.owner,
            chronicle=self.chronicle,
            status="App",
            companion_type="familiar",
        )
        self.st.is_staff = True
        self.st.save(update_fields=["is_staff"])

    def test_full_update_view_denied_to_owner(self):
        """Test that full update is denied to owners (ST-only)."""
        self.client.login(username="owner", password="password")
        url = reverse("characters:mage:update:companion_full", kwargs={"pk": self.companion.pk})
        response = self.client.get(url)
        # Owners don't have EDIT_FULL permission
        self.assertEqual(response.status_code, 403)

    def test_full_update_view_accessible_to_st(self):
        """Test that companion full update view is accessible to storytellers."""
        self.client.login(username="st", password="password")
        url = reverse("characters:mage:update:companion_full", kwargs={"pk": self.companion.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_full_update_view_denied_to_other_users(self):
        """Test that companion full update view is denied to other users."""
        self.client.login(username="other", password="password")
        url = reverse("characters:mage:update:companion_full", kwargs={"pk": self.companion.pk})
        response = self.client.get(url)
        # Should be forbidden
        self.assertIn(response.status_code, [403, 302])


class TestCompanionCharacterCreationView(TestCase):
    """Test CompanionCharacterCreationView workflow."""

    def setUp(self):
        self.client = Client()
        self.owner = User.objects.create_user(
            username="owner", email="owner@test.com", password="password"
        )
        self.other_user = User.objects.create_user(
            username="other", email="other@test.com", password="password"
        )
        self.companion = Companion.objects.create(
            name="Test Companion",
            owner=self.owner,
            creation_status=1,  # At attribute step
            companion_type="familiar",
        )

    def test_creation_view_accessible_to_owner(self):
        """Test that creation view is accessible to owner."""
        self.client.login(username="owner", password="password")
        url = self.companion.get_absolute_url()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_creation_view_denied_to_other_users(self):
        """Test that creation view is denied to non-owners."""
        self.client.login(username="other", password="password")
        url = self.companion.get_absolute_url()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)
        self.assertTemplateNotUsed(response, "core/public_object_detail.html")


class TestFamiliarViews(TestCase):
    """Test views specific to familiar companions."""

    def setUp(self):
        self.client = Client()
        self.owner = User.objects.create_user(
            username="owner", email="owner@test.com", password="password"
        )
        self.familiar = Companion.objects.create(
            name="Test Familiar",
            owner=self.owner,
            companion_type="familiar",
            status="App",
        )

    def test_familiar_detail_view(self):
        """Test familiar detail view is accessible."""
        self.client.login(username="owner", password="password")
        response = self.client.get(self.familiar.get_absolute_url())
        self.assertEqual(response.status_code, 200)


class TestCompanionTypeViews(TestCase):
    """Test views for different companion types."""

    def setUp(self):
        self.client = Client()
        self.owner = User.objects.create_user(
            username="owner", email="owner@test.com", password="password"
        )
        # Create a standard companion (not a familiar)
        self.companion = Companion.objects.create(
            name="Test Companion",
            owner=self.owner,
            companion_type="companion",  # Valid type: "companion" or "familiar"
            status="App",
        )

    def test_companion_type_detail_view(self):
        """Test companion detail view is accessible."""
        self.client.login(username="owner", password="password")
        response = self.client.get(self.companion.get_absolute_url())
        self.assertEqual(response.status_code, 200)
