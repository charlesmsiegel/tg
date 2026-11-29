"""Smoke test for scripts/find_dead_code.py.

The script points the default database at in-memory SQLite when imported, so it
runs in a subprocess rather than inside the test runner's process.
"""

import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "find_dead_code.py"
SECTIONS = ("urls", "views", "templates", "tags", "symbols")


class FindDeadCodeScriptTest(SimpleTestCase):
    def run_audit(self, *args):
        return subprocess.run(
            [sys.executable, *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=300,
        )

    def test_every_section_runs_and_reports_a_summary(self):
        result = self.run_audit(str(SCRIPT), *(f"--section={s}" for s in SECTIONS))
        self.assertEqual(result.returncode, 0, result.stderr)
        # A legacy full-sheet name absent from the URLconf is a checked negative.
        # Any new failure to collect evidence should be visible to this test.
        script_warnings = [
            line for line in result.stderr.splitlines() if line.startswith("warning:")
        ]
        self.assertEqual(script_warnings, [])
        for section in SECTIONS:
            self.assertIn(f"## {section}", result.stdout)
        self.assertIn("**Summary:**", result.stdout)

    def test_failed_saved_object_probe_marks_the_real_route_unverified(self):
        code = """
from unittest.mock import patch
from scripts import find_dead_code as audit
from django.urls import reverse
from characters.models.werewolf.fera import Fera

original_absolute_url = Fera.get_absolute_url

def absolute_url(self):
    if type(self) is not Fera:
        return original_absolute_url(self)
    if self._state.adding:
        raise ValueError("requires a saved object")
    return reverse("characters:werewolf:fera", kwargs={"pk": self.pk})

with patch.object(Fera, "get_absolute_url", absolute_url):
    audit.main(["--section", "urls", "--format", "tsv"])
assert any(
    row[:5] == ("characters:demon:list:dtfhuman", "char", "dtf", "dtf_human", "list")
    and row[6:] == ("yes", "")
    for row in audit.object_type_routes()
)
"""
        result = self.run_audit("-c", code)

        self.assertEqual(result.returncode, 0, result.stderr)
        candidates = [
            line.split("\t")
            for line in result.stdout.splitlines()
            if line.startswith("urls\tUnreferenced URL names\t")
        ]
        routes = {row[2]: row[5:] for row in candidates}
        status = "unverified: incomplete URL evidence"
        self.assertEqual(routes["characters:werewolf:fera"], [status, "-"])
        self.assertEqual(
            routes["characters:changeling:changeling"],
            [status, "(a) alias: Changeling.get_absolute_url() -> characters:character"],
        )
        self.assertNotIn("characters:mage:create:mage_full", routes)
        self.assertEqual(result.stderr.count("warning: url_getter:"), 1)
        self.assertIn(
            "characters.models.werewolf.fera.Fera.get_absolute_url (ValueError)", result.stderr
        )

    def test_summarizes_model_and_literal_probe_failures(self):
        code = """
from unittest.mock import patch
from scripts import find_dead_code as audit
from accounts.models import Profile

resolve_path = audit.resolve

def resolve(path):
    if path == "/broken-probe":
        raise ValueError("converter could not run")
    return resolve_path(path)

with (
    patch.object(Profile, "__init__", side_effect=ValueError("cannot construct bare profile")),
    patch.object(audit, "literal_files", side_effect=[{"/broken-probe", "/missing-probe"}, {}]),
    patch.object(audit, "resolve", side_effect=resolve),
):
    audit.main(["--section", "urls", "--format", "tsv"])
"""
        result = self.run_audit("-c", code)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.count("warning: model_instance:"), 1)
        self.assertIn("accounts.models.Profile.get_absolute_url (ValueError)", result.stderr)
        self.assertIn(
            "warning: literal_path: 1 failed probe(s) [/broken-probe (ValueError)]", result.stderr
        )

    def test_failed_routed_view_probe_marks_template_unverified(self):
        code = """
from unittest.mock import patch
from scripts import find_dead_code as audit
from django.views.generic import TemplateView

class RequestTemplate(TemplateView):
    def get_template_names(self):
        return [f"core/{self.request.site.slug}.html"]

class StaticTemplate(TemplateView):
    template_name = "core/confirmed-in-runtime.html"

templates = {
    "core/request-scope.html": "core/templates/core/request-scope.html",
    "core/confirmed-in-runtime.html": "core/templates/core/confirmed-in-runtime.html",
}
with (
    patch.object(audit, "routed_views", return_value={RequestTemplate, StaticTemplate}),
    patch.object(audit, "template_names", side_effect=[templates, {}]),
    patch.object(audit, "unrouted_views", return_value=([], [])),
):
    audit.main(["--section", "templates", "--format", "tsv"])
"""
        result = self.run_audit("-c", code)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "warning: template_lookup: 1 failed probe(s) [__main__.RequestTemplate (AttributeError)]",
            result.stderr,
        )
        self.assertIn(
            "core/templates/core/request-scope.html\tunverified: incomplete template evidence",
            result.stdout,
        )
        self.assertNotIn("core/confirmed-in-runtime.html", result.stdout)

    def test_project_import_failure_aborts_before_any_report_rows(self):
        code = """
from unittest.mock import patch
from scripts import find_dead_code as audit

import_module = audit.importlib.import_module

def fail_one_import(name, *args, **kwargs):
    if name == "core.views.object_type_redirect":
        raise ImportError("cannot import a project view")
    return import_module(name, *args, **kwargs)

with patch.object(audit.importlib, "import_module", side_effect=fail_one_import):
    audit.main(["--section", "views"])
"""
        result = self.run_audit("-c", code)

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn(
            "warning: project_import: 1 failed probe(s) [core.views.object_type_redirect (ImportError)]",
            result.stderr,
        )

    def test_tsv_format_is_one_tab_separated_row_per_line(self):
        result = self.run_audit(str(SCRIPT), "--section=urls", "--format=tsv")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertTrue(lines[0].startswith("# urls\t"), lines[0])
        self.assertNotIn("**Summary:**", result.stdout)
        headers, rows = None, 0
        for line in lines[1:]:
            fields = line.split("\t")
            if fields[:2] == ["section", "table"]:
                headers = fields
                continue
            self.assertIsNotNone(headers, f"row before any header: {line!r}")
            self.assertEqual(fields[0], "urls", line)
            self.assertEqual(len(fields), len(headers), line)
            rows += 1
        self.assertGreater(rows, 0)
        self.assertIn(
            "\t".join(
                ("section", "table", "URL name", "Route", "View", "Status", "Dead-route kind")
            ),
            lines,
        )
