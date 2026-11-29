"""Tests for node views."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.messages import SUCCESS, get_messages
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext

from characters.models.core import MeritFlaw
from characters.models.mage.focus import Practice
from characters.models.mage.resonance import Resonance
from game.models import ObjectType
from locations.forms.mage.node import NodeForm
from locations.models.mage import Node, NodeMeritFlawRating, NodeResonanceRating
from locations.models.mage.reality_zone import RealityZone, ZoneRating
from locations.tests.views.mage.chantry_fixtures import submitted_values


class TestNodeDetailViewQueryOptimization(TestCase):
    """Test that NodeDetailView uses optimized queries."""

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password", is_staff=True
        )
        self.node = Node.objects.create(name="Test Node", rank=3)

        for i in range(5):
            resonance = Resonance.objects.create(name=f"Resonance {i}")
            NodeResonanceRating.objects.create(node=self.node, resonance=resonance, rating=i + 1)

        node_type = ObjectType.objects.create(name="node", type="loc", gameline="mta")
        for i in range(3):
            mf = MeritFlaw.objects.create(
                name=f"Merit {i}",
                max_rating=i + 1,
                min_rating=i + 1,
            )
            mf.allowed_types.add(node_type)
            NodeMeritFlawRating.objects.create(node=self.node, mf=mf, rating=i + 1)

    def test_detail_view_query_count_is_bounded(self):
        """Test that detail view query count doesn't scale with related objects."""
        self.client.login(username="testuser", password="password")

        with CaptureQueriesContext(connection) as context:
            response = self.client.get(f"/locations/mage/node/{self.node.pk}/")

        self.assertEqual(response.status_code, 200)
        query_count = len(context.captured_queries)
        # With select_related on resonance and mf, queries should be bounded
        # Base queries include session, user, permissions checks, and template rendering
        self.assertLessEqual(
            query_count,
            35,
            f"Too many queries ({query_count}). Detail view may have N+1 issue.",
        )

    def test_resonance_is_in_context(self):
        """Test that resonance ratings are included in context."""
        self.client.login(username="testuser", password="password")
        response = self.client.get(f"/locations/mage/node/{self.node.pk}/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("resonance", response.context)
        self.assertEqual(response.context["resonance"].count(), 5)

    def test_merits_and_flaws_is_in_context(self):
        """Test that merits and flaws are included in context."""
        self.client.login(username="testuser", password="password")
        response = self.client.get(f"/locations/mage/node/{self.node.pk}/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("merits_and_flaws", response.context)
        self.assertEqual(response.context["merits_and_flaws"].count(), 3)


class NodeUpdateBudgetTests(TestCase):
    def test_outsider_cannot_view_or_submit_the_node_update_form(self):
        owner = User.objects.create_user("node_owner")
        outsider = User.objects.create_user("node_outsider")
        node = Node.objects.create(name="Grove", owner=owner, description="Original")
        self.client.force_login(outsider)
        url = node.get_update_url()

        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {"description": "Changed"}).status_code, 403)
        node.refresh_from_db()
        self.assertEqual(node.description, "Original")

    def test_concurrent_rating_edit_returns_a_form_error_and_preserves_the_saved_edit(self):
        owner = User.objects.create_user("node_owner")
        node = Node.objects.create(
            name="Grove",
            owner=owner,
            status="Un",
            rank=1,
            reality_zone=RealityZone.objects.create(name="Shared zone"),
        )
        base = Resonance.objects.create(name="Verdant")
        first_extra = Resonance.objects.create(name="Luminous")
        second_extra = Resonance.objects.create(name="Calm")
        NodeResonanceRating.objects.create(node=node, resonance=base, rating=1)
        for name, rating in (("Craftwork", 1), ("Hypertech", -1)):
            ZoneRating.objects.create(
                zone=node.reality_zone, practice=Practice.objects.create(name=name), rating=rating
            )
        self.client.force_login(owner)
        url = node.get_update_url()
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        data = {name: values[-1] for name, values in submitted_values(page).items() if values}

        def add_rating(resonance, description):
            return {
                **data,
                "description": description,
                "resonance-1-resonance": resonance.name,
                "resonance-1-rating": "2",
            }

        first_form = NodeForm(
            data=add_rating(first_extra, "First edit"),
            instance=Node.objects.get(pk=node.pk),
            request=page.wsgi_request,
        )
        self.assertTrue(first_form.is_valid(), first_form.errors)
        self.assertEqual(first_form.weekly_output, (0, 1))
        save = NodeForm.save

        def save_after_competing_edit(form, *args, **kwargs):
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(form.weekly_output, (0, 1))
            save(first_form)
            return save(form, *args, **kwargs)

        self.client.raise_request_exception = False
        with patch.object(NodeForm, "save", autospec=True, side_effect=save_after_competing_edit):
            response = self.client.post(url, add_rating(second_extra, "Second edit"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].non_field_errors())
        self.assertNotIn(
            SUCCESS, [message.level for message in get_messages(response.wsgi_request)]
        )
        node.refresh_from_db()
        self.assertEqual(node.description, "First edit")
        self.assertCountEqual(
            NodeResonanceRating.objects.filter(node=node).values_list("resonance_id", "rating"),
            [(base.pk, 1), (first_extra.pk, 2)],
        )
        self.assertEqual((node.quintessence_per_week, node.tass_per_week), (0, 1))
