"""Tests for XP spending service."""

from django.apps import apps
from django.contrib.auth.models import User
from django.test import TestCase, TransactionTestCase

from characters.models.core.ability_block import Ability
from characters.models.core.attribute_block import Attribute
from characters.models.core.background_block import Background, BackgroundRating
from characters.models.core.human import Human
from characters.models.core.merit_flaw_block import MeritFlaw, MeritFlawRating
from characters.models.mage.focus import Practice, Tenet
from characters.models.mage.mage import Mage, PracticeRating
from characters.models.mage.resonance import Resonance
from characters.models.mage.sphere import Sphere
from characters.services.xp_spending import (
    BastetXPSpendingService,
    CoraxXPSpendingService,
    FeraXPSpendingService,
    GarouXPSpendingService,
    MageXPSpendingService,
    VampireXPSpendingService,
    XPApplyResult,
    XPSpendingServiceFactory,
    XPSpendResult,
)
from game.models import Chronicle, ObjectType, XPSpendingRequest
from game.spending_approval import SpendingDecisionError, decide_spending_request


class TestXPSpendResult(TestCase):
    """Test XPSpendResult dataclass."""

    def test_success_result(self):
        """Test successful result creation."""
        result = XPSpendResult(
            success=True,
            trait="Strength",
            cost=4,
            message="Spent 4 XP on Strength",
        )
        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Strength")
        self.assertEqual(result.cost, 4)
        self.assertEqual(result.message, "Spent 4 XP on Strength")
        self.assertIsNone(result.error)

    def test_failure_result(self):
        """Test failure result creation."""
        result = XPSpendResult(
            success=False,
            trait="Strength",
            cost=0,
            message="",
            error="Insufficient XP",
        )
        self.assertFalse(result.success)
        self.assertEqual(result.error, "Insufficient XP")


