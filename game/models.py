import re
from copy import copy
from datetime import date, datetime, timedelta

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Exists, Max, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce, Greatest
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.timezone import (  # ensure timezone-aware now if using TIME_ZONE settings
    make_aware,
    now,
)

from core.base import ValidatedSaveMixin
from core.constants import GameLine, HeadingChoices, ObjectTypeChoices, XPApprovalStatus
from core.utils import dice
from core.validators import validate_gameline, validate_non_empty_name
from core.xp_utils import award_xp_atomically, calculate_story_xp
from game.rolls import roll_strip as build_roll_strip


class ObjectType(ValidatedSaveMixin, models.Model):
    name = models.CharField(max_length=100, default="", validators=[validate_non_empty_name])
    type = models.CharField(
        default="",
        max_length=100,
        choices=ObjectTypeChoices.CHOICES,
    )
    gameline = models.CharField(
        default="",
        max_length=100,
        choices=settings.GAMELINE_CHOICES,
    )

    class Meta:
        verbose_name = "Object Type"
        verbose_name_plural = "Object Types"
        ordering = ["type", "gameline", "name"]

    def __str__(self):
        return self.get_gameline_display() + "/" + self.get_type_display() + "/" + self.name

    def clean(self):
        """Validate object type data before saving."""
        super().clean()
        errors = {}

        # Validate type is in valid choices (ObjectType-specific)
        valid_types = ["char", "loc", "obj"]
        if self.type not in valid_types:
            errors["type"] = f"Invalid type '{self.type}'. Must be one of: {', '.join(valid_types)}"

        try:
            validate_gameline(self.gameline)
        except ValidationError as e:
            errors["gameline"] = e.messages[0]

        if errors:
            raise ValidationError(errors)


class SettingElement(ValidatedSaveMixin, models.Model):
    name = models.CharField(max_length=100, default="", validators=[validate_non_empty_name])
    description = models.TextField(default="")
    gameline = models.CharField(
        max_length=10,
        choices=settings.GAMELINE_CHOICES,
        default=GameLine.WOD,
        db_index=True,
        help_text="Game line this setting element belongs to",
    )

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("game:setting_element:detail", kwargs={"pk": self.pk})


class Gameline(ValidatedSaveMixin, models.Model):
    name = models.CharField(max_length=100, default="", validators=[validate_non_empty_name])

    def __str__(self):
        return self.name


class ChronicleQuerySet(models.QuerySet):
    def staffed_by(self, user):
        """Chronicles where ``user`` has a full storyteller read role."""
        if not user.is_authenticated:
            return self.none()
        if user.is_staff or user.is_superuser:
            return self.all()
        return self.filter(
            models.Q(head_st=user)
            | models.Q(game_storytellers=user)
            | models.Q(st_relationships__user=user)
        ).distinct()


class Chronicle(ValidatedSaveMixin, models.Model):
    name = models.CharField(max_length=100, default="", validators=[validate_non_empty_name])
    gameline_storytellers = models.ManyToManyField(
        User,
        blank=True,
        through="STRelationship",
        help_text="Storytellers with authority scoped to their assigned game lines",
    )

    # Head storyteller (primary ST with full control)
    head_st = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="chronicles_as_head_st",
        help_text="Primary storyteller with full chronicle control",
    )

    # Game storytellers (subordinate STs with view-only access)
    game_storytellers = models.ManyToManyField(
        User,
        related_name="chronicles_as_game_st",
        blank=True,
        help_text="Game STs can view all chronicle data but cannot edit most objects",
    )

    theme = models.CharField(max_length=200, default="", blank=True)
    mood = models.CharField(max_length=200, default="", blank=True)
    common_knowledge_elements = models.ManyToManyField(SettingElement, blank=True)
    year = models.IntegerField(default=2022)

    headings = models.CharField(
        default="",
        max_length=100,
        choices=HeadingChoices.CHOICES,
        blank=True,
    )

    allowed_objects = models.ManyToManyField(ObjectType, blank=True)

    objects = ChronicleQuerySet.as_manager()

    class Meta:
        verbose_name = "Chronicle"
        verbose_name_plural = "Chronicles"

    def __str__(self):
        return self.name

    def get_scenes(self):
        return Scene.objects.filter(chronicle=self)

    def get_active_scenes(self):
        return Scene.objects.filter(chronicle=self, finished=False)

    def get_absolute_url(self):
        return reverse("game:chronicle", kwargs={"pk": self.pk})

    def get_deceased_character_url(self):
        return reverse("game:deceased", kwargs={"pk": self.pk})

    def get_retired_character_url(self):
        return reverse("game:retired", kwargs={"pk": self.pk})

    def get_npc_url(self):
        return reverse("game:npc", kwargs={"pk": self.pk})

    def storyteller_list(self):
        return ", ".join([x.username for x in self.gameline_storytellers.all()])

    def add_setting_element(self, name, description):
        se = SettingElement.objects.get_or_create(name=name, description=description)[0]
        self.common_knowledge_elements.add(se)

    def total_scenes(self):
        return Scene.objects.filter(chronicle=self).count()

    def add_scene(self, name, location, date_of_scene=None, gameline=None):
        if isinstance(location, str):
            location_model = Scene._meta.get_field("location").related_model
            location = location_model.objects.get(name=location)
        if Scene.objects.filter(name=name, chronicle=self, location=location).exists():
            return Scene.objects.filter(name=name, chronicle=self, location=location).first()
        scene_kwargs = {
            "name": name,
            "chronicle": self,
            "location": location,
            "date_of_scene": date_of_scene,
        }
        if gameline:
            scene_kwargs["gameline"] = gameline
        return Scene.objects.create(**scene_kwargs)

    @cached_property
    def players(self):
        """Returns queryset of Users with characters in this chronicle.

        This property is cached after first access to avoid repeated database queries.
        The cache persists for the lifetime of the Chronicle instance.
        """
        return User.objects.filter(charactermodel__chronicle=self).distinct()

    def is_head_st(self, user):
        """Check if user is head ST of this chronicle."""
        return self.head_st == user

    def is_game_st(self, user):
        """Check if user is a game ST in this chronicle."""
        return self.game_storytellers.filter(id=user.id).exists()

    def clean(self):
        """Validate chronicle data before saving."""
        super().clean()
        errors = {}

        # Validate year is reasonable
        if self.year and (self.year < 1000 or self.year > 9999):
            errors["year"] = "Year must be between 1000 and 9999"

        if errors:
            raise ValidationError(errors)


