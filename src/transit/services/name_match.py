"""What did the rider mean by a place name that matched nothing?

Two different answers, and the line between them is the point of this module:

  `equivalent_ids`  the SAME name written another way. Word order, brackets,
                    "+" for a space, a missing "de": "ponta delgada hospital"
                    is `Ponta Delgada (Hospital)`, and "chá gorreana" is the
                    one stop on the island with that landmark. Search resolves
                    these without asking.
  `suggest_places`  a DIFFERENT name that looks close. "lagoal" is probably
                    Lagoa, but only the rider knows. These are offered as
                    "Did you mean ...?" and never searched on their behalf,
                    because a confident answer to the wrong question puts
                    someone at the wrong stop.

Both run only after every exact, alias and village lookup has failed, so a
name that resolves today resolves to exactly the same stops.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable

from azoresbus.services_stops import derive_area_key

MAX_SUGGESTIONS = 3

# What people call a place when the stop's own name says it differently. Only
# facts, never guesses: the island's hospital IS the Hospital do Divino Espírito
# Santo, and PDL is how Ponta Delgada signs itself.
SYNONYMS = (
    (('hospital', 'divino', 'espirito', 'santo'), ('hospital',)),
    (('hospital', 'do', 'divino', 'espirito', 'santo'), ('hospital',)),
    (('hdes',), ('ponta', 'delgada', 'hospital')),
    (('pdl',), ('ponta', 'delgada')),
)

# Below this the closest name is a coincidence, and "Did you mean X?" reads as
# a broken app. Set against the names real searches failed on.
MIN_SCORE = 0.72

# A typed word this unlike every word in a name is not in that name at all.
MIN_WORD_SCORE = 0.7

# One or two letters are close to everything.
MIN_QUERY_LETTERS = 3

# A pasted Google Maps link is not a misspelt stop.
MAX_QUERY_LENGTH = 80

_WORD_RE = re.compile(r'[a-z0-9]+')
_CONNECTORS = frozenset({'de', 'da', 'do', 'das', 'dos', 'd', 'e', 'a', 'o'})


@dataclass(frozen=True)
class Place:
    """Something search accepts by name: one stop, or a whole village."""

    name: str
    stop_ids: frozenset[int]
    is_area: bool = False


def words(value: str) -> list[str]:
    """Lower-case, unaccented words. Punctuation and "+" separate, never join."""
    value = value.replace('º', '').replace('ª', '')
    decomposed = unicodedata.normalize('NFKD', value.lower())
    plain = ''.join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _WORD_RE.findall(plain)


def query_words(value: str) -> list[str]:
    """The typed words, with `SYNONYMS` rewritten to what stops are called."""
    found = words(value)
    for phrase, replacement in SYNONYMS:
        size = len(phrase)
        for start in range(len(found) - size + 1):
            if tuple(found[start:start + size]) == phrase:
                found[start:start + size] = replacement
                break
    return found


def _significant(found: list[str]) -> tuple[str, ...]:
    """Order-free identity of a name, connectors dropped."""
    kept = [word for word in found if word not in _CONNECTORS]
    return tuple(sorted(kept or found))


def _landmark(name: str) -> str | None:
    """`Maia (Chá Gorreana)` -> `Chá Gorreana`."""
    if derive_area_key(name) is None:
        return None
    return name.split(' (', 1)[1].rsplit(')', 1)[0]


def build_places(stops: Iterable, area_index: dict[str, set[int]] | None) -> list[Place]:
    """Every name search accepts, villages first.

    `area_index` also holds retired spellings ("p. delgada"). Only a village's
    CURRENT name is offered, because that is what the picker shows.
    """
    stops = list(stops)
    areas: dict[str, Place] = {}
    if area_index:
        from transit.services.legacy_import import clean_string

        for stop in stops:
            key = derive_area_key(stop.name)
            if key and key not in areas and clean_string(key) in area_index:
                areas[key] = Place(key, frozenset(area_index[clean_string(key)]), True)
    return list(areas.values()) + [
        Place(stop.name, frozenset({stop.id})) for stop in stops
    ]


def equivalent_ids(query: str, places: list[Place]) -> set[int]:
    """Stops whose name is the query written another way, or an empty set.

    The full name wins over the landmark alone. A landmark needs two real words
    to stand by itself ("pico do fogo"): one word is too generic, and "largo"
    would become the single stop on the island whose landmark is just `Largo`.
    Two places sharing the query is no answer at all.
    """
    if len(query) > MAX_QUERY_LENGTH:
        return set()
    wanted = _significant(query_words(query))
    if sum(map(len, wanted)) < MIN_QUERY_LETTERS:
        return set()

    whole = [
        place for place in places if _significant(words(place.name)) == wanted
    ]
    if whole:
        chosen = [place for place in whole if place.is_area] or whole
        return set(chosen[0].stop_ids) if len(chosen) == 1 else set()

    if len(wanted) < 2:
        return set()
    by_landmark = [
        place for place in places
        if not place.is_area
        and (landmark := _landmark(place.name))
        and _significant(words(landmark)) == wanted
    ]
    return set(by_landmark[0].stop_ids) if len(by_landmark) == 1 else set()


def _ratio(left: str, right: str) -> float:
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


class _Scorer:
    """How well a place explains EVERY word the rider typed, 0..1.

    Two views, best one wins: word by word, which survives reordering and lets
    "milagres" find `Arrifes (Igreja dos Milagres)`; and the letters run
    together, which survives a stray space ("po ta delgada").

    Word scores are remembered, because 1,040 stop names are built from far
    fewer distinct words.
    """

    def __init__(self, typed: list[str]):
        self.typed = [w for w in typed if w not in _CONNECTORS] or typed
        self.joined = ''.join(typed)
        self.letters = sum(map(len, self.typed))
        self._seen: dict[tuple[str, str], float] = {}

    def word(self, typed: str, named: str) -> float:
        key = (typed, named)
        if key not in self._seen:
            score = _ratio(typed, named)
            if len(typed) >= 3 and named.startswith(typed):
                score = max(score, 0.95)
            self._seen[key] = score if score >= MIN_WORD_SCORE else 0.0
        return self._seen[key]

    def place(self, place: Place) -> float:
        place_words = words(place.name)
        named = [w for w in place_words if w not in _CONNECTORS] or place_words
        if not named:
            return 0.0

        by_word = sum(
            max(self.word(typed, word) for word in named) * len(typed)
            for typed in self.typed
        ) / self.letters
        # A place with many words the rider did NOT type is a weaker answer
        # than one that is nothing but them.
        covered = min(1.0, self.letters / sum(map(len, named)))
        by_word *= 0.88 + 0.12 * covered

        if place.is_area and all(
            len(word) >= 3 and max(self.word(typed, word) for typed in self.typed) >= 0.9
            for word in named
        ):
            # "ponta delgada pingo doce": the town is certain and the rest is
            # a place no stop is named after. The town is the useful answer.
            by_word = max(by_word, 0.8)

        joined_name = ''.join(place_words)
        matcher = SequenceMatcher(None, self.joined, joined_name, autojunk=False)
        joined = 0.0
        if matcher.real_quick_ratio() >= MIN_SCORE and matcher.quick_ratio() >= MIN_SCORE:
            joined = matcher.ratio()
        return max(by_word, joined)


def suggest_places(
    query: str, places: list[Place], *, limit: int = MAX_SUGGESTIONS,
) -> list[str]:
    """Closest place names, best first. Empty when nothing is really close."""
    typed = query_words(query)
    if (
        len(query) > MAX_QUERY_LENGTH
        or sum(map(len, typed)) < MIN_QUERY_LETTERS
    ):
        return []

    scorer = _Scorer(typed)
    scored: dict[str, float] = {}
    areas: set[str] = set()
    for place in places:
        score = scorer.place(place)
        if place.is_area:
            areas.add(place.name)
            # A village covers more of what "lagoal" could mean than one pole.
            score += 0.03
        if score >= MIN_SCORE and score > scored.get(place.name, 0.0):
            scored[place.name] = score

    ranked = sorted(scored.items(), key=lambda item: (-item[1], item[0]))
    names: list[str] = []
    villages: set[str] = set()
    for name, score in ranked:
        if score < ranked[0][1] - 0.12 or len(names) == limit:
            break
        if derive_area_key(name) in villages:
            continue            # its village is already on the list
        names.append(name)
        if name in areas:
            villages.add(name)
    return names