class TestMageXPSpendingServiceAttributes(TestCase):
    """Test MageXPSpendingService attribute spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
            strength=2,
        )
        self.strength = Attribute.objects.create(name="Strength", property_name="strength")

    def test_spend_on_attribute(self):
        """Test spending XP on an attribute."""
        service = MageXPSpendingService(self.mage)
        quote = service.quote("Attribute", self.strength)
        result = service.spend("Attribute", self.strength)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Strength")
        self.assertEqual(result.cost, 8)  # current * 4 = 2 * 4 = 8
        self.assertIn("XP", result.message)
        request = XPSpendingRequest.objects.get(character_id=self.mage.pk)
        self.assertEqual(result.request, request)
        self.assertEqual(
            (quote.trait, quote.trait_type, quote.trait_value, quote.cost),
            (request.trait_name, request.trait_type, request.trait_value, request.cost),
        )

        # Verify XP was deducted
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.xp, 42)

    def test_spend_on_attribute_insufficient_xp(self):
        """Test spending on attribute with insufficient XP."""
        self.mage.xp = 1
        self.mage.save()

        service = MageXPSpendingService(self.mage)
        quote = service.quote("Attribute", self.strength)
        result = service.spend("Attribute", self.strength)

        self.assertFalse(result.success)
        self.assertIn("Insufficient", result.error)
        self.assertEqual(quote, result)


class TestMageXPSpendingServiceAbilities(TestCase):
    """Test MageXPSpendingService ability spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
            alertness=2,
        )
        self.alertness = Ability.objects.create(name="Alertness", property_name="alertness")

    def test_spend_on_ability(self):
        """Test spending XP on an ability."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("Ability", self.alertness)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Alertness")
        self.assertEqual(result.cost, 4)  # current * 2 = 2 * 2 = 4


class TestMageXPSpendingServiceBackgrounds(TestCase):
    """Test MageXPSpendingService background spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
        )
        self.resources = Background.objects.create(name="Resources", property_name="resources")
        # Create existing background rating
        self.bg_rating = BackgroundRating.objects.create(
            char=self.mage,
            bg=self.resources,
            rating=2,
            note="Family wealth",
        )

    def test_spend_on_new_background(self):
        """Test spending XP on a new background."""
        contacts = Background.objects.create(name="Contacts", property_name="contacts")
        service = MageXPSpendingService(self.mage)
        result = service.spend("New Background", contacts, note="Street informants")

        self.assertTrue(result.success)
        self.assertIn("Contacts", result.trait)
        self.assertEqual(result.cost, 5)  # new background = 5 XP

    def test_spend_on_existing_background(self):
        """Test spending XP on an existing background."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("Existing Background", self.bg_rating)

        self.assertTrue(result.success)
        self.assertIn("Resources", result.trait)
        self.assertEqual(result.cost, 6)  # current * 3 = 2 * 3 = 6


class TestMageXPSpendingServiceWillpower(TestCase):
    """Test MageXPSpendingService willpower spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
            willpower=5,
        )

    def test_spend_on_willpower(self):
        """Test spending XP on willpower."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("Willpower", None)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Willpower")
        self.assertEqual(result.cost, 5)  # current willpower cost


class TestMageXPSpendingServiceMeritFlaw(TestCase):
    """Test MageXPSpendingService merit/flaw spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.approver = User.objects.create_user(username="storyteller")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle", head_st=self.approver)
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
        )
        mage_type, _ = ObjectType.objects.get_or_create(
            name="mage", defaults={"type": "char", "gameline": "mta"}
        )
        self.acute_sense = MeritFlaw.objects.create(
            name="Acute Senses",
            max_rating=3,
        )
        self.acute_sense.ratings.create(value=1)
        self.two_dots = self.acute_sense.ratings.create(value=2)
        self.acute_sense.ratings.create(value=3)
        self.acute_sense.allowed_types.add(mage_type)

    def test_spend_on_merit_flaw(self):
        """Test spending XP on a merit/flaw."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("MeritFlaw", self.acute_sense, value=2)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Acute Senses")
        self.assertEqual(result.cost, 6)  # (2 - 0) * 3 = 6
        request = XPSpendingRequest.objects.get(character=self.mage)
        self.assertEqual((request.trait_value, request.cost, request.approved), (2, 6, "Pending"))
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.xp, 44)

    def test_refused_rating_does_not_create_request_or_deduct_xp(self):
        result = MageXPSpendingService(self.mage).spend("MeritFlaw", self.acute_sense, value=4)

        self.assertFalse(result.success)
        self.assertEqual(result.error, "Invalid rating for Acute Senses.")
        self.assertFalse(XPSpendingRequest.objects.filter(character=self.mage).exists())
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.xp, 50)

    def _paid_request_for_removed_rating(self):
        self.assertTrue(self.mage.add_mf(self.acute_sense, 1))
        result = MageXPSpendingService(self.mage).spend("MeritFlaw", self.acute_sense, value=2)
        self.assertTrue(result.success, result.error)
        self.assertEqual(result.cost, 3)
        request = XPSpendingRequest.objects.get(character=self.mage)
        self.acute_sense.ratings.remove(self.two_dots)
        return request

    def _assert_request_unchanged(self, request):
        request.refresh_from_db()
        self.mage.refresh_from_db()
        self.assertEqual(request.approved, "Pending")
        self.assertIsNone(request.approved_by_id)
        self.assertIsNone(request.approved_at)
        self.assertEqual(self.mage.xp, 47)
        self.assertEqual(self.mage.mf_rating(self.acute_sense), 1)

    def test_direct_approval_refuses_paid_request_for_removed_rating(self):
        request = self._paid_request_for_removed_rating()

        result = MageXPSpendingService(self.mage).apply(request, self.approver)

        self.assertFalse(result.success)
        self.assertEqual(result.error, "Invalid rating for Acute Senses.")
        self._assert_request_unchanged(request)

    def test_refused_decision_leaves_paid_request_pending_and_refundable(self):
        request = self._paid_request_for_removed_rating()

        with self.assertRaisesMessage(SpendingDecisionError, "Invalid rating for Acute Senses."):
            decide_spending_request(
                XPSpendingRequest, self.mage, request.pk, self.approver, "approve"
            )

        self._assert_request_unchanged(request)
        result = decide_spending_request(
            XPSpendingRequest, self.mage, request.pk, self.approver, "deny"
        )
        self.assertTrue(result.success, result.error)
        request.refresh_from_db()
        self.mage.refresh_from_db()
        self.assertEqual(request.approved, "Denied")
        self.assertEqual(self.mage.xp, 50)
        self.assertEqual(self.mage.mf_rating(self.acute_sense), 1)


class TestMeritFlawApprovalAtomicity(TransactionTestCase):
    def test_rating_constraint_failure_does_not_leave_a_new_rating_row(self):
        character = Human.objects.create(name="Subject", xp=50)
        approver = User.objects.create_user(username="storyteller")
        merit = MeritFlaw.objects.create(name="Out-of-range catalogue entry")
        merit.add_rating(11)
        request = character.spend_xp(
            trait_display=merit.name, category="meritflaw", trait_value=11, cost=33
        )

        result = XPSpendingServiceFactory.get_service(character).apply(request, approver)

        self.assertFalse(result.success)
        self.assertFalse(MeritFlawRating.objects.filter(character=character, mf=merit).exists())
        request.refresh_from_db()
        character.refresh_from_db()
        self.assertEqual(request.approved, "Pending")
        self.assertIsNone(request.approved_by_id)
        self.assertIsNone(request.approved_at)
        self.assertEqual(character.xp, 17)


class TestMageXPSpendingServiceSpheres(TestCase):
    """Test MageXPSpendingService sphere spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.forces = Sphere.objects.create(name="Forces", property_name="forces")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=3,
            xp=50,
            forces=1,
            affinity_sphere=self.forces,
        )

    def test_spend_on_affinity_sphere(self):
        """Test spending XP on an affinity sphere."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("Sphere", self.forces)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Forces")
        # Affinity sphere cost: 7 * current = 7 * 1 = 7
        self.assertEqual(result.cost, 7)

    def test_spend_on_non_affinity_sphere(self):
        """Test spending XP on a non-affinity sphere."""
        prime = Sphere.objects.create(name="Prime", property_name="prime")
        self.mage.prime = 1
        self.mage.save()

        service = MageXPSpendingService(self.mage)
        result = service.spend("Sphere", prime)

        self.assertTrue(result.success)
        # Regular sphere cost: 8 * current = 8 * 1 = 8
        self.assertEqual(result.cost, 8)


class TestMageXPSpendingServiceTenets(TestCase):
    """Test MageXPSpendingService tenet spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.metaphysical = Tenet.objects.create(name="Everything is Data", tenet_type="met")
        self.personal = Tenet.objects.create(name="Self-Empowerment", tenet_type="per")
        self.ascension = Tenet.objects.create(
            name="Enlightenment Through Technology", tenet_type="asc"
        )
        self.other_tenet = Tenet.objects.create(name="All Is One", tenet_type="oth")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
            metaphysical_tenet=self.metaphysical,
            personal_tenet=self.personal,
            ascension_tenet=self.ascension,
        )

    def test_spend_on_tenet(self):
        """Test spending XP to add a tenet."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("Tenet", self.other_tenet)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "All Is One")
        self.assertEqual(result.cost, 0)  # Tenets are free

    def test_spend_on_remove_tenet(self):
        """Test spending XP to remove a tenet."""
        self.mage.other_tenets.add(self.other_tenet)
        self.mage.save()

        service = MageXPSpendingService(self.mage)
        result = service.spend("Remove Tenet", self.other_tenet)

        self.assertTrue(result.success)
        self.assertIn("Remove", result.trait)


class TestMageXPSpendingServicePractices(TestCase):
    """Test MageXPSpendingService practice spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
        )
        self.high_ritual = Practice.objects.create(name="High Ritual")
        # Create a practice rating
        PracticeRating.objects.create(
            mage=self.mage,
            practice=self.high_ritual,
            rating=1,
        )

    def test_spend_on_practice(self):
        """Test spending XP on a practice."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("Practice", self.high_ritual)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "High Ritual")
        # Practice cost: 1 * current = 1 * 1 = 1
        self.assertEqual(result.cost, 1)


class TestMageXPSpendingServiceArete(TestCase):
    """Test MageXPSpendingService Arete spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=2,
            xp=50,
        )

    def test_spend_on_arete(self):
        """Test spending XP on Arete."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("Arete", None)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Arete")
        # Arete cost: 8 * current = 8 * 2 = 16
        self.assertEqual(result.cost, 16)


class TestMageXPSpendingServiceResonance(TestCase):
    """Test MageXPSpendingService resonance spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
        )

    def test_spend_on_new_resonance(self):
        """Test spending XP on a new resonance."""
        service = MageXPSpendingService(self.mage)
        quote = service.quote("Resonance", resonance="Dynamic")
        self.assertEqual((quote.trait_value, quote.cost), (1, 5))
        self.assertFalse(Resonance.objects.filter(name="Dynamic").exists())

        result = service.spend("Resonance", None, resonance="Dynamic")

        self.assertTrue(result.success)
        self.assertIn("Dynamic", result.trait)
        # New resonance cost: 5 (for rating 0)
        self.assertEqual(result.cost, 5)
        self.assertTrue(Resonance.objects.filter(name="Dynamic").exists())


