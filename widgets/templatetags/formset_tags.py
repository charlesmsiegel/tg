"""
Template tags for FormsetManager widget.

Simplified Usage:
    {% load formset_tags %}

    {% formset my_formset prefix="items" add_label="Add Item" %}
        <div class="col-sm">{{ subform.name }}</div>
        <div class="col-sm">{{ subform.quantity }}</div>
    {% endformset %}

Standalone templates must end with {% load widget_media %}{% page_media %}.
The tag handles:
- Management form
- Container with data attributes
- Looping through existing forms
- Hidden empty form template
- Add button
- JavaScript media registration (rendered by the base template)
"""

from django import forms, template
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from .widget_media import register_media

register = template.Library()


class FormsetNode(template.Node):
    """
    Template node for the {% formset %} block tag.

    Renders a complete dynamic formset with add/remove functionality.
    """

    def __init__(
        self,
        formset_var,
        nodelist,
        prefix=None,
        add_label=None,
        add_class=None,
        remove_label=None,
        remove_class=None,
        wrapper_class=None,
        show_remove=True,
        animate=False,
    ):
        self.formset_var = formset_var
        self.nodelist = nodelist
        self.prefix = prefix
        self.add_label = add_label
        self.add_class = add_class
        self.remove_label = remove_label
        self.remove_class = remove_class
        self.wrapper_class = wrapper_class
        self.show_remove = show_remove
        self.animate = animate

    def render(self, context):
        # Resolve the formset variable
        formset = self.formset_var.resolve(context)

        # Resolve other variables
        prefix = self.prefix.resolve(context) if self.prefix else formset.prefix
        add_label = self.add_label.resolve(context) if self.add_label else "Add"
        add_class = self.add_class.resolve(context) if self.add_class else ""
        remove_label = self.remove_label.resolve(context) if self.remove_label else "Remove"
        remove_class = (
            self.remove_class.resolve(context) if self.remove_class else "tg-btn btn-danger btn-sm"
        )
        wrapper_class = self.wrapper_class.resolve(context) if self.wrapper_class else "form-row"
        show_remove = (
            self.show_remove.resolve(context)
            if hasattr(self.show_remove, "resolve")
            else self.show_remove
        )
        animate = (
            self.animate.resolve(context) if hasattr(self.animate, "resolve") else self.animate
        )

        parts = []

        # Management form
        parts.append(str(formset.management_form))

        # Container opening
        animate_attr = mark_safe(' data-formset-animate="true"') if animate else ""
        parts.append(
            format_html(
                '<div id="{}_formset" data-formset-container="" data-formset-prefix="{}"{}>',
                prefix,
                prefix,
                animate_attr,
            )
        )

        # Initial slots can only be removed through Django's deletion field.
        protected_forms = formset.initial_forms if show_remove and not formset.can_delete else ()
        for form in formset:
            parts.append(
                self._render_form_row(
                    context,
                    form,
                    prefix,
                    wrapper_class,
                    remove_label,
                    remove_class,
                    show_remove and form not in protected_forms,
                    is_empty=False,
                )
            )

        # Container closing
        parts.append("</div>")

        # Empty form template (hidden)
        parts.append(format_html('<div id="empty_{}_form" class="d-none">', prefix))
        parts.append(
            self._render_form_row(
                context,
                formset.empty_form,
                prefix,
                wrapper_class,
                remove_label,
                remove_class,
                show_remove,
                is_empty=True,
            )
        )
        parts.append("</div>")

        # Add button
        parts.append(
            format_html(
                '<button type="button" data-formset-add="{}" class="{}">{}</button>',
                prefix,
                add_class,
                add_label,
            )
        )

        register_media(
            context,
            formset.media
            + formset.empty_form.media
            + forms.Media(js=("widgets/formset_manager.js",)),
        )

        return mark_safe("\n".join(parts))

    def _render_form_row(
        self,
        context,
        form,
        prefix,
        wrapper_class,
        remove_label,
        remove_class,
        show_remove,
        is_empty,
    ):
        """Render a single form row with the user-provided content."""
        # Push subform into context
        with context.push():
            context["subform"] = form

            # Render the user's nodelist content
            content = self.nodelist.render(context)

        # Build remove button if enabled
        remove_btn = ""
        if show_remove:
            remove_btn = format_html(
                '<button type="button" data-formset-remove="{}" class="{}">{}</button>',
                prefix,
                remove_class,
                remove_label,
            )

        # Wrap in form row div
        return format_html(
            '<div class="{}" data-formset-form="">{}{}</div>',
            wrapper_class,
            content,
            remove_btn,
        )


