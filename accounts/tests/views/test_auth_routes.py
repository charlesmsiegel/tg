"""Pin the paths shared by the project's and Django's authentication URLconfs."""

from django.contrib.auth import views as auth_views
from django.test import SimpleTestCase
from django.urls import resolve, reverse

from accounts.views import CustomLoginView


class AuthRouteTests(SimpleTestCase):
    def test_both_login_names_resolve_to_the_project_login(self):
        path = "/accounts/login/"
        self.assertEqual(reverse("login"), path)
        self.assertEqual(reverse("accounts:login"), path)

        match = resolve(path)
        self.assertEqual(match.view_name, "accounts:login")
        self.assertIs(match.func.view_class, CustomLoginView)

    def test_password_reset_stages_use_the_project_templates(self):
        stages = (
            (
                "password_reset_done",
                "/accounts/password_reset/done/",
                {},
                auth_views.PasswordResetDoneView,
            ),
            (
                "password_reset_confirm",
                "/accounts/reset/MQ/set-password/",
                {"uidb64": "MQ", "token": "set-password"},
                auth_views.PasswordResetConfirmView,
            ),
            (
                "password_reset_complete",
                "/accounts/reset/done/",
                {},
                auth_views.PasswordResetCompleteView,
            ),
        )
        for name, path, kwargs, view in stages:
            with self.subTest(stage=name):
                self.assertEqual(reverse(name, kwargs=kwargs), path)

                match = resolve(path)
                self.assertEqual(match.view_name, name)
                self.assertIs(match.func.view_class, view)
                self.assertEqual(
                    match.func.view_initkwargs.get("template_name"), f"accounts/auth/{name}.html"
                )