class TestMageXPSpendingServiceRotePoints(TestCase):
    """Test MageXPSpendingService rote points spending."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
            rote_points=0,
        )

    def test_spend_on_rote_points(self):
        """Test spending XP on rote points."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("Rote Points", None)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Rote Points")
        # Rote points cost: 1 XP per point (buying 3 at a time)
        self.assertEqual(result.cost, 1)


class TestMageXPSpendingServiceUnknownCategory(TestCase):
    """Test MageXPSpendingService with unknown category."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
        )

    def test_unknown_category_returns_error(self):
        """Test that unknown category returns an error."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("Unknown Category", None)

        self.assertFalse(result.success)
        self.assertIn("Unknown", result.error)


class TestXPSpendingServiceFactory(TestCase):
    """Test XPSpendingServiceFactory returns correct services."""

    def setUp(self):

        self.factory = XPSpendingServiceFactory
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")

    def test_factory_returns_mage_service_for_mage(self):
        """Test factory returns MageXPSpendingService for mage characters."""
        mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            arete=1,
        )
        service = self.factory.get_service(mage)
        self.assertIsInstance(service, MageXPSpendingService)

    def test_factory_returns_correct_service_for_registered_types(self):
        """Test factory has all expected character types registered."""
        expected_types = [
            "human",
            "mage",
            "vampire",
            "werewolf",
            "wraith",
            "changeling",
            "demon",
            "hunter",
            "mummy",
            "sorcerer",
            "companion",
            "ghoul",
            "revenant",
            "kinfolk",
            "bastet",
            "corax",
        ]
        for char_type in expected_types:
            self.assertIn(
                char_type,
                self.factory._service_map,
                f"Character type '{char_type}' not registered in factory",
            )


