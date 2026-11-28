from django.test import SimpleTestCase
from django.urls import include, path
from django.views import View

from characters.views.core.human import HumanCharacterCreationView
from core import route_inventory
from core.views.generic import DictView


class StepView(View):
    pass


class DetailView(View):
    pass


class PublicView(View):
    pass


class FixtureRouter(DictView):
    view_mapping = {"class-default": DetailView}
    default_redirect = DetailView
    public_view_class = PublicView


class RouteInventoryTests(SimpleTestCase):
    def test_namespaced_route_and_all_router_targets_use_typed_rows(self):
        patterns = [
            path(
                "area/",
                include(
                    (
                        [
                            path(
                                "<int:pk>/",
                                FixtureRouter.as_view(
                                    chargen_router=True, view_mapping={"start": StepView}
                                ),
                                name="record",
                            )
                        ],
                        "area",
                    ),
                    namespace="desk",
                ),
            )
        ]

        (leaf,) = route_inventory.iter_patterns(patterns)
        self.assertIsInstance(leaf, route_inventory.NamedRoute)
        self.assertEqual((leaf.name, leaf.route), ("desk:record", "area/<int:pk>/"))
        rows = list(route_inventory.walk(patterns))
        self.assertTrue(all(isinstance(row, route_inventory.RoutedTarget) for row in rows))
        self.assertEqual(
            [(row.branch, row.view, row.chargen_step) for row in rows],
            [
                ("", FixtureRouter, False),
                ("start", StepView, True),
                ("<default>", DetailView, False),
                ("<public>", PublicView, False),
            ],
        )

    def test_real_chargen_router_flags_its_mapping_only(self):
        self.assertTrue(route_inventory.is_chargen_step(HumanCharacterCreationView, "view_mapping"))
        self.assertFalse(
            route_inventory.is_chargen_step(HumanCharacterCreationView, "default_redirect")
        )

    def test_broken_mapping_reports_error_and_still_audits_default(self):
        class BrokenRouter(DictView):
            default_redirect = DetailView

            @property
            def view_mapping(self):
                raise RuntimeError("invalid workflow")

        mapping, fallback = route_inventory.descendants(BrokenRouter)

        self.assertEqual(
            (mapping.branch, mapping.view, mapping.error),
            ("<mapping error>", None, "invalid workflow"),
        )
        self.assertIs(fallback.view, DetailView)

    def test_router_cycle_stops_after_the_first_cycle_edge(self):
        class CycleRouter(DictView):
            pass

        CycleRouter.view_mapping = {"cycle": CycleRouter}
        (branch,) = route_inventory.descendants(CycleRouter)

        self.assertEqual((branch.branch, branch.view), ("cycle", CycleRouter))

    def test_mounted_router_can_dispatch_to_its_default_configuration(self):
        class ReenteredRouter(DictView):
            view_mapping = {"ready": DetailView}

        rows = route_inventory.walk(
            [path("route/", ReenteredRouter.as_view(view_mapping={"ready": ReenteredRouter}))]
        )
        self.assertEqual(
            [(row.branch, row.view) for row in rows],
            [
                ("", ReenteredRouter),
                ("ready", ReenteredRouter),
                ("ready/ready", DetailView),
            ],
        )

    def test_bad_fallbacks_are_visible_and_named_redirects_are_allowed(self):
        class BrokenFallbacks(DictView):
            default_redirect = 123
            public_view_class = "wrong"

        default, public = route_inventory.descendants(BrokenFallbacks)
        self.assertEqual((default.branch, default.view, default.error), ("<default>", None, "123"))
        self.assertEqual((public.branch, public.view), ("<public>", None))

        class NamedRedirect(DictView):
            default_redirect = "accounts:login"

        self.assertEqual(list(route_inventory.descendants(NamedRedirect)), [])

    def test_methods_respect_initkwargs_at_the_mount(self):
        class MethodsView(View):
            def get(self, request):
                pass

            def post(self, request):
                pass

        (row,) = route_inventory.walk(
            [path("read/", MethodsView.as_view(http_method_names=["get"]))]
        )
        self.assertEqual(row.methods, "GET")
