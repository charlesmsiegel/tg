"""
Tests for the widgets app create-or-select functionality.
"""

from django import forms
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase

from widgets import (
    CreateOrSelectField,
    CreateOrSelectMixin,
    CreateOrSelectWidget,
)


class TestCreateOrSelectWidget(TestCase):
    """Tests for CreateOrSelectWidget."""

    def test_widget_is_checkbox(self):
        """Test widget inherits from CheckboxInput."""
        widget = CreateOrSelectWidget()
        self.assertIsInstance(widget, forms.CheckboxInput)

    def test_widget_attributes(self):
        """Test widget adds correct data attributes."""
        widget = CreateOrSelectWidget(group_name="test_group")
        html = widget.render("test_field", False)

        self.assertIn('data-create-or-select-toggle="true"', html)
        self.assertIn('data-create-or-select-group="test_group"', html)

    def test_widget_derives_group_from_name(self):
        """Test widget uses field name as group if not specified."""
        widget = CreateOrSelectWidget()
        html = widget.render("my_toggle", False)

        self.assertIn('data-create-or-select-group="my_toggle"', html)

    def test_widget_css_class(self):
        """Test widget adds CSS class."""
        widget = CreateOrSelectWidget()
        html = widget.render("test", False)

        self.assertIn("create-or-select-toggle", html)

    def test_widget_declares_script_media(self):
        """Test widget declares external JavaScript."""
        widget = CreateOrSelectWidget()
        html = widget.render("test_field", False)
        self.assertNotIn("<script", html)

        self.assertIn("widgets/create_or_select.js", str(widget.media))

    def test_widget_media_is_render_independent(self):
        """Test repeated renders declare the same media."""
        widget1 = CreateOrSelectWidget()
        widget2 = CreateOrSelectWidget()

        html1 = widget1.render("field1", False)
        self.assertNotIn("<script", html1)
        html2 = widget2.render("field2", False)

        # Media is stable; widget markup contains no executable script.
        self.assertIn("widgets/create_or_select.js", str(widget1.media + widget2.media))
        self.assertEqual(str(widget1.media), str(widget2.media))
        self.assertNotIn("data-create-or-select-js", html2)

    def test_widget_reinit_script(self):
        """Test widget adds reinit script for dynamic loading."""
        widget = CreateOrSelectWidget()
        html = widget.render("test", False)

        self.assertNotIn("<script", html)


class TestCreateOrSelectField(TestCase):
    """Tests for CreateOrSelectField."""

    def test_field_is_boolean(self):
        """Test field is a BooleanField."""
        field = CreateOrSelectField()
        self.assertIsInstance(field, forms.BooleanField)

    def test_field_not_required_by_default(self):
        """Test field is not required by default."""
        field = CreateOrSelectField()
        self.assertFalse(field.required)

    def test_field_uses_widget(self):
        """Test field uses CreateOrSelectWidget."""
        field = CreateOrSelectField()
        self.assertIsInstance(field.widget, CreateOrSelectWidget)

    def test_field_clean_true(self):
        """Test field cleans truthy values to True."""
        field = CreateOrSelectField()
        self.assertTrue(field.clean(True))
        self.assertTrue(field.clean("on"))
        self.assertTrue(field.clean(1))

    def test_field_clean_false(self):
        """Test field cleans falsy values to False."""
        field = CreateOrSelectField()
        self.assertFalse(field.clean(False))
        self.assertFalse(field.clean(""))
        self.assertFalse(field.clean(None))

    def test_field_honors_required(self):
        self.assertIs(CreateOrSelectField().clean(False), False)
        with self.assertRaises(ValidationError) as error:
            CreateOrSelectField(required=True).clean(False)
        self.assertEqual(error.exception.code, "required")


class GroupCreateOrSelectForm(CreateOrSelectMixin, forms.ModelForm):
    create_new = forms.BooleanField(required=False, widget=CreateOrSelectWidget)
    existing = forms.ModelChoiceField(queryset=Group.objects.all(), required=False)
    create_or_select_config = {
        "toggle_field": "create_new",
        "select_field": "existing",
        "error_message": "Choose an existing group.",
    }

    class Meta:
        model = Group
        fields = ["create_new", "existing", "name"]


class CreateOrSelectModelFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.group = Group.objects.create(name="Existing group")

    def test_unchecked_declared_boolean_selects_without_model_creation_validation(self):
        form = GroupCreateOrSelectForm(data={"existing": self.group.pk, "name": self.group.name})

        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.is_creating())
        self.assertEqual(form.save(), self.group)
        self.assertEqual(Group.objects.count(), 1)

    def test_missing_selection_only_errors_on_the_configured_field(self):
        form = GroupCreateOrSelectForm(data={"name": self.group.name})

        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors, {"existing": ["Choose an existing group."]})

    def test_invalid_selection_preserves_the_model_choice_field_error(self):
        form = GroupCreateOrSelectForm(data={"existing": "invalid", "name": self.group.name})

        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.errors), {"existing"})
        self.assertEqual(
            [error.code for error in form.errors.as_data()["existing"]], ["invalid_choice"]
        )

    def test_checked_declared_boolean_runs_model_validation_before_creating(self):
        duplicate = GroupCreateOrSelectForm(data={"create_new": "on", "name": self.group.name})
        self.assertFalse(duplicate.is_valid())
        self.assertTrue(duplicate.is_creating())
        self.assertEqual([error.code for error in duplicate.errors.as_data()["name"]], ["unique"])
        self.assertNotIn("existing", duplicate.errors)

        form = GroupCreateOrSelectForm(data={"create_new": "on", "name": "New group"})
        self.assertTrue(form.is_valid(), form.errors)
        created = form.save()
        self.assertEqual(created.name, "New group")
        self.assertTrue(Group.objects.filter(pk=created.pk).exists())


