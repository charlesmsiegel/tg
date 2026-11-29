"""
Tests for the OptionMetadataSelect widget.
"""

from django import forms
from django.test import TestCase

from widgets import ChainedChoiceField, ChainedSelectMixin, OptionMetadataSelect
from widgets.utils import normalize_choices


class TestOptionMetadataSelect(TestCase):
    """Tests for OptionMetadataSelect widget."""

    def test_widget_attributes(self):
        """Test widget adds correct data attributes."""
        widget = OptionMetadataSelect()
        attrs = widget.build_attrs({})
        self.assertEqual(attrs["data-metadata-select"], "true")

    def test_widget_declares_script_media(self):
        """Test widget declares external JavaScript."""
        widget = OptionMetadataSelect(choices=[("a", "A")])
        html = widget.render("test_field", "a")
        self.assertNotIn("<script>", html)
        self.assertIn("widgets/metadata_select.js", str(widget.media))

    def test_widget_media_is_render_independent(self):
        """Test repeated renders declare the same media."""
        widget1 = OptionMetadataSelect(choices=[])
        widget2 = OptionMetadataSelect(choices=[])

        html1 = widget1.render("field1", "")
        self.assertNotIn("<script", html1)
        html2 = widget2.render("field2", "")

        # Media is stable; widget markup contains no executable script.
        self.assertIn("widgets/metadata_select.js", str(widget1.media + widget2.media))
        self.assertEqual(str(widget1.media), str(widget2.media))
        self.assertNotIn("data-option-metadata-js", html2)

    def test_option_with_metadata(self):
        """Test options with 3-tuple metadata render data attributes."""
        choices = [
            ("val1", "Label 1", {"poolable": "true", "cost": "5"}),
            ("val2", "Label 2", {"poolable": "false", "cost": "3"}),
        ]
        widget = OptionMetadataSelect(choices=choices)
        html = widget.render("test_field", "")

        self.assertIn('data-poolable="true"', html)
        self.assertIn('data-poolable="false"', html)
        self.assertIn('data-cost="5"', html)
        self.assertIn('data-cost="3"', html)

    def test_option_without_metadata(self):
        """Test standard 2-tuple choices work normally."""
        choices = [
            ("val1", "Label 1"),
            ("val2", "Label 2"),
        ]
        widget = OptionMetadataSelect(choices=choices)
        html = widget.render("test_field", "")

        # Should render normally without data attributes
        self.assertIn("Label 1", html)
        self.assertIn("Label 2", html)

    def test_mixed_choices(self):
        """Test mix of 2-tuple and 3-tuple choices."""
        choices = [
            ("val1", "With Metadata", {"extra": "yes"}),
            ("val2", "Without Metadata"),
        ]
        widget = OptionMetadataSelect(choices=choices)
        html = widget.render("test_field", "")

        self.assertIn('data-extra="yes"', html)
        self.assertIn("Without Metadata", html)

    def test_plain_choice_field_validates_pairs_with_metadata_on_the_widget(self):
        field = forms.ChoiceField(
            choices=[(1, "With Metadata"), (2, "Empty"), (3, "Pair")],
            widget=OptionMetadataSelect,
        )
        field.widget.choices = [
            (1, "With Metadata", {"enabled": False, "rating": 0}),
            (2, "Empty", {}),
            (3, "Pair"),
        ]

        self.assertEqual(field.clean("1"), "1")
        self.assertEqual(field.clean("2"), "2")
        html = field.widget.render("test_field", None)
        self.assertInHTML(
            '<option value="1" data-enabled="False" data-rating="0">With Metadata</option>',
            html,
        )
        self.assertInHTML('<option value="2">Empty</option>', html)
        self.assertInHTML('<option value="3">Pair</option>', html)

    def test_standard_grouped_choices_render_as_an_optgroup(self):
        widget = OptionMetadataSelect(choices=[("Group", [(1, "First"), (2, "Second")])])
        html = widget.render("test_field", "1")
        self.assertInHTML(
            '<optgroup label="Group"><option value="1" selected>First</option>'
            '<option value="2">Second</option></optgroup>',
            html,
        )

    def test_plain_choice_field_renders_callable_choices(self):
        field = forms.ChoiceField(choices=lambda: [(1, "First")], widget=OptionMetadataSelect)

        self.assertEqual(field.clean("1"), "1")
        self.assertInHTML(
            '<option value="1" selected>First</option>',
            field.widget.render("test_field", "1"),
        )

    def test_metadata_fields_argument_is_removed(self):
        with self.assertRaisesRegex(TypeError, "metadata_fields"):
            OptionMetadataSelect(metadata_fields={"rating": "rating"})


