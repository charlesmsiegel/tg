import ast
import contextlib
import io
from pathlib import Path
from shutil import copymode
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from django.urls import path
from django.views.generic import DetailView

from characters.models.core import CharacterModel
from core.api.auth import LoginView
from core.registries import get_registry
from core.route_policy_manifest import VIEW_POLICIES
from core.views.generic import DictView
from scripts import build_route_policy_manifest as generator

MANIFEST = Path(__file__).resolve().parents[2] / "core" / "route_policy_manifest.py"


class ProposedCharacterDetailView(DetailView):
    model = CharacterModel


class BuildRoutePolicyManifestTests(SimpleTestCase):
    def test_default_output_preserves_the_reviewed_manifest(self):
        before = MANIFEST.read_bytes()
        stdout = io.StringIO()
        with (
            contextlib.redirect_stdout(stdout),
            mock.patch.object(generator, "write_candidate") as write,
            mock.patch.object(generator, "classify", side_effect=AssertionError("reviewed view")),
        ):
            generator.main([])

        write.assert_not_called()
        self.assertEqual(MANIFEST.read_bytes(), before)
        source = stdout.getvalue()
        self.assertEqual(source, MANIFEST.read_text(encoding="utf-8"))
        namespace = {}
        exec(compile(ast.parse(source), str(MANIFEST), "exec"), namespace)
        self.assertEqual(namespace["VIEW_POLICIES"], VIEW_POLICIES)
        registered = {
            action.view_path
            for app in ("items", "locations")
            for entry in get_registry(app)
            for action in entry.actions.values()
        }
        self.assertTrue(registered.isdisjoint(namespace["VIEW_POLICIES"]))

    def test_explicit_output_creates_only_the_requested_candidate(self):
        before = MANIFEST.read_bytes()
        with TemporaryDirectory() as directory:
            output = Path(directory) / "candidate.py"
            generator.main(["--output", str(output)])
            self.assertEqual(
                output.read_text(encoding="utf-8"), MANIFEST.read_text(encoding="utf-8")
            )
        self.assertEqual(MANIFEST.read_bytes(), before)

    def test_explicit_manifest_destination_replaces_the_temporary_manifest(self):
        with TemporaryDirectory() as directory:
            reviewed = Path(directory) / "route_policy_manifest.py"
            reviewed.write_bytes(MANIFEST.read_bytes())
            candidate = "core.views.test_candidate.NewView"
            with (
                mock.patch.object(generator, "MANIFEST", reviewed),
                mock.patch.object(
                    generator, "build_policies", return_value=VIEW_POLICIES | {candidate: "LOGIN"}
                ),
                mock.patch.object(generator, "copymode", wraps=copymode) as preserve_mode,
            ):
                generator.main(["--output", str(reviewed)])

            self.assertIn(f"\n{candidate}\n", reviewed.read_text(encoding="utf-8"))
            self.assertEqual(preserve_mode.call_args.args[0], reviewed)

    def test_diff_is_empty_for_the_reviewed_manifest(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            generator.main(["--diff"])
        self.assertEqual(stdout.getvalue(), "")

    def test_diff_reveals_a_new_candidate_without_writing(self):
        before = MANIFEST.read_bytes()
        candidate = "core.views.test_candidate.NewView"
        stdout = io.StringIO()
        with (
            contextlib.redirect_stdout(stdout),
            mock.patch.object(
                generator, "build_policies", return_value=VIEW_POLICIES | {candidate: "LOGIN"}
            ),
        ):
            generator.main(["--diff"])
        self.assertIn(f"+{candidate}\n", stdout.getvalue())
        self.assertEqual(MANIFEST.read_bytes(), before)

    def test_classifies_a_new_routed_view_and_preserves_a_reviewed_view(self):
        resolver = SimpleNamespace(
            url_patterns=[
                path("api/auth/login/", LoginView.as_view()),
                path("characters/<int:pk>/", ProposedCharacterDetailView.as_view()),
            ]
        )
        with (
            mock.patch.object(generator, "get_resolver", return_value=resolver),
            mock.patch.object(generator, "classify", wraps=generator.classify) as classify,
        ):
            policies = generator.build_policies()

        candidate = f"{__name__}.ProposedCharacterDetailView"
        reviewed = "core.api.auth.LoginView"
        classify.assert_called_once_with(candidate, ProposedCharacterDetailView, set())
        self.assertEqual(policies, {candidate: "OBJECT_DETAIL", reviewed: VIEW_POLICIES[reviewed]})

    def test_invalid_router_branch_blocks_candidate_generation(self):
        class BrokenRouter(DictView):
            view_mapping = {"missing": None}

        resolver = SimpleNamespace(url_patterns=[path("broken/", BrokenRouter.as_view())])
        with (
            mock.patch.object(generator, "get_resolver", return_value=resolver),
            self.assertRaisesRegex(ValueError, r"broken/.*missing"),
        ):
            generator.build_policies()

    def test_distinct_callbacks_cannot_share_a_project_policy_name(self):
        first = type("AmbiguousView", (DetailView,), {"__module__": __name__})
        second = type("AmbiguousView", (DetailView,), {"__module__": __name__})
        resolver = SimpleNamespace(
            url_patterns=[path("first/", first.as_view()), path("second/", second.as_view())]
        )
        with (
            mock.patch.object(generator, "get_resolver", return_value=resolver),
            self.assertRaisesRegex(ValueError, "AmbiguousView"),
        ):
            generator.build_policies()
