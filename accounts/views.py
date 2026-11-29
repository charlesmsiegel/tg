from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, PasswordResetView
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils.html import escape
from django.views import View
from django.views.generic import CreateView, DetailView, UpdateView

from accounts.forms import (
    CustomAuthenticationForm,
    CustomUserCreationForm,
    FreebieAwardForm,
    ProfileUpdateForm,
    SceneXP,
)
from accounts.models import Profile
from accounts.throttle import AuthThrottleMixin
from characters.models.core import Character
from core.constants import XPApprovalStatus
from core.mixins import MessageMixin
from core.permissions import PermissionManager
from core.services import ApprovalService
from game.forms import WeeklyXPRequestForm
from game.models import Scene, UserSceneReadStatus, Week, WeeklyXPRequest, XPSpendingRequest
from game.security import can_view_scene, filter_scenes, staffed_chronicles
from game.spending_approval import require_spending_approver


class SignUp(AuthThrottleMixin, MessageMixin, CreateView):
    """View for the Sign Up Page"""

    throttle_scope = "signup"
    form_class = CustomUserCreationForm
    success_url = reverse_lazy("core:home")
    template_name = "accounts/signup.html"
    success_message = "Account created successfully! Welcome to Tellurium Games."
    error_message = "Failed to create account. Please correct the errors below."


class CustomPasswordResetView(AuthThrottleMixin, PasswordResetView):
    throttle_scope = "password_reset"
    throttle_field = "email"
    # Not "registration/...": django.contrib.admin ships templates with those
    # names and sits earlier in INSTALLED_APPS, so they would win.
    template_name = "accounts/auth/password_reset_form.html"
    email_template_name = "accounts/registration/password_reset_email.txt"
    html_email_template_name = "accounts/registration/password_reset_email.html"


def verify_st_for_chronicle(request, chronicle, action_description="this action", gameline=None):
    """Verify the requesting user is an ST for the given chronicle.

    chronicle may be None (object with no chronicle); is_st_for(None)
    returns False, so access is denied in that case.

    Raises PermissionDenied with a descriptive message if not.
    """
    if not request.user.is_authenticated:
        # Callers use LoginRequiredMixin; this guard makes the
        # precondition explicit if the helper is ever reused without it.
        raise PermissionDenied("Authentication required.")
    allowed = (
        PermissionManager.can_manage_scope(request.user, chronicle, gameline, request)
        if gameline is not None
        else PermissionManager.can_manage_chronicle(request.user, chronicle, request)
    )
    if not allowed:
        # No messages.error here: the 403 page is rendered instead, so a queued
        # message would only surface on some later, unrelated page.
        raise PermissionDenied(
            f"You are not a storyteller for this chronicle. Cannot perform {action_description}."
        )


def object_error_redirect(request, object_type, pk, exc):
    """Back to the object with the validation messages (a browser form post, not an API)."""
    obj = get_object_or_404(ApprovalService.OBJECT_MODEL_MAP[object_type], pk=pk)
    for message in exc.messages:
        messages.error(request, message)
    return redirect(obj.get_absolute_url())


def profile_tab_redirect(request, tab):
    """Redirect to the requesting user's profile, on the given ?tab= page."""
    url = reverse("accounts:profile", kwargs={"pk": request.user.profile.pk})
    return redirect(f"{url}?tab={tab}")


def _flash_form_errors(request, form):
    """Show plain-text errors from an invalid profile action form."""
    for name, errors in form.errors.items():
        field = form[name] if name in form.fields else None
        label = field.label if field is not None and not field.is_hidden else None
        for error in errors:
            message = f"{label}: {error}" if label else error
            messages.error(request, escape(message))


class SceneXPAwardView(LoginRequiredMixin, View):
    """Award XP for a completed scene. ST only."""

    http_method_names = ["post"]

    def post(self, request, scene_pk):
        scene = get_object_or_404(Scene, pk=scene_pk)
        verify_st_for_chronicle(request, scene.chronicle, "scene XP award", scene.gameline)
        form = SceneXP(request.POST, scene=scene, prefix=f"scene_{scene.pk}")
        if form.is_valid():
            try:
                form.save()
            except ValidationError:
                # e.g. XP already awarded for this scene (stale tab/double submit)
                messages.error(request, f"XP was already awarded for scene '{scene.name}'.")
            else:
                messages.success(request, f"XP awarded for scene '{scene.name}'!")
        else:
            _flash_form_errors(request, form)
        return profile_tab_redirect(request, "experience")