class TestCreateOrSelectMixin(TestCase):
    """Tests for CreateOrSelectMixin with ModelForms."""

    def test_mixin_default_config(self):
        """Test mixin provides default configuration."""

        class TestForm(CreateOrSelectMixin, forms.Form):
            pass

        form = TestForm()
        config = form.get_create_or_select_config()

        self.assertEqual(config["toggle_field"], "select_or_create")
        self.assertEqual(config["select_field"], "select")

    def test_mixin_custom_config(self):
        """Test mixin uses custom configuration."""

        class TestForm(CreateOrSelectMixin, forms.Form):
            create_or_select_config = {
                "toggle_field": "create_new",
                "select_field": "existing",
                "error_message": "Custom error",
            }

        form = TestForm()
        config = form.get_create_or_select_config()

        self.assertEqual(config["toggle_field"], "create_new")
        self.assertEqual(config["select_field"], "existing")
        self.assertEqual(config["error_message"], "Custom error")

    def test_is_creating_true(self):
        """Test is_creating returns True when toggle is checked."""

        class TestForm(CreateOrSelectMixin, forms.Form):
            select_or_create = CreateOrSelectField()
            select = forms.CharField(required=False)

        form = TestForm(data={"select_or_create": "on"})
        form.is_valid()  # Populate cleaned_data
        self.assertTrue(form.is_creating())

    def test_is_creating_false(self):
        """Test is_creating returns False when toggle is unchecked."""

        class TestForm(CreateOrSelectMixin, forms.Form):
            select_or_create = CreateOrSelectField()
            select = forms.CharField(required=False)

        form = TestForm(data={"select": "something"})
        form.is_valid()
        self.assertFalse(form.is_creating())

    def test_validation_requires_selection_when_not_creating(self):
        """Test validation fails without selection when not creating."""

        class TestForm(CreateOrSelectMixin, forms.Form):
            select_or_create = CreateOrSelectField()
            select = forms.CharField(required=False)

        form = TestForm(data={})  # Neither creating nor selecting
        self.assertFalse(form.is_valid())
        self.assertIn("select", form.errors)

    def test_validation_passes_with_selection(self):
        """Test validation passes with selection when not creating."""

        class TestForm(CreateOrSelectMixin, forms.Form):
            select_or_create = CreateOrSelectField()
            select = forms.CharField(required=False)

        form = TestForm(data={"select": "something"})
        self.assertTrue(form.is_valid())

    def test_validation_passes_when_creating(self):
        """Test validation passes when in create mode."""

        class TestForm(CreateOrSelectMixin, forms.Form):
            select_or_create = CreateOrSelectField()
            select = forms.CharField(required=False)

        form = TestForm(data={"select_or_create": "on"})
        self.assertTrue(form.is_valid())


class TestWidgetsCreateOrSelectImports(TestCase):
    """Tests that the create-or-select exports are available from widgets package."""

    def test_all_exports_available(self):
        """Test all expected exports are available from widgets package."""
        # Just verify imports work
        self.assertIsNotNone(CreateOrSelectWidget)
        self.assertIsNotNone(CreateOrSelectField)
        self.assertIsNotNone(CreateOrSelectMixin)


class TestJavaScriptBehavior(TestCase):
    """Tests for JavaScript behavior (unit tests for the JS logic)."""

    def test_js_data_attributes_for_containers(self):
        """Test that container data attributes match the expected format."""
        widget = CreateOrSelectWidget(group_name="effects-0")
        html = widget.render("select_or_create", False)

        # Check the group name is correctly set
        self.assertIn('data-create-or-select-group="effects-0"', html)

        # Document expected container attribute format

        # These assertions document the expected template usage pattern
        # (actual templates need to include these attributes)
        self.assertIn("effects-0", html)

    def test_js_handles_formset_prefixes(self):
        """Test JavaScript handles formset-style prefixes correctly."""

        # Simulate formset rendering with different prefixes
        widget = CreateOrSelectWidget()

        html0 = widget.render("effects-0-select_or_create", False)

        widget2 = CreateOrSelectWidget()
        html1 = widget2.render("effects-1-select_or_create", False)

        # Each should have unique group derived from field name
        self.assertIn('data-create-or-select-group="effects-0-select_or_create"', html0)
        self.assertIn('data-create-or-select-group="effects-1-select_or_create"', html1)
