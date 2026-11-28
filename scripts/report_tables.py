"""Render plain Markdown or TSV tables for the repository reports."""

from itertools import chain


def _single_line(value):
    return str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


def _markdown_row(row):
    return "| " + " | ".join(_single_line(value).replace("|", "\\|") for value in row) + " |"


def emit_table(headers, rows, fmt="markdown", *, stream=None):
    """Write headers and rows in order, using the current stdout by default.

    Line breaks become spaces in both formats. Markdown escapes pipes. TSV
    keeps pipes as text and uses spaces for tabs inside cells.
    """
    if fmt == "tsv":
        for row in chain((headers,), rows):
            print("\t".join(_single_line(value).replace("\t", " ") for value in row), file=stream)
        return
    if fmt not in ("markdown", "md"):
        raise ValueError(f"Unknown table format: {fmt!r}")

    headers = tuple(headers)
    print(_markdown_row(headers), file=stream)
    print("|" + "---|" * len(headers), file=stream)
    for row in rows:
        print(_markdown_row(row), file=stream)