class ObjectApprovalView(LoginRequiredMixin, View):
    """Approve a character, location, item, or rote. ST only."""

    http_method_names = ["post"]

    def post(self, request, object_type, pk):
        model_class = ApprovalService.OBJECT_MODEL_MAP.get(object_type)
        if not model_class:
            raise Http404
        obj = get_object_or_404(model_class, pk=pk)
        chronicle = getattr(obj, "chronicle", None)
        verify_st_for_chronicle(request, chronicle, f"{object_type} approval", obj.get_gameline())
        try:
            _, msg = ApprovalService.approve_object(object_type, pk, request.user)
        except ValidationError as exc:
            return object_error_redirect(request, object_type, pk, exc)
        messages.success(request, msg)
        return redirect("accounts:profile", pk=request.user.profile.pk)


class ObjectSubmissionView(LoginRequiredMixin, View):
    """A creator submits an unfinished or returned object for ST review."""

    http_method_names = ["post"]

    def post(self, request, object_type, pk):
        if object_type not in ApprovalService.OBJECT_MODEL_MAP:
            raise Http404
        try:
            obj = ApprovalService.transition_object(object_type, pk, request.user, "Sub")
        except ValidationError as exc:
            return object_error_redirect(request, object_type, pk, exc)
        messages.success(request, f"'{obj.name}' submitted for approval.")
        return redirect(obj.get_absolute_url())


class ObjectRevisionView(LoginRequiredMixin, View):
    """A scoped ST returns a submitted object to its creator."""

    http_method_names = ["post"]

    def post(self, request, object_type, pk):
        if object_type not in ApprovalService.OBJECT_MODEL_MAP:
            raise Http404
        try:
            obj = ApprovalService.transition_object(object_type, pk, request.user, "Rev")
        except ValidationError as exc:
            return object_error_redirect(request, object_type, pk, exc)
        messages.success(request, f"'{obj.name}' returned for revisions.")
        return redirect(obj.get_absolute_url())


class ImageApprovalView(LoginRequiredMixin, View):
    """Approve a pending image for a character, location, or item. ST only."""

    http_method_names = ["post"]

    def post(self, request, object_type, pk):
        model_class = ApprovalService.IMAGE_MODEL_MAP.get(object_type)
        if not model_class:
            raise Http404
        obj = get_object_or_404(model_class, pk=pk)
        chronicle = getattr(obj, "chronicle", None)
        verify_st_for_chronicle(
            request, chronicle, f"{object_type} image approval", obj.get_gameline()
        )
        _, msg = ApprovalService.approve_image(object_type, pk)
        messages.success(request, msg)
        return redirect("accounts:profile", pk=request.user.profile.pk)


class FreebieAwardView(LoginRequiredMixin, View):
    """Award backstory freebies to a character. ST only."""

    http_method_names = ["post"]

    def post(self, request, character_pk):
        char = get_object_or_404(Character, pk=character_pk)
        verify_st_for_chronicle(request, char.chronicle, "freebie approval", char.get_gameline())
        form = FreebieAwardForm(request.POST, character=char)
        if form.is_valid():
            try:
                form.save()
            except ValidationError as exc:
                # e.g. freebies already approved (stale tab, double submit, second ST)
                for message in exc.messages:
                    messages.error(request, message)
            else:
                messages.success(request, f"Freebies awarded to '{char.name}'!")
        else:
            _flash_form_errors(request, form)
        return redirect("accounts:profile", pk=request.user.profile.pk)