class STRelationshipManager(models.Manager):
    """Custom manager for STRelationship with optimized queries."""

    def for_user_optimized(self, user):
        """Get ST relationships for a user with related data pre-fetched"""
        return self.filter(user=user).select_related("chronicle", "gameline")


class STRelationship(ValidatedSaveMixin, models.Model):
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="st_relationships",
        db_index=True,
    )
    chronicle = models.ForeignKey(
        Chronicle,
        on_delete=models.SET_NULL,
        null=True,
        related_name="st_relationships",
        db_index=True,
    )
    gameline = models.ForeignKey(
        Gameline,
        on_delete=models.SET_NULL,
        null=True,
        related_name="st_relationships",
        db_index=True,
    )

    objects = STRelationshipManager()

    class Meta:
        ordering = ["gameline__id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "chronicle", "gameline"],
                name="unique_st_per_chronicle_gameline",
                violation_error_message="User is already a storyteller for this gameline in this chronicle",
            ),
        ]

    def __str__(self):
        user_name = self.user.username if self.user else "No User"
        chronicle_name = self.chronicle.name if self.chronicle else "No Chronicle"
        gameline_name = self.gameline.name if self.gameline else "No Gameline"
        return f"{user_name} - {chronicle_name} ({gameline_name})"

    def clean(self):
        """Validate ST relationship data before saving."""
        super().clean()
        errors = {}

        # Validate required foreign keys
        if not self.user_id:
            errors["user"] = "User is required"
        if not self.chronicle_id:
            errors["chronicle"] = "Chronicle is required"
        if not self.gameline_id:
            errors["gameline"] = "Gameline is required"

        if errors:
            raise ValidationError(errors)


class Story(ValidatedSaveMixin, models.Model):
    name = models.CharField(max_length=100, default="", validators=[validate_non_empty_name])
    xp_given = models.BooleanField(default=False)
    # Stories created before they belonged to a chronicle have none; the chronicle
    # page lists only its own stories and shows the unassigned ones to its managers.
    chronicle = models.ForeignKey(
        "game.Chronicle",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stories",
    )

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("game:story:detail", kwargs={"pk": self.pk})

    @transaction.atomic
    def award_xp(self, character_awards):
        """Award XP to characters based on XP categories.

        This operation is atomic - either all characters receive XP or none do.

        Args:
            character_awards: Dict mapping Character objects to dicts with keys:
                             'success', 'danger', 'growth', 'drama', 'duration'
                             Each boolean key awards 1 XP, duration is an integer.

        Raises:
            ValidationError: If XP has already been awarded for this story
        """
        # Convert category dicts to XP amounts
        character_xp_map = {
            char: calculate_story_xp(xp_categories)
            for char, xp_categories in character_awards.items()
        }

        return award_xp_atomically(Story, self.pk, character_xp_map)


class Week(ValidatedSaveMixin, models.Model):
    end_date = models.DateField()
    characters = models.ManyToManyField("characters.CharacterModel", blank=True)

    class Meta:
        ordering = ["-end_date"]

    @property
    def start_date(self):
        return self.end_date - timedelta(days=7)

    def __str__(self):
        return f"{self.start_date } - { self.end_date }"

    def get_absolute_url(self):
        return reverse("game:week:detail", kwargs={"pk": self.pk})

    def finished_scenes(self):
        # Subquery to get the most recent datetime_created for each Scene
        recent_post_subquery = (
            Post.objects.filter(scene=OuterRef("pk"))
            .values("scene")
            .annotate(latest_dt=Max("datetime_created"))
            .values("latest_dt")
        )

        # Annotate each Scene with latest_post_date (datetime)
        # and then filter by conditions:
        # 1) Scene is finished
        # 2) The date portion of latest_post_date is between start_date and end_date
        return Scene.objects.annotate(latest_post_date=Subquery(recent_post_subquery)).filter(
            finished=True,
            latest_post_date__date__gte=self.start_date,
            latest_post_date__date__lte=self.end_date,
        )

    def weekly_characters(self):
        """Get all characters who participated in scenes this week.

        Optimized to avoid N+1 query issues by prefetching owner and chronicle.
        """
        scene_ids = self.finished_scenes().values_list("id", flat=True)
        return (
            apps.get_model("characters", "Human")
            .objects.filter(scenes__id__in=scene_ids, npc=False)
            .select_related("owner", "chronicle")
            .distinct()
            .order_by("name")
        )

    def clean(self):
        """Validate week data before saving."""
        super().clean()
        errors = {}

        # Validate end_date is provided
        if not self.end_date:
            errors["end_date"] = "End date is required"

        if errors:
            raise ValidationError(errors)


class SceneQuerySet(models.QuerySet):
    """Custom queryset for Scene with chainable query patterns."""

    def active(self):
        """Scenes that are not finished"""
        return self.filter(finished=False)

    def finished(self):
        """Scenes that are finished"""
        return self.filter(finished=True)

    def awaiting_xp(self):
        """Finished scenes that haven't had XP awarded yet"""
        return self.filter(finished=True, xp_given=False)

    def waiting_for_st(self):
        """Scenes waiting for storyteller response"""
        return self.filter(waiting_for_st=True)

    def with_location(self):
        """Scenes with location pre-fetched"""
        return self.select_related("location")

    def for_chronicle(self, chronicle):
        """Scenes in a specific chronicle"""
        return self.filter(chronicle=chronicle)

    def active_for_chronicle(self, chronicle):
        """Active scenes in a specific chronicle"""
        return self.filter(chronicle=chronicle, finished=False)

    def for_user_chronicles(self, user):
        """Scenes in chronicles the user staffs or heads."""
        scope = models.Q(chronicle__in=Chronicle.objects.staffed_by(user))
        if user.is_authenticated and (user.is_staff or user.is_superuser):
            scope |= models.Q(chronicle__isnull=True)
        return self.filter(scope)


