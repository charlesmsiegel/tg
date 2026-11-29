"""
Tests for the FormsetManager widget and template tags.
"""

from django import forms
from django.template import Context, Template
from django.templatetags.static import static
from django.test import TestCase

from widgets.templatetags.formset_tags import (
    formset_add_btn,
    formset_container,
    formset_form_wrapper,
    formset_script,
)
from widgets.templatetags.widget_media import page_media
from widgets.widgets.formset_manager import formset_manager_script_tag


class TestFormsetManagerScript(TestCase):
    """Tests for FormsetManager JavaScript rendering."""

    def test_formset_manager_script_tag(self):
        self.assertHTMLEqual(
            formset_manager_script_tag(),
            f'<script src="{static("widgets/formset_manager.js")}"></script>',
        )

    def test_formset_manager_script_tag_is_independent(self):
        """Test repeated rendering returns the same external script."""
        html1 = formset_manager_script_tag()
        html2 = formset_manager_script_tag()

        self.assertIn("widgets/formset_manager.js", html1)
        self.assertEqual(html2, html1)

    def test_repeated_script_render(self):
        """Test repeated rendering needs no global flag."""
        formset_manager_script_tag()
        html = formset_manager_script_tag()
        self.assertIn("widgets/formset_manager.js", html)


class TestFormsetTemplateTags(TestCase):
    """Tests for formset simple template tags (advanced use)."""

    def test_formset_script_tag(self):
        """Test formset_script template tag."""
        context = Context({})
        formset_script(context)
        result = str(page_media(context))
        self.assertIn("widgets/formset_manager.js", result)

    def test_formset_container_basic(self):
        """Test formset_container returns correct attributes."""
        result = formset_container("my_prefix")
        self.assertIn('data-formset-container=""', result)
        self.assertIn('data-formset-prefix="my_prefix"', result)

    def test_formset_container_with_empty_form_id(self):
        """Test formset_container with custom empty form ID."""
        result = formset_container("my_prefix", empty_form_id="custom_empty")
        self.assertIn('data-formset-empty-form="custom_empty"', result)

    def test_formset_container_with_animate(self):
        """Test formset_container with animation enabled."""
        result = formset_container("my_prefix", animate=True)
        self.assertIn('data-formset-animate="true"', result)

    def test_formset_add_btn_basic(self):
        """Test formset_add_btn creates button."""
        result = formset_add_btn("my_prefix", "Add Item")
        self.assertIn("<button", result)
        self.assertIn('data-formset-add="my_prefix"', result)
        self.assertIn('type="button"', result)
        self.assertIn("Add Item", result)

    def test_formset_add_btn_with_attrs(self):
        """Test formset_add_btn with custom attributes."""
        result = formset_add_btn("my_prefix", "Add", **{"class": "btn btn-primary"})
        self.assertIn('class="btn btn-primary"', result)

    def test_formset_form_wrapper(self):
        """Test formset_form_wrapper returns correct attribute."""
        result = formset_form_wrapper()
        self.assertIn('data-formset-form=""', result)