class WeeklyXPRequestView(LoginRequiredMixin, View):
    """Submit a weekly XP request. Character owner only."""

    http_method_names = ["post"]

    def post(self, request, week_pk, character_pk):
        week = get_object_or_404(Week, pk=week_pk)
        char = get_object_or_404(Character, pk=character_pk)
        if char.owner != request.user:
            raise PermissionDenied("You can only submit requests for your own characters.")
        form = WeeklyXPRequestForm(request.POST, week=week, character=char)
        if form.is_valid():
            if form.submit() is None:
                messages.error(
                    request, f"A weekly XP request for '{char.name}' was already submitted."
                )
            else:
                messages.success(request, f"Weekly XP request submitted for '{char.name}'!")
        else:
            _flash_form_errors(request, form)
        return profile_tab_redirect(request, "experience")


class WeeklyXPApprovalView(LoginRequiredMixin, View):
    """Approve a weekly XP request. ST only."""

    http_method_names = ["post"]

    def post(self, request, week_pk, character_pk):
        week = get_object_or_404(Week, pk=week_pk)
        char = get_object_or_404(Character, pk=character_pk)
        require_spending_approver(request.user, char)
        # One request per (week, character) since tg_schema 0010; prefer a pending one
        # so a database that still holds duplicates can't raise MultipleObjectsReturned.
        xp_request = (
            WeeklyXPRequest.objects.filter(character=char, week=week)
            .order_by("approved", "pk")
            .first()
        )
        if xp_request is None:
            raise Http404("No weekly XP request for this character and week.")
        form = WeeklyXPRequestForm(request.POST, week=week, character=char, instance=xp_request)
        if form.is_valid():
            try:
                form.st_save()
            except ValueError:
                # WeeklyXPRequest.approve raises if already approved
                messages.error(
                    request, f"Weekly XP request for '{char.name}' was already approved."
                )
            else:
                messages.success(request, f"Weekly XP request approved for '{char.name}'!")
        else:
            _flash_form_errors(request, form)
        return profile_tab_redirect(request, "experience")


class MarkSceneReadView(LoginRequiredMixin, View):
    """Mark a scene as read. Any logged-in user.

    Uses request.user (the old ProfileView handler used the viewed
    profile's user — always the same person, since ProfileView only
    allows viewing your own profile).
    """

    http_method_names = ["post"]

    def post(self, request, scene_pk):
        with transaction.atomic():
            scene = get_object_or_404(Scene, pk=scene_pk)
            if not can_view_scene(request.user, scene):
                raise Http404("Scene not found")
            UserSceneReadStatus.objects.get_or_create(scene=scene, user=request.user)
            # Read through the latest post, so the scene shows no unread divider.
            UserSceneReadStatus.objects.mark_read(scene, request.user.pk)
        messages.success(request, f"Scene '{scene.name}' marked as read!")
        return redirect("accounts:profile", pk=request.user.profile.pk)


