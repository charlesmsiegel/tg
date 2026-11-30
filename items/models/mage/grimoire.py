import datetime
import math
import random
from copy import copy

from django.db import models, transaction
from django.db.models import Q

from characters.models.core.ability_block import Ability
from characters.models.mage.effect import Effect
from characters.models.mage.faction import MageFaction
from characters.models.mage.focus import Instrument, Practice
from characters.models.mage.resonance import Resonance
from characters.models.mage.rote import Rote
from characters.models.mage.sphere import Sphere
from core.constants import CharacterStatus
from core.models import Language, Noun
from core.utils import weighted_choice
from items.models.core.item import background_cost_for_rating
from items.models.core.material import Material
from items.models.core.medium import Medium
from items.models.mage.wonder import Wonder


class Grimoire(Wonder):
    type = "grimoire"

    # Name a generated grimoire carries until random_name() replaces it: the
    # book must be saved (and so validated) before its spheres exist to name it.
    PLACEHOLDER_NAME = "Untitled Grimoire"
    # A generated book spends two background points per rank.
    MAX_GENERATED_RANK = 5

    abilities = models.ManyToManyField(Ability, blank=True)
    spheres = models.ManyToManyField(Sphere, blank=True)
    date_written = models.IntegerField(default=-5000)
    faction = models.ForeignKey(
        "characters.MageFaction", null=True, blank=True, on_delete=models.SET_NULL
    )
    practices = models.ManyToManyField(Practice, blank=True)
    instruments = models.ManyToManyField(Instrument, blank=True)
    is_primer = models.BooleanField(default=False)
    language = models.ForeignKey(Language, null=True, blank=True, on_delete=models.SET_NULL)
    length = models.IntegerField(default=0)
    cover_material = models.ForeignKey(
        Material,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="is_cover",
    )
    inner_material = models.ForeignKey(
        Material,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="is_inner",
    )
    medium = models.ForeignKey(Medium, null=True, blank=True, on_delete=models.SET_NULL)
    rotes = models.ManyToManyField(Rote, blank=True)

    class Meta:
        verbose_name = "Grimoire"
        verbose_name_plural = "Grimoires"

    def set_abilities(self, abilities):
        abilities = tuple(abilities)
        if any(not isinstance(ability, Ability) for ability in abilities):
            raise TypeError("Grimoire abilities must be Ability instances")
        if abilities:
            self.abilities.add(*abilities)

    def has_abilities(self):
        return self.abilities.exists()

    def set_date_written(self, date_written):
        self.date_written = date_written

    def has_date_written(self):
        return self.date_written != -5000

    def set_faction(self, faction):
        self.faction = faction

    def has_faction(self):
        return self.faction is not None

    def set_focus(self, practices, instruments):
        self.practices.set(practices)
        self.instruments.set(instruments)

    def has_focus(self):
        return self.practices.exists() and self.instruments.exists()

    def set_language(self, language):
        self.language = language

    def has_language(self):
        return self.language is not None

    def set_length(self, length):
        self.length = length

    def has_length(self):
        return self.length != 0

    def set_materials(self, cover_material, inner_material):
        self.cover_material = cover_material
        self.inner_material = inner_material

    def has_materials(self):
        return self.cover_material is not None and self.inner_material is not None

    def set_medium(self, medium):
        self.medium = medium

    def has_medium(self):
        return self.medium is not None

    def set_rank(self, rank):
        if (
            isinstance(rank, bool)
            or not isinstance(rank, int)
            or not 1 <= rank <= self.MAX_GENERATED_RANK
        ):
            raise ValueError(
                f"Grimoire rank must be an integer from 1 to {self.MAX_GENERATED_RANK}"
            )
        self.rank = rank

    def has_rank(self):
        return self.rank != 0

    def set_rotes(self, rotes):
        self.rotes.set(rotes)

    def contents_complete(self):
        """Return whether the contents fill exactly rank + 3 slots."""
        tot = (
            self.rotes.count()
            + self.practices.count()
            + self.spheres.count()
            + self.abilities.count()
        )
        if self.is_primer:
            tot += 1
        return tot == self.rank + 3

    def set_spheres(self, spheres):
        spheres = tuple(spheres)
        if any(not isinstance(sphere, Sphere) for sphere in spheres):
            raise TypeError("Grimoire spheres must be Sphere instances")
        if spheres:
            self.spheres.add(*spheres)

    def has_spheres(self):
        return self.spheres.exists()

    def set_is_primer(self, is_primer):
        self.is_primer = is_primer

    def random_abilities(self, abilities=None):
        if not self.practices.exists():
            raise ValueError("Must have Practice before assigning abilities")
        if abilities is None:
            ability_list = Ability.objects.none()
            for practice in self.practices.all():
                ability_list = ability_list | practice.abilities.all()
            ability_list = ability_list.distinct()
            ability_dict = {x: 1 for x in ability_list}
            if len(ability_dict) > 0:
                choice = weighted_choice(ability_dict, ceiling=20)
            else:
                raise ValueError("No Abilties")
            abilities = [choice]
            while random.random() < 0.1:
                if len(ability_dict) > len(abilities):
                    abilities.append(
                        weighted_choice(
                            {k: v for k, v in ability_dict.items() if k not in abilities}
                        )
                    )
        self.set_abilities(abilities)

    def random_date_written(self, date_written=None):
        if date_written is None:
            this_year = datetime.datetime.now().year
            founded = self.faction.founded if self.faction is not None else None
            if founded is not None and founded <= this_year:
                date_written = random.randint(founded, this_year)
            else:
                date_written = random.randint(this_year - 100, this_year)
        self.set_date_written(date_written)

    def random_faction(self, faction=None):
        if faction is None:
            faction_probs = {}

            for candidate in MageFaction.objects.select_related("parent__parent"):
                if candidate.parent is None:
                    faction_probs[candidate] = 30
                elif candidate.parent.parent is None:
                    faction_probs[candidate] = 10
                elif candidate.parent.parent.parent is None:
                    faction_probs[candidate] = 1
            if faction_probs:
                faction = weighted_choice(faction_probs, ceiling=100)
        self.set_faction(faction)

    def random_practices(self, practices):
        if self.faction is None:
            raise ValueError("Faction must come before Practice")
        if practices is None:
            practices = self.faction.practices.all()
            if not practices.exists():
                practices = Practice.objects.all()
            num_practices = 1
            while random.random() < 0.25 and num_practices < practices.distinct().count():
                num_practices += 1
            practices = practices.order_by("?").distinct()[:num_practices]
        return practices

    def random_instruments(self, instruments, practices=None):
        if instruments is None:
            if practices is not None:
                instruments = Instrument.objects.none()
                for practice in practices:
                    instruments |= practice.instruments.all()
            else:
                instruments = Instrument.objects.all()
            if not instruments.exists():
                instruments = Instrument.objects.all()
            num_instruments = 1
            while random.random() < 0.3 and num_instruments < instruments.distinct().count():
                num_instruments += 1
            instruments = instruments.order_by("?").distinct()[:num_instruments]
        return instruments

    def random_focus(self, practices=None, instruments=None):
        practices = self.random_practices(practices)
        instruments = self.random_instruments(instruments, practices=practices)
        self.set_focus(practices, instruments)

    def random_language(self, language=None):
        if language is None:
            weights = {}
            if self.faction is not None:
                weights = {
                    candidate: candidate.frequency for candidate in self.faction.languages.all()
                }
            if not weights:
                weights = {candidate: candidate.frequency for candidate in Language.objects.all()}
            if weights:
                language = weighted_choice(weights)
        self.set_language(language)

    def random_length(self, length=None):
        if length is None:
            length = int(200 * (random.random() + random.random()) + 50)
            if self.is_primer:
                length += 50
            if self.medium is not None and self.medium.length_modifier is not None:
                modifier = self.medium.length_modifier
                match self.medium.length_modifier_type:
                    case "/" if modifier != 0:
                        length /= modifier
                    case "+":
                        length += modifier
                    case "*":
                        length *= modifier
                    case "-":
                        length -= modifier
            length = int(length)
        self.set_length(length)

    def random_material(self, cover_material=None, inner_material=None):
        if cover_material is None:
            if self.faction is not None:
                if self.faction.materials.exists():
                    cover_material = self.faction.materials.order_by("?").first()
                else:
                    cover_material = Material.objects.order_by("?").first()
            else:
                cover_material = Material.objects.order_by("?").first()
        if inner_material is None:
            is_hard = random.random() <= 0.3
            if self.faction is not None:
                if self.faction.materials.filter(is_hard=is_hard).exists():
                    inner_material = (
                        self.faction.materials.filter(is_hard=is_hard).order_by("?").first()
                    )
                else:
                    inner_material = Material.objects.filter(is_hard=is_hard).order_by("?").first()
            else:
                inner_material = Material.objects.filter(is_hard=is_hard).order_by("?").first()
        self.set_materials(cover_material, inner_material)

    def random_medium(self, medium=None):
        if medium is None:
            if self.faction is not None:
                if self.faction.media.exists():
                    medium = self.faction.media.order_by("?").first()
                else:
                    medium = Medium.objects.order_by("?").first()
            else:
                medium = Medium.objects.order_by("?").first()
        self.set_medium(medium)

    def random_rank(self, rank=None):
        if rank is None:
            roll = 1 / random.random()
            roll = int(math.log(roll, 10))
            rank = max(min(roll, self.MAX_GENERATED_RANK), 1)
        self.set_rank(rank)

    def random_rotes(self, rotes=None):
        if not self.spheres.exists():
            raise ValueError("Spheres must be determiend before rotes")
        if rotes is None:
            effects = []

            kwargs = {f"{sphere.property_name}__gt": 0 for sphere in self.spheres.all()}
            q_objects = Q()
            for key, value in kwargs.items():
                q_objects |= Q(**{key: value})
            effects = Effect.objects.filter(q_objects)

            kwargs = {f"{sphere.property_name}__lte": self.rank for sphere in Sphere.objects.all()}
            for key, value in kwargs.items():
                effects = effects.filter(Q(**{key: value}))
            num_rotes = self.rank
            if self.spheres.count() > 1:
                num_rotes -= self.spheres.count() - 1
            if self.practices.count() > 1:
                num_rotes -= self.practices.count() - 1
            if self.abilities.count() > 1:
                num_rotes -= self.abilities.count() - 1
            if self.is_primer:
                num_rotes -= 1
            while num_rotes < 0:
                options = []
                if self.spheres.count() > 1:
                    options.append("spheres")
                elif self.practices.count() > 1:
                    options.append("practices")
                elif self.abilities.count() > 1:
                    options.append("abilities")
                choice = random.choice(options)
                if choice == "spheres":
                    self.spheres.remove(self.spheres.last())
                if choice == "practices":
                    self.practices.remove(self.practices.last())
                if choice == "abilities":
                    self.abilities.remove(self.abilities.last())
                num_rotes = (
                    self.rank
                    + 3
                    - self.spheres.count()
                    - self.practices.count()
                    - self.abilities.count()
                )
                if self.is_primer:
                    num_rotes -= 1

            # Rote.random() fills the name, practice, attribute and ability, then saves.
            rotes = [Rote(effect=effect) for effect in effects.order_by("?")[:num_rotes]]
            for rote in rotes:
                rote.random(book=self)
        self.set_rotes(rotes)

    def random_spheres(self, spheres=None):
        if spheres is None:
            spheres = []
            sphere_dict = {x: 1 for x in Sphere.objects.all()}
            if self.faction is not None:
                for sphere in self.faction.affinities.all():
                    sphere_dict[sphere] += 5
            spheres.append(weighted_choice(sphere_dict))
            while random.random() < 0.1:
                remaining = {k: v for k, v in sphere_dict.items() if k not in spheres}
                if not remaining:
                    break
                spheres.append(weighted_choice(remaining))
        self.set_spheres(spheres)

    def random_is_primer(self, is_primer=None):
        if is_primer is None:
            is_primer = random.random() < 0.1
        self.set_is_primer(is_primer)

    def random_name(self):
        if self.has_name() and self.name != self.PLACEHOLDER_NAME:
            return False
        spheres = list(self.spheres.all())
        name = f"Grimoire {self.pk}"
        # Stop rolling once the small vocabulary is exhausted and number the last roll.
        for _ in range(20):
            sphere = random.choice(spheres)
            noun = Noun.objects.order_by("?").first()
            if noun is None:
                name = f"Grimoire {self.pk}"
                break
            noun2 = Noun.objects.order_by("?").first()
            resonance = (
                Resonance.objects.filter(**{sphere.property_name: True}).order_by("?").first()
            )
            if noun2 is None or resonance is None:
                name = f"Grimoire {self.pk}"
                break
            noun, noun2 = noun.name.title(), noun2.name.title()
            resonance = resonance.name.title()
            sphere = str(sphere).title()
            forms = [
                f"Book of {resonance} {noun}",
                f"{resonance} {sphere} Grimoire",
                f"{noun} of {resonance} {noun2}",
            ]
            if self.medium is not None:
                forms.insert(2, f"{resonance} {self.medium} of {sphere}")
            name = random.choice(forms)
            if not Grimoire.objects.filter(name=name).exists():
                return self.set_name(name)
        base, number = name, 2
        while Grimoire.objects.filter(name=name).exists():
            name = f"{base} {number}"
            number += 1
        return self.set_name(name)

    def random(
        self,
        rank=None,
        is_primer=None,
        faction=None,
        practices=None,
        instruments=None,
        date_written=None,
        medium=None,
        cover_material=None,
        inner_material=None,
        length=None,
        language=None,
        abilities=None,
        spheres=None,
        rotes=None,
    ):
        """Generate and submit a saved grimoire in a single transaction."""
        # Database rollback does not restore the caller's pending fields or
        # relation caches, which Django mutates during saves and related writes.
        original = self.__dict__.copy()
        original["_state"] = copy(self._state)
        original["_state"].fields_cache = self._state.fields_cache.copy()
        if "_prefetched_objects_cache" in original:
            original["_prefetched_objects_cache"] = original["_prefetched_objects_cache"].copy()

        try:
            with transaction.atomic():
                self.random_rank(rank)
                self.background_cost = background_cost_for_rating(self.rank, multiplier=2)
                self.quintessence_max = 5 * self.rank
                self.random_is_primer(is_primer)
                self.random_faction(faction)
                self.random_medium(medium)
                self.random_material(cover_material, inner_material)
                self.random_length(length)
                self.random_focus(practices, instruments)
                self.random_date_written(date_written)
                self.random_abilities(abilities)
                self.random_language(language)
                self.random_spheres(spheres)
                self.random_rotes(rotes)
                self.random_name()
                self.update_status(CharacterStatus.SUBMITTED)
                self.save()
        except Exception:
            self.__dict__.clear()
            self.__dict__.update(original)
            raise