@register.tag("formset")
def do_formset(parser, token):
    """
    Render a complete dynamic formset.

    Usage:
        {% formset formset_var prefix="prefix" add_label="Add" %}
            {{ subform.field1 }}
            {{ subform.field2 }}
        {% endformset %}

    Arguments:
        formset_var: The Django formset object (required)
        prefix: The formset prefix (optional, defaults to formset.prefix)
        add_label: Text for the add button (default: "Add")
        add_class: CSS class for add button (default: "")
        remove_label: Text for remove buttons (default: "Remove")
        remove_class: CSS class for remove button (default: "tg-btn btn-danger btn-sm")
        wrapper_class: CSS class for form row wrapper (default: "form-row")
        show_remove: Whether to show remove buttons (default: True)
        animate: Whether to animate add/remove (default: False)

    Inside the block, use {{ subform.fieldname }} to render fields.
    """
    bits = token.split_contents()
    tag_name = bits[0]

    if len(bits) < 2:
        raise template.TemplateSyntaxError(
            f"'{tag_name}' tag requires at least one argument (the formset)"
        )

    formset_var = parser.compile_filter(bits[1])

    # Parse keyword arguments
    kwargs = {}
    for bit in bits[2:]:
        if "=" in bit:
            key, value = bit.split("=", 1)

            # Handle boolean literals
            if value == "True":
                kwargs[key] = True
            elif value == "False":
                kwargs[key] = False
            # Handle quoted strings - strip quotes and store as string
            elif (value.startswith('"') and value.endswith('"')) or (
                value.startswith("'") and value.endswith("'")
            ):
                # Store the unquoted value as a simple string variable
                kwargs[key] = parser.compile_filter(value)
            else:
                # Variable reference
                kwargs[key] = parser.compile_filter(value)
        else:
            raise template.TemplateSyntaxError(
                f"'{tag_name}' tag arguments must be in key=value format"
            )

    # Parse the nodelist until {% endformset %}
    nodelist = parser.parse(("endformset",))
    parser.delete_first_token()

    return FormsetNode(
        formset_var=formset_var,
        nodelist=nodelist,
        prefix=kwargs.get("prefix"),
        add_label=kwargs.get("add_label"),
        add_class=kwargs.get("add_class"),
        remove_label=kwargs.get("remove_label"),
        remove_class=kwargs.get("remove_class"),
        wrapper_class=kwargs.get("wrapper_class"),
        show_remove=kwargs.get("show_remove", True),
        animate=kwargs.get("animate", False),
    )


# Keep the simple tags for advanced/custom use cases
@register.simple_tag(takes_context=True)
def formset_script(context):
    """Declare FormsetManager for the base template's page_media output."""
    register_media(context, forms.Media(js=("widgets/formset_manager.js",)))
    return ""


@register.simple_tag
def formset_container(prefix, empty_form_id=None, animate=False):
    """Return data attributes for a formset container (advanced use)."""
    attrs = [("data-formset-container", ""), ("data-formset-prefix", prefix)]
    if empty_form_id:
        attrs.append(("data-formset-empty-form", empty_form_id))
    if animate:
        attrs.append(("data-formset-animate", "true"))
    return format_html_join(" ", '{}="{}"', attrs)


@register.simple_tag
def formset_add_btn(prefix, label="Add", **kwargs):
    """Render an add button (advanced use)."""
    attrs = [("data-formset-add", prefix), ("type", "button")]
    attrs.extend((key.replace("_", "-"), value) for key, value in kwargs.items())
    return format_html("<button {}>{}</button>", format_html_join(" ", '{}="{}"', attrs), label)


@register.simple_tag
def formset_form_wrapper():
    """Return data attribute to mark a form row (advanced use)."""
    return mark_safe('data-formset-form=""')