class TestNormalizeChoicesWithMetadata(TestCase):
    """Tests for normalize_choices with metadata support."""

    def test_normalize_2tuple_choices(self):
        """Test normalizing standard 2-tuple choices."""
        choices = [("a", "Label A"), ("b", "Label B")]
        result = normalize_choices(choices)

        self.assertEqual(len(result), 2)
        self.assertEqual(result[0], {"value": "a", "label": "Label A"})
        self.assertEqual(result[1], {"value": "b", "label": "Label B"})

    def test_normalize_3tuple_choices(self):
        """Test normalizing 3-tuple choices with metadata."""
        choices = [
            ("a", "Label A", {"poolable": "true"}),
            ("b", "Label B", {"poolable": "false", "cost": "5"}),
        ]
        result = normalize_choices(choices)

        self.assertEqual(len(result), 2)
        self.assertEqual(
            result[0],
            {"value": "a", "label": "Label A", "metadata": {"poolable": "true"}},
        )
        self.assertEqual(
            result[1],
            {
                "value": "b",
                "label": "Label B",
                "metadata": {"poolable": "false", "cost": "5"},
            },
        )

    def test_normalize_mixed_choices(self):
        """Test normalizing mixed 2-tuple and 3-tuple choices."""
        choices = [
            ("a", "Label A"),
            ("b", "Label B", {"extra": "data"}),
        ]
        result = normalize_choices(choices)

        self.assertEqual(result[0], {"value": "a", "label": "Label A"})
        self.assertEqual(
            result[1], {"value": "b", "label": "Label B", "metadata": {"extra": "data"}}
        )

    def test_normalize_empty_metadata(self):
        """Test normalizing 3-tuple with empty metadata dict."""
        choices = [("a", "Label A", {})]
        result = normalize_choices(choices)

        # Empty metadata should not be included
        self.assertEqual(result[0], {"value": "a", "label": "Label A"})

    def test_normalize_none_metadata(self):
        """Test normalizing 3-tuple with None metadata."""
        choices = [("a", "Label A", None)]
        result = normalize_choices(choices)

        # None metadata should not be included
        self.assertEqual(result[0], {"value": "a", "label": "Label A"})


class TestChainedSelectWithMetadata(TestCase):
    """Tests for ChainedSelect with metadata support."""

    def test_chained_select_with_metadata_choices(self):
        """Test ChainedSelectMixin handles 3-tuple choices correctly."""

        class TestForm(ChainedSelectMixin, forms.Form):
            category = ChainedChoiceField(choices=[("bg", "Background"), ("mf", "Merit/Flaw")])
            example = ChainedChoiceField(
                parent_field="category",
                choices_map={
                    "bg": [
                        ("bg1", "Allies", {"poolable": "true"}),
                        ("bg2", "Resources", {"poolable": "false"}),
                    ],
                    "mf": [("mf1", "Acute Sense"), ("mf2", "Ambidextrous")],
                },
            )

        form = TestForm()

        # The choices tree should include metadata
        root_widget = form.fields["category"].widget
        self.assertIsNotNone(root_widget.choices_tree)

        # Check that metadata is preserved in the tree
        bg_key = "category:bg"
        self.assertIn(bg_key, root_widget.choices_tree)

        bg_choices = root_widget.choices_tree[bg_key]
        self.assertEqual(len(bg_choices), 2)

        # First choice should have metadata
        self.assertEqual(bg_choices[0]["value"], "bg1")
        self.assertEqual(bg_choices[0]["metadata"], {"poolable": "true"})

        # Second choice should also have metadata
        self.assertEqual(bg_choices[1]["value"], "bg2")
        self.assertEqual(bg_choices[1]["metadata"], {"poolable": "false"})

    def test_chained_select_mf_choices_without_metadata(self):
        """Test ChainedSelectMixin handles 2-tuple choices correctly."""

        class TestForm(ChainedSelectMixin, forms.Form):
            category = ChainedChoiceField(choices=[("bg", "Background"), ("mf", "Merit/Flaw")])
            example = ChainedChoiceField(
                parent_field="category",
                choices_map={
                    "bg": [("bg1", "Allies"), ("bg2", "Resources")],
                    "mf": [("mf1", "Acute Sense"), ("mf2", "Ambidextrous")],
                },
            )

        form = TestForm()

        # The choices tree should work without metadata
        root_widget = form.fields["category"].widget
        bg_choices = root_widget.choices_tree["category:bg"]

        # Choices should not have metadata key
        self.assertNotIn("metadata", bg_choices[0])


class TestImports(TestCase):
    """Tests that the new exports are available."""

    def test_option_metadata_exports(self):
        """Test OptionMetadataSelect exports are available from widgets package."""
        self.assertIsNotNone(OptionMetadataSelect)