# Create SceneManager from the QuerySet to expose all QuerySet methods on the manager
SceneManager = models.Manager.from_queryset(SceneQuerySet)


class Scene(models.Model):
    class Visibility(models.TextChoices):
        CHRONICLE = "CHRONICLE", "Chronicle"
        PARTICIPANTS = "PARTICIPANTS", "Participants and storytellers"
        PUBLIC = "PUBLIC", "Public"

    name = models.CharField(max_length=100, default="")
    visibility = models.CharField(
        max_length=12,
        choices=Visibility.choices,
        default=Visibility.CHRONICLE,
        db_index=True,
    )
    chronicle = models.ForeignKey("game.Chronicle", on_delete=models.SET_NULL, null=True)
    date_played = models.DateField(auto_now_add=True)
    characters = models.ManyToManyField(
        "characters.CharacterModel", related_name="scenes", blank=True
    )
    location = models.ForeignKey("locations.LocationModel", on_delete=models.SET_NULL, null=True)
    user_read_status = models.ManyToManyField(User, blank=True, through="UserSceneReadStatus")
    finished = models.BooleanField(default=False, db_index=True)
    xp_given = models.BooleanField(default=False)
    waiting_for_st = models.BooleanField(default=False)
    st_message = models.CharField(max_length=300, default="")
    date_of_scene = models.DateField(default=now, null=True, blank=True)
    gameline = models.CharField(
        max_length=10,
        choices=settings.GAMELINE_CHOICES,
        default=GameLine.WOD,
        db_index=True,
        help_text="Game line this scene is primarily focused on",
    )

    objects = SceneManager()

    class Meta:
        verbose_name = "Scene"
        verbose_name_plural = "Scenes"
        ordering = ["-date_of_scene", "-date_played"]

    def __str__(self):
        if self.name not in ["", "''"]:
            return self.name
        # Unnamed scenes: the setting and the in-game date (or the day it was played).
        when = self.date_of_scene or self.date_played
        return f"{self.location or 'Scene'} {when or ''}".strip()

    def get_absolute_url(self):
        return reverse("game:scene", kwargs={"pk": self.pk})

    def close(self):
        self.finished = True
        latest_post_time = Post.objects.filter(scene=self).aggregate(
            latest=Max("datetime_created")
        )["latest"]
        from_date = latest_post_time.date() if latest_post_time is not None else date.today()

        sunday_date = get_next_sunday(from_date)

        week, created = Week.objects.get_or_create(end_date=sunday_date)
        week.characters.add(*self.characters.all())

        self.save()

    def total_characters(self):
        return self.characters.count()

    def add_character(self, character):
        if isinstance(character, str):
            character = self.characters.model.objects.get(name=character)
        self.characters.add(character)
        return character

    def total_posts(self):
        return Post.objects.filter(scene=self).count()

    @transaction.atomic
    def add_post(self, character, display, message, *, storyteller=False):
        """Return the new post, or None for a note addressed to the storyteller.

        The caller supplies ``storyteller`` when the poster can answer requests in
        this scope. A malformed command raises MalformedDiceCommand and rolls back the post.
        """
        if character is not None:
            if character not in self.characters.all():
                self.add_character(character)
            if display == "":
                display = character.name
        if message.lower().startswith("@storyteller"):
            self.waiting_for_st = True
            self.st_message = message[len("@storyteller ") :]
            self.save()
            return None
        message, roll = process_message(character, message)
        if character is not None and self.waiting_for_st and storyteller:
            self.waiting_for_st = False
            self.save()
        post = Post.objects.create(
            character=character, message=message, display_name=display, scene=self, roll=roll
        )
        UserSceneReadStatus.objects.record_post(self, post, character.owner if character else None)
        return post

    def most_recent_post(self):
        return Post.objects.filter(scene=self).order_by("-pk").first()

    def award_xp(self, character_awards):
        """Award XP to characters based on dict of {character: bool}.

        This operation is atomic - either all characters receive XP or none do.

        Args:
            character_awards: Dict mapping Character objects to bool indicating
                             whether they should receive XP.

        Raises:
            ValidationError: If XP has already been awarded for this scene
        """
        # Convert bool dict to XP amounts (1 XP per character if True)
        character_xp_map = {
            char: 1 if should_award else 0 for char, should_award in character_awards.items()
        }

        return award_xp_atomically(Scene, self.pk, character_xp_map)


# mark_read's default: read through the scene's latest post, looked up at update time.
LATEST_POST = object()