class TestHandlerInheritance(TestCase):
    """Test that handler inheritance works correctly via metaclass."""

    def test_mage_service_has_human_handlers(self):
        """Test MageXPSpendingService inherits HumanXPSpendingService handlers."""
        # Human handlers that should be inherited
        human_handlers = [
            "Attribute",
            "Ability",
            "New Background",
            "Existing Background",
            "Willpower",
            "MeritFlaw",
        ]
        for handler in human_handlers:
            self.assertIn(
                handler,
                MageXPSpendingService._handlers,
                f"Handler '{handler}' not inherited by MageXPSpendingService",
            )

    def test_mage_service_has_mage_specific_handlers(self):
        """Test MageXPSpendingService has its own handlers."""
        mage_handlers = [
            "Sphere",
            "Arete",
            "Practice",
            "Tenet",
            "Remove Tenet",
            "Resonance",
            "Rote Points",
        ]
        for handler in mage_handlers:
            self.assertIn(
                handler,
                MageXPSpendingService._handlers,
                f"Handler '{handler}' not found in MageXPSpendingService",
            )

    def test_vampire_service_inherits_from_vtm_human(self):
        """Test VampireXPSpendingService inherits VtMHumanXPSpendingService handlers."""
        # VtMHuman adds Virtue handler, Vampire should inherit it
        self.assertIn("Virtue", VampireXPSpendingService._handlers)
        # Plus Vampire-specific handlers
        self.assertIn("Discipline", VampireXPSpendingService._handlers)
        self.assertIn("Morality", VampireXPSpendingService._handlers)

    def test_garou_service_has_werewolf_handlers(self):
        """Test GarouXPSpendingService has werewolf-specific handlers."""
        werewolf_handlers = ["Gift", "Rite", "Rage", "Gnosis"]
        for handler in werewolf_handlers:
            self.assertIn(
                handler,
                GarouXPSpendingService._handlers,
                f"Handler '{handler}' not found in GarouXPSpendingService",
            )

    def test_fera_services_inherit_from_garou(self):
        """Test Fera services inherit Garou handlers."""
        for service_class in [
            FeraXPSpendingService,
            BastetXPSpendingService,
            CoraxXPSpendingService,
        ]:
            self.assertIn(
                "Gift",
                service_class._handlers,
                f"Gift handler not inherited by {service_class.__name__}",
            )
            self.assertIn(
                "Gnosis",
                service_class._handlers,
                f"Gnosis handler not inherited by {service_class.__name__}",
            )


