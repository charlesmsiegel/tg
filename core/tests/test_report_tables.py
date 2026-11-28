import contextlib
import io
from unittest import TestCase

from scripts.report_tables import emit_table


class EmitTableTests(TestCase):
    def test_markdown_escapes_pipes_and_keeps_caller_order(self):
        stream = io.StringIO()

        emit_table(("Route | branch", "Count"), iter([("z|branch", 2), ("a", 1)]), stream=stream)

        self.assertEqual(
            stream.getvalue(),
            "| Route \\| branch | Count |\n" "|---|---|\n" "| z\\|branch | 2 |\n" "| a | 1 |\n",
        )

    def test_markdown_alias_writes_to_current_stdout(self):
        stream = io.StringIO()

        with contextlib.redirect_stdout(stream):
            emit_table(("Route", "Reason"), [("detail", "first\nsecond")], "md")

        self.assertEqual(
            stream.getvalue(), "| Route | Reason |\n|---|---|\n| detail | first second |\n"
        )

    def test_tsv_keeps_pipes_and_replaces_embedded_tabs_and_line_breaks(self):
        stream = io.StringIO()

        emit_table(
            ("Route\tbranch", "Reason"),
            [("a|b\tchild", "one\r\ntwo\rthree\nfour"), ("plain", 0)],
            "tsv",
            stream=stream,
        )

        self.assertEqual(
            stream.getvalue(),
            "Route branch\tReason\na|b child\tone two three four\nplain\t0\n",
        )