class UserSceneReadStatusManager(models.Manager):
    def record_post(self, scene, post, author):
        """A new post: unread for the scene's other players, read up to it for its author.

        Every user with a character in the scene gets a row; ``author`` (the
        post's character's owner, or ``None``) has read the scene through ``post``.
        """
        user_ids = set(
            User.objects.filter(charactermodel__scenes=scene).values_list("pk", flat=True)
        )
        if not user_ids:
            return
        author_id = author.pk if author is not None and author.pk in user_ids else None
        existing = set(
            self.filter(scene=scene, user_id__in=user_ids).values_list("user_id", flat=True)
        )
        self.bulk_create(
            [
                self.model(
                    user_id=user_id,
                    scene=scene,
                    read=user_id == author_id,
                    last_read_post=post if user_id == author_id else None,
                )
                for user_id in user_ids - existing
            ],
            # A concurrent post may have created the row since ``existing`` was read.
            ignore_conflicts=True,
        )
        # Every participant's row, not just those in ``existing``: a row a concurrent
        # post created in between holds that post's state and needs this one's.
        others = self.filter(scene=scene, user_id__in=user_ids)
        if author_id is not None:
            others = others.exclude(user_id=author_id)
            self.mark_read(scene, author_id, post)
        others.update(read=False)

    def mark_read(self, scene, user_id, post=LATEST_POST, shown_from=None):
        """``user_id`` has read ``scene`` through ``post`` (by default its latest post).

        ``post=None`` means an empty window was shown: the scene becomes read only
        if it still has no posts, so a first post that lands meanwhile stays unread.

        Updates existing rows only, in one query; the marker never moves back
        to an older post. ``read`` becomes true only if no post is newer than the
        new marker, checked in the same UPDATE: a post that lands after the page
        was rendered (and was never shown) keeps the scene unread. With
        ``shown_from`` (the first of the posts just shown, e.g. delivered live), a
        row moves only if no unread post precedes it: a backlog the reader has not
        loaded yet keeps its marker. Returns the number of rows changed.
        """
        rows = self.filter(scene=scene, user_id=user_id)
        if post is LATEST_POST:
            post = Post.objects.filter(scene=scene).order_by("-pk").only("pk").first()
        if post is None:
            return rows.update(read=~Exists(Post.objects.filter(scene=scene)))
        # Already read through ``post`` (e.g. its author, or a re-sent live post): no write.
        rows = rows.exclude(read=True, last_read_post__gte=post.pk)
        if shown_from is not None:
            unseen = Post.objects.filter(
                scene=scene,
                pk__lt=shown_from.pk,
                pk__gt=Coalesce(OuterRef("last_read_post"), Value(0)),
            )
            rows = rows.exclude(Exists(unseen))
        marker = Greatest(Coalesce("last_read_post", Value(post.pk)), Value(post.pk))
        newer = Post.objects.filter(
            scene=scene,
            pk__gt=Greatest(Coalesce(OuterRef("last_read_post"), Value(post.pk)), Value(post.pk)),
        )
        return rows.update(read=~Exists(newer), last_read_post=marker)