class TestAvailableCategories(TestCase):
    """Test available_categories property returns correct handlers."""

    def test_mage_available_categories(self):
        """Test MageXPSpendingService.available_categories returns all categories."""
        user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        mage = Mage.objects.create(
            name="Test Mage",
            owner=user,
            chronicle=chronicle,
            arete=1,
        )
        service = MageXPSpendingService(mage)
        categories = service.available_categories

        # Should include human + mage categories
        expected = [
            "Attribute",
            "Ability",
            "New Background",
            "Existing Background",
            "Willpower",
            "MeritFlaw",
            "Sphere",
            "Arete",
            "Practice",
            "Tenet",
            "Remove Tenet",
            "Resonance",
            "Rote Points",
        ]
        for cat in expected:
            self.assertIn(cat, categories, f"Category '{cat}' not in available_categories")


# =============================================================================
# APPLY/DENY TESTS
# =============================================================================


class TestXPApplyResult(TestCase):
    """Test XPApplyResult dataclass."""

    def test_success_result(self):
        """Test successful apply result creation."""
        result = XPApplyResult(
            success=True,
            trait="Strength",
            message="Approved Strength increase to 3",
        )
        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Strength")
        self.assertEqual(result.message, "Approved Strength increase to 3")
        self.assertIsNone(result.error)

    def test_failure_result(self):
        """Test failure apply result creation."""
        result = XPApplyResult(
            success=False,
            trait="Unknown",
            message="",
            error="Unknown trait type",
        )
        self.assertFalse(result.success)
        self.assertEqual(result.error, "Unknown trait type")


class TestApplyAttribute(TestCase):
    """Test applying attribute XP spending requests."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.approver = User.objects.create_user(
            username="approver", email="approver@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
            strength=2,
        )
        self.strength = Attribute.objects.create(name="Strength", property_name="strength")

    def test_apply_attribute(self):
        """Test applying an approved attribute XP request."""
        # Create pending request
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Strength",
            trait_type="attribute",
            trait_value=3,
            cost=8,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Strength")
        self.assertIn("Approved", result.message)

        # Verify attribute was increased
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.strength, 3)

        # Verify request was marked approved
        xp_request.refresh_from_db()
        self.assertEqual(xp_request.approved, "Approved")
        self.assertEqual(xp_request.approved_by, self.approver)
        self.assertIsNotNone(xp_request.approved_at)


class TestApplyAbility(TestCase):
    """Test applying ability XP spending requests."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.approver = User.objects.create_user(
            username="approver", email="approver@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
            alertness=2,
        )
        self.alertness = Ability.objects.create(name="Alertness", property_name="alertness")

    def test_apply_ability(self):
        """Test applying an approved ability XP request."""
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Alertness",
            trait_type="ability",
            trait_value=3,
            cost=4,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Alertness")

        # Verify ability was increased
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.alertness, 3)