class TestFormsetBlockTag(TestCase):
    """Tests for the {% formset %} block tag."""

    def _create_formset(self, prefix="items", extra=1):
        """Create a simple formset for testing."""

        class ItemForm(forms.Form):
            name = forms.CharField()
            quantity = forms.IntegerField()

        ItemFormSet = forms.formset_factory(ItemForm, extra=extra)
        return ItemFormSet(prefix=prefix)

    def test_formset_block_keeps_outer_form_visible(self):
        class OuterForm(forms.Form):
            name = forms.CharField()

        template = Template(
            "{% load formset_tags %}"
            "{% formset fs %}<span>{{ form.name.html_name }}|"
            "{{ subform.name.html_name }}</span>{% endformset %}"
        )
        html = template.render(
            Context({"form": OuterForm(prefix="parent"), "fs": self._create_formset()})
        )

        self.assertInHTML("<span>parent-name|items-0-name</span>", html)
        self.assertInHTML("<span>parent-name|items-__prefix__-name</span>", html)

    def test_formset_block_tag_renders_management_form(self):
        """Test block tag renders management form."""
        formset = self._create_formset()

        template = Template(
            """
        {% load formset_tags %}
        {% formset fs prefix="items" %}
            {{ subform.name }}
        {% endformset %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({"fs": formset})
        )
        self.assertIn("id_items-TOTAL_FORMS", result)
        self.assertIn("id_items-INITIAL_FORMS", result)

    def test_formset_block_tag_renders_container(self):
        """Test block tag renders container with data attributes."""
        formset = self._create_formset()

        template = Template(
            """
        {% load formset_tags %}
        {% formset fs prefix="items" %}
            {{ subform.name }}
        {% endformset %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({"fs": formset})
        )
        self.assertIn('data-formset-container=""', result)
        self.assertIn('data-formset-prefix="items"', result)
        self.assertIn('id="items_formset"', result)

    def test_formset_block_tag_renders_empty_form(self):
        """Test block tag renders hidden empty form template."""
        formset = self._create_formset()

        template = Template(
            """
        {% load formset_tags %}
        {% formset fs prefix="items" %}
            {{ subform.name }}
        {% endformset %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({"fs": formset})
        )
        self.assertIn('id="empty_items_form"', result)
        self.assertIn('class="d-none"', result)

    def test_formset_block_tag_renders_add_button(self):
        """Test block tag renders add button."""
        formset = self._create_formset()

        template = Template(
            """
        {% load formset_tags %}
        {% formset fs prefix="items" add_label="Add Item" %}
            {{ subform.name }}
        {% endformset %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({"fs": formset})
        )
        self.assertIn('data-formset-add="items"', result)
        self.assertIn("Add Item", result)

    def test_formset_block_tag_renders_js_once(self):
        """Test block tag renders JS only once."""
        formset1 = self._create_formset(prefix="items1")
        formset2 = self._create_formset(prefix="items2")

        template = Template(
            """
        {% load formset_tags %}
        {% formset fs1 prefix="items1" %}{{ subform.name }}{% endformset %}
        {% formset fs2 prefix="items2" %}{{ subform.name }}{% endformset %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({"fs1": formset1, "fs2": formset2})
        )
        count = result.count("widgets/formset_manager.js")
        self.assertEqual(count, 1)

    def test_formset_block_tag_renders_remove_buttons(self):
        """Test block tag renders remove buttons by default."""
        formset = self._create_formset()

        template = Template(
            """
        {% load formset_tags %}
        {% formset fs prefix="items" %}
            {{ subform.name }}
        {% endformset %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({"fs": formset})
        )
        self.assertIn('data-formset-remove="items"', result)

    def test_formset_block_hides_remove_for_nondeletable_initial_rows(self):
        class RowForm(forms.Form):
            name = forms.CharField()

        class ExtraFirstFormSet(forms.BaseFormSet):
            def __iter__(self):
                return iter([*self.extra_forms, *self.initial_forms])

        formset_class = forms.formset_factory(RowForm, formset=ExtraFirstFormSet, can_delete=False)
        formset = formset_class(
            {
                "items-TOTAL_FORMS": "2",
                "items-INITIAL_FORMS": "1",
                "items-0-name": "Saved",
                "items-1-name": "Extra",
            },
            initial=[{"name": "Saved"}],
            prefix="items",
        )
        template = Template(
            "{% load formset_tags %}"
            '{% formset fs wrapper_class="fixture-row" remove_class="fixture-remove" %}'
            "{{ subform.prefix }}{% endformset %}"
        )

        html = template.render(Context({"fs": formset}))

        self.assertInHTML('<div class="fixture-row" data-formset-form="">items-0</div>', html)
        remove = (
            '<button type="button" data-formset-remove="items" '
            'class="fixture-remove">Remove</button>'
        )
        for index in ("1", "__prefix__"):
            with self.subTest(index=index):
                self.assertInHTML(
                    f'<div class="fixture-row" data-formset-form="">items-{index}{remove}</div>',
                    html,
                )

    def test_formset_block_tag_hide_remove_buttons(self):
        """Test block tag can hide remove buttons."""
        formset = self._create_formset()

        template = Template(
            """
        {% load formset_tags %}
        {% formset fs prefix="items" show_remove=False %}
            {{ subform.name }}
        {% endformset %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({"fs": formset})
        )
        self.assertNotIn('data-formset-remove="items"', result)

    def test_formset_block_tag_custom_wrapper_class(self):
        """Test block tag uses custom wrapper class."""
        formset = self._create_formset()

        template = Template(
            """
        {% load formset_tags %}
        {% formset fs prefix="items" wrapper_class="custom-row" %}
            {{ subform.name }}
        {% endformset %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({"fs": formset})
        )
        self.assertIn('class="custom-row"', result)

    def test_formset_block_tag_renders_form_fields(self):
        """Test block tag renders form fields correctly."""
        formset = self._create_formset()

        template = Template(
            """
        {% load formset_tags %}
        {% formset fs prefix="items" %}
            <div class="field">{{ subform.name }}</div>
        {% endformset %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({"fs": formset})
        )
        self.assertIn('class="field"', result)
        self.assertIn("id_items-0-name", result)


class TestFormsetTemplateTagsInTemplate(TestCase):
    """Tests for formset template tags when used in actual templates."""

    def test_formset_script_in_template(self):
        """Test formset_script tag works in template context."""
        template = Template("{% load formset_tags %}{% formset_script %}")
        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({})
        )
        self.assertIn("widgets/formset_manager.js", result)

    def test_formset_container_in_template(self):
        """Test formset_container tag works in template context."""
        template = Template('{% load formset_tags %}<div {% formset_container "test" %}></div>')
        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({})
        )
        self.assertIn('data-formset-container=""', result)
        self.assertIn('data-formset-prefix="test"', result)

    def test_formset_add_btn_in_template(self):
        """Test formset_add_btn tag works in template context."""
        template = Template('{% load formset_tags %}{% formset_add_btn "test" "Add Row" %}')
        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({})
        )
        self.assertIn("<button", result)
        self.assertIn("Add Row", result)


class TestFormsetManagerIntegration(TestCase):
    """Integration tests for FormsetManager with Django formsets."""

    def test_formset_rendering_pattern_advanced(self):
        """Test the complete formset rendering pattern with advanced tags."""

        class ItemForm(forms.Form):
            name = forms.CharField()
            quantity = forms.IntegerField()

        ItemFormSet = forms.formset_factory(ItemForm, extra=1)
        formset = ItemFormSet(prefix="items")

        template = Template(
            """
        {% load formset_tags %}
        {{ formset.management_form }}
        <div id="items_formset" {% formset_container "items" %}>
            {% for form in formset %}
                <div class="form-row" {% formset_form_wrapper %}>
                    {{ form.name }} {{ form.quantity }}
                </div>
            {% endfor %}
        </div>
        <div id="empty_items_form" class="d-none">
            <div class="form-row" {% formset_form_wrapper %}>
                {{ formset.empty_form.name }} {{ formset.empty_form.quantity }}
            </div>
        </div>
        {% formset_add_btn "items" "Add Item" %}
        {% formset_script %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({"formset": formset})
        )

        # Check all necessary elements are present
        self.assertIn('data-formset-container=""', result)
        self.assertIn('data-formset-prefix="items"', result)
        self.assertIn('data-formset-form=""', result)
        self.assertIn('data-formset-add="items"', result)
        self.assertIn("widgets/formset_manager.js", result)
        self.assertIn("id_items-TOTAL_FORMS", result)

    def test_script_only_rendered_once_across_formsets(self):
        """Test script is only rendered once even with multiple formsets."""
        template = Template(
            """
        {% load formset_tags %}
        {% formset_script %}
        {% formset_script %}
        {% formset_script %}
        """
        )

        result = (Template(template.source + "{% load widget_media %}{% page_media %}")).render(
            Context({})
        )

        # Should only appear once
        count = result.count("widgets/formset_manager.js")
        self.assertEqual(count, 1)
