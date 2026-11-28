"""Guard: citations and book mentions in populate_db use canonical Book titles.

``Model.add_source(title, page)`` looks the book up with ``Book.objects.get_or_create(
name=title)``, so a title that differs from the Book row by as little as a capital letter
creates a second, bare Book (no gameline, edition or URL) and cites that instead.
"""

import ast
import re
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.test import SimpleTestCase

POPULATE_DB = Path(settings.BASE_DIR) / "populate_db"

# Titles that do not say which edition they cite, so no Book can be chosen for them
# without the book in hand. Do not add to this list: fix the title instead.
AMBIGUOUS_TITLES = {
    "Tradition Book: Celestial Chorus",
    "Tradition Book: Euthanatos",
    "Tradition Book: Verbena",
}

# These titles also name a game, faction, trait, or ordinary phrase in seed prose.
# As with single-word titles, quotation or emphasis marks them as a book mention.
AMBIGUOUS_PROSE_TITLES = {
    "Blood Bond",
    "Caine's Chosen",
    "Demon: the Fallen",
    "Fear to Tread",
    "Past Lives",
    "The Order of Reason",
}
TITLE_DELIMITERS = {'"': '"', "'": "'", "*": "*", "`": "`", "“": "”", "‘": "’"}


def scan(root=POPULATE_DB):
    """Return book names, cited-title counts, and title case mismatches."""
    books, cited = set(), Counter()
    literals = []
    for path in sorted(root.rglob("*.py")):
        relative_path = path.relative_to(root).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                literals.append((relative_path, node.lineno, node.value))
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            is_book_create = (
                isinstance(func, ast.Attribute)
                and func.attr == "get_or_create"
                and isinstance(func.value, ast.Attribute)
                and isinstance(func.value.value, ast.Name)
                and func.value.value.id == "Book"
            )
            for keyword in node.keywords:
                if not isinstance(keyword.value, ast.Constant):
                    continue
                if is_book_create and keyword.arg == "name":
                    books.add(keyword.value.value)
                elif keyword.arg == "source_book":
                    cited[keyword.value.value] += 1
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "add_source"
                and node.args
                and isinstance(node.args[0], ast.Constant)
            ):
                cited[node.args[0].value] += 1
    return books, cited, find_title_case_mismatches(books, literals)


def find_title_case_mismatches(books, literals):
    """Match complete title phrases, preferring the longest match at each position."""
    if not books:
        return []
    folded_titles = {title.casefold(): title for title in sorted(books)}
    alternatives = "|".join(re.escape(title) for title in sorted(books, key=lambda t: (-len(t), t)))
    pattern = re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)
    mismatches = []
    for path, line, value in literals:
        for match in pattern.finditer(value):
            spelling = match.group()
            if spelling in books:
                continue
            title = folded_titles.get(spelling.casefold())
            if title is None:
                continue
            if (" " not in title or title in AMBIGUOUS_PROSE_TITLES) and not marked_title(
                value, *match.span()
            ):
                continue
            mismatches.append(f"{path}:{line}: {spelling!r} should be {title!r}")
    return sorted(mismatches)


def marked_title(text, start, end):
    return start > 0 and end < len(text) and TITLE_DELIMITERS.get(text[start - 1]) == text[end]


class SourceTitlesMatchBooksTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.books, cls.cited, cls.mismatches = scan()

    def test_every_cited_title_is_a_book(self):
        self.assertGreater(len(self.books), 500)
        unknown = {
            title: count
            for title, count in self.cited.items()
            if title not in self.books and title not in AMBIGUOUS_TITLES
        }
        self.assertEqual(unknown, {}, "add_source titles with no matching Book name")

    def test_ambiguous_titles_are_still_cited(self):
        # Drop a title from AMBIGUOUS_TITLES once its citations are fixed.
        self.assertEqual(
            {title for title in AMBIGUOUS_TITLES if self.cited[title]}, AMBIGUOUS_TITLES
        )

    def test_book_titles_use_canonical_case_in_prose(self):
        self.assertEqual(self.mismatches, [], "Book names with incorrect capitalisation")

    def test_scan_distinguishes_book_mentions_from_ordinary_prose(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "00_books.py").write_text(
                'Book.objects.get_or_create(name="Mage: the Ascension")\n'
                'Book.objects.get_or_create(name="Mage: The Ascension (Revised) Quickstart")\n'
                'Book.objects.get_or_create(name="Blood Bond")\n'
                'Book.objects.get_or_create(name="Enchanted")\n',
                encoding="utf-8",
            )
            (root / "descriptions.py").write_text(
                'description = "See Mage: The Ascension (Revised) Quickstart."\n'
                'description = "Rules for the blood bond of enchanted characters."\n'
                'description = "See Mage: The Ascension for more detail."\n'
                "description = 'Read \"blood bond\" or *enchanted*.'\n"
                'description = "A Blood Bonded Kindred is enchanted."\n'
                'obj.add_source("Mage: The Ascension", 5)\n'
                'description = "Read “blood bond” or ‘enchanted’."\n',
                encoding="utf-8",
            )

            _books, cited, mismatches = scan(root)

        self.assertEqual(cited, {"Mage: The Ascension": 1})
        self.assertCountEqual(
            mismatches,
            [
                "descriptions.py:3: 'Mage: The Ascension' should be 'Mage: the Ascension'",
                "descriptions.py:4: 'enchanted' should be 'Enchanted'",
                "descriptions.py:4: 'blood bond' should be 'Blood Bond'",
                "descriptions.py:6: 'Mage: The Ascension' should be 'Mage: the Ascension'",
                "descriptions.py:7: 'blood bond' should be 'Blood Bond'",
                "descriptions.py:7: 'enchanted' should be 'Enchanted'",
            ],
        )