class TestApplyBackground(TestCase):
    """Test applying background XP spending requests."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.approver = User.objects.create_user(
            username="approver", email="approver@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
        )
        self.resources = Background.objects.create(name="Resources", property_name="resources")
        self.bg_rating = BackgroundRating.objects.create(
            char=self.mage,
            bg=self.resources,
            rating=2,
            note="Family wealth",
        )

    def test_apply_existing_background(self):
        """Test applying an existing background XP request."""
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Resources (Family wealth)",
            trait_type="background",
            trait_value=3,
            cost=6,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertTrue(result.success)

        # Verify background rating was increased
        self.bg_rating.refresh_from_db()
        self.assertEqual(self.bg_rating.rating, 3)

    def test_apply_new_background(self):
        """Test applying a new background XP request."""
        Background.objects.create(name="Contacts", property_name="contacts")

        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Contacts (Street informants)",
            trait_type="new-background",
            trait_value=1,
            cost=5,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertTrue(result.success)

        # Verify new background was created
        new_bg = self.mage.backgrounds.filter(bg__name="Contacts").first()
        self.assertIsNotNone(new_bg)
        self.assertEqual(new_bg.rating, 1)
        self.assertEqual(new_bg.note, "Street informants")

    def test_apply_existing_background_without_matching_rating_fails(self):
        """A request whose rating no longer matches is refused and stays pending."""
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Resources (Old note)",
            trait_type="background",
            trait_value=3,
            cost=6,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertFalse(result.success)
        self.assertIn("Resources (Old note)", result.error)
        xp_request.refresh_from_db()
        self.assertEqual(xp_request.approved, "Pending")
        self.assertIsNone(xp_request.approved_by)
        self.bg_rating.refresh_from_db()
        self.assertEqual(self.bg_rating.rating, 2)

    def test_apply_existing_background_with_parenthesised_note(self):
        """A note that itself holds parentheses still finds its rating."""
        contacts = Background.objects.create(name="Contacts", property_name="contacts")
        rating = BackgroundRating.objects.create(
            char=self.mage, bg=contacts, rating=1, note="Police (Vice)"
        )
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Contacts (Police (Vice))",
            trait_type="background",
            trait_value=2,
            cost=3,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertTrue(result.success, result.error)
        rating.refresh_from_db()
        self.assertEqual(rating.rating, 2)
        xp_request.refresh_from_db()
        self.assertEqual(xp_request.approved, "Approved")

    def test_apply_existing_background_refuses_stale_rating(self):
        """The rating the request paid for is written, never one dot more."""
        self.bg_rating.rating = 3
        self.bg_rating.save()
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Resources (Family wealth)",
            trait_type="background",
            trait_value=3,
            cost=6,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertFalse(result.success)
        self.assertIn("3", result.error)
        self.bg_rating.refresh_from_db()
        self.assertEqual(self.bg_rating.rating, 3)
        xp_request.refresh_from_db()
        self.assertEqual(xp_request.approved, "Pending")

    def test_apply_new_background_with_parenthesised_note(self):
        """A new background keeps the whole note, parentheses included."""
        Background.objects.create(name="Contacts", property_name="contacts")
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Contacts (Police (Vice))",
            trait_type="new-background",
            trait_value=1,
            cost=5,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertTrue(result.success, result.error)
        new_bg = self.mage.backgrounds.get(bg__name="Contacts")
        self.assertEqual(new_bg.note, "Police (Vice)")
        self.assertEqual(new_bg.rating, 1)


class TestApplyWillpower(TestCase):
    """Test applying willpower XP spending requests."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.approver = User.objects.create_user(
            username="approver", email="approver@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
            willpower=5,
        )

    def test_apply_willpower(self):
        """Test applying a willpower XP request."""
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Willpower",
            trait_type="willpower",
            trait_value=6,
            cost=5,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Willpower")

        # Verify willpower was increased
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.willpower, 6)


class TestApplySphere(TestCase):
    """Test applying sphere XP spending requests."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.approver = User.objects.create_user(
            username="approver", email="approver@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.forces = Sphere.objects.create(name="Forces", property_name="forces")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=3,
            xp=50,
            forces=1,
            affinity_sphere=self.forces,
        )

    def test_apply_sphere(self):
        """Test applying a sphere XP request."""
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Forces",
            trait_type="sphere",
            trait_value=2,
            cost=7,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Forces")

        # Verify sphere was increased
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.forces, 2)


class TestApplyArete(TestCase):
    """Test applying arete XP spending requests."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.approver = User.objects.create_user(
            username="approver", email="approver@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=2,
            xp=50,
        )

    def test_apply_arete(self):
        """Test applying an arete XP request."""
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Arete",
            trait_type="arete",
            trait_value=3,
            cost=16,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertTrue(result.success)
        self.assertEqual(result.trait, "Arete")

        # Verify arete was increased
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.arete, 3)


