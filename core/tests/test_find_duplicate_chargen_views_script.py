from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent

from django.test import SimpleTestCase

from characters.chargen.definitions import WORKFLOWS
from scripts.find_duplicate_chargen_views import duplicate_report

REPO_ROOT = Path(__file__).resolve().parents[2]


class FindDuplicateChargenViewsTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.report = duplicate_report(REPO_ROOT)

    def test_report_counts_the_common_chargen_families(self):
        families = self.report["families"]
        for name in (
            "AlliesView",
            "AttributeView",
            "BackgroundsView",
            "BasicsView",
            "CreationView",
        ):
            with self.subTest(family=name):
                self.assertGreaterEqual(families.get(name, {}).get("classes", 0), 15)
        self.assertTrue({"CreateView", "DetailView", "UpdateView"}.isdisjoint(families))

    def test_report_includes_every_registered_step_class(self):
        reported = {entry["class"] for entry in self.report["classes"]}
        registered = {step.view_path for workflow in WORKFLOWS.values() for step in workflow.steps}
        self.assertEqual(registered - reported, set())

    def test_report_includes_the_biography_implementation_behind_its_adapter(self):
        methods = {entry["class"]: entry["methods"] for entry in self.report["classes"]}
        base = "characters.views.core.human.HumanBiographicalInformation"
        self.assertTrue(methods.get(base))
        self.assertEqual(methods[f"{base}ChargenView"], [])

    def test_report_groups_shared_extras_with_its_adapters(self):
        families = {entry["class"]: entry["family"] for entry in self.report["classes"]}
        self.assertEqual(families["characters.views.core.extras.CharacterExtrasView"], "ExtrasView")

    def test_report_groups_exact_methods_and_shapes_in_a_new_family(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            views = root / "characters" / "views"
            views.mkdir(parents=True)
            for prefix, rating in (("Ash", 1), ("Briar", 1), ("Cedar", 2)):
                path = views / f"{prefix.lower()}.py"
                path.write_text(
                    dedent(
                        f"""
                        from characters.views.core.chargen_mixins import ChargenStepMixin

                        class {prefix}BasicsView(FormView):
                            pass

                        class {prefix}LegendsView(ChargenStepMixin, UpdateView):
                            async def get_rating(self):
                                "{prefix}'s docstring."
                                return {rating}

                        class {prefix}ExtraLegendsView({prefix}LegendsView):
                            label = "Additional Legends"

                        class {prefix}LegendsDetailView(DetailView):
                            async def get_rating(self):
                                return {rating}
                        """
                    ),
                    encoding="utf-8",
                )

            (views / "catalog.py").write_text(
                dedent(
                    """
                    from .ash import AshLegendsView as LegendsStep

                    class CatalogLegendsView(LegendsStep):
                        pass

                    class AshLegendsView(DetailView):
                        pass

                    class CatalogDetailView(AshLegendsView):
                        pass
                    """
                ),
                encoding="utf-8",
            )
            report = duplicate_report(root)

        self.assertEqual(
            report["families"].get("LegendsView"),
            {"classes": 3, "own_implementations": 3, "lines": 12},
        )
        self.assertEqual(
            report["families"].get("ExtraLegendsView"),
            {"classes": 3, "own_implementations": 0, "lines": 6},
        )
        classes = [
            "characters.views.ash.AshLegendsView",
            "characters.views.briar.BriarLegendsView",
            "characters.views.cedar.CedarLegendsView",
        ]
        self.assertEqual(
            report["duplicate_groups"],
            {"exact": [classes[:2]], "shape": [classes]},
        )
        self.assertNotIn("LegendsDetailView", report["families"])
        reported = {entry["class"] for entry in report["classes"]}
        self.assertIn("characters.views.catalog.CatalogLegendsView", reported)
        self.assertNotIn("characters.views.catalog.AshLegendsView", reported)
        self.assertNotIn("characters.views.catalog.CatalogDetailView", reported)
