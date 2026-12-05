"""Canonical Card Source YAML shards (deck/cards/a.yaml-z.yaml), Deck Order manifest (deck/order.yaml), and validators."""

from __future__ import annotations

import copy
import hashlib
import html
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from anki_german.wiktionary import _ARTICLELESS_PROPER_NOUNS

_GENDER_ARTICLE: dict[str, str] = {
    "m": "der",
    "f": "die",
    "n": "das",
    "pl": "die",
}

_YAML_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _yaml_safe_load(text: str) -> Any:
    """Parse YAML safely using libyaml CSafeLoader when available."""
    return yaml.load(text, Loader=_YAML_SAFE_LOADER)


CARD_SCHEMA_VERSION = 1
ORDER_SCHEMA_VERSION = 1

DEFAULT_DECK_DIR = Path("deck")
DEFAULT_CARDS_DIR = DEFAULT_DECK_DIR / "cards"
DEFAULT_ORDER_PATH = DEFAULT_DECK_DIR / "order.yaml"

SHARD_LETTERS: tuple[str, ...] = tuple("abcdefghijklmnopqrstuvwxyz")
SHARD_LETTER_SET: frozenset[str] = frozenset(SHARD_LETTERS)

VALID_PART_ROLES: frozenset[str] = frozenset(
    {"promotable", "excluded", "affix", "linking"}
)
VALID_EXCLUDED_REASONS: frozenset[str] = frozenset(
    {"low_freq", "opaque", "bound", "archaic"}
)
VALID_ORIGINS: frozenset[str] = frozenset({"core", "pulled_forward", "added_root"})
FORBIDDEN_CARD_ORDER_FIELDS: frozenset[str] = frozenset(
    {"position", "origin", "freq_rank", "lemma_rank", "prerequisite_for"}
)
GRAMMAR_REFRESH_FIELDS: frozenset[str] = frozenset(
    {"ipa", "morphology", "word_sub_hint", "parts"}
)
HOOK_YAML_FIELDS: frozenset[str] = frozenset({"mnemonic", "hook_vivid", "hook_gender"})

_GERMAN_FOLD_MAP: dict[str, str] = {
    "Ä": "a",
    "ä": "a",
    "Ö": "o",
    "ö": "o",
    "Ü": "u",
    "ü": "u",
    "ß": "s",
    "ẞ": "s",
}


class StoreError(Exception):
    """Base error for Card Source and Deck Order operations."""


class FrozenOrderError(StoreError):
    """Raised when attempting to overwrite an existing frozen Deck Order without explicit opt-in."""


class CardExistsError(StoreError):
    """Raised when attempting to overwrite an existing Card Source entry in additive mode."""


class StoreValidationError(StoreError):
    """Raised when YAML Card Source or Deck Order data fails schema validation."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        preview = "; ".join(self.errors[:5])
        suffix = f" (+{len(self.errors) - 5} more)" if len(self.errors) > 5 else ""
        super().__init__(
            f"Store validation failed ({len(self.errors)} error(s)): {preview}{suffix}"
        )


@dataclass(frozen=True)
class CardExample:
    """Coupled German/English example sentence pair (REQ-SRC-03)."""

    de: str
    en: str

    def to_dict(self) -> dict[str, str]:
        return {"de": self.de, "en": self.en}

    @classmethod
    def from_dict(
        cls, data: Mapping[str, Any], *, context: str = "example"
    ) -> CardExample:
        if not isinstance(data, Mapping):
            raise StoreValidationError(
                [f"{context}: must be a mapping with 'de' and 'en'"]
            )
        de = data.get("de")
        en = data.get("en")
        if not isinstance(de, str) or not isinstance(en, str):
            raise StoreValidationError(
                [f"{context}: both 'de' and 'en' must be strings"]
            )
        return cls(de=de, en=en)


@dataclass(frozen=True)
class CardStory:
    """Coupled etymology story and Wiktionary quote block (REQ-CARD-14)."""

    text: str
    wiktionary_quote: str

    def to_dict(self) -> dict[str, str]:
        return {"text": self.text, "wiktionary_quote": self.wiktionary_quote}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, context: str = "story") -> CardStory:
        if not isinstance(data, Mapping):
            raise StoreValidationError(
                [f"{context}: must be a mapping with 'text' and 'wiktionary_quote'"]
            )
        text = data.get("text")
        quote = data.get("wiktionary_quote")
        if not isinstance(text, str) or not isinstance(quote, str):
            raise StoreValidationError(
                [f"{context}: both 'text' and 'wiktionary_quote' must be strings"]
            )
        return cls(text=text, wiktionary_quote=quote)


@dataclass(frozen=True)
class CardPart:
    """Single left-to-right morphological component in a card's `parts:` list."""

    text: str
    role: str  # promotable | excluded | affix | linking
    ref: str | None = None
    reason: str | None = None
    gloss: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"text": self.text, "role": self.role}
        if self.ref is not None:
            out["ref"] = self.ref
        if self.reason is not None:
            out["reason"] = self.reason
        if self.gloss is not None:
            out["gloss"] = self.gloss
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, context: str = "part") -> CardPart:
        if not isinstance(data, Mapping):
            raise StoreValidationError([f"{context}: must be a mapping"])
        text = data.get("text")
        role = data.get("role")
        if not isinstance(text, str) or not isinstance(role, str):
            raise StoreValidationError(
                [f"{context}: 'text' and 'role' must be strings"]
            )
        ref = data.get("ref")
        reason = data.get("reason")
        gloss = data.get("gloss")
        return cls(
            text=text,
            role=role,
            ref=ref if ref is None else str(ref),
            reason=reason if reason is None else str(reason),
            gloss=gloss if gloss is None else str(gloss),
        )


@dataclass
class Card:
    """Canonical human-editable Card Source entry stored in deck/cards/<letter>.yaml."""

    canonical_key: str
    lemma: str
    pos: str
    ipa: str
    definition: str
    example: CardExample
    morphology: dict[str, Any] = field(default_factory=dict)
    word_sub_hint: str | None = None
    parts: list[CardPart] = field(default_factory=list)
    disambig_hint: str | None = None
    story: CardStory | None = None
    mnemonic: str | None = None
    hook_vivid: str | None = None
    hook_gender: str | None = None
    tts_override: str | dict[str, str] | None = None
    make_prod: bool = True
    locked_fields: list[str] = field(default_factory=list)

    @property
    def display_word(self) -> str:
        """Display form including definite article for nouns and ``sich`` for reflexive verbs."""
        morph = self.morphology if isinstance(self.morphology, Mapping) else {}
        if self.pos == "noun":
            if self.lemma in _ARTICLELESS_PROPER_NOUNS:
                return self.lemma
            if morph.get("adjectival") and isinstance(morph.get("definite_nom"), str):
                def_nom = morph["definite_nom"].strip()
                if def_nom:
                    return def_nom
            article = morph.get("article")
            if isinstance(article, str) and article.strip():
                return f"{article.strip()} {self.lemma}"
            gender = str(morph.get("gender") or "").strip()
            art = _GENDER_ARTICLE.get(gender, "")
            if art:
                return f"{art} {self.lemma}"
            return self.lemma
        if (
            self.pos == "verb"
            and morph.get("reflexive") is True
            and not self.lemma.startswith("sich ")
        ):
            return f"sich {self.lemma}"
        return self.lemma

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "lemma": self.lemma,
            "pos": self.pos,
            "ipa": self.ipa,
        }
        if self.morphology:
            out["morphology"] = copy.deepcopy(self.morphology)
        if self.word_sub_hint:
            out["word_sub_hint"] = self.word_sub_hint
        if self.parts:
            out["parts"] = [p.to_dict() for p in self.parts]
        out["definition"] = self.definition
        if self.disambig_hint:
            out["disambig_hint"] = self.disambig_hint
        out["example"] = self.example.to_dict()
        if self.story is not None:
            out["story"] = self.story.to_dict()
        if self.mnemonic:
            out["mnemonic"] = self.mnemonic
        if self.hook_vivid:
            out["hook_vivid"] = self.hook_vivid
        if self.hook_gender:
            out["hook_gender"] = self.hook_gender
        if self.tts_override is not None:
            out["tts_override"] = copy.deepcopy(self.tts_override)
        if self.make_prod is False:
            out["make_prod"] = False
        if self.locked_fields:
            out["locked_fields"] = list(self.locked_fields)
        return out

    @classmethod
    def from_dict(cls, canonical_key: str, data: Mapping[str, Any]) -> Card:
        if not isinstance(data, Mapping):
            raise StoreValidationError(
                [f"{canonical_key}: card entry must be a mapping"]
            )
        lemma = data.get("lemma")
        pos = data.get("pos")
        ipa = data.get("ipa", "")
        definition = data.get("definition")
        if (
            not isinstance(lemma, str)
            or not isinstance(pos, str)
            or not isinstance(definition, str)
        ):
            raise StoreValidationError(
                [f"{canonical_key}: 'lemma', 'pos', and 'definition' must be strings"]
            )
        if not isinstance(ipa, str):
            raise StoreValidationError([f"{canonical_key}: 'ipa' must be a string"])

        morphology_raw = data.get("morphology")
        if morphology_raw is None:
            morphology: dict[str, Any] = {}
        elif isinstance(morphology_raw, Mapping):
            morphology = copy.deepcopy(dict(morphology_raw))
        else:
            raise StoreValidationError(
                [f"{canonical_key}: 'morphology' must be a mapping"]
            )

        parts_raw = data.get("parts")
        parts: list[CardPart] = []
        if parts_raw is not None:
            if not isinstance(parts_raw, list):
                raise StoreValidationError([f"{canonical_key}: 'parts' must be a list"])
            parts = [
                CardPart.from_dict(p, context=f"{canonical_key}.parts[{idx}]")
                for idx, p in enumerate(parts_raw)
            ]

        example_raw = data.get("example")
        example = CardExample.from_dict(example_raw, context=f"{canonical_key}.example")  # type: ignore[arg-type]

        story_raw = data.get("story")
        story = (
            None
            if story_raw is None
            else CardStory.from_dict(story_raw, context=f"{canonical_key}.story")
        )

        make_prod = data.get("make_prod", True)
        if not isinstance(make_prod, bool):
            raise StoreValidationError(
                [f"{canonical_key}: 'make_prod' must be a boolean"]
            )

        locked_raw = data.get("locked_fields")
        if locked_raw is None:
            locked_fields: list[str] = []
        elif isinstance(locked_raw, list) and all(
            isinstance(x, str) for x in locked_raw
        ):
            locked_fields = list(locked_raw)
        else:
            raise StoreValidationError(
                [f"{canonical_key}: 'locked_fields' must be a list of strings"]
            )

        hook_values: dict[str, str | None] = {}
        for hook_field in ("mnemonic", "hook_vivid", "hook_gender"):
            raw_hook = data.get(hook_field)
            if raw_hook is not None and not isinstance(raw_hook, str):
                raise StoreValidationError(
                    [f"{canonical_key}: '{hook_field}' must be a string"]
                )
            hook_values[hook_field] = raw_hook

        return cls(
            canonical_key=canonical_key,
            lemma=lemma,
            pos=pos,
            ipa=ipa,
            morphology=morphology,
            word_sub_hint=data.get("word_sub_hint"),
            parts=parts,
            definition=definition,
            disambig_hint=data.get("disambig_hint"),
            example=example,
            story=story,
            mnemonic=hook_values["mnemonic"],
            hook_vivid=hook_values["hook_vivid"],
            hook_gender=hook_values["hook_gender"],
            tts_override=copy.deepcopy(data.get("tts_override")),
            make_prod=make_prod,
            locked_fields=locked_fields,
        )


