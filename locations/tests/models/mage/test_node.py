from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase

from characters.models.core import MeritFlaw
from characters.models.mage import Resonance
from characters.tests.utils import mage_setup
from game.models import Chronicle
from locations.models.mage import Node, NodeMeritFlawRating, NodeResonanceRating
from locations.models.mage.node import RatioChoices, SizeChoices


class TestNode(TestCase):
    def setUp(self):
        mage_setup()
        self.node = Node.objects.create(name="Test Node")

    def test_add_resonance(self):
        res = Resonance.objects.order_by("?").first()
        self.assertEqual(self.node.resonance_rating(res), 0)
        self.assertTrue(self.node.add_resonance(res))
        self.assertEqual(self.node.resonance_rating(res), 1)

    def test_filter_resonance(self):
        self.assertEqual(len(self.node.filter_resonance()), 65)
        for res in Resonance.objects.order_by("?")[:3]:
            self.assertTrue(self.node.add_resonance(res))
        self.assertEqual(len(self.node.filter_resonance(maximum=0)), 62)

    def test_total_resonance(self):
        resonance = Resonance.objects.order_by("?")[:2]
        for res in resonance:
            self.node.add_resonance(res)
            self.node.add_resonance(res)
        self.assertEqual(self.node.total_resonance(), 4)
        self.assertNotEqual(self.node.total_resonance(), 5)
        self.node.add_resonance(resonance[1])
        self.assertEqual(self.node.total_resonance(), 5)

    def test_check_resonance(self):
        r = Resonance.objects.create(name="Test Res")
        self.assertTrue(self.node.check_resonance(r))
        self.node.add_resonance(r)
        self.node.add_resonance(r)
        self.node.add_resonance(r)
        self.node.add_resonance(r)
        self.node.add_resonance(r)
        self.assertFalse(self.node.check_resonance(r))
        r2 = Resonance.objects.create(name="Test Res 2", forces=True)
        self.assertFalse(self.node.check_resonance(r2, sphere="life"))
        self.assertTrue(self.node.check_resonance(r2, sphere="forces"))
        self.assertTrue(self.node.check_resonance(r2))
        self.node.add_resonance(r2)
        self.node.add_resonance(r2)
        self.node.add_resonance(r2)
        self.node.add_resonance(r2)
        self.node.add_resonance(r2)
        self.assertFalse(self.node.check_resonance(r2, sphere="forces"))

    def test_has_resonance(self):
        self.node.rank = 1
        resonance = Resonance.objects.create(name="Test Resonance")
        self.node.add_resonance(resonance)
        self.assertTrue(self.node.has_resonance())

    def test_resonance_rating(self):
        resonance = Resonance.objects.create(name="Test Resonance")
        rating = 3
        NodeResonanceRating.objects.create(node=self.node, resonance=resonance, rating=rating)
        self.assertEqual(self.node.resonance_rating(resonance), rating)

    def test_set_rank(self):
        self.assertEqual(self.node.rank, 0)
        self.assertTrue(self.node.set_rank(3))
        self.assertEqual(self.node.rank, 3)
        self.assertEqual(self.node.points, 9)

    def test_resonance_postprocessing(self):
        merit1 = MeritFlaw.objects.create(name="Corrupted")
        merit1.add_rating(0)
        merit2 = MeritFlaw.objects.create(name="Sphere Attuned (Forces)")
        merit2.add_rating(0)
        Resonance.objects.create(name="Corrupted")
        Resonance.objects.create(
            name="Sphered",
            correspondence=True,
            entropy=True,
            forces=True,
            matter=True,
            life=True,
            time=True,
            prime=True,
            spirit=True,
            mind=True,
        )
        self.node.merits_and_flaws.add(merit1)
        self.node.merits_and_flaws.add(merit2)
        self.node.save()
        self.node.resonance_postprocessing()
        self.assertEqual(self.node.total_resonance(), 3)
        self.assertIn("Corrupted", [x.name for x in self.node.resonance.all()])
        self.assertGreaterEqual(len([x for x in self.node.resonance.all() if x.forces]), 1)

    def test_add_mf(self):
        num = self.node.total_mf()
        self.assertFalse(self.node.add_mf(MeritFlaw.objects.get(name="Node Merit 3"), 4))
        self.assertTrue(self.node.add_mf(MeritFlaw.objects.get(name="Node Merit 3"), 3))
        self.assertEqual(self.node.total_mf(), num + 3)

    def test_filter_mf(self):
        self.assertEqual(len(self.node.filter_mf()), 10)
        self.assertEqual(len(self.node.filter_mf(minimum=0)), 5)
        for mf in MeritFlaw.objects.all():
            if "Merit" in mf.name:
                self.node.add_mf(mf, mf.min_rating)
        self.assertEqual(len(self.node.filter_mf()), 5)
        self.assertEqual(len(self.node.filter_mf(maximum=0)), 5)
        for mf in MeritFlaw.objects.all():
            if "Flaw" in mf.name:
                self.node.add_mf(mf, mf.min_rating)
        self.assertEqual(len(self.node.filter_mf()), 0)

    def test_total_mf(self):
        self.assertEqual(self.node.total_mf(), 0)
        self.node.add_mf(MeritFlaw.objects.get(name="Node Merit 3"), 3)
        self.assertEqual(self.node.total_mf(), 3)
        self.node.add_mf(MeritFlaw.objects.get(name="Node Flaw 2"), -2)
        self.assertEqual(self.node.total_mf(), 1)

    def test_mf_rating(self):
        mf = MeritFlaw.objects.create(name="Test MF")
        mf.add_ratings([1, 2, 3])
        rating = 2
        NodeMeritFlawRating.objects.create(node=self.node, mf=mf, rating=rating)
        self.assertEqual(self.node.mf_rating(mf), rating)

    def test_total_merits(self):
        """Test inherited total_merits() method from MeritFlawBlock."""
        self.assertEqual(self.node.total_merits(), 0)
        self.node.add_mf(MeritFlaw.objects.get(name="Node Merit 3"), 3)
        self.assertEqual(self.node.total_merits(), 3)
        self.node.add_mf(MeritFlaw.objects.get(name="Node Merit 2"), 2)
        self.assertEqual(self.node.total_merits(), 5)
        # Flaws don't count toward merits total
        self.node.add_mf(MeritFlaw.objects.get(name="Node Flaw 1"), -1)
        self.assertEqual(self.node.total_merits(), 5)

    def test_total_flaws(self):
        """Test inherited total_flaws() method from MeritFlawBlock."""
        self.assertEqual(self.node.total_flaws(), 0)
        self.node.add_mf(MeritFlaw.objects.get(name="Node Flaw 2"), -2)
        self.assertEqual(self.node.total_flaws(), -2)
        self.node.add_mf(MeritFlaw.objects.get(name="Node Flaw 3"), -3)
        self.assertEqual(self.node.total_flaws(), -5)
        # Merits don't count toward flaws total
        self.node.add_mf(MeritFlaw.objects.get(name="Node Merit 1"), 1)
        self.assertEqual(self.node.total_flaws(), -5)

    def test_has_max_flaws(self):
        """Test inherited has_max_flaws() method from MeritFlawBlock."""
        self.assertFalse(self.node.has_max_flaws())
        # Add flaws totaling -7 (the max)
        self.node.add_mf(MeritFlaw.objects.get(name="Node Flaw 5"), -5)
        self.assertFalse(self.node.has_max_flaws())
        self.node.add_mf(MeritFlaw.objects.get(name="Node Flaw 2"), -2)
        self.assertTrue(self.node.has_max_flaws())

    def test_get_mf_and_rating_list(self):
        """Test inherited get_mf_and_rating_list() method from MeritFlawBlock."""
        self.assertEqual(self.node.get_mf_and_rating_list(), [])
        merit = MeritFlaw.objects.get(name="Node Merit 3")
        flaw = MeritFlaw.objects.get(name="Node Flaw 2")
        self.node.add_mf(merit, 3)
        self.node.add_mf(flaw, -2)
        mf_list = self.node.get_mf_and_rating_list()
        self.assertEqual(len(mf_list), 2)
        # Check that each tuple contains a MeritFlaw and its rating
        mf_dict = {mf.name: rating for mf, rating in mf_list}
        self.assertEqual(mf_dict["Node Merit 3"], 3)
        self.assertEqual(mf_dict["Node Flaw 2"], -2)

    def test_set_size(self):
        self.assertEqual(self.node.size, 0)
        self.assertEqual(self.node.get_size_display(), "Average Room")
        self.assertTrue(self.node.set_size(2))
        self.assertEqual(self.node.size, 2)
        self.assertEqual(self.node.get_size_display(), "Large Building")
        self.assertTrue(self.node.set_size(-2))
        self.assertEqual(self.node.size, -2)
        self.assertEqual(self.node.get_size_display(), "Household Object")

    def test_set_ratio(self):
        self.assertEqual(self.node.ratio, 0)
        self.assertEqual(self.node.get_ratio_display(), "0.5")
        self.assertTrue(self.node.set_ratio(2))
        self.assertEqual(self.node.ratio, 2)
        self.assertEqual(self.node.get_ratio_display(), "1.0")
        self.assertTrue(self.node.set_ratio(-2))
        self.assertEqual(self.node.ratio, -2)
        self.assertEqual(self.node.get_ratio_display(), "0.0")

    def test_update_output(self):
        self.node.rank = 4
        self.node.points = 1
        self.node.size = SizeChoices.LARGE
        self.node.save()
        resonance = Resonance.objects.create(name="Budget Resonance")
        NodeResonanceRating.objects.create(node=self.node, resonance=resonance, rating=2)
        NodeResonanceRating.objects.create(node=self.node, resonance=resonance, rating=4)
        self.assertTrue(self.node.add_mf(MeritFlaw.objects.get(name="Node Merit 3"), 3))
        self.assertTrue(self.node.add_mf(MeritFlaw.objects.get(name="Node Flaw 1"), -1))

        # After resonance, merits, flaws and size, seven points remain before ratio cost.
        cases = (
            (RatioChoices.TINY, 0, 9),
            (RatioChoices.SMALL, 2, 6),
            (RatioChoices.NORMAL, 3, 4),
            (RatioChoices.LARGE, 4, 2),
            (RatioChoices.HUGE, 5, 0),
        )
        for ratio, quintessence, tass in cases:
            with self.subTest(ratio=ratio):
                self.node.ratio = ratio
                self.node.save(update_fields=["ratio"])
                node = Node.objects.get(pk=self.node.pk)
                self.assertEqual(node.points, 1)
                self.assertTrue(node.update_output())
                self.assertEqual(
                    (node.quintessence_per_week, node.tass_per_week), (quintessence, tass)
                )

    def test_update_output_rejects_insufficient_resonance(self):
        node = Node.objects.create(name="Unfinished Node", rank=3)
        resonance = Resonance.objects.create(name="Partial Resonance")
        NodeResonanceRating.objects.create(node=node, resonance=resonance, rating=2)
        node.description = "Can still be edited before ratings are complete"
        node.save()
        node.refresh_from_db()
        self.assertEqual(node.rank, 3)
        self.assertEqual(node.description, "Can still be edited before ratings are complete")

        with self.assertRaisesRegex(ValidationError, "Resonance total must match or exceed rank"):
            node.update_output()

    def test_update_output_rejects_nonpositive_budget(self):
        self.node.set_rank(1)
        resonance = Resonance.objects.create(name="Spent Budget Resonance")
        NodeResonanceRating.objects.create(node=self.node, resonance=resonance, rating=1)
        self.assertTrue(self.node.add_mf(MeritFlaw.objects.get(name="Node Merit 3"), 3))

        for size in (SizeChoices.NORMAL, SizeChoices.LARGE):
            with self.subTest(size=size):
                self.node.size = size
                with self.assertRaisesRegex(ValidationError, "spend fewer points"):
                    self.node.update_output()

    def test_update_output_rejects_output_above_field_maximum_without_mutating(self):
        node = Node.objects.create(
            name="Overproductive Node",
            rank=10,
            points=7,
            size=SizeChoices.TINY,
            ratio=RatioChoices.TINY,
            quintessence_per_week=4,
            tass_per_week=6,
        )
        resonance = Resonance.objects.create(name="Maximum Budget Resonance")
        NodeResonanceRating.objects.create(node=node, resonance=resonance, rating=10)
        flaw = MeritFlaw.objects.create(name="Budget Flaw")
        flaw.add_rating(-10)
        NodeMeritFlawRating.objects.bulk_create(
            [NodeMeritFlawRating(node=node, mf=flaw, rating=-10) for _ in range(7)]
        )

        # With no Quintessence, base 30 plus credits 74 would produce 104 Tass.
        with self.assertRaises(ValidationError):
            node.update_output()

        self.assertEqual((node.points, node.quintessence_per_week, node.tass_per_week), (7, 4, 6))

    def test_has_output_forms(self):
        self.assertFalse(self.node.has_output_forms())
        self.node.set_output_forms("Quintessence", "Tass")
        self.assertTrue(self.node.has_output_forms())

    def test_set_output_forms(self):
        self.assertFalse(self.node.has_output_forms())
        self.assertTrue(self.node.set_output_forms("Quintessence", "Tass"))
        self.assertTrue(self.node.has_output_forms())

    def test_has_output(self):
        self.node.set_rank(3)
        resonance = Resonance.objects.create(name="Output Resonance")
        NodeResonanceRating.objects.create(node=self.node, resonance=resonance, rating=3)
        self.assertFalse(self.node.has_output())
        self.node.update_output()
        self.assertTrue(self.node.has_output())