class TestDenyXPRequest(TestCase):
    """Test denying XP spending requests."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.denier = User.objects.create_user(
            username="denier", email="denier@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=42,  # After spending 8 XP on strength
            strength=2,
        )

    def test_deny_refunds_xp(self):
        """Test that denying a request refunds the XP cost."""
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Strength",
            trait_type="attribute",
            trait_value=3,
            cost=8,
            approved="Pending",
        )

        initial_xp = self.mage.xp  # 42

        service = MageXPSpendingService(self.mage)
        result = service.deny(xp_request, self.denier)

        self.assertTrue(result.success)
        self.assertIn("refunded", result.message)
        self.assertIn("8", result.message)

        # Verify XP was refunded
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.xp, initial_xp + 8)  # 42 + 8 = 50

        # Verify request was marked denied
        xp_request.refresh_from_db()
        self.assertEqual(xp_request.approved, "Denied")
        self.assertEqual(xp_request.approved_by, self.denier)
        self.assertIsNotNone(xp_request.approved_at)

    def test_deny_does_not_change_trait(self):
        """Test that denying a request does not change the trait value."""
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Strength",
            trait_type="attribute",
            trait_value=3,
            cost=8,
            approved="Pending",
        )

        initial_strength = self.mage.strength  # 2

        service = MageXPSpendingService(self.mage)
        service.deny(xp_request, self.denier)

        # Verify strength was NOT changed
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.strength, initial_strength)


class TestApplyUnknownTraitType(TestCase):
    """Test applying requests with unknown trait types."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.approver = User.objects.create_user(
            username="approver", email="approver@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=1,
            xp=50,
        )

    def test_unknown_trait_type_returns_error(self):
        """Test that unknown trait type returns an error."""
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Unknown Trait",
            trait_type="unknown_type",
            trait_value=1,
            cost=10,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertFalse(result.success)
        self.assertIn("Unknown trait type", result.error)


class TestApplierInheritance(TestCase):
    """Test that applier inheritance works correctly via metaclass."""

    def test_mage_service_has_human_appliers(self):
        """Test MageXPSpendingService inherits HumanXPSpendingService appliers."""
        human_appliers = [
            "attribute",
            "ability",
            "background",
            "new-background",
            "willpower",
            "meritflaw",
        ]
        for applier_type in human_appliers:
            self.assertIn(
                applier_type,
                MageXPSpendingService._appliers,
                f"Applier '{applier_type}' not inherited by MageXPSpendingService",
            )

    def test_mage_service_has_mage_specific_appliers(self):
        """Test MageXPSpendingService has its own appliers."""
        mage_appliers = [
            "sphere",
            "arete",
            "practice",
            "tenet",
            "remove tenet",
            "resonance",
            "rotes",
        ]
        for applier_type in mage_appliers:
            self.assertIn(
                applier_type,
                MageXPSpendingService._appliers,
                f"Applier '{applier_type}' not found in MageXPSpendingService",
            )

    def test_vampire_service_inherits_appliers(self):
        """Test VampireXPSpendingService inherits appliers correctly."""
        # VtMHuman adds virtue applier
        self.assertIn("virtue", VampireXPSpendingService._appliers)
        # Plus Vampire-specific appliers
        self.assertIn("discipline", VampireXPSpendingService._appliers)
        self.assertIn("morality", VampireXPSpendingService._appliers)

    def test_garou_service_has_werewolf_appliers(self):
        """Test GarouXPSpendingService has werewolf-specific appliers."""
        werewolf_appliers = ["gift", "rite", "rage", "gnosis"]
        for applier_type in werewolf_appliers:
            self.assertIn(
                applier_type,
                GarouXPSpendingService._appliers,
                f"Applier '{applier_type}' not found in GarouXPSpendingService",
            )


class TestAvailableAppliers(TestCase):
    """Test available_appliers property returns correct appliers."""

    def test_mage_available_appliers(self):
        """Test MageXPSpendingService.available_appliers returns all appliers."""
        user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        mage = Mage.objects.create(
            name="Test Mage",
            owner=user,
            chronicle=chronicle,
            arete=1,
        )
        service = MageXPSpendingService(mage)
        appliers = service.available_appliers

        # Should include human + mage appliers
        expected = [
            "attribute",
            "ability",
            "background",
            "new-background",
            "willpower",
            "meritflaw",
            "sphere",
            "arete",
            "practice",
            "tenet",
            "remove tenet",
            "resonance",
            "rotes",
        ]
        for app in expected:
            self.assertIn(app, appliers, f"Applier '{app}' not in available_appliers")