def shard_letter_for_lemma(lemma: str) -> str:
    """Route a German lemma to its alphabetical shard letter a-z (folding Ä/Ö/Ü/ß)."""
    cleaned = lemma.strip()
    for ch in cleaned:
        folded = _GERMAN_FOLD_MAP.get(ch)
        if folded is not None:
            return folded
        decomposed = unicodedata.normalize("NFD", ch).lower()
        for base in decomposed:
            if "a" <= base <= "z":
                return base
    raise ValueError(f"Cannot route lemma {lemma!r} to an alphabetical shard a-z")


def shard_letter_for_key(canonical_key: str) -> str:
    """Route a canonical_key (`lemma|pos|disambig`) to its alphabetical shard letter a-z."""
    lemma = canonical_key.split("|", 1)[0]
    return shard_letter_for_lemma(lemma)


def shard_path(cards_dir: Path, letter: str) -> Path:
    """Return the path to a single alphabetical shard `<cards_dir>/<letter>.yaml`."""
    low = letter.lower()
    if low not in SHARD_LETTER_SET:
        raise ValueError(f"Invalid shard letter {letter!r}; expected a-z")
    return Path(cards_dir) / f"{low}.yaml"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _dump_shard_yaml(cards: Mapping[str, Card]) -> str:
    sorted_cards = {k: cards[k].to_dict() for k in sorted(cards.keys())}
    payload: dict[str, Any] = {
        "schema_version": CARD_SCHEMA_VERSION,
        "cards": sorted_cards,
    }
    return yaml.safe_dump(
        payload,
        sort_keys=False,
        allow_unicode=True,
        width=100,
        default_flow_style=False,
    )


def load_shard(path: Path) -> dict[str, Card]:
    """Load all cards from a single alphabetical shard YAML file."""
    raw = _yaml_safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise StoreValidationError(
            [f"{path}: top-level YAML document must be a mapping"]
        )
    ver = raw.get("schema_version")
    if ver != CARD_SCHEMA_VERSION:
        raise StoreValidationError(
            [
                f"{path}: unsupported schema_version {ver!r} (expected {CARD_SCHEMA_VERSION})"
            ]
        )
    cards_raw = raw.get("cards")
    if cards_raw is None:
        return {}
    if not isinstance(cards_raw, Mapping):
        raise StoreValidationError([f"{path}: 'cards' must be a mapping"])
    return {str(k): Card.from_dict(str(k), v) for k, v in cards_raw.items()}


def load_cards(cards_dir: Path = DEFAULT_CARDS_DIR) -> dict[str, Card]:
    """Load all cards across all existing alphabetical shards in `cards_dir`."""
    root = Path(cards_dir)
    if not root.exists():
        return {}
    all_cards: dict[str, Card] = {}
    for letter in SHARD_LETTERS:
        path = root / f"{letter}.yaml"
        if not path.exists():
            continue
        shard_cards = load_shard(path)
        for key, card in shard_cards.items():
            if key in all_cards:
                raise StoreValidationError(
                    [f"Duplicate canonical_key across shards: {key}"]
                )
            all_cards[key] = card
    return all_cards


def save_shard(cards: Mapping[str, Card], path: Path) -> Path:
    """Atomically write a single Card Source shard sorted deterministically by canonical_key."""
    target = Path(path)
    _atomic_write_text(target, _dump_shard_yaml(cards))
    return target


def save_cards(
    cards: Mapping[str, Card],
    cards_dir: Path = DEFAULT_CARDS_DIR,
    *,
    write_all_shards: bool = True,
) -> list[Path]:
    """Shard cards across `a.yaml`-`z.yaml` sorted deterministically by canonical_key."""
    root = Path(cards_dir)
    root.mkdir(parents=True, exist_ok=True)
    buckets: dict[str, dict[str, Card]] = {letter: {} for letter in SHARD_LETTERS}
    for key, card in cards.items():
        if card.canonical_key != key:
            raise StoreValidationError(
                [
                    f"Key mismatch: mapping key {key!r} != card.canonical_key {card.canonical_key!r}"
                ]
            )
        letter = shard_letter_for_key(key)
        buckets[letter][key] = card

    written: list[Path] = []
    for letter in SHARD_LETTERS:
        if not write_all_shards and not buckets[letter]:
            continue
        written.append(save_shard(buckets[letter], root / f"{letter}.yaml"))
    return written


def upsert_card(
    card: Card,
    cards_dir: Path = DEFAULT_CARDS_DIR,
    *,
    allow_overwrite: bool = False,
) -> Path:
    """Insert or update a single card in its alphabetical shard atomically."""
    letter = shard_letter_for_key(card.canonical_key)
    path = shard_path(cards_dir, letter)
    existing = load_shard(path) if path.exists() else {}
    if card.canonical_key in existing and not allow_overwrite:
        raise CardExistsError(
            f"Card {card.canonical_key!r} already exists in {path}. "
            "Pass allow_overwrite=True to intentionally overwrite."
        )
    existing[card.canonical_key] = card
    return save_shard(existing, path)


def add_missing_cards(
    cards: Iterable[Card],
    cards_dir: Path = DEFAULT_CARDS_DIR,
) -> tuple[list[str], list[str]]:
    """Additive-only card writer (REQ-SRC-05): writes only missing canonical_keys, never overwrites."""
    by_letter: dict[str, list[Card]] = {}
    for card in cards:
        letter = shard_letter_for_key(card.canonical_key)
        by_letter.setdefault(letter, []).append(card)

    added: list[str] = []
    skipped: list[str] = []
    for letter in sorted(by_letter.keys()):
        path = shard_path(cards_dir, letter)
        existing = load_shard(path) if path.exists() else {}
        changed = False
        for card in by_letter[letter]:
            if card.canonical_key in existing:
                skipped.append(card.canonical_key)
            else:
                existing[card.canonical_key] = card
                added.append(card.canonical_key)
                changed = True
        if changed:
            save_shard(existing, path)
    return added, skipped


@dataclass
class RefreshGrammarReport:
    """Result summary for `refresh_grammar_in_store` (--refresh-grammar, REQ-SRC-08)."""

    updated_cards: dict[str, list[str]] = field(default_factory=dict)
    skipped_locked: dict[str, list[str]] = field(default_factory=dict)
    missing_keys: list[str] = field(default_factory=list)


def _is_field_locked(path: str, locked_set: frozenset[str]) -> bool:
    if path in locked_set:
        return True
    parts = path.split(".")
    for idx in range(1, len(parts)):
        if ".".join(parts[:idx]) in locked_set:
            return True
    return False


def _merge_nested_grammar(
    current: dict[str, Any],
    incoming: Mapping[str, Any],
    *,
    prefix: str,
    locked_set: frozenset[str],
    updated: list[str],
    skipped: list[str],
) -> None:
    for key, new_val in incoming.items():
        path = f"{prefix}.{key}"
        if _is_field_locked(path, locked_set):
            skipped.append(path)
            continue
        cur_val = current.get(key)
        if isinstance(new_val, Mapping) and isinstance(cur_val, dict):
            _merge_nested_grammar(
                cur_val,
                new_val,
                prefix=path,
                locked_set=locked_set,
                updated=updated,
                skipped=skipped,
            )
        elif cur_val != new_val:
            current[key] = copy.deepcopy(
                dict(new_val) if isinstance(new_val, Mapping) else new_val
            )
            updated.append(path)