class ProfileView(LoginRequiredMixin, DetailView):
    """View for user profile. Requires authentication.

    Security: Users can only view their own profile unless they are staff.
    This prevents IDOR (Insecure Direct Object Reference) attacks.
    """

    model = Profile
    template_name = "accounts/detail.html"

    def get_object(self, queryset=None):
        """Get profile object with authorization check.

        Only the profile owner or staff members can view the profile.

        Returns:
            Profile: The requested profile if authorized.

        Raises:
            PermissionDenied: If user is not authorized to view this profile.
        """
        obj = super().get_object(queryset)
        if obj.user != self.request.user and not self.request.user.is_staff:
            raise PermissionDenied("You can only view your own profile.")
        return obj

    def get_context_data(self, **kwargs):
        """Build context for the profile detail page.

        Adds forms for XP requests, freebie approvals, and weekly XP management.
        Only storytellers see the scenes_waiting list.

        Returns:
            dict: Context with profile data, XP forms, and approval queues.
        """
        context = super().get_context_data(**kwargs)
        # Profile.is_st() is one query; decide it once here and hand the answer to
        # get_needs_you and the templates. The viewer and the profile owner differ when
        # staff open another profile, so settings.html gets the viewer's own answer.
        is_own = self.request.user == self.object.user
        is_st = self.object.is_st()
        context["is_st"] = is_st
        context["is_own"] = is_own
        context["viewer_is_st"] = is_st if is_own else self.request.user.profile.is_st()
        context["scenes_waiting"] = []
        if is_st:
            context["scenes_waiting"] = filter_scenes(
                Scene.objects.waiting_for_st().filter(
                    chronicle__in=staffed_chronicles(self.object.user)
                ),
                self.object.user,
            )

        # The storyteller forms show only on a storyteller's own profile (st_queues in
        # get_needs_you); skip their queries for everyone else.
        st_queues = is_own and is_st
        context["scenexp_forms"] = []
        context["freebie_forms"] = []
        context["weekly_xp_request_forms_to_approve"] = []
        if st_queues:
            scenes = self.object.xp_requests().select_related("chronicle", "location")
            # Include polymorphic_ctype for subclass-specific method calls in templates
            characters = self.object.freebies_to_approve().select_related(
                "polymorphic_ctype", "owner", "owner__profile", "chronicle"
            )
            context["scenexp_forms"] = [SceneXP(scene=s, prefix=f"scene_{s.pk}") for s in scenes]
            context["freebie_forms"] = [
                FreebieAwardForm(character=character) for character in characters
            ]
            pairs = self.object.get_unfulfilled_weekly_xp_requests_to_approve()
            # One query for every pending request instead of one per (character, week) row.
            # Each pair comes from a pending request, so the map holds one for every pair;
            # should duplicates predate tg_schema 0010, the oldest wins and a pair shows once.
            pending = {}
            for r in WeeklyXPRequest.objects.filter(
                approved=False,
                character__in=[c for c, _w in pairs],
                week__in=[w for _c, w in pairs],
            ).order_by("pk"):
                pending.setdefault((r.character_id, r.week_id), r)
            context["weekly_xp_request_forms_to_approve"] = [
                WeeklyXPRequestForm(character=c, week=w, instance=pending.pop((c.pk, w.pk)))
                for c, w in pairs
                if (c.pk, w.pk) in pending
            ]
        if "weekly_xp_request_forms" not in context:
            context["weekly_xp_request_forms"] = [
                WeeklyXPRequestForm(character=c, week=w)
                for c, w in self.object.get_unfulfilled_weekly_xp_requests()
            ]
        context.update(self.get_needs_you(context))
        context["tab"] = self.get_tab(context)
        return context

    def get_needs_you(self, context):
        """Everything waiting on this profile's owner, for the NEEDS YOU tab.

        Storyteller queues (approvals, freebies, scene and weekly XP awards) only show on
        the owner's own profile, as they always have; scenes needing attention and XP
        spend requests show to anyone viewing a storyteller's profile. Each queue is
        evaluated once here so the tab count and the tab body agree. ``is_st`` and
        ``is_own`` come from ``get_context_data``, which decided them once.
        """
        profile = self.object
        is_st = context["is_st"]
        is_own = context["is_own"]
        st_queues = is_st and is_own
        empty = []

        def st_only(build):
            return build() if st_queues else empty

        xp_spend_requests = empty
        if is_st:
            xp_spend_requests = list(
                profile.xp_spend_requests()
                .select_related("chronicle", "polymorphic_ctype")
                .prefetch_related(
                    Prefetch(
                        "xp_spendings",
                        queryset=XPSpendingRequest.objects.filter(
                            approved=XPApprovalStatus.PENDING
                        ),
                        to_attr="pending_spendings",
                    )
                )
            )
        queues = {
            "unread_scenes": list(profile.unread_scenes()),
            "scenes_waiting": list(context["scenes_waiting"]),
            "xp_spend_requests": xp_spend_requests,
            "characters_to_approve": st_only(
                lambda: list(
                    profile.characters_to_approve().select_related(
                        "owner", "owner__profile", "chronicle", "polymorphic_ctype"
                    )
                )
            ),
            "locations_to_approve": st_only(
                lambda: list(profile.locations_to_approve().select_related("owner", "chronicle"))
            ),
            "items_to_approve": st_only(
                lambda: list(profile.items_to_approve().select_related("owner", "chronicle"))
            ),
            "rotes_to_approve": st_only(lambda: list(profile.rotes_to_approve().items())),
            "character_images_to_approve": st_only(
                lambda: list(profile.character_images_to_approve().select_related("owner"))
            ),
            "location_images_to_approve": st_only(
                lambda: list(profile.location_images_to_approve().select_related("owner"))
            ),
            "item_images_to_approve": st_only(
                lambda: list(profile.item_images_to_approve().select_related("owner"))
            ),
        }
        scene_xp = context["scenexp_forms"] if st_queues else empty
        weekly_to_approve = context["weekly_xp_request_forms_to_approve"] if st_queues else empty
        freebies = context["freebie_forms"] if st_queues else empty
        weekly_requests = context["weekly_xp_request_forms"] if is_own else empty
        image_count = (
            len(queues["character_images_to_approve"])
            + len(queues["location_images_to_approve"])
            + len(queues["item_images_to_approve"])
        )
        other_queues = [
            ("Locations", len(queues["locations_to_approve"]), "location-approval-section"),
            ("Items", len(queues["items_to_approve"]), "item-approval-section"),
            ("Rotes", len(queues["rotes_to_approve"]), "rote-approval-section"),
            ("Images", image_count, "image-approval-section"),
        ]
        weeks = [form.week for form in (*weekly_to_approve, *weekly_requests)]
        needs_count = (
            len(queues["unread_scenes"])
            + len(queues["scenes_waiting"])
            + len(queues["xp_spend_requests"])
            + len(queues["characters_to_approve"])
            + len(scene_xp)
            + len(weekly_to_approve)
            + len(weekly_requests)
            + len(freebies)
            + sum(count for _label, count, _anchor in other_queues)
        )
        return {
            **queues,
            "is_st": is_st,
            "is_own": is_own,
            "st_queues": st_queues,
            "other_queues": other_queues if any(c for _l, c, _a in other_queues) else empty,
            "weekly_xp_summary": {
                "scenes": len(scene_xp),
                "to_approve": len(weekly_to_approve),
                "to_file": len(weekly_requests),
                "week": max(weeks, key=lambda week: week.end_date) if weeks else None,
            },
            "needs_count": needs_count,
        }

    def get_tab(self, context):
        """The ?tab= page, falling back to NEEDS YOU when something waits, else characters."""
        tabs = {"needs", "characters", "experience"}
        if context["is_st"]:
            tabs |= {"chronicles", "journals"}
        tab = self.request.GET.get("tab")
        if tab in tabs:
            return tab
        return "needs" if context["needs_count"] else "characters"