class TestSphereAreteXPValidation(TestCase):
    """Test that sphere XP spending respects Arete limits."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.forces = Sphere.objects.create(name="Forces", property_name="forces")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=2,  # Arete is 2
            xp=50,
            forces=2,  # Forces is already at Arete level
        )

    def test_sphere_cannot_exceed_arete_xp(self):
        """Test that spending XP on a sphere that would exceed Arete fails."""
        service = MageXPSpendingService(self.mage)
        result = service.spend("Sphere", self.forces)

        self.assertFalse(result.success)
        self.assertIn("cannot exceed Arete", result.error)

    def test_sphere_at_arete_cannot_increase_xp(self):
        """Test sphere exactly at Arete limit cannot be increased with XP."""
        self.mage.forces = 2
        self.mage.arete = 2
        self.mage.save()

        service = MageXPSpendingService(self.mage)
        result = service.spend("Sphere", self.forces)

        self.assertFalse(result.success)
        self.assertIn("cannot exceed Arete", result.error)

    def test_sphere_below_arete_can_increase_xp(self):
        """Test sphere below Arete limit can be increased with XP."""
        self.mage.forces = 1
        self.mage.arete = 3
        self.mage.save()

        service = MageXPSpendingService(self.mage)
        result = service.spend("Sphere", self.forces)

        self.assertTrue(result.success)


class TestApplySphereAreteValidation(TestCase):
    """Test that applying sphere XP requests respects Arete limits."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.approver = User.objects.create_user(
            username="approver", email="approver@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.forces = Sphere.objects.create(name="Forces", property_name="forces")
        self.mage = Mage.objects.create(
            name="Test Mage",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            arete=2,
            xp=50,
            forces=1,
        )

    def test_apply_sphere_exceeds_arete_fails(self):
        """Test that applying a sphere request that exceeds Arete fails."""
        # Create a request that would exceed Arete
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Forces",
            trait_type="sphere",
            trait_value=3,  # Would exceed Arete of 2
            cost=8,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertFalse(result.success)
        self.assertIn("cannot exceed Arete", result.error)

        # Verify sphere was NOT changed
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.forces, 1)

    def test_apply_sphere_within_arete_succeeds(self):
        """Test that applying a sphere request within Arete succeeds."""
        xp_request = XPSpendingRequest.objects.create(
            character=self.mage,
            trait_name="Forces",
            trait_type="sphere",
            trait_value=2,  # Equals Arete of 2
            cost=10,
            approved="Pending",
        )

        service = MageXPSpendingService(self.mage)
        result = service.apply(xp_request, self.approver)

        self.assertTrue(result.success)

        # Verify sphere was changed
        self.mage.refresh_from_db()
        self.assertEqual(self.mage.forces, 2)


class TestEveryCharacterTypeCanSpendXP(TestCase):
    """The services call spend_xp with keywords; every model must accept them."""

    def test_willpower_spend_files_a_request_for_every_character_type(self):
        user = User.objects.create_user(username="spender")
        models = [
            model
            for model in apps.get_app_config("characters").get_models()
            if issubclass(model, Human) and not model._meta.abstract
        ]
        self.assertGreater(len(models), 30)
        for model in models:
            with self.subTest(type=model.type):
                character = model(name=f"XP {model.type}", owner=user, xp=50)
                for field in model._meta.concrete_fields:
                    # Types such as Inanimae require a choice (kingdom, season...).
                    if field.choices and not field.blank and not getattr(character, field.attname):
                        setattr(character, field.attname, field.choices[0][0])
                character.save()
                service = XPSpendingServiceFactory.get_service(character)
                result = service.spend("Willpower")
                self.assertTrue(result.success, result.error)
                self.assertTrue(
                    XPSpendingRequest.objects.filter(
                        character=character, trait_type="willpower"
                    ).exists()
                )