def _coerce_parts_list(raw_parts: Any, canonical_key: str) -> list[CardPart]:
    if not isinstance(raw_parts, list):
        raise StoreValidationError(
            [f"{canonical_key}: 'parts' refresh value must be a list"]
        )
    out: list[CardPart] = []
    for idx, item in enumerate(raw_parts):
        if isinstance(item, CardPart):
            out.append(item)
        else:
            out.append(
                CardPart.from_dict(item, context=f"{canonical_key}.parts[{idx}]")
            )
    return out


def refresh_card_grammar(
    card: Card,
    fresh_grammar: Mapping[str, Any],
) -> tuple[Card, list[str], list[str]]:
    """Apply deterministic Wiktionary grammar updates to a card while skipping `locked_fields`.

    Only fields in `GRAMMAR_REFRESH_FIELDS` (`ipa`, `morphology`, `word_sub_hint`, `parts`)
    may be modified; editorial fields (`definition`, `example`, `story`, `mnemonic`, etc.)
    are always left untouched.
    """
    locked_set = frozenset(card.locked_fields)
    updated: list[str] = []
    skipped: list[str] = []

    new_ipa = card.ipa
    new_morph = copy.deepcopy(card.morphology)
    new_word_sub_hint = card.word_sub_hint
    new_parts = list(card.parts)

    if "ipa" in fresh_grammar:
        if _is_field_locked("ipa", locked_set):
            skipped.append("ipa")
        elif fresh_grammar["ipa"] != new_ipa:
            new_ipa = str(fresh_grammar["ipa"])
            updated.append("ipa")

    if "morphology" in fresh_grammar:
        morph_in = fresh_grammar["morphology"]
        if not isinstance(morph_in, Mapping):
            raise StoreValidationError(
                [f"{card.canonical_key}: 'morphology' must be a mapping"]
            )
        if _is_field_locked("morphology", locked_set):
            skipped.append("morphology")
        else:
            _merge_nested_grammar(
                new_morph,
                morph_in,
                prefix="morphology",
                locked_set=locked_set,
                updated=updated,
                skipped=skipped,
            )

    if "word_sub_hint" in fresh_grammar:
        if _is_field_locked("word_sub_hint", locked_set):
            skipped.append("word_sub_hint")
        elif fresh_grammar["word_sub_hint"] != new_word_sub_hint:
            new_word_sub_hint = fresh_grammar["word_sub_hint"]
            updated.append("word_sub_hint")

    if "parts" in fresh_grammar:
        if _is_field_locked("parts", locked_set):
            skipped.append("parts")
        else:
            coerced = _coerce_parts_list(fresh_grammar["parts"], card.canonical_key)
            if coerced != new_parts:
                new_parts = coerced
                updated.append("parts")

    refreshed = Card(
        canonical_key=card.canonical_key,
        lemma=card.lemma,
        pos=card.pos,
        ipa=new_ipa,
        morphology=new_morph,
        word_sub_hint=new_word_sub_hint,
        parts=new_parts,
        definition=card.definition,
        disambig_hint=card.disambig_hint,
        example=card.example,
        story=card.story,
        mnemonic=card.mnemonic,
        hook_vivid=card.hook_vivid,
        hook_gender=card.hook_gender,
        tts_override=copy.deepcopy(card.tts_override),
        make_prod=card.make_prod,
        locked_fields=list(card.locked_fields),
    )
    return refreshed, updated, skipped


def refresh_grammar_in_store(
    cards_dir: Path,
    grammar_updates: Mapping[str, Mapping[str, Any]],
    *,
    dry_run: bool = False,
) -> RefreshGrammarReport:
    """Refresh deterministic Wiktionary grammar across alphabetical shards, skipping `locked_fields`."""
    report = RefreshGrammarReport()
    by_letter: dict[str, list[str]] = {}
    for key in sorted(grammar_updates.keys()):
        letter = shard_letter_for_key(key)
        by_letter.setdefault(letter, []).append(key)

    for letter, keys in by_letter.items():
        path = shard_path(cards_dir, letter)
        shard_cards = load_shard(path) if path.exists() else {}
        shard_dirty = False
        for key in keys:
            card = shard_cards.get(key)
            if card is None:
                report.missing_keys.append(key)
                continue
            refreshed, updated, skipped = refresh_card_grammar(
                card, grammar_updates[key]
            )
            if updated:
                report.updated_cards[key] = updated
                shard_cards[key] = refreshed
                shard_dirty = True
            if skipped:
                report.skipped_locked[key] = skipped
        if shard_dirty and not dry_run:
            save_shard(shard_cards, path)

    return report


_UNSET: Any = object()


def copy_card_with_hooks(
    card: Card,
    *,
    mnemonic: str | None | Any = _UNSET,
    hook_vivid: str | None | Any = _UNSET,
    hook_gender: str | None | Any = _UNSET,
) -> Card:
    """Return a deep-copied `Card` with updated, whitespace-normalized Memory Hook fields."""

    def _norm(val: Any, current: str | None) -> str | None:
        if val is _UNSET:
            return current
        cleaned = val.strip() if isinstance(val, str) else ""
        return cleaned if cleaned else None

    return Card(
        canonical_key=card.canonical_key,
        lemma=card.lemma,
        pos=card.pos,
        ipa=card.ipa,
        morphology=copy.deepcopy(card.morphology),
        word_sub_hint=card.word_sub_hint,
        parts=list(card.parts),
        definition=card.definition,
        disambig_hint=card.disambig_hint,
        example=card.example,
        story=card.story,
        mnemonic=_norm(mnemonic, card.mnemonic),
        hook_vivid=_norm(hook_vivid, card.hook_vivid),
        hook_gender=_norm(hook_gender, card.hook_gender),
        tts_override=copy.deepcopy(card.tts_override),
        make_prod=card.make_prod,
        locked_fields=list(card.locked_fields),
    )


@dataclass
class HookUpdateReport:
    """Result summary for `update_card_hooks_in_store`."""

    updated_cards: dict[str, list[str]] = field(default_factory=dict)
    skipped_locked: dict[str, list[str]] = field(default_factory=dict)
    missing_keys: list[str] = field(default_factory=list)


def update_card_hooks_in_store(
    cards_dir: Path,
    updates_by_key: Mapping[str, Mapping[str, str | None]],
    *,
    dry_run: bool = False,
) -> HookUpdateReport:
    """Atomically update only `HOOK_YAML_FIELDS` per shard while respecting `locked_fields`."""
    report = HookUpdateReport()
    by_letter: dict[str, list[str]] = {}
    for key in sorted(updates_by_key.keys()):
        raw_fields = updates_by_key[key]
        unknown = sorted(set(raw_fields.keys()) - HOOK_YAML_FIELDS)
        if unknown:
            raise StoreValidationError(
                [f"{key}: non-hook field(s) not allowed in hook update: {unknown}"]
            )
        letter = shard_letter_for_key(key)
        by_letter.setdefault(letter, []).append(key)

    for letter, keys in by_letter.items():
        path = shard_path(cards_dir, letter)
        shard_cards = load_shard(path) if path.exists() else {}
        shard_dirty = False
        for key in keys:
            card = shard_cards.get(key)
            if card is None:
                report.missing_keys.append(key)
                continue
            locked_set = frozenset(card.locked_fields)
            updated_fields: list[str] = []
            skipped_fields: list[str] = []
            new_vals = {
                "mnemonic": card.mnemonic,
                "hook_vivid": card.hook_vivid,
                "hook_gender": card.hook_gender,
            }
            for fname in ("mnemonic", "hook_vivid", "hook_gender"):
                if fname not in updates_by_key[key]:
                    continue
                if _is_field_locked(fname, locked_set):
                    skipped_fields.append(fname)
                    continue
                raw_val = updates_by_key[key][fname]
                cleaned = raw_val.strip() if isinstance(raw_val, str) else ""
                normalized: str | None = cleaned if cleaned else None
                if normalized != new_vals[fname]:
                    new_vals[fname] = normalized
                    updated_fields.append(fname)

            if updated_fields:
                updated_card = copy_card_with_hooks(
                    card,
                    mnemonic=new_vals["mnemonic"],
                    hook_vivid=new_vals["hook_vivid"],
                    hook_gender=new_vals["hook_gender"],
                )
                card_errs = validate_card(updated_card)
                if card_errs:
                    raise StoreValidationError(card_errs)
                shard_cards[key] = updated_card
                report.updated_cards[key] = updated_fields
                shard_dirty = True
            if skipped_fields:
                report.skipped_locked[key] = skipped_fields
        if shard_dirty and not dry_run:
            save_shard(shard_cards, path)

    return report


