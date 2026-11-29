"""Routes for widget requests."""

from django.urls import path

from .views import chained_select_options

urlpatterns = [
    path("__chained_select__/", chained_select_options, name="__chained_select_ajax__"),
]