class TestNodeDetailView(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(username="testuser", password="password")
        self.location = Node.objects.create(
            name="Test Node",
            owner=self.user,
            status="App",
        )
        self.url = self.location.get_absolute_url()

    def test_location_detail_view_status_code(self):
        self.client.login(username="testuser", password="password")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

    def test_location_detail_view_templates(self):
        self.client.login(username="testuser", password="password")
        response = self.client.get(self.url)
        self.assertTemplateUsed(response, "locations/mage/node/detail.html")


class TestNodeCreateView(TestCase):
    """Test Node create view GET requests."""

    def setUp(self):
        self.user = User.objects.create_user(username="testuser", password="password")
        self.url = Node.get_creation_url()

    def test_create_view_status_code(self):
        self.client.login(username="testuser", password="password")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

    def test_create_view_template(self):
        self.client.login(username="testuser", password="password")
        response = self.client.get(self.url)
        self.assertTemplateUsed(response, "locations/mage/node/form.html")


class TestNodeUpdateView(TestCase):
    """Test Node update view GET requests.

    Note: POST tests require complex setup with ObjectType and other dependencies
    which is beyond the scope of basic CRUD view tests. GET tests verify accessibility.
    """

    def setUp(self):
        self.st = User.objects.create_user(username="st_user", password="password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.chronicle.gameline_storytellers.add(self.st)
        self.chronicle.head_st = self.st
        self.chronicle.save(update_fields=["head_st"])
        self.node = Node.objects.create(
            name="Test Node",
            description="Test description",
            owner=self.st,
            chronicle=self.chronicle,
            status="App",
        )
        self.url = self.node.get_update_url()

    def test_update_view_status_code(self):
        self.client.login(username="st_user", password="password")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

    def test_update_view_template(self):
        self.client.login(username="st_user", password="password")
        response = self.client.get(self.url)
        self.assertTemplateUsed(response, "locations/mage/node/form.html")
