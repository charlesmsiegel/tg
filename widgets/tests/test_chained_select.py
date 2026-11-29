"""
Tests for the widgets app chained select functionality.
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

from django import forms
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory, TestCase
from django.urls import get_script_prefix, reverse, set_script_prefix

from widgets import (
    ChainedChoiceField,
    ChainedModelChoiceField,
    ChainedSelect,
    ChainedSelectMixin,
    chained_select_options,
)
from widgets.views import REGISTERED_FORMS


class RemoteChoiceForm(ChainedSelectMixin, forms.Form):
    parent = ChainedChoiceField(choices=[("", "Choose"), ("1", "One")])
    child = ChainedChoiceField(parent_field="parent", choices_callback=lambda _: [(7, "Child")])

    def allowed_chained_parent(self, field, parent_id):
        return field == "child" and parent_id == 1


class ProtocolForm(ChainedSelectMixin, forms.Form):
    parent = ChainedChoiceField(choices=[("alpha", "Alpha")], initial="alpha")
    child = ChainedChoiceField(
        parent_field="parent",
        choices_map={"alpha": [(7, "Child", {"enabled": True})]},
    )
    rating = ChainedChoiceField(
        parent_field="child", choices_map={"7": [(1, "One")]}, empty_label="Choose a rating"
    )


class TestChainedChoiceField(TestCase):
    """Tests for ChainedChoiceField."""

    def test_field_with_choices(self):
        """Test basic field with direct choices."""
        field = ChainedChoiceField(
            choices=[("a", "Option A"), ("b", "Option B")],
        )
        # Empty choice is prepended
        self.assertEqual(len(field.choices), 3)
        self.assertEqual(field.choices[0][0], "")

    def test_field_with_parent(self):
        """Test child field with parent_field."""
        field = ChainedChoiceField(
            parent_field="parent",
            choices_map={
                "a": [("a1", "A1"), ("a2", "A2")],
                "b": [("b1", "B1")],
            },
        )
        self.assertEqual(field.parent_field, "parent")
        self.assertEqual(len(field.choices_map["a"]), 2)

    def test_get_choices_for_parent(self):
        """Test getting choices based on parent value."""
        field = ChainedChoiceField(
            parent_field="parent",
            choices_map={
                "a": [("a1", "A1"), ("a2", "A2")],
                "b": [("b1", "B1")],
            },
        )
        choices = field.get_choices_for_parent("a")
        # Should include empty choice plus mapped choices
        self.assertEqual(len(choices), 3)
        self.assertEqual(choices[1][0], "a1")

    def test_get_choices_for_parent_empty(self):
        """Test getting choices with no parent value."""
        field = ChainedChoiceField(
            parent_field="parent",
            choices_map={"a": [("a1", "A1")]},
        )
        choices = field.get_choices_for_parent("")
        # Only empty choice
        self.assertEqual(len(choices), 1)

    def test_valid_value_root_field(self):
        """Test validation for root field."""
        field = ChainedChoiceField(
            choices=[("a", "Option A"), ("b", "Option B")],
        )
        self.assertTrue(field.valid_value("a"))
        self.assertTrue(field.valid_value(""))
        self.assertFalse(field.valid_value("invalid"))

    def test_valid_value_child_field(self):
        """Test validation for child field defers to form level."""
        field = ChainedChoiceField(
            parent_field="parent",
            choices_map={"a": [("a1", "A1")]},
        )
        # Child fields always return True for non-empty values
        self.assertTrue(field.valid_value("any_value"))

    def test_choices_callback(self):
        """Test field with choices_callback."""

        def get_choices(parent_value):
            if parent_value == "x":
                return [("x1", "X1")]
            return []

        field = ChainedChoiceField(
            parent_field="parent",
            choices_callback=get_choices,
        )
        choices = field.get_choices_for_parent("x")
        self.assertEqual(len(choices), 2)  # empty + x1


class TestChainedSelect(TestCase):
    """Tests for ChainedSelect widget."""

    def test_widget_attributes(self):
        """Test widget adds correct data attributes."""
        widget = ChainedSelect(
            chain_name="test_chain",
            chain_position=1,
            parent_field="parent",
        )
        attrs = widget.build_attrs({})
        self.assertEqual(attrs["data-chained-select"], "true")
        self.assertEqual(attrs["data-chain-name"], "test_chain")
        self.assertEqual(attrs["data-chain-position"], "1")
        self.assertEqual(attrs["data-parent-field"], "parent")

    def test_widget_css_class(self):
        """Test widget adds CSS class."""
        widget = ChainedSelect()
        attrs = widget.build_attrs({})
        self.assertIn("chained-select", attrs["class"])

    def test_widget_declares_script_media(self):
        """Test widget declares external JavaScript."""
        widget = ChainedSelect(
            chain_name="test",
            chain_position=0,
            choices=[("a", "A")],
        )
        html = widget.render("test_field", "a")
        self.assertNotIn("<script>", html)
        self.assertIn("widgets/chained.js", str(widget.media))

    def test_widget_render_choices_tree(self):
        """Test widget embeds choices tree for root position."""
        widget = ChainedSelect(
            chain_name="test",
            chain_position=0,
            choices_tree={"key": [{"value": "1", "label": "One"}]},
            choices=[("a", "A")],
        )
        html = widget.render("test_field", "a")
        self.assertIn("data-chain-tree", html)

    def test_widget_media_is_render_independent(self):
        """Test repeated renders declare the same media."""
        widget1 = ChainedSelect(chain_name="test1", chain_position=0, choices=[])
        widget2 = ChainedSelect(chain_name="test2", chain_position=0, choices=[])

        html1 = widget1.render("field1", "")
        self.assertNotIn("<script", html1)
        html2 = widget2.render("field2", "")

        # Media is stable; widget markup contains no executable script.
        self.assertIn("widgets/chained.js", str(widget1.media + widget2.media))
        self.assertEqual(str(widget1.media), str(widget2.media))
        self.assertNotIn("data-chained-select-js", html2)


class TestChainedSelectMixin(TestCase):
    """Tests for ChainedSelectMixin form mixin."""

    def test_unregistered_classic_callback_cannot_advertise_ajax(self):
        form_path = f"{RemoteChoiceForm.__module__}.{RemoteChoiceForm.__name__}"
        with self.assertRaises(ImproperlyConfigured) as error:
            RemoteChoiceForm()
        self.assertIn(form_path, str(error.exception))
        self.assertIn("child", str(error.exception))

    def test_registered_classic_callback_reverses_url_under_script_prefix(self):
        self.addCleanup(set_script_prefix, get_script_prefix())
        set_script_prefix("/campaign/")
        form_path = f"{RemoteChoiceForm.__module__}.{RemoteChoiceForm.__name__}"
        with patch.dict(REGISTERED_FORMS, {form_path: frozenset({"child"})}):
            form = RemoteChoiceForm()

        url = reverse("__chained_select_ajax__")
        self.assertEqual(url, "/campaign/__chained_select__/")
        html = str(form["child"])
        self.assertIn(f'data-ajax-url="{url}"', html)
        self.assertIn(f'data-form-path="{form_path}"', html)

    def test_embedded_and_ajax_options_use_the_same_metadata_rule(self):
        choices = [
            (1, "Pair"),
            [2, "Empty", {}],
            (3, "Missing", None),
            (4, "False", False),
            (5, "Metadata", {"enabled": False, "rating": 0}),
        ]

        class MetadataForm(ChainedSelectMixin, forms.Form):
            parent = ChainedChoiceField(choices=[("1", "Parent")])
            child = ChainedChoiceField(
                parent_field="parent",
                choices_map={"1": choices},
                choices_callback=lambda _: choices,
            )

            def allowed_chained_parent(self, field, parent_id):
                return field == "child" and parent_id == 1

        form = MetadataForm()
        self.assertNotIn("data-ajax-url", str(form["child"]))
        self.assertNotIn("data-form-path", str(form["child"]))
        form_path = "widgets.tests.test_chained_select.MetadataForm"
        request = RequestFactory().get(
            reverse("__chained_select_ajax__"),
            {"form": form_path, "field": "child", "parent_value": "1"},
        )
        request.user = SimpleNamespace(is_authenticated=True)
        with (
            patch.dict(REGISTERED_FORMS, {form_path: frozenset({"child"})}),
            patch("widgets.views.import_string") as import_form,
        ):
            import_form.return_value.return_value = form
            response = chained_select_options(request)

        expected = [
            {"value": "1", "label": "Pair"},
            {"value": "2", "label": "Empty"},
            {"value": "3", "label": "Missing"},
            {"value": "4", "label": "False"},
            {"value": "5", "label": "Metadata", "metadata": {"enabled": False, "rating": 0}},
        ]
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["choices"], expected)
        self.assertEqual(form.fields["parent"].widget.choices_tree["parent:1"], expected)

    def test_simple_chain_setup(self):
        """Test mixin sets up simple parent-child chain."""

        class TestForm(ChainedSelectMixin, forms.Form):
            parent = ChainedChoiceField(
                choices=[("a", "A"), ("b", "B")],
            )
            child = ChainedChoiceField(
                parent_field="parent",
                choices_map={
                    "a": [("a1", "A1")],
                    "b": [("b1", "B1")],
                },
            )

        form = TestForm()
        # Check chain is configured
        self.assertIsNotNone(form.fields["parent"]._chain_name)
        self.assertEqual(form.fields["parent"]._chain_position, 0)
        self.assertEqual(form.fields["child"]._chain_position, 1)

    def test_three_level_chain(self):
        """Test mixin handles three-level chain."""

        class TestForm(ChainedSelectMixin, forms.Form):
            level1 = ChainedChoiceField(choices=[("x", "X")])
            level2 = ChainedChoiceField(
                parent_field="level1",
                choices_map={"x": [("x1", "X1")]},
            )
            level3 = ChainedChoiceField(
                parent_field="level2",
                choices_map={"x1": [("x1a", "X1A")]},
            )

        form = TestForm()
        self.assertEqual(form.fields["level1"]._chain_position, 0)
        self.assertEqual(form.fields["level2"]._chain_position, 1)
        self.assertEqual(form.fields["level3"]._chain_position, 2)

    def test_bound_form_populates_choices(self):
        """Test bound form populates child choices from parent value."""

        class TestForm(ChainedSelectMixin, forms.Form):
            parent = ChainedChoiceField(
                choices=[("a", "A"), ("b", "B")],
            )
            child = ChainedChoiceField(
                parent_field="parent",
                choices_map={
                    "a": [("a1", "A1"), ("a2", "A2")],
                    "b": [("b1", "B1")],
                },
            )

        form = TestForm(data={"parent": "a", "child": "a1"})
        # Child should have parent "a" choices
        child_values = [c[0] for c in form.fields["child"].choices]
        self.assertIn("a1", child_values)
        self.assertIn("a2", child_values)

    def test_form_validation_valid_selection(self):
        """Test form validates consistent selections."""

        class TestForm(ChainedSelectMixin, forms.Form):
            parent = ChainedChoiceField(
                choices=[("a", "A"), ("b", "B")],
            )
            child = ChainedChoiceField(
                parent_field="parent",
                choices_map={
                    "a": [("a1", "A1")],
                    "b": [("b1", "B1")],
                },
            )

        form = TestForm(data={"parent": "a", "child": "a1"})
        self.assertTrue(form.is_valid())

    def test_form_validation_invalid_selection(self):
        """Test form rejects inconsistent selections."""

        class TestForm(ChainedSelectMixin, forms.Form):
            parent = ChainedChoiceField(
                choices=[("a", "A"), ("b", "B")],
            )
            child = ChainedChoiceField(
                parent_field="parent",
                choices_map={
                    "a": [("a1", "A1")],
                    "b": [("b1", "B1")],
                },
            )

        form = TestForm(data={"parent": "a", "child": "b1"})
        self.assertFalse(form.is_valid())
        self.assertIn("child", form.errors)

    def test_declared_parent_initial_populates_classic_child_choices(self):
        form = ProtocolForm()

        self.assertIn('<option value="alpha" selected>Alpha</option>', str(form["parent"]))
        self.assertIn('<option value="7">Child</option>', str(form["child"]))

    def test_rebuild_chains_refreshes_changed_choices_map(self):
        form = ProtocolForm()
        form.fields["child"].choices_map = {"alpha": [(8, "Replacement")]}

        form.rebuild_chains()

        tree = form.fields["parent"].widget.choices_tree
        self.assertEqual(tree["parent:alpha"], [{"value": "8", "label": "Replacement"}])
        self.assertIn('<option value="8">Replacement</option>', str(form["child"]))
        self.assertNotIn('<option value="7">Child</option>', str(form["child"]))

    def test_rebuild_retires_generated_ajax_attributes_for_embedded_choices(self):
        for ajax_url, form_path in ((None, None), ("/custom/", "custom.Form")):
            with self.subTest(ajax_url=ajax_url):
                widget = ChainedSelect(ajax_url=ajax_url, form_path=form_path)

                class CallbackForm(ChainedSelectMixin, forms.Form):
                    parent = ChainedChoiceField(choices=[("alpha", "Alpha")], initial="alpha")
                    child = ChainedChoiceField(
                        parent_field="parent",
                        choices_callback=lambda _: [(7, "Remote")],
                        widget=widget,
                    )

                callback_path = f"{CallbackForm.__module__}.{CallbackForm.__name__}"
                with patch.dict(REGISTERED_FORMS, {callback_path: frozenset({"child"})}):
                    form = CallbackForm()
                html = str(form["child"])
                self.assertIn("data-ajax-url=", html)
                self.assertIn("data-form-path=", html)

                form.fields["child"].choices_map = {"alpha": [(8, "Embedded")]}
                form.fields["child"].choices_callback = None
                form.rebuild_chains()

                tree = form.fields["parent"].widget.choices_tree
                self.assertEqual(tree["parent:alpha"], [{"value": "8", "label": "Embedded"}])
                html = str(form["child"])
                self.assertIn('<option value="8">Embedded</option>', html)
                self.assertNotIn('<option value="7">Remote</option>', html)
                if ajax_url is None:
                    self.assertNotIn("data-ajax-url=", html)
                    self.assertNotIn("data-form-path=", html)
                else:
                    self.assertIn(f'data-ajax-url="{ajax_url}"', html)
                    self.assertIn(f'data-form-path="{form_path}"', html)

    def test_htmx_fills_child_from_first_option_when_replacing_radio_root(self):
        class RadioRootForm(ChainedSelectMixin, forms.Form):
            parent = forms.ChoiceField(choices=[("alpha", "Alpha")], widget=forms.RadioSelect)
            child = ChainedChoiceField(parent_field="parent", choices_map={"alpha": [(7, "Child")]})

        form = RadioRootForm()
        self.assertIsInstance(form.fields["parent"].widget, forms.RadioSelect)

        form.enable_htmx_chains("/step/")

        self.assertIsInstance(form.fields["parent"].widget, forms.Select)
        self.assertIn('<option value="7">Child</option>', str(form["child"]))

    def test_chain_options_resolve_a_prefixed_child_and_reset_descendants(self):
        form = ProtocolForm(prefix="row")
        submitted = {
            "parent": "ignore this unprefixed name",
            "row-parent": "alpha",
            "row-child": "7",
            "row-rating": "1",
        }

        self.assertEqual(
            form.chain_options("child", submitted),
            {
                "choices": [("", "---------"), ("7", "Child")],
                "resets": [("id_row-rating", "Choose a rating")],
                "values": {"parent": "alpha", "child": "", "rating": ""},
                "ancestors": {"row-parent": "alpha"},
            },
        )

    def test_chain_options_reject_unknown_and_root_fields(self):
        form = ProtocolForm()
        for name in ("missing", "parent"):
            with self.subTest(name=name):
                self.assertIsNone(form.chain_options(name, {"parent": "alpha"}))

    def test_rebuild_keeps_configured_htmx_protocol(self):
        form = ProtocolForm(prefix="row")
        form.enable_htmx_chains(
            "/library/choices/", options_param="next_field", expected_fragment="library-options"
        )
        form.fields["child"].choices_map = {"alpha": [(8, "Replacement")]}

        form.rebuild_chains()

        root = str(form["parent"])
        self.assertIn('hx-get="/library/choices/"', root)
        self.assertIn('hx-target="#id_row-child"', root)
        self.assertIn('hx-vals="{&quot;next_field&quot;: &quot;child&quot;}"', root)
        self.assertIn('data-tg-expect="library-options"', root)
        self.assertNotIn("data-chain-tree", root)
        self.assertIn('<option value="8">Replacement</option>', str(form["child"]))

    def test_initial_data_populates_choices(self):
        """Test form with initial data populates child choices."""

        class TestForm(ChainedSelectMixin, forms.Form):
            parent = ChainedChoiceField(
                choices=[("a", "A"), ("b", "B")],
            )
            child = ChainedChoiceField(
                parent_field="parent",
                choices_map={
                    "a": [("a1", "A1")],
                    "b": [("b1", "B1")],
                },
            )

        form = TestForm(initial={"parent": "b"})
        child_values = [c[0] for c in form.fields["child"].choices]
        self.assertIn("b1", child_values)

    def test_multiple_independent_chains(self):
        """Test form with multiple independent chains."""

        class TestForm(ChainedSelectMixin, forms.Form):
            # First chain
            color = ChainedChoiceField(choices=[("red", "Red")])
            shade = ChainedChoiceField(
                parent_field="color",
                choices_map={"red": [("dark", "Dark")]},
            )
            # Second chain
            size = ChainedChoiceField(choices=[("small", "Small")])
            detail = ChainedChoiceField(
                parent_field="size",
                choices_map={"small": [("tiny", "Tiny")]},
            )

        form = TestForm()
        # Should have two separate chains
        self.assertNotEqual(
            form.fields["color"]._chain_name,
            form.fields["size"]._chain_name,
        )


class TestWidgetsImports(TestCase):
    """Tests that the widgets package exports correctly."""

    def test_all_exports_available(self):
        """Test all expected exports are available from widgets package."""
        # Just verify imports work
        self.assertIsNotNone(ChainedChoiceField)
        self.assertIsNotNone(ChainedModelChoiceField)
        self.assertIsNotNone(ChainedSelect)
        self.assertIsNotNone(ChainedSelectMixin)
        self.assertIsNotNone(chained_select_options)