@dataclass(frozen=True)
class OrderPolicy:
    """Scheduling invariants frozen in deck/order.yaml."""

    a1_floor: int = 100
    min_lead_time: int = 80
    max_depth_early: int = 2
    max_depth_deck: int = 3

    def to_dict(self) -> dict[str, int]:
        return {
            "a1_floor": self.a1_floor,
            "min_lead_time": self.min_lead_time,
            "max_depth_early": self.max_depth_early,
            "max_depth_deck": self.max_depth_deck,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OrderPolicy:
        if not isinstance(data, Mapping):
            raise StoreValidationError(["order.policy: must be a mapping"])
        return cls(
            a1_floor=int(data.get("a1_floor", 100)),
            min_lead_time=int(data.get("min_lead_time", 80)),
            max_depth_early=int(data.get("max_depth_early", 2)),
            max_depth_deck=int(data.get("max_depth_deck", 3)),
        )


@dataclass(frozen=True)
class OrderSummary:
    """High-level deck counts stored in deck/order.yaml."""

    total_count: int
    core_count: int
    pulled_forward_count: int
    added_root_count: int

    def to_dict(self) -> dict[str, int]:
        return {
            "total_count": self.total_count,
            "core_count": self.core_count,
            "pulled_forward_count": self.pulled_forward_count,
            "added_root_count": self.added_root_count,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OrderSummary:
        if not isinstance(data, Mapping):
            raise StoreValidationError(["order.summary: must be a mapping"])
        return cls(
            total_count=int(data.get("total_count", 0)),
            core_count=int(data.get("core_count", 0)),
            pulled_forward_count=int(data.get("pulled_forward_count", 0)),
            added_root_count=int(data.get("added_root_count", 0)),
        )


@dataclass(frozen=True)
class OrderSignOff:
    """Maintainer sign-off metadata and SHA-256 tamper seal (REQ-ROOT-11)."""

    signed_off_by: str | None = None
    signed_off_at: str | None = None
    order_sha256: str | None = None
    core_count: int = 0
    added_root_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "signed_off_by": self.signed_off_by,
            "signed_off_at": self.signed_off_at,
            "order_sha256": self.order_sha256,
            "core_count": self.core_count,
            "added_root_count": self.added_root_count,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> OrderSignOff:
        if data is None:
            return cls()
        if not isinstance(data, Mapping):
            raise StoreValidationError(["order.sign_off: must be a mapping"])
        return cls(
            signed_off_by=data.get("signed_off_by"),
            signed_off_at=data.get("signed_off_at"),
            order_sha256=data.get("order_sha256"),
            core_count=int(data.get("core_count", 0)),
            added_root_count=int(data.get("added_root_count", 0)),
        )


@dataclass(frozen=True)
class BrokenCycleEdge:
    """Prerequisite edge dropped to break a linguistic cycle while keeping card `parts` intact."""

    from_key: str
    dropped_prereq: str
    reason: str = "cycle_break"
    cycle: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "from": self.from_key,
            "dropped_prereq": self.dropped_prereq,
            "reason": self.reason,
        }
        if self.cycle:
            out["cycle"] = list(self.cycle)
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> BrokenCycleEdge:
        if not isinstance(data, Mapping):
            raise StoreValidationError(
                ["scheduling_overrides.broken_cycles entry must be a mapping"]
            )
        from_key = data.get("from") or data.get("dropped_from")
        dropped = data.get("dropped_prereq") or data.get("dropped_to")
        if not isinstance(from_key, str) or not isinstance(dropped, str):
            raise StoreValidationError(
                [
                    "scheduling_overrides.broken_cycles entry requires string 'from' and 'dropped_prereq'"
                ]
            )
        cycle_raw = data.get("cycle") or []
        return cls(
            from_key=from_key,
            dropped_prereq=dropped,
            reason=str(data.get("reason", "cycle_break")),
            cycle=[str(x) for x in cycle_raw],
        )


@dataclass(frozen=True)
class DepthCappedEdge:
    """Prerequisite edge dropped to enforce max DAG depth while keeping card `parts` intact."""

    from_key: str
    dropped_prereq: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {
            "from": self.from_key,
            "dropped_prereq": self.dropped_prereq,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DepthCappedEdge:
        if not isinstance(data, Mapping):
            raise StoreValidationError(
                ["scheduling_overrides.depth_capped_edges entry must be a mapping"]
            )
        from_key = data.get("from") or data.get("parent_key")
        dropped = data.get("dropped_prereq") or data.get("prereq_key")
        if not isinstance(from_key, str) or not isinstance(dropped, str):
            raise StoreValidationError(
                [
                    "scheduling_overrides.depth_capped_edges entry requires 'from' and 'dropped_prereq'"
                ]
            )
        return cls(
            from_key=from_key,
            dropped_prereq=dropped,
            reason=str(data.get("reason", "max_depth")),
        )


@dataclass(frozen=True)
class SchedulingOverrides:
    """Topological edge breaks kept out of Card Source so linguistic `parts` stay accurate."""

    broken_cycles: list[BrokenCycleEdge] = field(default_factory=list)
    depth_capped_edges: list[DepthCappedEdge] = field(default_factory=list)

    def overridden_edge_set(self) -> set[tuple[str, str]]:
        edges = {(e.from_key, e.dropped_prereq) for e in self.broken_cycles}
        edges.update((e.from_key, e.dropped_prereq) for e in self.depth_capped_edges)
        return edges

    def to_dict(self) -> dict[str, Any]:
        return {
            "broken_cycles": [c.to_dict() for c in self.broken_cycles],
            "depth_capped_edges": [d.to_dict() for d in self.depth_capped_edges],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> SchedulingOverrides:
        if data is None:
            return cls()
        if not isinstance(data, Mapping):
            raise StoreValidationError(
                ["order.scheduling_overrides: must be a mapping"]
            )
        return cls(
            broken_cycles=[
                BrokenCycleEdge.from_dict(x) for x in data.get("broken_cycles", [])
            ],
            depth_capped_edges=[
                DepthCappedEdge.from_dict(x) for x in data.get("depth_capped_edges", [])
            ],
        )


@dataclass(frozen=True)
class OrderEntry:
    """Single 1-based queue entry in `deck/order.yaml`'s `order:` sequence."""

    key: str
    origin: str  # core | pulled_forward | added_root
    freq_rank: int | None
    lemma_rank: int | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "origin": self.origin,
            "freq_rank": self.freq_rank,
        }
        if self.lemma_rank is not None:
            out["lemma_rank"] = self.lemma_rank
        return out

    def to_flow_yaml_line(self) -> str:
        key_q = json.dumps(self.key, ensure_ascii=False)
        freq_s = "null" if self.freq_rank is None else str(self.freq_rank)
        parts = [f"key: {key_q}", f"origin: {self.origin}", f"freq_rank: {freq_s}"]
        if self.lemma_rank is not None:
            parts.append(f"lemma_rank: {self.lemma_rank}")
        return "- {" + ", ".join(parts) + "}"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, index: int = 0) -> OrderEntry:
        if not isinstance(data, Mapping):
            raise StoreValidationError([f"order[{index}]: entry must be a mapping"])
        if "position" in data:
            raise StoreValidationError(
                [
                    f"order[{index}]: hardcoded 'position' field is forbidden (index defines position)"
                ]
            )
        key = data.get("key")
        origin = data.get("origin")
        if not isinstance(key, str) or not isinstance(origin, str):
            raise StoreValidationError(
                [f"order[{index}]: 'key' and 'origin' must be strings"]
            )
        freq_rank = data.get("freq_rank")
        if freq_rank is not None and (
            isinstance(freq_rank, bool) or not isinstance(freq_rank, int)
        ):
            raise StoreValidationError(
                [f"order[{index}] ({key}): 'freq_rank' must be int or null"]
            )
        lemma_rank = data.get("lemma_rank")
        if lemma_rank is not None and (
            isinstance(lemma_rank, bool) or not isinstance(lemma_rank, int)
        ):
            raise StoreValidationError(
                [f"order[{index}] ({key}): 'lemma_rank' must be int or null"]
            )
        return cls(key=key, origin=origin, freq_rank=freq_rank, lemma_rank=lemma_rank)


@dataclass
class DeckOrder:
    """Canonical Deck Order manifest stored in deck/order.yaml (REQ-SRC-02, REQ-ROOT-11)."""

    schema_version: int
    policy: OrderPolicy
    summary: OrderSummary
    sign_off: OrderSignOff
    scheduling_overrides: SchedulingOverrides
    order: list[OrderEntry]

    def position_map(self) -> dict[str, int]:
        """Return 1-based `#QueueID` position map keyed by canonical_key."""
        return {entry.key: idx for idx, entry in enumerate(self.order, start=1)}

    def entry_map(self) -> dict[str, OrderEntry]:
        return {entry.key: entry for entry in self.order}

    def compute_summary(self) -> OrderSummary:
        core_count = sum(
            1 for e in self.order if e.origin in {"core", "pulled_forward"}
        )
        pulled_count = sum(1 for e in self.order if e.origin == "pulled_forward")
        added_count = sum(1 for e in self.order if e.origin == "added_root")
        return OrderSummary(
            total_count=len(self.order),
            core_count=core_count,
            pulled_forward_count=pulled_count,
            added_root_count=added_count,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "policy": self.policy.to_dict(),
            "summary": self.summary.to_dict(),
            "sign_off": self.sign_off.to_dict(),
            "scheduling_overrides": self.scheduling_overrides.to_dict(),
            "order": [e.to_dict() for e in self.order],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DeckOrder:
        if not isinstance(data, Mapping):
            raise StoreValidationError(
                ["deck/order.yaml: top-level YAML document must be a mapping"]
            )
        ver = data.get("schema_version")
        if ver != ORDER_SCHEMA_VERSION:
            raise StoreValidationError(
                [
                    f"deck/order.yaml: unsupported schema_version {ver!r} (expected {ORDER_SCHEMA_VERSION})"
                ]
            )
        order_raw = data.get("order")
        if not isinstance(order_raw, list):
            raise StoreValidationError(["deck/order.yaml: 'order' must be a list"])
        entries = [
            OrderEntry.from_dict(item, index=idx) for idx, item in enumerate(order_raw)
        ]
        return cls(
            schema_version=ver,
            policy=OrderPolicy.from_dict(data.get("policy", {})),
            summary=OrderSummary.from_dict(data.get("summary", {})),
            sign_off=OrderSignOff.from_dict(data.get("sign_off")),
            scheduling_overrides=SchedulingOverrides.from_dict(
                data.get("scheduling_overrides")
            ),
            order=entries,
        )


def compute_order_sha256(manifest: DeckOrder) -> str:
    """Compute canonical SHA-256 over Deck Order sequence, policy, and scheduling_overrides."""
    canonical_payload = {
        "schema_version": manifest.schema_version,
        "policy": manifest.policy.to_dict(),
        "scheduling_overrides": manifest.scheduling_overrides.to_dict(),
        "order": [entry.to_dict() for entry in manifest.order],
    }
    blob = json.dumps(
        canonical_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def stamp_order_sign_off(
    manifest: DeckOrder,
    *,
    signed_off_by: str,
    signed_off_at: str | None = None,
) -> DeckOrder:
    """Return a copy of `manifest` stamped with maintainer sign-off and verified `order_sha256`."""
    if not signed_off_by.strip():
        raise ValueError("signed_off_by must be a non-empty username/identifier")
    timestamp = signed_off_at or datetime.now(UTC).replace(
        microsecond=0
    ).isoformat().replace("+00:00", "Z")
    computed_summary = manifest.compute_summary()
    digest = compute_order_sha256(manifest)
    return DeckOrder(
        schema_version=manifest.schema_version,
        policy=manifest.policy,
        summary=computed_summary,
        sign_off=OrderSignOff(
            signed_off_by=signed_off_by.strip(),
            signed_off_at=timestamp,
            order_sha256=digest,
            core_count=computed_summary.core_count,
            added_root_count=computed_summary.added_root_count,
        ),
        scheduling_overrides=manifest.scheduling_overrides,
        order=list(manifest.order),
    )


def verify_order_sign_off(
    manifest: DeckOrder, *, require_signed: bool = True
) -> list[str]:
    """Verify `sign_off` completeness and exact `order_sha256` match against `manifest`."""
    errors: list[str] = []
    so = manifest.sign_off
    expected_sha = compute_order_sha256(manifest)
    computed_summary = manifest.compute_summary()

    if so.order_sha256 is not None and so.order_sha256 != expected_sha:
        errors.append(
            f"sign_off.order_sha256 mismatch: recorded {so.order_sha256}, computed {expected_sha}"
        )

    if require_signed:
        if not so.signed_off_by or not so.signed_off_by.strip():
            errors.append("sign_off.signed_off_by is missing")
        if not so.signed_off_at or not so.signed_off_at.strip():
            errors.append("sign_off.signed_off_at is missing")
        if not so.order_sha256:
            errors.append("sign_off.order_sha256 is missing")
        if so.core_count != computed_summary.core_count:
            errors.append(
                f"sign_off.core_count ({so.core_count}) != actual core_count ({computed_summary.core_count})"
            )
        if so.added_root_count != computed_summary.added_root_count:
            errors.append(
                f"sign_off.added_root_count ({so.added_root_count}) != actual added_root_count ({computed_summary.added_root_count})"
            )

    return errors


def _dump_order_yaml(manifest: DeckOrder) -> str:
    header_payload: dict[str, Any] = {
        "schema_version": manifest.schema_version,
        "policy": manifest.policy.to_dict(),
        "summary": manifest.summary.to_dict(),
        "sign_off": manifest.sign_off.to_dict(),
        "scheduling_overrides": manifest.scheduling_overrides.to_dict(),
    }
    header_yaml = yaml.safe_dump(
        header_payload,
        sort_keys=False,
        allow_unicode=True,
        width=100,
        default_flow_style=False,
    )
    if not manifest.order:
        return header_yaml + "order: []\n"
    order_lines = "\n".join(
        f"  {entry.to_flow_yaml_line()}" for entry in manifest.order
    )
    return f"{header_yaml}order:\n{order_lines}\n"


def load_order(path: Path = DEFAULT_ORDER_PATH) -> DeckOrder:
    """Load the Deck Order manifest from `deck/order.yaml`."""
    raw = _yaml_safe_load(Path(path).read_text(encoding="utf-8"))
    return DeckOrder.from_dict(raw)


def save_order(
    manifest: DeckOrder,
    path: Path = DEFAULT_ORDER_PATH,
    *,
    allow_overwrite: bool = False,
) -> Path:
    """Atomically write `deck/order.yaml`, enforcing the frozen-order guard (REQ-SRC-06)."""
    target = Path(path)
    if target.exists() and not allow_overwrite:
        raise FrozenOrderError(
            f"Deck Order already exists and is frozen at {target}. "
            "Pass allow_overwrite=True (or an explicit update flag) to overwrite."
        )
    _atomic_write_text(target, _dump_order_yaml(manifest))
    return target


# ---------------------------------------------------------------------------
# Strict Markup & Structural Validators (REQ-SRC-01..03, REQ-CARD-09,12,14)
# ---------------------------------------------------------------------------

_RAW_HTML_TAG_RE = re.compile(
    r"<(?:!--[\s\S]*?--|/?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*?)?/?)>"
)
_BOLD_SPAN_RE = re.compile(r"\*\*([^*]+?)\*\*")
_CANONICAL_KEY_RE = re.compile(r"^[^|\s][^|]*\|[^|\s][^|]*\|[^|]*$")


@dataclass(frozen=True)
class ValidationResult:
    """Result container for offline store and deck validators."""

    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


def find_raw_html_tags(text: str) -> list[str]:
    """Return all raw HTML tags or HTML comments found in `text`."""
    return _RAW_HTML_TAG_RE.findall(text)


def validate_no_raw_html(data: Any, path: str = "") -> list[str]:
    """Recursively verify zero raw HTML tags appear anywhere in a YAML-compatible structure."""
    errors: list[str] = []
    if isinstance(data, str):
        for tag in find_raw_html_tags(data):
            loc = path or "value"
            errors.append(f"{loc}: contains raw HTML tag {tag!r}")
    elif isinstance(data, Mapping):
        for k, v in data.items():
            key_str = str(k)
            sub_path = f"{path}.{key_str}" if path else key_str
            if isinstance(k, str):
                for tag in find_raw_html_tags(k):
                    errors.append(f"{sub_path}: key contains raw HTML tag {tag!r}")
            errors.extend(validate_no_raw_html(v, sub_path))
    elif isinstance(data, list | tuple):
        for idx, item in enumerate(data):
            sub_path = f"{path}[{idx}]" if path else f"[{idx}]"
            errors.extend(validate_no_raw_html(item, sub_path))
    return errors


def validate_markdown_syntax(text: str) -> list[str]:
    """Verify bold/italic Markdown (`**...**`, `*...*`, `__...__`, `_..._`) is strictly balanced."""
    errors: list[str] = []
    stack: list[tuple[str, int]] = []
    i = 0
    n = len(text)

    def _handle_token(tok: str, start_idx: int, end_idx: int) -> None:
        if stack and stack[-1][0] == tok:
            _, open_end = stack.pop()
            inner = text[open_end:start_idx]
            if not inner.strip():
                errors.append(f"empty Markdown span {tok!r} at index {start_idx}")
        elif any(item[0] == tok for item in stack):
            errors.append(
                f"improperly nested/crossed Markdown delimiter {tok!r} at index {start_idx}"
            )
            # Pop up to matching delimiter so subsequent tokens stay intelligible
            while stack and stack[-1][0] != tok:
                stack.pop()
            if stack:
                stack.pop()
        else:
            stack.append((tok, end_idx))

    while i < n:
        ch = text[i]
        if ch in {"*", "_"}:
            j = i
            while j < n and text[j] == ch:
                j += 1
            run_len = j - i
            if run_len >= 4:
                errors.append(
                    f"empty/excessive Markdown delimiter run {text[i:j]!r} at index {i}"
                )
            elif run_len == 3:
                single = ch
                double = ch * 2
                if stack and stack[-1][0] == single:
                    _handle_token(single, i, i + 1)
                    _handle_token(double, i + 1, j)
                else:
                    _handle_token(double, i, i + 2)
                    _handle_token(single, i + 2, j)
            elif run_len == 2:
                _handle_token(ch * 2, i, j)
            else:
                _handle_token(ch, i, j)
            i = j
        else:
            i += 1

    for tok, open_end in stack:
        errors.append(
            f"unterminated Markdown delimiter {tok!r} at index {open_end - len(tok)}"
        )
    return errors


def validate_plain_text_no_markdown(text: str) -> list[str]:
    """Reject any bold/italic Markdown markers or stray `*`/`_` delimiters in plain-text fields."""
    errors: list[str] = []
    if "**" in text or "__" in text or "*" in text or "_" in text:
        errors.append(
            f"stray Markdown delimiter (* or _) in plain-text field: {text!r}"
        )
    return errors


def markdown_bold_to_html(text: str) -> str:
    """Convert balanced Markdown `**word**` bolding to `<b>word</b>` with HTML-escaped text."""
    syntax_errs = validate_markdown_syntax(text)
    if syntax_errs:
        raise StoreValidationError(syntax_errs)
    parts: list[str] = []
    last = 0
    for match in _BOLD_SPAN_RE.finditer(text):
        parts.append(html.escape(text[last : match.start()], quote=False))
        parts.append(f"<b>{html.escape(match.group(1), quote=False)}</b>")
        last = match.end()
    parts.append(html.escape(text[last:], quote=False))
    return "".join(parts)


def strip_markdown_bold(text: str) -> str:
    """Strip Markdown `**word**` delimiters for TTS synthesis and plain-text comparison."""
    return _BOLD_SPAN_RE.sub(r"\1", text)


def validate_example_de_bolding(card: Card) -> list[str]:
    """Validate balanced Markdown and target-word `**...**` bolding in `card.example.de`."""
    errors: list[str] = []
    de = card.example.de
    md_errs = validate_markdown_syntax(de)
    if md_errs:
        return [f"{card.canonical_key}: example.de {err}" for err in md_errs]

    spans = [m.group(1).strip() for m in _BOLD_SPAN_RE.finditer(de)]
    if not spans:
        errors.append(
            f"{card.canonical_key}: example.de must bold the target word with **...**"
        )
        return errors

    is_sep = card.pos == "verb" and bool(card.morphology.get("separable"))
    sep_prefix = card.morphology.get("sep_prefix")
    if is_sep and isinstance(sep_prefix, str) and sep_prefix.strip():
        pref_low = sep_prefix.strip().lower()
        if len(spans) == 1:
            if pref_low not in spans[0].lower():
                errors.append(
                    f"{card.canonical_key}: separable verb example.de bolds only {spans[0]!r} "
                    f"without prefix {sep_prefix!r}"
                )
        elif len(spans) == 2:
            if not any(sp.lower() == pref_low for sp in spans):
                errors.append(
                    f"{card.canonical_key}: separable verb example.de has 2 bold spans {spans!r} "
                    f"but neither matches prefix {sep_prefix!r}"
                )
        else:
            errors.append(
                f"{card.canonical_key}: separable verb example.de has too many bold spans ({len(spans)})"
            )
    return errors


def validate_card(card: Card) -> list[str]:
    """Validate a typed `Card` instance against all Card Source invariants."""
    errors: list[str] = []
    key = card.canonical_key

    if not _CANONICAL_KEY_RE.match(key):
        errors.append(
            f"{key}: invalid canonical_key format (expected 'lemma|pos|disambiguator')"
        )
    else:
        k_lemma, k_pos, _ = key.split("|", 2)
        if k_lemma != card.lemma:
            errors.append(
                f"{key}: lemma {card.lemma!r} does not match canonical_key lemma {k_lemma!r}"
            )
        if k_pos != card.pos:
            errors.append(
                f"{key}: pos {card.pos!r} does not match canonical_key pos {k_pos!r}"
            )

    if not card.lemma.strip():
        errors.append(f"{key}: lemma must be non-empty")
    if not card.pos.strip():
        errors.append(f"{key}: pos must be non-empty")
    if not card.definition.strip():
        errors.append(f"{key}: definition must be non-empty")
    if not card.example.de.strip():
        errors.append(f"{key}: example.de must be non-empty")
    if not card.example.en.strip():
        errors.append(f"{key}: example.en must be non-empty")

    if card.story is not None:
        if not card.story.text.strip():
            errors.append(
                f"{key}: story.text must be non-empty when story block is present"
            )
        if not card.story.wiktionary_quote.strip():
            errors.append(
                f"{key}: story.wiktionary_quote must be non-empty when story block is present"
            )

    # Zero raw HTML across all fields
    errors.extend(validate_no_raw_html(card.to_dict(), path=key))

    # Markdown balance & target bolding in example.de
    if card.example.de.strip():
        errors.extend(validate_example_de_bolding(card))

    # Plain-text-only fields must have zero stray Markdown
    plain_checks: list[tuple[str, str | None]] = [
        ("definition", card.definition),
        ("example.en", card.example.en),
        ("story.text", card.story.text if card.story is not None else None),
        ("mnemonic", card.mnemonic),
        ("hook_vivid", card.hook_vivid),
        ("hook_gender", card.hook_gender),
        ("word_sub_hint", card.word_sub_hint),
        ("disambig_hint", card.disambig_hint),
    ]
    for field_name, val in plain_checks:
        if val:
            for err in validate_plain_text_no_markdown(val):
                errors.append(f"{key}: {field_name}: {err}")

    # Forbidden control characters across all three Memory Hook fields
    for hook_field, hook_val in (
        ("mnemonic", card.mnemonic),
        ("hook_vivid", card.hook_vivid),
        ("hook_gender", card.hook_gender),
    ):
        if hook_val and (
            "\ufffd" in hook_val
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in hook_val)
        ):
            errors.append(
                f"{key}: {hook_field} contains forbidden control/replacement character"
            )

    # Gender Anchor scope: singular der/die/das nouns only (no non-nouns, pl, or articleless proper nouns)
    if (card.hook_gender or "").strip():
        morph_gender = str((card.morphology or {}).get("gender") or "").strip()
        if (
            card.pos != "noun"
            or card.lemma in _ARTICLELESS_PROPER_NOUNS
            or morph_gender not in {"m", "f", "n"}
        ):
            errors.append(
                f"{key}: hook_gender is only allowed on singular der/die/das nouns "
                f"(got pos={card.pos!r}, gender={morph_gender!r})"
            )

    # Parts validation & Excluded Root invariants (REQ-CARD-09, REQ-CARD-12)
    has_excluded = False
    for idx, part in enumerate(card.parts):
        p_ctx = f"{key}.parts[{idx}]"
        if not part.text.strip():
            errors.append(f"{p_ctx}: text must be non-empty")
        if part.role not in VALID_PART_ROLES:
            errors.append(f"{p_ctx}: invalid role {part.role!r}")
        if part.role == "promotable" and (
            not part.ref or not _CANONICAL_KEY_RE.match(part.ref)
        ):
            errors.append(
                f"{p_ctx}: promotable part requires valid canonical_key 'ref'"
            )
        if part.role == "excluded":
            has_excluded = True
            if not part.gloss or not part.gloss.strip():
                errors.append(f"{p_ctx}: excluded root must have a non-blank gloss")
            if part.reason not in VALID_EXCLUDED_REASONS:
                errors.append(
                    f"{p_ctx}: excluded root requires valid reason in {sorted(VALID_EXCLUDED_REASONS)}"
                )
        if part.gloss:
            for err in validate_plain_text_no_markdown(part.gloss):
                errors.append(f"{p_ctx}.gloss: {err}")

    if has_excluded and card.story is None:
        errors.append(
            f"{key}: card with excluded root must include a non-empty coupled story block"
        )

    for lf in card.locked_fields:
        if not lf.strip():
            errors.append(f"{key}: locked_fields contains an empty path")

    return errors


def validate_card_dict(canonical_key: str, raw: Mapping[str, Any]) -> list[str]:
    """Validate a raw YAML card mapping before/after coercion into `Card`."""
    if not isinstance(raw, Mapping):
        return [f"{canonical_key}: card entry must be a mapping"]

    errors: list[str] = []
    for forbidden in sorted(FORBIDDEN_CARD_ORDER_FIELDS):
        if forbidden in raw:
            errors.append(
                f"{canonical_key}: forbidden queue-ordering field '{forbidden}' in Card Source"
            )

    errors.extend(validate_no_raw_html(raw, path=canonical_key))

    try:
        card = Card.from_dict(canonical_key, raw)
    except StoreValidationError as exc:
        errors.extend(exc.errors)
        return errors

    # Avoid duplicating HTML errors already gathered from raw dict
    card_errs = [e for e in validate_card(card) if "contains raw HTML tag" not in e]
    errors.extend(card_errs)
    return errors


def validate_cards_dir(cards_dir: Path = DEFAULT_CARDS_DIR) -> ValidationResult:
    """Validate all Card Source YAML shards in `cards_dir` offline."""
    root = Path(cards_dir)
    if not root.exists():
        return ValidationResult([f"Cards directory does not exist: {root}"])

    errors: list[str] = []
    seen_keys: dict[str, str] = {}
    yaml_files = sorted(root.glob("*.yaml"))
    if not yaml_files:
        return ValidationResult([f"No shard YAML files found in {root}"])

    for path in yaml_files:
        stem = path.stem
        if stem not in SHARD_LETTER_SET:
            errors.append(
                f"{path.name}: unexpected shard filename (expected a.yaml-z.yaml)"
            )
            continue
        raw = _yaml_safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, Mapping):
            errors.append(f"{path.name}: top-level YAML document must be a mapping")
            continue
        if raw.get("schema_version") != CARD_SCHEMA_VERSION:
            errors.append(
                f"{path.name}: schema_version must be {CARD_SCHEMA_VERSION}, got {raw.get('schema_version')!r}"
            )
        cards_raw = raw.get("cards")
        if not isinstance(cards_raw, Mapping):
            errors.append(f"{path.name}: 'cards' must be a mapping")
            continue

        keys = [str(k) for k in cards_raw]
        if keys != sorted(keys):
            errors.append(
                f"{path.name}: cards must be sorted deterministically by canonical_key"
            )

        for key, card_data in cards_raw.items():
            key_s = str(key)
            if key_s in seen_keys:
                errors.append(
                    f"{path.name}: duplicate canonical_key {key_s!r} (also in {seen_keys[key_s]})"
                )
            else:
                seen_keys[key_s] = path.name
            try:
                expected_letter = shard_letter_for_key(key_s)
            except ValueError as exc:
                errors.append(f"{path.name}: {key_s}: {exc}")
            else:
                if expected_letter != stem:
                    errors.append(
                        f"{path.name}: {key_s} belongs in shard '{expected_letter}.yaml', not '{path.name}'"
                    )
            errors.extend(validate_card_dict(key_s, card_data))

    return ValidationResult(errors)


def build_effective_edges(
    manifest: DeckOrder,
    cards: Mapping[str, Card],
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Build `(prereqs_by_key, dependents_by_key)` from `card.parts` minus `scheduling_overrides`."""
    overridden = manifest.scheduling_overrides.overridden_edge_set()
    prereqs_by_key: dict[str, list[str]] = {entry.key: [] for entry in manifest.order}
    dependents_by_key: dict[str, list[str]] = {
        entry.key: [] for entry in manifest.order
    }

    for entry in manifest.order:
        card = cards.get(entry.key)
        if card is None:
            continue
        seen: set[str] = set()
        for part in card.parts:
            if part.role != "promotable" or not part.ref:
                continue
            ref = part.ref
            if ref == entry.key or ref in seen or (entry.key, ref) in overridden:
                continue
            seen.add(ref)
            prereqs_by_key[entry.key].append(ref)
            if ref in dependents_by_key:
                dependents_by_key[ref].append(entry.key)

    return prereqs_by_key, dependents_by_key


def _compute_dag_depths(
    prereqs_by_key: Mapping[str, list[str]],
) -> tuple[dict[str, int], list[str]]:
    """Compute effective DAG depth per node (0 for root with no prereqs) and report any cycle."""
    memo: dict[str, int] = {}
    visiting: set[str] = set()
    cycle_errors: list[str] = []

    def _depth(node: str) -> int:
        if node in memo:
            return memo[node]
        if node in visiting:
            cycle_errors.append(
                f"Effective prerequisite graph contains a cycle involving {node!r}"
            )
            return 0
        visiting.add(node)
        best = 0
        for p in prereqs_by_key.get(node, []):
            if p in prereqs_by_key:
                best = max(best, 1 + _depth(p))
        visiting.remove(node)
        memo[node] = best
        return best

    for key in prereqs_by_key:
        _depth(key)
    return memo, cycle_errors


def validate_order(
    manifest: DeckOrder,
    cards: Mapping[str, Card] | None = None,
    *,
    require_sign_off: bool = False,
    early_depth_cutoff: int = 300,
) -> ValidationResult:
    """Validate Deck Order structure, sign-off, A1 Floor, Lead Time >= 80, topology, and depth caps."""
    errors: list[str] = []

    if manifest.schema_version != ORDER_SCHEMA_VERSION:
        errors.append(
            f"order.schema_version must be {ORDER_SCHEMA_VERSION}, got {manifest.schema_version!r}"
        )

    pos_by_key: dict[str, int] = {}
    entry_by_key: dict[str, OrderEntry] = {}
    for pos, entry in enumerate(manifest.order, start=1):
        if entry.key in pos_by_key:
            errors.append(
                f"Duplicate key in Deck Order: {entry.key!r} (pos #{pos_by_key[entry.key]} and #{pos})"
            )
        else:
            pos_by_key[entry.key] = pos
            entry_by_key[entry.key] = entry

        if entry.origin not in VALID_ORIGINS:
            errors.append(f"pos #{pos} ({entry.key}): invalid origin {entry.origin!r}")
        elif entry.origin in {"core", "pulled_forward"}:
            if entry.freq_rank is None or entry.freq_rank < 1:
                errors.append(
                    f"pos #{pos} ({entry.key}): origin {entry.origin!r} requires freq_rank >= 1"
                )
        elif entry.origin == "added_root":
            if entry.freq_rank is not None:
                errors.append(
                    f"pos #{pos} ({entry.key}): origin 'added_root' must have freq_rank: null"
                )
            if entry.lemma_rank is None or entry.lemma_rank < 1:
                errors.append(
                    f"pos #{pos} ({entry.key}): origin 'added_root' requires lemma_rank >= 1"
                )

        # REQ-ROOT-07 / ADR-0002: A1 Floor (#0001..#a1_floor) must have zero promoted/added roots
        if pos <= manifest.policy.a1_floor and entry.origin in {
            "pulled_forward",
            "added_root",
        }:
            errors.append(
                f"A1 Floor violation at #{pos:04d}: {entry.key} has origin {entry.origin!r} "
                f"inside 1..{manifest.policy.a1_floor}"
            )

    expected_summary = manifest.compute_summary()
    if manifest.summary != expected_summary:
        errors.append(
            f"summary mismatch: recorded {manifest.summary.to_dict()}, "
            f"computed {expected_summary.to_dict()}"
        )

    errors.extend(verify_order_sign_off(manifest, require_signed=require_sign_off))

    if cards is not None:
        order_keys = set(pos_by_key.keys())
        card_keys = set(cards.keys())
        for missing in sorted(order_keys - card_keys):
            errors.append(f"Deck Order key missing from Card Source: {missing}")
        for orphan in sorted(card_keys - order_keys):
            errors.append(f"Card Source key absent from Deck Order: {orphan}")

        prereqs_by_key, _ = build_effective_edges(manifest, cards)
        for entry in manifest.order:
            dep_pos = pos_by_key[entry.key]
            for prereq_key in prereqs_by_key.get(entry.key, []):
                prereq_pos = pos_by_key.get(prereq_key)
                if prereq_pos is None:
                    errors.append(
                        f"#{dep_pos:04d} ({entry.key}): promotable part ref {prereq_key!r} absent from Deck Order"
                    )
                    continue
                if prereq_pos >= dep_pos:
                    errors.append(
                        f"Topological inversion: {entry.key} (#{dep_pos:04d}) depends on "
                        f"{prereq_key} (#{prereq_pos:04d})"
                    )
                    continue
                prereq_entry = entry_by_key[prereq_key]
                lead = dep_pos - prereq_pos
                if (
                    prereq_entry.origin in {"pulled_forward", "added_root"}
                    and lead < manifest.policy.min_lead_time
                ):
                    errors.append(
                        f"Lead Time violation: {prereq_key} (#{prereq_pos:04d}, {prereq_entry.origin}) -> "
                        f"{entry.key} (#{dep_pos:04d}) has lead +{lead} < {manifest.policy.min_lead_time}"
                    )

        depths, cycle_errs = _compute_dag_depths(prereqs_by_key)
        errors.extend(cycle_errs)
        for key, depth in depths.items():
            pos = pos_by_key[key]
            if (
                manifest.policy.a1_floor < pos <= early_depth_cutoff
                and depth > manifest.policy.max_depth_early
            ):
                errors.append(
                    f"Early DAG depth violation at #{pos:04d} ({key}): depth {depth} > {manifest.policy.max_depth_early}"
                )
            elif depth > manifest.policy.max_depth_deck:
                errors.append(
                    f"Deck DAG depth violation at #{pos:04d} ({key}): depth {depth} > {manifest.policy.max_depth_deck}"
                )

    return ValidationResult(errors)


def validate_deck(
    cards_dir: Path = DEFAULT_CARDS_DIR,
    order_path: Path = DEFAULT_ORDER_PATH,
    *,
    require_sign_off: bool = False,
) -> ValidationResult:
    """Validate both Card Source (`deck/cards/*.yaml`) and Deck Order (`deck/order.yaml`) together."""
    errors: list[str] = []
    cards_res = validate_cards_dir(cards_dir)
    errors.extend(cards_res.errors)

    order_file = Path(order_path)
    if not order_file.exists():
        errors.append(f"Deck Order file does not exist: {order_file}")
        return ValidationResult(errors)

    try:
        manifest = load_order(order_file)
    except StoreValidationError as exc:
        errors.extend(exc.errors)
        return ValidationResult(errors)

    cards = load_cards(cards_dir) if cards_res.ok else None
    order_res = validate_order(manifest, cards, require_sign_off=require_sign_off)
    errors.extend(order_res.errors)
    return ValidationResult(errors)


# ---------------------------------------------------------------------------
# Denormalized Inspection & Rich Rendering (`inspect-order`, REQ-ROOT-12)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InspectRow:
    """Denormalized Deck Order row joining queue position, card display word, and edges."""

    position: int
    key: str
    display: str
    origin: str  # core | pulled_forward | added_root
    freq_rank: int | None
    lemma_rank: int | None
    dependents: tuple[tuple[str, str, int], ...]  # (key, display_word, dep_pos)
    prereqs: tuple[tuple[str, str, int], ...]  # (key, display_word, prereq_pos)


def build_inspect_rows(
    manifest: DeckOrder,
    cards: Mapping[str, Card],
) -> list[InspectRow]:
    """Join Deck Order entries with Card Source display words and effective dependency edges."""
    pos_by_key = manifest.position_map()
    prereqs_by_key, dependents_by_key = build_effective_edges(manifest, cards)

    def _display(k: str) -> str:
        c = cards.get(k)
        return c.display_word if c is not None else k.split("|", 1)[0]

    rows: list[InspectRow] = []
    for pos, entry in enumerate(manifest.order, start=1):
        deps = tuple(
            sorted(
                (
                    (dk, _display(dk), pos_by_key[dk])
                    for dk in dependents_by_key.get(entry.key, [])
                    if dk in pos_by_key
                ),
                key=lambda x: x[2],
            )
        )
        prereqs = tuple(
            sorted(
                (
                    (pk, _display(pk), pos_by_key[pk])
                    for pk in prereqs_by_key.get(entry.key, [])
                    if pk in pos_by_key
                ),
                key=lambda x: x[2],
            )
        )
        rows.append(
            InspectRow(
                position=pos,
                key=entry.key,
                display=_display(entry.key),
                origin=entry.origin,
                freq_rank=entry.freq_rank,
                lemma_rank=entry.lemma_rank,
                dependents=deps,
                prereqs=prereqs,
            )
        )
    return rows


def _origin_badge(origin: str) -> Any:
    from rich.text import Text

    if origin == "pulled_forward":
        return Text("pulled", style="bold cyan")
    if origin == "added_root":
        return Text("added", style="bold magenta")
    return Text("core", style="dim")


def _lead_style(lead: int, min_lead: int) -> str:
    if lead < min_lead:
        return "bold red"
    if lead <= min_lead + 10:
        return "bold yellow"
    return "green"


def _row_has_violation(row: InspectRow, policy: OrderPolicy) -> bool:
    if row.position <= policy.a1_floor and row.origin in {
        "pulled_forward",
        "added_root",
    }:
        return True
    for _, _, dep_pos in row.dependents:
        lead = dep_pos - row.position
        if lead <= 0:
            return True
        if (
            row.origin in {"pulled_forward", "added_root"}
            and lead < policy.min_lead_time
        ):
            return True
    return False


def render_key_lineage(
    console: Any,
    row: InspectRow,
    policy: OrderPolicy,
) -> None:
    """Render a Rich Tree panel showing prerequisites and dependent compounds for one canonical_key."""
    from rich.panel import Panel
    from rich.tree import Tree

    rank_lbl = (
        f"#{row.freq_rank:,}"
        if row.freq_rank is not None
        else f"~{row.lemma_rank:,}"
        if row.lemma_rank
        else "n/a"
    )
    tree = Tree(
        f"[bold white]#{row.position:04d} {row.display}[/bold white] "
        f"[dim]({row.key} · {row.origin} · freq {rank_lbl})[/dim]"
    )

    if row.prereqs:
        prereq_branch = tree.add("[bold yellow]Prerequisites[/bold yellow]")
        for pk, p_disp, p_pos in row.prereqs:
            lead = row.position - p_pos
            style = _lead_style(lead, policy.min_lead_time)
            mark = " ✗" if lead <= 0 else ""
            prereq_branch.add(
                f"[white]{p_disp}[/white] [dim]#{p_pos:04d} ({pk})[/dim]  "
                f"[{style}]lead +{lead}{mark}[/{style}]"
            )

    dep_branch = tree.add("[bold cyan]Dependent Compounds[/bold cyan]")
    if row.dependents:
        for dk, d_disp, d_pos in row.dependents:
            lead = d_pos - row.position
            req = (
                policy.min_lead_time
                if row.origin in {"pulled_forward", "added_root"}
                else 1
            )
            style = _lead_style(lead, req)
            mark = " ✗" if lead < req else ""
            dep_branch.add(
                f"[white]{d_disp}[/white] [dim]#{d_pos:04d} ({dk})[/dim]  "
                f"[{style}]lead +{lead}{mark}[/{style}]"
            )
    else:
        dep_branch.add("[dim](none)[/dim]")

    console.print(
        Panel(tree, title="[bold]Root Lineage View[/bold]", border_style="cyan")
    )


def render_inspect_order(
    console: Any,
    manifest: DeckOrder,
    cards: Mapping[str, Card],
    *,
    with_compounds: bool = False,
    origin: str = "all",
    key: str | None = None,
    violations_only: bool = False,
    limit: int = 0,
    order_label: str = "deck/order.yaml",
) -> int:
    """Render `anki-german inspect-order` Rich summary + table (or `--key` lineage tree).

    Returns the number of detected ordering/A1-floor violations (or raises `KeyError` if `--key` is absent).
    """
    from rich import box
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    all_rows = build_inspect_rows(manifest, cards)
    policy = manifest.policy

    if key is not None:
        match = next((r for r in all_rows if r.key == key), None)
        if match is None:
            raise KeyError(key)
        render_key_lineage(console, match, policy)
        return 1 if _row_has_violation(match, policy) else 0

    a1_roots = sum(
        1
        for r in all_rows
        if r.position <= policy.a1_floor
        and r.origin in {"pulled_forward", "added_root"}
    )
    lead_violations = 0
    min_lead_seen: int | None = None
    for r in all_rows:
        if r.origin not in {"pulled_forward", "added_root"}:
            continue
        for _, _, dep_pos in r.dependents:
            lead = dep_pos - r.position
            min_lead_seen = lead if min_lead_seen is None else min(min_lead_seen, lead)
            if lead < policy.min_lead_time:
                lead_violations += 1

    total_violations = a1_roots + lead_violations
    summary = manifest.compute_summary()
    status_color = "red" if total_violations else "green"
    status_label = (
        f"FAIL ({total_violations} violation{'s' if total_violations != 1 else ''})"
        if total_violations
        else "PASS (0 violations)"
    )
    a1_color = "red" if a1_roots else "green"
    a1_label = f"{a1_roots} roots ✗" if a1_roots else "0 roots"
    min_lead_str = f"+{min_lead_seen}" if min_lead_seen is not None else "n/a"
    title = (
        "[bold]anki-german inspect-order --with-compounds[/bold]"
        if with_compounds
        else "[bold]anki-german inspect-order[/bold]"
    )

    console.print(
        Panel(
            f"[bold]Deck Order:[/bold] {order_label}  ·  "
            f"[bold]Total:[/bold] {summary.total_count:,} "
            f"({summary.core_count:,} Core + {summary.added_root_count:,} Added Roots, "
            f"{summary.pulled_forward_count:,} Pulled Forward)\n"
            f"[bold]A1 Floor (#0001–#{policy.a1_floor:04d}):[/bold] [{a1_color}]{a1_label}[/{a1_color}]  ·  "
            f"[bold]Min Lead Time:[/bold] [{status_color}]{min_lead_str}[/{status_color}] "
            f"(req >= +{policy.min_lead_time})  ·  "
            f"[bold]Status:[/bold] [{status_color}]{status_label}[/{status_color}]",
            title=title,
            border_style="cyan",
            padding=(0, 1),
        )
    )

    rows = all_rows
    if with_compounds:
        rows = [
            r
            for r in rows
            if r.origin in {"pulled_forward", "added_root"} or r.dependents
        ]
    if origin != "all":
        rows = [r for r in rows if r.origin == origin]
    if violations_only:
        rows = [r for r in rows if _row_has_violation(r, policy)]
    if limit > 0:
        rows = rows[:limit]

    if with_compounds:
        table = Table(
            box=box.SIMPLE_HEAVY, show_lines=False, pad_edge=False, expand=True
        )
        table.add_column("Pos", style="bold", justify="right", width=8, no_wrap=True)
        table.add_column("Origin", width=7, no_wrap=True)
        table.add_column("Root", style="bold white", width=18, no_wrap=True)
        table.add_column("Rank", justify="right", style="dim", width=8, no_wrap=True)
        table.add_column("Min Lead", justify="right", width=10, no_wrap=True)
        table.add_column("Dependent Compounds (Pos, Lead Time)", ratio=1)

        for r in rows:
            a1_bad = r.position <= policy.a1_floor and r.origin in {
                "pulled_forward",
                "added_root",
            }
            pos_text = Text(
                f"#{r.position:04d}", style="bold red" if a1_bad else "bold"
            )
            if a1_bad:
                pos_text.append(" ✗", style="bold red")

            rank_str = (
                f"#{r.freq_rank:,}"
                if r.freq_rank is not None
                else (f"~{r.lemma_rank:,}" if r.lemma_rank is not None else "—")
            )
            req_lead = (
                policy.min_lead_time
                if r.origin in {"pulled_forward", "added_root"}
                else 1
            )
            if r.dependents:
                min_lead = min(dep_pos - r.position for _, _, dep_pos in r.dependents)
                lead_text = Text(f"+{min_lead}", style=_lead_style(min_lead, req_lead))
                if min_lead < req_lead:
                    lead_text.append(" ✗", style="bold red")
            else:
                lead_text = Text("—", style="dim")

            dep_chunks = Text()
            shown = r.dependents[:4]
            for idx, (_, word, dep_pos) in enumerate(shown):
                lead = dep_pos - r.position
                if idx:
                    dep_chunks.append("  ·  ", style="dim")
                dep_chunks.append(word, style="white")
                dep_chunks.append(f" (#{dep_pos:04d}, ", style="dim")
                dep_chunks.append(f"+{lead}", style=_lead_style(lead, req_lead))
                if lead < req_lead:
                    dep_chunks.append(" ✗", style="bold red")
                dep_chunks.append(")", style="dim")
            if len(r.dependents) > len(shown):
                dep_chunks.append(
                    f"  +{len(r.dependents) - len(shown)} more", style="dim italic"
                )

            table.add_row(
                pos_text,
                _origin_badge(r.origin),
                r.display,
                rank_str,
                lead_text,
                dep_chunks,
            )

        console.print(table)
    else:
        table = Table(
            box=box.SIMPLE_HEAVY, show_lines=False, pad_edge=False, expand=True
        )
        table.add_column("Pos", style="bold", justify="right", width=8, no_wrap=True)
        table.add_column("Origin", width=7, no_wrap=True)
        table.add_column("Word", style="bold white", width=18, no_wrap=True)
        table.add_column("Canonical Key", style="dim", ratio=1)
        table.add_column("Rank", justify="right", style="dim", width=8, no_wrap=True)
        table.add_column("Deps", justify="right", width=6, no_wrap=True)

        for r in rows:
            rank_str = (
                f"#{r.freq_rank:,}"
                if r.freq_rank is not None
                else (f"~{r.lemma_rank:,}" if r.lemma_rank is not None else "—")
            )
            table.add_row(
                f"#{r.position:04d}",
                _origin_badge(r.origin),
                r.display,
                r.key,
                rank_str,
                str(len(r.dependents)),
            )

        console.print(table)

    return total_violations