class UserSceneReadStatus(models.Model):
    # One row per user and scene (tg_schema 0008 merged older duplicates); a row
    # goes with its user or scene. The columns stay nullable for legacy databases.
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        related_name="scene_read_statuses",
        db_index=True,
    )
    scene = models.ForeignKey(
        Scene,
        on_delete=models.CASCADE,
        null=True,
        related_name="user_read_statuses",
        db_index=True,
    )
    read = models.BooleanField(default=True)
    # The newest post this user has seen in the scene: the unread divider sits
    # above the first post after it. Null for rows from before it was tracked.
    last_read_post = models.ForeignKey(
        "game.Post",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    objects = UserSceneReadStatusManager()

    class Meta:
        indexes = [
            models.Index(fields=["user", "scene"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["user", "scene"], name="unique_user_scene_read_status"),
        ]

    def __str__(self):
        return f"{self.user}-{self.scene}: {self.read}"


class PostManager(models.Manager):
    """Custom manager for Post with optimized queries."""

    def for_scene_optimized(self, scene):
        """Posts for a scene with their character and its owner joined.

        Unordered beyond ``Meta.ordering``: the ``game.selectors`` windows order
        by id and add ``author_is_st``.
        """
        return self.filter(scene=scene).select_related("character", "character__owner")


class Post(models.Model):
    character = models.ForeignKey(
        "characters.CharacterModel", on_delete=models.SET_NULL, null=True, db_index=True
    )
    display_name = models.CharField(max_length=100)
    scene = models.ForeignKey("game.Scene", on_delete=models.SET_NULL, null=True, db_index=True)
    message = models.TextField(default="")
    datetime_created = models.DateTimeField(default=now, db_index=True, editable=False)
    # The dice command's outcome (``roll_record``) for the roll strip; the roll is
    # also written out in ``message``. Null for other posts and older rolls.
    roll = models.JSONField(null=True, blank=True, default=None)

    objects = PostManager()

    class Meta:
        verbose_name = "Post"
        verbose_name_plural = "Posts"
        indexes = [
            # Ordering posts by creation time
            models.Index(fields=["-datetime_created"]),
            # Scene-based queries (most common - get posts for a scene chronologically)
            models.Index(fields=["scene", "-datetime_created"]),
            # Character-based queries (get all posts by a character chronologically)
            models.Index(fields=["character", "-datetime_created"]),
        ]
        ordering = ["pk"]

    def __str__(self):
        if self.display_name:
            return self.display_name + ": " + self.message
        return self.character.name + ": " + self.message

    @cached_property
    def roll_strip(self):
        """The roll strip for this post, or ``None`` to show its message as text."""
        return build_roll_strip(self.roll)


class JournalEntry(models.Model):
    journal = models.ForeignKey(
        "Journal",
        on_delete=models.SET_NULL,
        null=True,
        related_name="entries",
        db_index=True,
    )
    message = models.TextField(default="")
    st_message = models.TextField(default="")
    date = models.DateTimeField(db_index=True)
    datetime_created = models.DateTimeField(default=now, db_index=True)

    class Meta:
        ordering = ["-date", "datetime_created"]
        indexes = [
            models.Index(fields=["journal", "-date"]),
        ]

    def __str__(self):
        journal_name = str(self.journal) if self.journal else "No Journal"
        date_str = self.date.strftime("%Y-%m-%d") if self.date else "No Date"
        return f"{journal_name} - {date_str}"


class Journal(models.Model):
    character = models.OneToOneField("characters.CharacterModel", on_delete=models.CASCADE)

    @property
    def owner(self):
        """Return the character's owner for permission checks."""
        return self.character.owner if self.character else None

    @property
    def chronicle(self):
        """Return the character's chronicle for permission checks."""
        return self.character.chronicle if self.character else None

    @transaction.atomic
    def add_post(self, date, message):
        """Create a journal entry or raise MalformedDiceCommand."""
        message = message_processing(self.character.get_real_instance(), message)
        # Convert date to timezone-aware datetime if needed
        if isinstance(date, datetime):
            aware_date = date if date.tzinfo is not None else make_aware(date)
        else:
            aware_date = make_aware(datetime.combine(date, datetime.min.time()))
        je = JournalEntry.objects.create(journal=self, message=message, date=aware_date)
        return je

    def get_absolute_url(self):
        return reverse("game:journal", kwargs={"pk": self.pk})

    def __str__(self):
        return f"{self.character.name}'s Journal"

    def all_entries(self):
        return JournalEntry.objects.filter(journal=self)


def message_processing(character, message):
    """The message as stored: point spends applied and any dice command rolled."""
    return process_message(character, message)[0]


# Version of the roll data stored on ``Post.roll``; ``game.rolls`` reads it.
ROLL_DATA_VERSION = 1
ROLL_COMMAND = re.compile(r"(?<!\S)/(?P<command>extended|rolls|stat|roll)(?=\s|$)")
POINT_TAG = re.compile(r"#WP(-?\d+)|#WP|#Q(-?\d+)|#P(-?\d+)|#(-?\d+)(B|L|A)")
ROLLABLE_STAT_POOLS = (
    "arete",
    "banality",
    "conscience",
    "conviction",
    "courage",
    "faith",
    "glamour",
    "gnosis",
    "humanity",
    "instinct",
    "ka_rating",
    "pathos",
    "rage",
    "sekhem",
    "self_control",
    "willpower",
)


def roll_record(kind, text, spent, *, pool, difficulty, specialty, results, **extra):
    """A dice command's outcome as data for ``Post.roll`` (the scene's roll strip).

    ``results`` are ``roll_result`` dicts in the order rolled. ``successes`` is
    their total (a botched roll counts as none) and ``botch`` is set when a roll
    botched; ``extra`` carries the kind's own facts (``pool_label``,
    ``willpower``, ``target``, ``max_rolls``, ``complete``).
    """
    record = {
        "version": ROLL_DATA_VERSION,
        "kind": kind,
        "text": text,
        "spent": spent,
        "pool": pool,
        "pool_label": "",
        "difficulty": difficulty,
        "specialty": specialty,
        "willpower": False,
        "rolls": results,
        "roll_count": len(results),
        "successes": sum(max(result["successes"], 0) for result in results),
        "botch": any(result["botch"] for result in results),
    }
    record.update(extra)
    return record


def _roll_line(text, spent, description, outcome):
    """The roll written into the message text, as posts have always stored it."""
    line = ""
    if text:
        line += text + ": "
    if spent:
        line += spent + ": "
    return line + description + ": " + outcome


class MalformedDiceCommand(ValueError):
    """The message contains a point tag or roll the parser cannot interpret."""

    user_message = "Command does not match the expected format."


class DiceCommandUsageError(MalformedDiceCommand):
    """A parser rejection with a specific message for the player."""

    @property
    def user_message(self):
        return str(self)


def process_message(character, message):
    """Apply a message's point spends and roll its dice command.

    Returns ``(message, roll)``: the text to store, with the roll written out in
    it as before, and the roll as data (``roll_record``) for the roll strip, or
    ``None`` when the message has no dice command. A malformed command raises
    ``MalformedDiceCommand`` and leaves the character's original state intact.
    """
    # Point tags change scalar fields while resolving the roll. Use a separate
    # model instance so even a failed parse on an unsaved character is harmless.
    roller = copy(character) if "#" in message else character
    with transaction.atomic():
        try:
            expenditures, wp_spend, needs_save = _apply_point_tags(roller, message)
        except ValueError as exc:
            raise MalformedDiceCommand(str(exc)) from exc
        if needs_save:
            # Save hooks may update derived traits that the roll reads.
            roller.save()
        try:
            result = _roll_message(roller, message, expenditures, wp_spend)
        except MalformedDiceCommand:
            raise
        except ValueError as exc:
            raise MalformedDiceCommand(str(exc)) from exc
    if needs_save:
        # Keep the caller's instance in sync with the successfully saved copy.
        vars(character).update(vars(roller))
    return result


def _apply_point_tags(character, message):
    wp_spend = False
    expenditures = []
    needs_save = False

    for match in POINT_TAG.finditer(message):
        full_match = match.group(0)
        if match.group(1):
            wp_amount = int(match.group(1))
            character.temporary_willpower = max(0, character.temporary_willpower - wp_amount)
            expenditures.append(f"{wp_amount}WP")
            needs_save = True
        elif full_match == "#WP":
            character.temporary_willpower = max(0, character.temporary_willpower - 1)
            wp_spend = True
            expenditures.append("WP")
            needs_save = True
        elif match.group(2):
            if hasattr(character, "quintessence"):
                character.quintessence -= int(match.group(2))
                expenditures.append(f"{int(match.group(2))}Q")
                needs_save = True
        elif match.group(3):
            if hasattr(character, "paradox"):
                character.paradox += int(match.group(3))
                expenditures.append(f"{int(match.group(3))}P")
                needs_save = True
        elif match.group(4):
            damage_type = match.group(5)
            damage_amount = int(match.group(4))
            expenditures.append(f"{damage_amount}{damage_type}")
            if damage_type == "B":
                for _ in range(damage_amount):
                    character.add_bashing()
            if damage_type == "L":
                for _ in range(damage_amount):
                    character.add_lethal()
            if damage_type == "A":
                for _ in range(damage_amount):
                    character.add_aggravated()
            needs_save = True

    expenditures = ", ".join(["#" + x for x in expenditures])
    return expenditures, wp_spend, needs_save


def _rollable_traits(character):
    traits = {name: getattr(character, name, None) for name in ROLLABLE_STAT_POOLS}
    for source in ("get_attributes", "get_abilities"):
        get_traits = getattr(character, source, None)
        if get_traits is not None:
            traits.update(get_traits())
    return traits


def _roll_message(character, message, expenditures, wp_spend):
    command = ROLL_COMMAND.search(message)
    if command is None:
        return message, None
    if ROLL_COMMAND.search(message, command.end()):
        raise DiceCommandUsageError("Use one dice command per message.")
    text = message[: command.start()].strip()
    roll = POINT_TAG.sub(" ", message[command.end() :]).strip()
    kind = command.group("command")

    if kind == "extended":
        if match := re.fullmatch(
            r"(?P<num_dice>\d+)\s+target\s+(?P<target>\d+)(?:\s+difficulty\s+(?P<difficulty>\d+))?(?:\s+(?P<specialty>true|false))?",
            roll,
            re.IGNORECASE,
        ):
            num_dice = int(match.group("num_dice"))
            target_successes = int(match.group("target"))
            difficulty = int(match.group("difficulty")) if match.group("difficulty") else 6
            specialty_str = match.group("specialty")
            specialty = specialty_str.lower() == "true" if specialty_str else False
            results = extended_roll_results(
                num_dice, target_successes, difficulty=difficulty, specialty=specialty
            )
            roll_description = f"extended roll of {num_dice} dice at difficulty {difficulty} targeting {target_successes} successes"
            if specialty:
                roll_description += " with relevant specialty"
            outcome = format_extended_roll(results, target_successes, EXTENDED_MAX_ROLLS)
            record = roll_record(
                "extended",
                text,
                expenditures,
                pool=num_dice,
                difficulty=difficulty,
                specialty=specialty,
                results=results,
                target=target_successes,
                max_rolls=EXTENDED_MAX_ROLLS,
            )
            record["complete"] = not record["botch"] and record["successes"] >= target_successes
            return _roll_line(text, expenditures, roll_description, outcome), record
        raise ValueError("Command does not match the expected format.")
    elif kind == "rolls":
        if match := re.fullmatch(
            r"(?P<num_rolls>\d+)\s+rolls\s+@\s+(?P<num_dice>\d+)(?:\s+difficulty\s+(?P<difficulty>\d+))?(?:\s+(?P<specialty>true|false))?",
            roll,
            re.IGNORECASE,
        ):
            num_rolls = int(match.group("num_rolls"))
            num_dice = int(match.group("num_dice"))
            difficulty = int(match.group("difficulty")) if match.group("difficulty") else 6
            specialty_str = match.group("specialty")
            specialty = specialty_str.lower() == "true" if specialty_str else False
            results = rolls_results(num_rolls, num_dice, difficulty=difficulty, specialty=specialty)
            roll_description = f"{num_rolls} rolls of {num_dice} dice at difficulty {difficulty}"
            if specialty:
                roll_description += " with relevant specialty"
            record = roll_record(
                "rolls",
                text,
                expenditures,
                pool=num_dice,
                difficulty=difficulty,
                specialty=specialty,
                results=results,
                requested_rolls=num_rolls,
            )
            return _roll_line(text, expenditures, roll_description, format_rolls(results)), record
        raise ValueError("Command does not match the expected format.")
    elif kind == "stat":
        if match := re.fullmatch(
            r"(?P<stats>[-a-zA-Z0-9_\s+]+?)(?:\s+difficulty\s+(?P<difficulty>\d+)(?:\s+(?P<specialty>true|false))?)?",
            roll,
            re.IGNORECASE,
        ):
            stats_string = match.group("stats").strip()
            difficulty = int(match.group("difficulty")) if match.group("difficulty") else 6
            specialty_str = match.group("specialty")
            specialty = specialty_str.lower() == "true" if specialty_str else False

            # Parse the stats (e.g., "Dexterity + Firearms" or "Strength + Brawl + 2")
            stat_parts = [s.strip() for s in stats_string.split("+")]
            stat_words = re.split(r"[\s+]+", stats_string.lower())
            if not all(stat_parts) or {"difficulty", "true", "false"}.intersection(stat_words):
                raise ValueError(MalformedDiceCommand.user_message)
            num_dice = 0
            stat_display_parts = []
            traits = _rollable_traits(character)

            for stat in stat_parts:
                # Check if it's a number (flat modifier)
                if stat.isdigit():
                    num_dice += int(stat)
                    stat_display_parts.append(stat)
                else:
                    trait = re.sub(r"[\s_-]+", "_", stat.lower())
                    stat_value = traits.get(trait)
                    if not isinstance(stat_value, int) or isinstance(stat_value, bool):
                        raise DiceCommandUsageError(f"Stat '{stat}' not found on character")
                    num_dice += stat_value
                    stat_display_parts.append(f"{stat.replace('_', ' ').title()} ({stat_value})")

            if num_dice <= 0:
                raise ValueError("Dice pool must be at least 1")

            result = roll_result(
                num_dice, difficulty=difficulty, specialty=specialty, willpower=wp_spend
            )
            pool_description = " + ".join(stat_display_parts)
            roll_description = (
                f"roll of {pool_description} = {num_dice} dice at difficulty {difficulty}"
            )
            if specialty:
                roll_description += " with relevant specialty"
            record = roll_record(
                "stat",
                text,
                expenditures,
                pool=num_dice,
                difficulty=difficulty,
                specialty=specialty,
                results=[result],
                pool_label=pool_description,
                willpower=wp_spend,
            )
            line = _roll_line(text, expenditures, roll_description, format_roll(result))
            return line, record
        raise ValueError("Command does not match the expected format.")
    else:
        if match := re.fullmatch(
            r"(?P<num_dice>\d+)(?:\s+difficulty\s+(?P<difficulty>\d+))?(?:\s+(?P<specialty>true|false))?",
            roll,
            re.IGNORECASE,
        ):
            num_dice = int(match.group("num_dice"))
            difficulty = int(match.group("difficulty")) if match.group("difficulty") else 6
            specialty_str = match.group("specialty")
            specialty = specialty_str.lower() == "true" if specialty_str else False
            result = roll_result(
                num_dice, difficulty=difficulty, specialty=specialty, willpower=wp_spend
            )
            roll_description = f"roll of {num_dice} dice at difficulty {difficulty}"
            if specialty:
                roll_description += " with relevant specialty"
            record = roll_record(
                "roll",
                text,
                expenditures,
                pool=num_dice,
                difficulty=difficulty,
                specialty=specialty,
                results=[result],
                willpower=wp_spend,
            )
            line = _roll_line(text, expenditures, roll_description, format_roll(result))
            return line, record
        raise ValueError("Command does not match the expected format.")


def roll_result(number_of_dice, difficulty=6, specialty=False, willpower=False):
    """Roll once: ``{"dice", "difficulty", "successes", "botch"}``.

    A botch is a roll with no successes and at least one 1 (``dice`` reports it
    as negative successes). Willpower adds one success and so cancels a botch.
    """
    roll, success_count = dice(number_of_dice, difficulty=difficulty, specialty=specialty)
    if willpower:
        success_count = max(success_count + 1, 0)
    return {
        "dice": roll,
        "difficulty": difficulty,
        "successes": success_count,
        "botch": success_count < 0,
    }


def format_roll(result):
    return ", ".join(map(str, result["dice"])) + f": <b>{result['successes']}</b>"


def roll_once(number_of_dice, difficulty=6, specialty=False, willpower=False):
    return format_roll(roll_result(number_of_dice, difficulty, specialty, willpower))


def rolls_results(num_rolls, num_dice, difficulty, specialty):
    """``num_rolls`` rolls; a failure raises the next roll's difficulty, a botch ends them."""
    results = []
    for _ in range(num_rolls):
        result = roll_result(num_dice, difficulty=difficulty, specialty=specialty)
        results.append(result)
        if result["successes"] == 0:
            difficulty += 1
        if result["botch"]:
            break
    return results


def format_rolls(results):
    join_list = []
    for result in results:
        line = format_roll(result)
        if result["successes"] == 0:
            line += f": difficulty increased to {result['difficulty'] + 1}"
        join_list.append(line)
    return "Rolls:<br>" + "<br>".join(join_list)


def rolls(num_rolls, num_dice, difficulty, specialty):
    return format_rolls(rolls_results(num_rolls, num_dice, difficulty, specialty))


EXTENDED_MAX_ROLLS = 100


def extended_roll_results(
    num_dice, target_successes, difficulty=6, specialty=False, max_rolls=EXTENDED_MAX_ROLLS
):
    """Roll until the successes reach ``target_successes``, a roll botches or ``max_rolls``."""
    results = []
    cumulative_successes = 0
    for _ in range(max_rolls):
        result = roll_result(num_dice, difficulty=difficulty, specialty=specialty)
        results.append(result)
        cumulative_successes += result["successes"]
        # A botch (negative successes) is a catastrophic failure.
        if result["botch"] or cumulative_successes >= target_successes:
            break
    return results


def format_extended_roll(results, target_successes, max_rolls):
    join_list = []
    running_total = 0
    for i, result in enumerate(results, 1):
        running_total += result["successes"]
        dice_str = ", ".join(map(str, result["dice"]))
        join_list.append(
            f"Roll {i}: {dice_str}: <b>{result['successes']}</b> (Total: {running_total})"
        )

    output = "Extended Roll:<br>" + "<br>".join(join_list)

    # Add final status
    if results and results[-1]["botch"]:
        output += "<br><b>BOTCH! Extended action failed catastrophically.</b>"
    elif running_total >= target_successes:
        output += (
            f"<br><b>SUCCESS! Target of {target_successes} reached in {len(results)} rolls.</b>"
        )
    else:
        output += f"<br><b>INCOMPLETE: Only {running_total}/{target_successes} successes after {max_rolls} rolls.</b>"
    return output


def extended_roll(
    num_dice, target_successes, difficulty=6, specialty=False, max_rolls=EXTENDED_MAX_ROLLS
):
    """
    Perform an extended roll, accumulating successes until target is reached or botch occurs.

    Args:
        num_dice: Number of dice to roll each time
        target_successes: Total successes needed to complete the action
        difficulty: Target number for each die (default 6)
        specialty: If True, 10s count as 2 successes
        max_rolls: Maximum number of rolls before giving up (default 100)

    Returns:
        HTML string showing each roll and cumulative progress
    """
    results = extended_roll_results(num_dice, target_successes, difficulty, specialty, max_rolls)
    return format_extended_roll(results, target_successes, max_rolls)


class WeeklyXPAlreadyApproved(ValueError):
    """A weekly XP request has already been approved."""


class WeeklyXPRequest(ValidatedSaveMixin, models.Model):
    week = models.ForeignKey(Week, on_delete=models.SET_NULL, null=True)
    character = models.ForeignKey("characters.CharacterModel", on_delete=models.SET_NULL, null=True)
    finishing = models.BooleanField(default=True)
    learning = models.BooleanField(default=False)
    rp = models.BooleanField(default=False)
    focus = models.BooleanField(default=False)
    standingout = models.BooleanField(default=False)
    learning_scene = models.ForeignKey(
        Scene, on_delete=models.SET_NULL, null=True, blank=True, related_name="learning_requests"
    )
    rp_scene = models.ForeignKey(
        Scene, on_delete=models.SET_NULL, null=True, blank=True, related_name="rp_requests"
    )
    focus_scene = models.ForeignKey(
        Scene, on_delete=models.SET_NULL, null=True, blank=True, related_name="focus_requests"
    )
    standingout_scene = models.ForeignKey(
        Scene, on_delete=models.SET_NULL, null=True, blank=True, related_name="standingout_requests"
    )
    approved = models.BooleanField(default=False)

    class Meta:
        indexes = [
            models.Index(fields=["character", "week"]),
            models.Index(fields=["approved"]),
        ]
        # One request per character and week (tg_schema 0010 removed older duplicates).
        constraints = [
            models.UniqueConstraint(
                fields=["week", "character"],
                name="unique_weekly_xp_request",
                violation_error_message="This character already has an XP request for this week.",
            ),
        ]

    def __str__(self):
        return f"{self.character.name} request for {self.week}"

    def clean(self):
        """Validate that scenes are provided when XP is claimed for those categories."""
        super().clean()
        errors = {}
        if self.learning and not self.learning_scene:
            errors["learning_scene"] = "Learning scene required when learning XP is claimed"
        if self.rp and not self.rp_scene:
            errors["rp_scene"] = "RP scene required when RP XP is claimed"
        if self.focus and not self.focus_scene:
            errors["focus_scene"] = "Focus scene required when focus XP is claimed"
        if self.standingout and not self.standingout_scene:
            errors["standingout_scene"] = (
                "Standing out scene required when standing out XP is claimed"
            )
        if errors:
            raise ValidationError(errors)

    def total_xp(self):
        """Calculate total XP for this request."""
        return sum([self.finishing, self.learning, self.rp, self.focus, self.standingout])

    @transaction.atomic
    def approve(self, xp_data=None):
        """
        Approve this XP request and award XP to the character atomically.

        Args:
            xp_data: Optional dict with XP category values to update before approval.
                     Keys can be: finishing, learning, rp, focus, standingout.

        Returns:
            The total XP awarded.

        Raises:
            ValueError: If the request is unsaved.
            WeeklyXPAlreadyApproved: If the request is already approved.
        """
        if self.pk is None:
            raise ValueError("Save the XP request before approval.")
        locked = type(self).objects.select_for_update().get(pk=self.pk)
        if locked.approved:
            raise WeeklyXPAlreadyApproved("This XP request has already been approved.")

        # Update XP categories and scene fields if provided
        if xp_data:
            for field in [
                "finishing",
                "learning",
                "learning_scene",
                "rp",
                "rp_scene",
                "focus",
                "focus_scene",
                "standingout",
                "standingout_scene",
            ]:
                if field in xp_data:
                    setattr(locked, field, xp_data[field])

        locked.approved = True
        xp_increase = locked.total_xp()

        # Award XP to the character, locked and re-read so a concurrent award or
        # spend is not overwritten (the same pattern as core.xp_utils).
        if locked.character_id:
            character_model = apps.get_model("characters", "Character")
            character = character_model.objects.select_for_update().get(pk=locked.character_id)
            character.xp += xp_increase
            character.save(update_fields=["xp"])

        locked.save()
        self.approved = True
        return xp_increase


class StoryXPRequest(models.Model):
    story = models.ForeignKey(Story, on_delete=models.SET_NULL, null=True)
    character = models.ForeignKey("characters.CharacterModel", on_delete=models.SET_NULL, null=True)
    success = models.BooleanField(default=False)
    danger = models.BooleanField(default=False)
    growth = models.BooleanField(default=False)
    drama = models.BooleanField(default=False)
    duration = models.IntegerField(default=0)

    def __str__(self):
        char_name = self.character.name if self.character else "No Character"
        story_name = self.story.name if self.story else "No Story"
        return f"{char_name} - {story_name}"


class XPSpendingRequest(models.Model):
    """
    Model for tracking XP spending requests.

    Replaces the spent_xp JSONField with proper database relations.
    Allows efficient querying and prevents index-based update issues.
    """

    character = models.ForeignKey(
        "characters.CharacterModel",
        on_delete=models.CASCADE,
        related_name="xp_spendings",
    )
    trait_name = models.CharField(max_length=100, help_text="Display name of the trait")
    trait_type = models.CharField(
        max_length=50,
        help_text="Category of trait (attribute, ability, background, etc.)",
    )
    trait_value = models.IntegerField(help_text="New value after spending")
    cost = models.IntegerField(help_text="XP cost")
    approved = models.CharField(
        max_length=20,
        choices=XPApprovalStatus.CHOICES,
        default=XPApprovalStatus.PENDING,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_xp_spendings",
    )

    class Meta:
        verbose_name = "XP Spending Request"
        verbose_name_plural = "XP Spending Requests"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["character", "approved"]),
            models.Index(fields=["character", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.character.name} - {self.trait_name} ({self.approved})"


class FreebieSpendingRecord(models.Model):
    """
    Model for tracking freebie point spending during character creation.

    Replaces the spent_freebies JSONField with proper database relations.
    Includes approval workflow fields for ST review of freebie spending choices.
    """

    character = models.ForeignKey(
        "characters.CharacterModel",
        on_delete=models.CASCADE,
        related_name="freebie_spendings",
    )
    trait_name = models.CharField(max_length=100, help_text="Display name of the trait")
    trait_type = models.CharField(
        max_length=50,
        help_text="Category of trait (attribute, ability, background, etc.)",
    )
    trait_value = models.IntegerField(help_text="Value gained")
    cost = models.IntegerField(help_text="Freebie point cost")
    approved = models.CharField(
        max_length=20,
        choices=XPApprovalStatus.CHOICES,
        default=XPApprovalStatus.PENDING,
        help_text="Approval status for ST review",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_freebie_spendings",
    )

    class Meta:
        verbose_name = "Freebie Spending Record"
        verbose_name_plural = "Freebie Spending Records"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["character", "-created_at"]),
            models.Index(fields=["character", "approved"]),
        ]

    def __str__(self):
        return f"{self.character.name} - {self.trait_name} ({self.cost} freebies)"


def get_next_sunday(from_date):
    """
    Given a date, returns a date object representing the upcoming Sunday
    (including the given date if it's already a Sunday).
    """
    # weekday(): Monday=0, Sunday=6
    offset = (6 - from_date.weekday()) % 7
    return from_date + timedelta(days=offset)