class ProfileUpdateView(MessageMixin, LoginRequiredMixin, UpdateView):
    """View for updating user profile. Requires authentication.

    Security: Users can only update their own profile unless they are staff.
    This prevents IDOR (Insecure Direct Object Reference) attacks.
    """

    model = Profile
    form_class = ProfileUpdateForm
    template_name = "accounts/form.html"
    success_message = "Profile updated successfully!"
    error_message = "Failed to update profile. Please correct the errors below."

    def get_object(self, queryset=None):
        """Get profile object with authorization check.

        Only the profile owner or staff members can update the profile.

        Returns:
            Profile: The requested profile if authorized.

        Raises:
            PermissionDenied: If user is not authorized to update this profile.
        """
        obj = super().get_object(queryset)
        if obj.user != self.request.user and not self.request.user.is_staff:
            raise PermissionDenied("You can only update your own profile.")
        return obj


class CustomLoginView(AuthThrottleMixin, LoginView):
    throttle_scope = "login"
    throttle_field = "username"
    form_class = CustomAuthenticationForm

    def get_success_url(self):
        """Get URL to redirect to after successful login.

        Adds a welcome message and redirects to the user's profile page.

        Returns:
            str: URL to the user's profile page.
        """
        messages.success(self.request, f"Welcome back, {self.request.user.username}!")
        return self.request.user.profile.get_absolute_url()

    def form_invalid(self, form):
        """Handle invalid login form submission.

        Displays an error message when login credentials are incorrect.

        Returns:
            HttpResponse: Rendered login form with error message.
        """
        messages.error(self.request, "Invalid username or password.")
        return super().form_invalid(form)
