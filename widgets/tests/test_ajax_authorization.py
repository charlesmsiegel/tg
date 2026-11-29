"""Security contract for the chained-select endpoint."""

from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from django import forms
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import Resolver404, URLResolver, get_resolver, resolve, reverse
from django.utils.module_loading import import_string

from characters.models.mage.faction import MageFaction
from core.local_apps import project_app_configs
from widgets import ChainedChoiceField, ChainedSelectMixin
from widgets.views import REGISTERED_FORMS, chained_select_options


def ajax_callback_fields(fields):
    return frozenset(
        name
        for name, field in fields.items()
        if isinstance(field, ChainedChoiceField)
        and field.choices_callback
        and not field.choices_map
    )


def destinations_for_region(parent_id):
    return {7: [("harbor", "Harbor")], 8: [("station", "Station")]}.get(parent_id, [])


class RegionalDestinationForm(ChainedSelectMixin, forms.Form):
    region = ChainedChoiceField(choices=[("7", "Coast"), ("8", "Inland")])
    destination = ChainedChoiceField(
        parent_field="region",
        choices_callback=destinations_for_region,
    )

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def allowed_chained_parent(self, field_name, parent_id):
        return self.user.is_authenticated and field_name == "destination" and parent_id == 7


class ChainedSelectRouteTests(SimpleTestCase):
    def test_embedded_choices_with_a_callback_fallback_need_no_registration(self):
        class EmbeddedDestinationForm(RegionalDestinationForm):
            destination = ChainedChoiceField(
                parent_field="region",
                choices_map={"7": [("harbor", "Harbor")]},
                choices_callback=destinations_for_region,
            )

        self.assertFalse(ajax_callback_fields(EmbeddedDestinationForm.base_fields))
        self.assertIsNone(EmbeddedDestinationForm(user=None).fields["destination"].widget.ajax_url)

    def test_route_is_declared_in_widgets_urls(self):
        name = "__chained_select_ajax__"
        url = reverse(name)
        self.assertEqual(url, "/__chained_select__/")
        match = resolve(url)
        self.assertEqual(match.url_name, name)
        self.assertIs(match.func, chained_select_options)

        mounted_patterns = []
        for pattern in get_resolver().url_patterns:
            try:
                candidate = pattern.resolve(url.removeprefix("/"))
            except Resolver404:
                continue
            if candidate is not None and candidate.func is chained_select_options:
                mounted_patterns.append(pattern)
        self.assertEqual(len(mounted_patterns), 1)
        self.assertIsInstance(mounted_patterns[0], URLResolver)
        self.assertEqual(mounted_patterns[0].urlconf_module.__name__, "widgets.urls")


class ChainedSelectAuthorizationTests(TestCase):
    form = "characters.forms.mage.mage.MageCreationForm"

    def setUp(self):
        self.url = reverse("__chained_select_ajax__")
        self.user = get_user_model().objects.create_user(
            username="mage_player", password="password"
        )

    def test_registry_matches_local_forms_with_callback_fields(self):
        declarations = {}
        base_dir = settings.BASE_DIR.resolve()
        for config in project_app_configs(apps.get_app_configs(), base_dir):
            app_dir = Path(config.path).resolve()
            for path in (*app_dir.glob("forms.py"), *app_dir.glob("forms/**/*.py")):
                module_name = ".".join(path.relative_to(base_dir).with_suffix("").parts)
                module = import_module(module_name.removesuffix(".__init__"))
                for member in vars(module).values():
                    if (
                        not isinstance(member, type)
                        or member.__module__ != module.__name__
                        or not issubclass(member, ChainedSelectMixin)
                    ):
                        continue
                    callbacks = ajax_callback_fields(member.base_fields)
                    if callbacks:
                        declarations[f"{module.__name__}.{member.__name__}"] = callbacks

        self.assertEqual(dict(REGISTERED_FORMS), declarations)

    def test_second_registered_form_serves_only_an_authorized_parent(self):
        self.client.force_login(self.user)
        form_path = f"{__name__}.{RegionalDestinationForm.__name__}"
        query = {"form": form_path, "field": "destination"}

        with patch.dict(REGISTERED_FORMS, {form_path: frozenset({"destination"})}):
            response = self.client.get(self.url, {**query, "parent_value": "7"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"choices": [{"value": "harbor", "label": "Harbor"}]})

            response = self.client.get(self.url, {**query, "parent_value": "8"})
            self.assertEqual(response.status_code, 400)

    def test_registered_forms_honour_the_endpoint_contract(self):
        """Every registered form takes ``user=`` and decides its own chained parents."""
        for path, fields in REGISTERED_FORMS.items():
            with self.subTest(form=path):
                form = import_string(path)(user=self.user)
                self.assertTrue(callable(getattr(form, "allowed_chained_parent", None)))
                for field_name in fields:
                    self.assertTrue(callable(form.fields[field_name].choices_callback))

    def test_anonymous_cannot_request_choices(self):
        response = self.client.get(self.url, {"form": self.form, "field": "faction"})
        self.assertEqual(response.status_code, 401)

    def test_unregistered_import_path_is_rejected(self):
        self.client.force_login(self.user)
        for form in ("os.abort", "os.getcwd", "os.path"):
            with self.subTest(form=form):
                response = self.client.get(
                    self.url, {"form": form, "field": "faction", "parent_value": "1"}
                )
                self.assertEqual(response.status_code, 400)

    def test_registered_form_returns_only_valid_child_choices(self):
        parent = MageFaction.objects.create(name="Traditions")
        child = MageFaction.objects.create(name="Order of Hermes", parent=parent)
        self.client.force_login(self.user)

        response = self.client.get(
            self.url,
            {"form": self.form, "field": "faction", "parent_value": str(parent.pk)},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["choices"],
            [{"value": str(child.pk), "label": child.name}],
        )

    def test_invalid_field_and_parent_are_rejected(self):
        self.client.force_login(self.user)
        for data in (
            {"form": self.form, "field": "name", "parent_value": "1"},
            {"form": self.form, "field": "faction", "parent_value": "not-an-id"},
            {"form": self.form, "field": "faction", "parent_value": "999999"},
        ):
            with self.subTest(data=data):
                self.assertEqual(self.client.get(self.url, data).status_code, 400)

    def test_post_is_not_accepted(self):
        self.client.force_login(self.user)
        response = self.client.post(self.url, {"form": self.form, "field": "faction"})
        self.assertEqual(response.status_code, 405)
