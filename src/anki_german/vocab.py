"""Build a clean-room, case-preserving 5,000-word German lexicon from wordfreq + Leipzig Corpora + Wiktionary v2."""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from wordfreq import top_n_list, zipf_frequency

from anki_german.wiktionary import (
    CORE_CONTRACTIONS,
    WiktionaryEntry,
    WiktionaryIndex,
    format_adj_sub,
    format_display_word,
    format_noun_sub,
    render_case_table_html,
    render_verb_table_html,
)

# Valid modern German word token (min length 2; allows standard loanword accents and internal single hyphens)
_GERMAN_WORD_RE = re.compile(
    r"^[A-Za-zÄÖÜäöüßÉÈÊÀÁÂéèêàáâîïôûç]"
    r"(?:[A-Za-zÄÖÜäöüßÉÈÊÀÁÂéèêàáâîïôûç]|-(?=[A-Za-zÄÖÜäöüßÉÈÊÀÁÂéèêàáâîïôûç]))+$"
)

_EXCLUDED_POS = frozenset(
    {
        "name",
        "prefix",
        "suffix",
        "affix",
        "interfix",
        "infix",
        "circumfix",
        "character",
        "punct",
        "symbol",
        "letter",
        "phrase",
        "proverb",
        "abbrev",
        "romanization",
        "combining_form",
    }
)

# Approved proper-noun carve-outs (REQ-VOC-02 / Q4):
# 5 major countries/continents + 6 common-noun languages + 2 calendar holidays (zero cities)
_ALLOWED_NAMES = frozenset(
    {
        "Deutsch",
        "Englisch",
        "Französisch",
        "Spanisch",
        "Italienisch",
        "Russisch",
        "Deutschland",
        "Österreich",
        "Schweiz",
        "Europa",
        "Amerika",
        "Weihnachten",
        "Ostern",
    }
)

# Commercial brands & metonymic product trademarks excluded under REQ-VOC-02 / F03(a)
_EXCLUDED_BRAND_LEMMAS = frozenset(
    {
        "Telekom",
        "Mercedes",
        "Opel",
        "Audi",
        "Volkswagen",
        "Samsung",
        "Android",
        "Sony",
        "Tesla",
    }
)

# Sub-national city/state demonyms inflated by news toponymic adjectives (REQ-VOC-02 / F03(b))
# National/continental demonyms (Amerikaner, Franzose, Schweizer, etc.) are explicitly retained!
_EXCLUDED_CITY_STATE_DEMONYMS = frozenset(
    {
        "Berliner",
        "Wiener",
        "Hamburger",
        "Bayer",
        "Münchner",
        "Frankfurter",
        "Kölner",
        "Leipziger",
        "Stuttgarter",
        "Düsseldorfer",
        "Bremer",
        "Thüringer",
        "Hesse",
        "Salzburger",
        "Pariser",
        "Bonner",
        "Dresdner",
        "Londoner",
        "Zürcher",
        "Mainzer",
        "Augsburger",
        "Dortmunder",
        "Nürnberger",
        "Tiroler",
        "Kieler",
    }
)

# Nonstandard spellings, English-token collisions, and regional/non-Bundesdeutsch currencies (F05)
_EXCLUDED_NONSTANDARD_LEMMAS = frozenset(
    {
        "nochmal",
        "ma",
        "My",
        "gezeichnet",
        "Franken",
        "Klub",
    }
)

# Crude-slang/derogatory headwords (F20) & Classroom-Safe PG exclusions (REQ-VOC-09 / Q5)
_EXCLUDED_PG_AND_SLANG_LEMMAS = frozenset(
    {
        "geil",
        "Bernd",
        "festen",
        "ma",
        "Weib",
        "Knast",
        "Johannes",
        "Vergewaltigung",
        "Selbstmord",
        "vergewaltigen",
    }
)

# Deterministic REQ-VOC-08 / REQ-VOC-09 secondary gloss sanitizer patterns
_VULGAR_OR_NON_PG_GLOSS_RE = re.compile(
    r"\b(?:fuck(?:ing|ed|er)?|shit(?:ty)?|bullshit|crap|dick(?:head)?|"
    r"cunt|pussy|whore|slut|bitch|bastard|asshole|arsehole|turd|fellate|fellatio|"
    r"oral sex|cunnilingus|penis|scrotum|testicle|vulva|vagina|salacious|"
    r"orgasm|erection|sod|damn|poop|defecate|cocaine|weed|stoned|"
    r"hammered|Nazischwein|woman,\s*broad|slammer|prostitution|allochthonous|"
    r"dope\s*\(narcotic|dope,\s*rad|most often derogatory|"
    r"extremely strong insult|commit suicide|spank someone)\b",
    re.IGNORECASE,
)
_COCK_GLOSS_RE = re.compile(r"\bcock\b", re.IGNORECASE)
_HORNY_GLOSS_RE = re.compile(r"\bhorny\b", re.IGNORECASE)
_PRICK_GLOSS_RE = re.compile(r"\bprick\b", re.IGNORECASE)
_PRICK_BENIGN_RE = re.compile(
    r"\b(?:sting|poke|stab|thorn|needle|pin|ears|prick up)\b", re.IGNORECASE
)
_VULGAR_LABEL_RE = re.compile(r"\bvulgar\b", re.IGNORECASE)
_CLINICAL_GLOSS_EXEMPT_LEMMAS = frozenset({"Samen", "Stuhl", "Cannabis"})
_ARCHITECTURAL_ERECTION_LEMMAS = frozenset({"Aufstellung", "Errichtung"})

# Targeted clinical/primary gloss replacements where Wiktionary's only clean gloss is imprecise (F21)
_PRIMARY_GLOSS_FIXES: dict[str, tuple[str, str]] = {
    "Holocaust": ("a holocaust", "the Holocaust"),
}

# Preferred gloss reordering for entries where Wiktionary puts an obscure sense ahead of the everyday meaning
_PREFERRED_GLOSS_FIRST_SUBSTR: dict[str, str] = {
    "Schneider": "tailor",
}

# Rare/niche proper-name & English-word homographs whose frequency comes from names/English (F06(a))
_EXCLUDED_PROPER_NAME_ENGLISH_HOMOGRAPHS = frozenset(
    {
        "Klaus",
        "Johannes",
        "Horst",
        "Bernd",
        "Benjamin",
        "Henry",
        "Kai",
        "Boy",
        "Don",
        "Bob",
        "Charlotte",
        "Dietrich",
        "Hugo",
        "Beck",
        "Van",
        "Meier",
        "Köhler",
        "Springer",
        "Rom",
        "Münster",
        "Kiel",
        "Baden",
        "Real",
        "Siemens",
        "Werder",
        "Mars",
        "Manchester",
        "Konstanz",
        "German",
        "Tesla",
        "Harz",
    }
)

# Guardrail #6: Everyday German occupations/nouns that also occur as common surnames — keep, gently discount
_EVERYDAY_SURNAME_COMMON_NOUNS = frozenset(
    {
        "Müller",
        "Fischer",
        "Bauer",
        "Koch",
        "Schneider",
        "Weber",
        "Schäfer",
        "Zimmermann",
        "Kohl",
    }
)

# Proper-name gloss cues indicating a Wiktionary pos='name' entry is a given name/place/club
# (never reject solely on 'surname' since everyday German nouns like Sonntag/Herbst/Bäcker are surnames)
_PROPER_NAME_COLLISION_CUES = (
    "given name",
    "a city in",
    "a town in",
    "a municipality",
    "a village in",
    "a river in",
    "a region in",
    "a district",
    "football club",
)

# Capitalized forms whose corpus probability is overwhelmingly sentence-initial lowercase usage (F10)
_SENTENCE_INITIAL_FOLD_TO_LOWER = frozenset(
    {
        "Hallo",
        "Nein",
        "Ja",
        "Ach",
        "Danke",
        "Tschüss",
        "Oh",
        "Na",
        "Hey",
        "Somit",
        "Leider",
        "Heute",
        "Gestern",
        "Niemand",
        "All",
        "Super",
        "Rund",
        "Gerade",
        "Laut",
        "Trotz",
        "Hast",
        "Los",
        "Werden",
        "Haben",
        "Null",
        "Eins",
        "Zwei",
        "Drei",
        "Vier",
        "Fünf",
        "Sechs",
        "Sieben",
        "Acht",
        "Neun",
        "Zehn",
        "Elf",
        "Zwölf",
        "Hundert",
        "Tausend",
    }
)

# Genuine standalone nouns whose surface collides with another noun's plural (F07)
_STANDALONE_NOUN_PLURAL_ALLOWLIST = frozenset(
    {
        "Kosten",
        "Eltern",
        "Leute",
        "Ferien",
        "Möbel",
        "Daten",
        "Mittel",
        "Zeichen",
        "Wesen",
        "Zimmer",
        "Fenster",
        "Messer",
        "Wasser",
        "Wetter",
        "Feuer",
        "Alter",
        "Lager",
        "Opfer",
        "Muster",
        "Rätsel",
        "Spiegel",
        "Flügel",
        "Schlüssel",
        "Vogel",
        "Apfel",
        "Mantel",
        "Garten",
        "Boden",
        "Laden",
        "Wagen",
        "Schaden",
        "Graben",
        "Hafen",
        "Ofen",
        "Bogen",
        "Magen",
        "Kragen",
        "Faden",
        "Fakten",
        "Schulden",
        "Trümmer",
        "Geschwister",
        "Lebensmittel",
        "Medikamente",
        "Finanzen",
        "Streitkräfte",
        "Norden",
        "Süden",
        "Osten",
        "Westen",
        "Reifen",
    }
)

# Lexicalized comparatives/ordinals/determiners that should stay standalone (not fold into base adj/num)
_LEXICALIZED_COMPARATIVES_AND_ORDINALS = frozenset(
    {
        "weiter",
        "früher",
        "später",
        "mehr",
        "weniger",
        "eher",
        "lieber",
        "erst",
        "erste",
        "zweite",
        "dritte",
        "letzte",
        "nächste",
        "meist",
        "anderer",
        "einzeln",
        "eigen",
        "selbst",
        "alle",
        "einige",
    }
)

# Explicit clean-room A1 Closed-Set Core Inclusion Floor (REQ-VOC-05 / F13):
# Guarantees 100% presence & dominant POS of all 11 closed grammatical/lexical A1 sets
# (needed because news corpora render numerals >= 13 as digits and undercount basic colors).
_A1_CLOSED_SET_FLOOR: frozenset[str] = frozenset(
    {
        # 12 Months
        "Januar",
        "Februar",
        "März",
        "April",
        "Mai",
        "Juni",
        "Juli",
        "August",
        "September",
        "Oktober",
        "November",
        "Dezember",
        # 7 Weekdays
        "Montag",
        "Dienstag",
        "Mittwoch",
        "Donnerstag",
        "Freitag",
        "Samstag",
        "Sonntag",
        # 4 Seasons
        "Frühling",
        "Sommer",
        "Herbst",
        "Winter",
        # Numbers 0-20
        "null",
        "eins",
        "zwei",
        "drei",
        "vier",
        "fünf",
        "sechs",
        "sieben",
        "acht",
        "neun",
        "zehn",
        "elf",
        "zwölf",
        "dreizehn",
        "vierzehn",
        "fünfzehn",
        "sechzehn",
        "siebzehn",
        "achtzehn",
        "neunzehn",
        "zwanzig",
        # Tens 30-90, 100, 1000
        "dreißig",
        "vierzig",
        "fünfzig",
        "sechzig",
        "siebzig",
        "achtzig",
        "neunzig",
        "hundert",
        "tausend",
        # 11 Basic Colors
        "rot",
        "blau",
        "grün",
        "gelb",
        "schwarz",
        "weiß",
        "grau",
        "braun",
        "orange",
        "rosa",
        "lila",
        # 2 Articles
        "der",
        "ein",
        # 17 Core Pronouns
        "ich",
        "du",
        "er",
        "sie",
        "es",
        "wir",
        "ihr",
        "Sie",
        "man",
        "sich",
        "wer",
        "was",
        "jemand",
        "niemand",
        "etwas",
        "nichts",
        "alles",
        # 14 Core Determiners
        "kein",
        "mein",
        "dein",
        "sein",
        "unser",
        "euer",
        "Ihr",
        "dieser",
        "jeder",
        "welcher",
        "all",
        "alle",
        "einige",
        # 27 Core Prepositions
        "in",
        "an",
        "auf",
        "mit",
        "von",
        "zu",
        "für",
        "über",
        "unter",
        "vor",
        "nach",
        "bei",
        "aus",
        "um",
        "durch",
        "gegen",
        "ohne",
        "bis",
        "seit",
        "während",
        "wegen",
        "trotz",
        "zwischen",
        "neben",
        "hinter",
        "ab",
        "entlang",
        # 6 Modal Verbs
        "können",
        "müssen",
        "wollen",
        "sollen",
        "dürfen",
        "mögen",
    }
)

# Clean-room universal elementary-German thematic vocabulary floor (REQ-VOC-06 / Q2):
# Concrete daily-life words (food, household, clothing, family, school, transit, weather,
# calendar/spatial adverbs, everyday routines & split separable verbs) that general news/web
# corpora systematically undercount relative to bureaucratic/financial/political compounds.
_EVERYDAY_LEARNER_CORE: frozenset[str] = frozenset(
    {
        # 1. Calendar, time-of-day, weekday & frequency adverbs
        "montags",
        "dienstags",
        "mittwochs",
        "donnerstags",
        "freitags",
        "samstags",
        "sonntags",
        "morgens",
        "vormittags",
        "mittags",
        "nachmittags",
        "abends",
        "nachts",
        "vorgestern",
        "übermorgen",
        "einmal",
        "zweimal",
        "dreimal",
        "viermal",
        "Neujahr",
        "Wochentag",
        "Arbeitstag",
        "Werktag",
        "lange",
        "minus",
        "viertel",
        # 2. Spatial & directional adverbs + cardinal directions
        "geradeaus",
        "nebenan",
        "drinnen",
        "draußen",
        "drüben",
        "nirgends",
        "woher",
        "wohin",
        "vorwärts",
        "rückwärts",
        "Norden",
        "Süden",
        "Osten",
        "Westen",
        # 3. Everyday food, fruit, vegetables, drinks & kitchen/tableware
        "Banane",
        "Birne",
        "Zitrone",
        "Orange",
        "Tomate",
        "Kartoffel",
        "Bohne",
        "Gurke",
        "Zwiebel",
        "Brötchen",
        "Torte",
        "Schinken",
        "Hähnchen",
        "Rind",
        "Nudel",
        "Mineralwasser",
        "Speisekarte",
        "Portion",
        "Appetit",
        "Durst",
        "Gabel",
        "Löffel",
        "Geschirr",
        "Herd",
        "Eis",
        # 4. Household, clothing, hygiene, school & office essentials
        "Seife",
        "Handtuch",
        "Wäsche",
        "Schere",
        "Schirm",
        "Creme",
        "Parfüm",
        "Kosmetik",
        "Bluse",
        "Mütze",
        "Stiefel",
        "Pullover",
        "Geldbörse",
        "Taschengeld",
        "Stockwerk",
        "Apparat",
        "Wörterbuch",
        "Bleistift",
        "Kugelschreiber",
        "Notiz",
        "Buchstabe",
        "Hausaufgabe",
        "Stundenplan",
        "Biologie",
        "Geografie",
        "Poster",
        "Prospekt",
        "Tablet",
        "E-Book",
        "Mobiltelefon",
        "Fax",
        "Briefmarke",
        "Postkarte",
        "Absender",
        "Postleitzahl",
        "Vorwahl",
        "Anrufbeantworter",
        "Fotoapparat",
        "Automat",
        # 5. Family, personal info, everyday jobs & community places
        "Großmutter",
        "Großvater",
        "Großeltern",
        "Ehepartner",
        "Hausfrau",
        "Hausmann",
        "Vorname",
        "Familienname",
        "Familienstand",
        "Geburtsort",
        "Geburtsjahr",
        "Nationalität",
        "Bäcker",
        "Bäckerei",
        "Friseur",
        "Kellner",
        "Mechaniker",
        "Krankenpfleger",
        "Auszubildender",
        "Kaufhaus",
        "Einkaufszentrum",
        "Flohmarkt",
        "Kiosk",
        "Cafeteria",
        "Schwimmbad",
        "Sportplatz",
        "Zirkus",
        "Disco",
        "Reisebüro",
        "Jugendherberge",
        "Sekretariat",
        "Rezeption",
        "Stipendium",
        "Anrede",
        "Volleyball",
        "Quiz",
        "Babysitter",
        "Kauffrau",
        "Türke",
        "Finne",
        "Mexikaner",
        "Luxemburger",
        # 6. Transit, travel & accommodation essentials
        "Abflug",
        "Bahnsteig",
        "Fahrkarte",
        "Fahrplan",
        "Verkehrsmittel",
        "Schalter",
        "Ansage",
        "Durchsage",
        "Rundgang",
        "Reiseführer",
        "Stadtplan",
        "Sehenswürdigkeit",
        "Einzelzimmer",
        "Doppelzimmer",
        "Halbpension",
        "Apartment",
        "Ermäßigung",
        "Motorroller",
        # 7. Weather, health & concrete everyday adjectives
        "sonnig",
        "bewölkt",
        "windig",
        "neblig",
        "regnen",
        "schneien",
        "Grippe",
        "Tablette",
        "husten",
        "Sprechstunde",
        "hässlich",
        "schmutzig",
        "blond",
        "fett",
        "faul",
        "eilig",
        "preiswert",
        "romantisch",
        "stressig",
        "schädlich",
        "arbeitslos",
        "ledig",
        "geschieden",
        "aufregend",
        "ausländisch",
        "schade",
        # 8. Everyday daily-routine verbs, split separable verbs & greetings
        "duschen",
        "frühstücken",
        "putzen",
        "spazieren",
        "braten",
        "grillen",
        "basteln",
        "joggen",
        "chatten",
        "surfen",
        "speichern",
        "notieren",
        "buchstabieren",
        "ankreuzen",
        "reservieren",
        "übernachten",
        "verreisen",
        "besichtigen",
        "vermieten",
        "überweisen",
        "leihen",
        "renovieren",
        "beeilen",
        "verlieben",
        "schimpfen",
        "begründen",
        "abfahren",
        "abfliegen",
        "anmachen",
        "aufmachen",
        "zumachen",
        "aussteigen",
        "einsteigen",
        "umsteigen",
        "mitkommen",
        "zuhören",
        "aufräumen",
        "einpacken",
        "auspacken",
        "fernsehen",
        "wehtun",
        "leidtun",
        "tschüss",
        "Wiederhören",
    }
)
# Lowercase function words / particles / interjections exempt from verb-form folding
_STANDALONE_VERB_FORM_FUNCTION_EXEMPT = frozenset(
    {
        "bitte",
        "danke",
        "halt",
        "mal",
        "nur",
        "schon",
        "wohl",
        "eben",
        "gerade",
        "aber",
        "oder",
        "und",
        "weil",
        "denn",
        "doch",
        "ja",
        "nein",
        "hallo",
        "ach",
        "oh",
        "na",
        "hey",
        "weg",
        "hin",
        "ab",
        "an",
        "auf",
        "aus",
        "bei",
        "ein",
        "mit",
        "nach",
        "um",
        "vor",
        "zu",
        "los",
        "rund",
        "laut",
        "trotz",
        "bar",
        "gar",
        "recht",
        "gleich",
        "ganz",
        "voll",
        "fest",
        "klar",
        "gut",
        "lange",
    }
)

# Entries where ALL senses carry one of these tags are filtered out as non-core/noise
_BAD_ALL_SENSE_TAGS = frozenset(
    {
        "archaic",
        "obsolete",
        "dated",
        "historical",
        "regional",
        "dialectal",
        "pejorative",
        "derogatory",
        "vulgar",
        "offensive",
        "slang",
        "clipping",
        "abbreviation",
        "initialism",
        "acronym",
        "misspelling",
        "nonstandard",
        "alt-of",
        "pronunciation-spelling",
        "rare",
        "uncommon",
        "Austria",
        "Switzerland",
        "Swiss",
        "Austrian",
        "Liechtenstein",
        "Bavaria",
        "Northern-Germany",
        "Southern-Germany",
        "Low-German",
        "Central-Germany",
        "letter",
        "surname",
        "given-name",
        "toponym",
        "demonym",
        "eye-dialect",
        "proscribed",
        "poetic",
        "jocular",
        "humorous",
        "euphemistic",
        "colloquial",
    }
)

_BAD_GLOSS_RE = re.compile(
    r"^(?:misspelling of|alternative spelling of|alternative form of|obsolete form of|"
    r"archaic form of|dated form of|eye dialect of|pronunciation spelling of|"
    r"Switzerland and Liechtenstein standard spelling of|"
    r"abbreviation of|initialism of|acronym of|"
    r"clipping of|short for|a surname|a male given name|a female given name|a diminutive of|"
    r"a municipality|a town in|a city in|a village in|a river in|a district of|"
    r"a car (?:of that brand|made by|manufactured by)|device produced by|"
    r"telecommunications company|mobile operating system|automobile manufacturer|"
    r"native or inhabitant of (?:the (?:city|state|town|municipality|borough|canton)|"
    r"Berlin|Vienna|Munich|Hamburg|Cologne|Frankfurt|Leipzig|Stuttgart|Düsseldorf|"
    r"Bremen|Thuringia|Hesse|Salzburg|Paris|Bonn|Dresden|London|Zurich|Mainz|"
    r"Augsburg|Dortmund|Nuremberg|Tyrol|Kiel|Bavaria)\b|"
    r"the \w+ letter of|letter of the|name of the letter|inflection of)\b",
    re.IGNORECASE,
)

# Meta-gloss nouns ("gerund of ...", "agent noun of ...") that should fold into a capitalized
# singular noun when the surface form is actually a plural/inflection of that noun (e.g. Bilder -> Bild).
_META_NOUN_GLOSS_RE = re.compile(
    r"^(?:gerund of|agent noun of|verbal noun of|plural of)\b",
    re.IGNORECASE,
)

# Genuine high-frequency nominalized infinitives to keep standalone even if Wiktionary has meta-glosses
_TRUE_GERUND_NOUNS = frozenset(
    {"Treffen", "Wohnen", "Rauchen", "Essen", "Leben", "Wissen", "Schreiben", "Lesen"}
)

# Classic German gender homographs where both genders are distinct everyday words
_MULTI_GENDER_NOUNS = frozenset(
    {"See", "Band", "Leiter", "Schild", "Steuer", "Gehalt", "Moment", "Erbe"}
)

# Classic German dual-behavior (separable vs inseparable) verbs
_DUAL_SEP_VERBS = frozenset(
    {
        "übersetzen",
        "umfahren",
        "umgehen",
        "wiederholen",
        "überlegen",
        "unterstellen",
        "durchfahren",
        "umstellen",
    }
)

# Primary separability preference for dual-behavior verbs (True = separable primary, False = inseparable primary)
_PREFERRED_VERB_SEP: dict[str, bool] = {
    "umgehen": True,
    "wiederholen": False,
    "überlegen": False,
    "übersetzen": False,
}

# Preferred dominant-sense cues for same-slot homographs with multiple Wiktionary rows (F17)
_PREFERRED_SAME_SLOT_GLOSS_CUE: dict[str, str] = {
    "Star": "celebrity",
    "Weiche": "railway switch",
    "Flucht": "escape",
    "Bande": "gang",
    "Zins": "interest",
    "Watt": "watt",
    "Bank": "financial institution",
    "Kater": "tomcat",
    "Mal": "time",
    "Viertel": "quarter",
}

_BRACKET_GRAMMAR_GLOSS_RE = re.compile(r"^\[[^\]]+\]$")
_INFLECTION_CASE_GLOSS_RE = re.compile(
    r"^(?:strong|weak|mixed)?\s*(?:nominative|accusative|dative|genitive)",
    re.IGNORECASE,
)

# Classic lowercase dual-POS function words where both POS are essential A1/A2 words
_DUAL_POS_LOWER: dict[str, list[str]] = {
    "sein": ["verb", "det"],
    "ihr": ["pron", "det"],
}

# Core closed-class inflected forms that should fold into their base lemma
# (rather than matching rare homograph verbs/pronouns like "einen" = "to unite" or "einer" = pron)
_FORCE_FOLD_INFLECTIONS: dict[str, str] = {
    "die": "der",
    "das": "der",
    "den": "der",
    "dem": "der",
    "des": "der",
    "eine": "ein",
    "einen": "ein",
    "einem": "ein",
    "einer": "ein",
    "eines": "ein",
    "keine": "kein",
    "keinen": "kein",
    "keinem": "kein",
    "keiner": "kein",
    "keines": "kein",
    "meine": "mein",
    "meinem": "mein",
    "meiner": "mein",
    "meines": "mein",
    "deine": "dein",
    "deinen": "dein",
    "deinem": "dein",
    "deiner": "dein",
    "deines": "dein",
    "seine": "sein",
    "seinen": "sein",
    "seinem": "sein",
    "seiner": "sein",
    "seines": "sein",
    "ihre": "ihr",
    "ihren": "ihr",
    "ihrem": "ihr",
    "ihrer": "ihr",
    "ihres": "ihr",
    "Ihre": "Ihr",
    "Ihren": "Ihr",
    "Ihrem": "Ihr",
    "Ihrer": "Ihr",
    "Ihres": "Ihr",
    "unsere": "unser",
    "unseren": "unser",
    "unserem": "unser",
    "unserer": "unser",
    "unseres": "unser",
    "eure": "euer",
    "euren": "euer",
    "eurem": "euer",
    "eurer": "euer",
    "eures": "euer",
    "allen": "alle",
    "allem": "alle",
    "aller": "alle",
    "einigen": "einige",
    "einiger": "einige",
    "einiges": "einige",
    "einigem": "einige",
    "deren": "der",
    "dessen": "der",
    "denen": "der",
    "wen": "wer",
    "wem": "wer",
    "wessen": "wer",
    "diese": "dieser",
    "diesen": "dieser",
    "diesem": "dieser",
    "dieses": "dieser",
    "jede": "jeder",
    "jeden": "jeder",
    "jedem": "jeder",
    "jedes": "jeder",
    "welche": "welcher",
    "welchen": "welcher",
    "welchem": "welcher",
    "welches": "welcher",
    "mir": "ich",
    "mich": "ich",
    "dir": "du",
    "dich": "du",
    "ihn": "er",
    "ihm": "er",
    "ihnen": "sie",
    "Ihnen": "Sie",
    "uns": "wir",
    "euch": "ihr",
    "war": "sein",
    "warst": "sein",
    "wart": "sein",
    "waren": "sein",
    "ist": "sein",
    "sind": "sein",
    "bin": "sein",
    "bist": "sein",
    "seid": "sein",
    "wäre": "sein",
    "wärest": "sein",
    "wäret": "sein",
    "wären": "sein",
    "gewesen": "sein",
    "habe": "haben",
    "hast": "haben",
    "hat": "haben",
    "habt": "haben",
    "hatte": "haben",
    "hattest": "haben",
    "hattet": "haben",
    "hatten": "haben",
    "hätte": "haben",
    "hättest": "haben",
    "hättet": "haben",
    "hätten": "haben",
    "gehabt": "haben",
    "wirst": "werden",
    "wird": "werden",
    "werdet": "werden",
    "wurde": "werden",
    "wurdest": "werden",
    "wurdet": "werden",
    "wurden": "werden",
    "würde": "werden",
    "würdest": "werden",
    "würdet": "werden",
    "würden": "werden",
    "geworden": "werden",
    "worden": "werden",
    "Tage": "Tag",
    "Tagen": "Tag",
    "Andere": "anderer",
    "Anderen": "anderer",
    "Einer": "ein",
    "Eine": "ein",
    "Einen": "ein",
    "Einem": "ein",
    "Eines": "ein",
}

# Genuine lexicalized participial adjectives that SHOULD stay standalone (not fold into their verb)
_TRUE_PARTICIPIAL_ADJS = frozenset(
    {
        "bekannt",
        "beliebt",
        "bereit",
        "berühmt",
        "beschäftigt",
        "besorgt",
        "betroffen",
        "bewusst",
        "entscheidend",
        "enttäuscht",
        "erfahren",
        "geeignet",
        "gespannt",
        "interessiert",
        "kompliziert",
        "überrascht",
        "überzeugt",
        "verantwortlich",
        "verboten",
        "verheiratet",
        "verletzt",
        "verliebt",
        "verrückt",
        "verschieden",
        "versteckt",
        "vertraut",
        "zufrieden",
        "ausgezeichnet",
        "begeistert",
        "geboren",
        "gewohnt",
        "dringend",
        "spannend",
        "laufend",
        "entsprechend",
        "ausreichend",
        "bedeutend",
        "bestimmt",
        "gelungen",
        "geschlossen",
        "geöffnet",
        "vergangen",
        "getrennt",
        "besetzt",
        "geschieden",
        "aufregend",
        "bewölkt",
        "erlaubt",
        "erneut",
        "anschließend",
        "entfernt",
        "verloren",
        "doppelt",
        "gelegen",
        "geehrt",
        "erkältet",
        "verabredet",
    }
)

# Rare/niche capitalized nouns whose surface matches a high-frequency lowercase function word
# (e.g. "Es" = E-flat musical note, "Ich" = psychological ego, "As" = A-flat, "Des" = D-flat)
_BLOCKED_FUNC_CAPITAL_NOUNS = frozenset(
    {
        "Es",
        "Ich",
        "Du",
        "Er",
        "Wir",
        "Ihr",
        "As",
        "Des",
        "Ges",
        "Aber",
        "Und",
        "Oder",
        "Denn",
        "Weil",
        "Wenn",
        "Dass",
        "Als",
        "Wie",
        "Nicht",
        "Auch",
        "Noch",
        "Nur",
        "Doch",
        "Schon",
        "Sehr",
        "Mehr",
        "Ohne",
        "Gegen",
        "Durch",
        "Unter",
        "Über",
        "Nach",
        "Vor",
        "Bei",
        "Aus",
        "Mit",
        "Von",
        "Für",
        "Auf",
        "Bis",
        "Seit",
        "Um",
        "Zu",
        "An",
        "In",
        "Am",
        "Im",
        "Zum",
        "Zur",
        "Beim",
        "Ins",
        "Ans",
        "Vom",
        "Ja",
        "Nein",
        "Man",
        "Wer",
        "Was",
        "Wo",
        "Wann",
        "Warum",
        "Hier",
        "Dort",
        "Jetzt",
        "Dann",
        "Immer",
        "Nie",
        "So",
    }
)

# Clean contraction subtitle labels
_CONTRACTION_SUBS: dict[str, str] = {
    "im": "in + dem",
    "am": "an + dem",
    "zum": "zu + dem",
    "zur": "zu + der",
    "beim": "bei + dem",
    "ins": "in + das",
    "ans": "an + das",
    "vom": "von + dem",
}

# Preferred POS priority when deduplicating same-case homographs (F15):
# Closed-class function words and numerals outrank rare verb/adj homographs; adj outranks minor adv.
_POS_PRIORITY: dict[str, int] = {
    "noun": 1,
    "article": 2,
    "contraction": 3,
    "pron": 4,
    "det": 5,
    "prep": 6,
    "conj": 7,
    "num": 8,
    "verb": 9,
    "adj": 10,
    "adv": 11,
    "particle": 12,
    "intj": 13,
    "postp": 14,
}

# Explicit POS overrides for common words where Wiktionary lists a secondary POS first (F15)
_PREFERRED_POS_OVERRIDE: dict[str, str] = {
    "ja": "intj",
    "nein": "intj",
    "danke": "intj",
    "hallo": "intj",
    "bitte": "adv",
    "doch": "particle",
    "mal": "adv",
    "noch": "adv",
    "so": "adv",
    "nur": "adv",
    "trotzdem": "adv",
    "deshalb": "adv",
    "darum": "adv",
    "daher": "adv",
    "also": "adv",
    "weiter": "adv",
    "mehr": "adv",
    "gerade": "adv",
    "eigentlich": "adv",
    "gar": "adv",
    "hin": "adv",
    "eben": "adv",
    "endlich": "adv",
    "genug": "adv",
    "ziemlich": "adv",
    "weg": "adv",
    "unbedingt": "adv",
    "bloß": "adv",
    "letztendlich": "adv",
    "bar": "adv",
    "eh": "adv",
    "wobei": "adv",
    "wo": "adv",
    "allein": "adv",
    "gerne": "adv",
    "viel": "det",
    "gut": "adj",
    "modern": "adj",
    "erwachsen": "adj",
    "bescheiden": "adj",
    "einig": "adj",
    "der": "article",
    "ein": "article",
    "kein": "pron",
    "all": "det",
    "alle": "det",
    "einige": "pron",
    "alles": "pron",
    "dieser": "pron",
    "jeder": "det",
    "mein": "det",
    "dein": "det",
    "unser": "det",
    "euer": "det",
    "Ihr": "det",
    "was": "pron",
    "wer": "pron",
    "man": "pron",
    "es": "pron",
    "ich": "pron",
    "du": "pron",
    "er": "pron",
    "sie": "pron",
    "Sie": "pron",
    "wir": "pron",
    "sich": "pron",
    "sieben": "num",
    "eins": "num",
    "null": "num",
    "als": "conj",
    "wie": "conj",
    "wenn": "conj",
    "weil": "conj",
    "dass": "conj",
    "aber": "conj",
    "oder": "conj",
    "und": "conj",
    "denn": "conj",
    "ob": "conj",
    "sondern": "conj",
    "obwohl": "conj",
    "bevor": "conj",
    "nachdem": "conj",
    "falls": "conj",
    "damit": "conj",
    "sodass": "conj",
    "solange": "conj",
    "sobald": "conj",
    "indem": "conj",
    "in": "prep",
    "an": "prep",
    "auf": "prep",
    "mit": "prep",
    "von": "prep",
    "zu": "prep",
    "für": "prep",
    "über": "prep",
    "unter": "prep",
    "vor": "prep",
    "nach": "prep",
    "bei": "prep",
    "aus": "prep",
    "um": "prep",
    "durch": "prep",
    "gegen": "prep",
    "ohne": "prep",
    "bis": "prep",
    "seit": "prep",
    "während": "prep",
    "wegen": "prep",
    "trotz": "prep",
    "zwischen": "prep",
    "neben": "prep",
    "hinter": "prep",
    "ab": "prep",
    "entlang": "prep",
    "gemäß": "prep",
    "bezüglich": "prep",
    "inmitten": "prep",
    "im": "contraction",
    "am": "contraction",
    "zum": "contraction",
    "zur": "contraction",
    "beim": "contraction",
    "ins": "contraction",
    "ans": "contraction",
    "vom": "contraction",
}

# Explicit gender override for nouns with a minor secondary gender or inverted multi-gender order (F16)
_PREFERRED_NOUN_GENDER: dict[str, str] = {
    "Morgen": "m",
    "Teil": "m",
    "Tor": "n",
    "Band": "n",
    "Post": "f",
    "Messer": "n",
    "Stift": "m",
    "Bord": "m",
    "Militär": "n",
    "Golf": "n",
    "Service": "m",
    "Plastik": "n",
    "Gehalt": "n",
    "Steuer": "f",
    "Schild": "n",
    "See": "m",
    "Erbe": "n",
    "Moment": "m",
    "Leiter": "m",
    "Böse": "n",
    "Single": "m",
    "Match": "n",
    "Verdienst": "m",
    "Euro": "m",
}

# Modal particles / pure interjections that are untestable on EN -> DE Production cards
UNTESTABLE_PROD_WORDS = frozenset(
    {
        "ach",
        "aha",
        "äh",
        "ähm",
        "au",
        "aua",
        "boah",
        "bravo",
        "doch",
        "eh",
        "ey",
        "gell",
        "halt",
        "he",
        "hey",
        "hm",
        "hmm",
        "huch",
        "igitt",
        "jawohl",
        "mensch",
        "na",
        "naja",
        "nanu",
        "ne",
        "nö",
        "oh",
        "oha",
        "pfui",
        "puh",
        "tja",
        "uff",
        "wow",
    }
)


def make_canonical_key(lemma: str, pos: str, disambiguator: str = "") -> str:
    """Composite canonical key preserving case, POS, and gender/separability disambiguator."""
    return f"{lemma}|{pos}|{disambiguator}"


@dataclass
class LexiconEntry:
    canonical_key: str
    lemma: str  # Case-preserved headword
    pos: str
    disambiguator: str  # m/f/n/pl for nouns; sep/insep for verbs; "" otherwise
    rank: int  # 1..5000 frequency rank
    zipf: float
    score: float
    display_word: str
    tts_word: str
    word_sub: str
    ipa: str
    glosses: list[str]
    morph: dict[str, Any] = field(default_factory=dict)
    grammar_html: str = ""
    etymology_text: str = ""
    etymology_templates: list[dict[str, Any]] = field(default_factory=list)
    make_prod: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> LexiconEntry:
        return cls(**d)


def load_leipzig_frequencies(word_files: list[tuple[Path, float]]) -> dict[str, float]:
    """Load case-preserving relative frequencies from Leipzig Corpora `*-words.txt` files."""
    combined: dict[str, float] = {}
    total_weight = sum(w for _, w in word_files)
    if total_weight <= 0:
        raise ValueError("Leipzig corpus weights must sum to a positive number")

    for path, weight in word_files:
        counts: dict[str, int] = {}
        total_tokens = 0
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 3:
                    continue
                tok = parts[1].strip()
                if not _GERMAN_WORD_RE.match(tok):
                    continue
                try:
                    cnt = int(parts[2])
                except ValueError:
                    continue
                if cnt <= 0:
                    continue
                counts[tok] = counts.get(tok, 0) + cnt
                total_tokens += cnt

        if total_tokens == 0:
            continue
        norm_w = weight / total_weight
        for tok, cnt in counts.items():
            combined[tok] = combined.get(tok, 0.0) + norm_w * (cnt / total_tokens)

    return combined


def _is_vulgar_or_non_pg_gloss(gloss: str, *, lemma: str = "") -> bool:
    """Return True if an individual gloss carries profanity, sexual vulgarity, slurs, or self-harm cues."""
    if lemma in _CLINICAL_GLOSS_EXEMPT_LEMMAS:
        return False
    low = gloss.lower()
    if _VULGAR_LABEL_RE.search(gloss):
        return True
    if _COCK_GLOSS_RE.search(gloss) and "rooster" not in low:
        return True
    if _HORNY_GLOSS_RE.search(gloss) and "horny plate" not in low:
        return True
    if _PRICK_GLOSS_RE.search(gloss) and not _PRICK_BENIGN_RE.search(gloss):
        return True
    matches = {m.lower() for m in _VULGAR_OR_NON_PG_GLOSS_RE.findall(gloss)}
    if lemma in _ARCHITECTURAL_ERECTION_LEMMAS:
        matches.discard("erection")
    return bool(matches)


def _sanitize_glosses(word: str, glosses: list[str]) -> list[str]:
    """Strip vulgar/slang/derogatory/self-harm secondary glosses and normalize clinical primaries."""
    cleaned: list[str] = []
    fix = _PRIMARY_GLOSS_FIXES.get(word)
    for g in glosses:
        if _is_vulgar_or_non_pg_gloss(g, lemma=word):
            continue
        if fix and g.strip().lower() == fix[0]:
            cleaned.append(fix[1])
        else:
            cleaned.append(g)
    pref_sub = _PREFERRED_GLOSS_FIRST_SUBSTR.get(word)
    if pref_sub and len(cleaned) > 1:
        cleaned.sort(key=lambda g: 0 if pref_sub in g.lower() else 1)
    return cleaned


def _is_valid_learner_entry(e: WiktionaryEntry) -> bool:
    """True if this WiktionaryEntry is a clean modern German headword suitable for learners."""
    if not _GERMAN_WORD_RE.match(e.word):
        return False
    if e.is_inflection_only or e.is_archaic:
        return False
    if not e.has_clean_bundesdeutsch_sense:
        return False

    if e.word in CORE_CONTRACTIONS and e.pos == "contraction":
        return True

    # Standard equally-frequent Bundesdeutsch variant of gern|adv| (Ticket #20)
    if e.word == "gerne" and e.pos == "adv":
        return True

    if (
        e.word in _EXCLUDED_NONSTANDARD_LEMMAS
        or e.word in _EXCLUDED_PG_AND_SLANG_LEMMAS
    ):
        return False

    if e.pos == "noun" and (
        e.word in _BLOCKED_FUNC_CAPITAL_NOUNS
        or e.word in _EXCLUDED_BRAND_LEMMAS
        or e.word in _EXCLUDED_CITY_STATE_DEMONYMS
        or e.word in _EXCLUDED_PROPER_NAME_ENGLISH_HOMOGRAPHS
    ):
        return False

    if e.pos in _EXCLUDED_POS:
        if e.pos == "name" and e.word in _ALLOWED_NAMES:
            return not (
                e.word == "Europa"
                and e.glosses
                and any(cue in e.glosses[0].lower() for cue in ("princess", "moon"))
            )
        return False

    clean_glosses = _sanitize_glosses(e.word, e.glosses)
    if not clean_glosses:
        return False

    all_t = set(e.all_sense_tags)
    strict_bad = _BAD_ALL_SENSE_TAGS - {"colloquial"}
    if all_t & strict_bad:
        return False

    if all(_BAD_GLOSS_RE.match(g) for g in clean_glosses):
        return False

    if e.pos == "noun":
        if not e.word[0].isupper():
            return False
        if not e.gender:
            return False
    else:
        if (
            e.word[0].isupper()
            and e.word not in {"Sie", "Ihr"}
            and e.word not in _ALLOWED_NAMES
        ):
            return False

    return True


def _is_meta_or_grammar_gloss_list(glosses: list[str]) -> bool:
    """True if every gloss in the list is a meta-description or bracketed case note."""
    if not glosses:
        return True
    return all(
        bool(_META_NOUN_GLOSS_RE.match(g.strip()))
        or bool(_BRACKET_GRAMMAR_GLOSS_RE.match(g.strip()))
        or bool(_INFLECTION_CASE_GLOSS_RE.match(g.strip()))
        for g in glosses
    )


def _with_glosses(e: WiktionaryEntry, glosses: list[str]) -> WiktionaryEntry:
    return WiktionaryEntry(
        word=e.word,
        pos=e.pos,
        etymology_text=e.etymology_text,
        etymology_templates=e.etymology_templates,
        glosses=glosses,
        ipa=e.ipa,
        is_archaic=e.is_archaic,
        is_inflection_only=e.is_inflection_only,
        morph=e.morph,
        sense_tags=e.sense_tags,
        all_sense_tags=e.all_sense_tags,
        head_expansion=e.head_expansion,
        has_clean_bundesdeutsch_sense=e.has_clean_bundesdeutsch_sense,
    )


def _by_slot_rank_key(
    e: WiktionaryEntry, *, from_allowed_name: bool
) -> tuple[Any, ...]:
    """Deterministic ranking key for competing entries in the same (pos, disambiguator) slot (F17)."""
    cue = _PREFERRED_SAME_SLOT_GLOSS_CUE.get(e.word)
    gloss_joined = " | ".join(e.glosses).lower()
    cue_miss = 0 if (cue and cue in gloss_joined) else 1
    meta_pen = 1 if _is_meta_or_grammar_gloss_list(e.glosses) else 0
    verb_cls_pen = 0
    if e.pos == "verb":
        vc = str(e.morph.get("verb_class") or "")
        verb_cls_pen = 0 if vc == "strong" else (1 if vc == "irregular" else 2)
    style_pen = (
        1 if (set(e.all_sense_tags) & {"literary", "dated", "formal", "rare"}) else 0
    )
    return (
        0 if from_allowed_name else 1,
        cue_miss,
        meta_pen,
        verb_cls_pen,
        style_pen,
        -len(e.glosses),
        0 if e.etymology_text else 1,
        e.word,
        e.pos,
        e.disambiguator,
        e.glosses[0] if e.glosses else "",
        e.ipa,
        e.head_expansion,
    )


def _select_entries_for_surface(
    word: str, entries: list[WiktionaryEntry]
) -> list[WiktionaryEntry]:
    """Select clean, deduplicated Wiktionary entries for an exact-case surface word."""
    valid = [e for e in entries if _is_valid_learner_entry(e)]
    if not valid:
        return []

    normalized: list[tuple[WiktionaryEntry, bool]] = []
    for e in valid:
        clean_glosses = _sanitize_glosses(e.word, e.glosses)
        if not clean_glosses:
            continue
        if e.pos == "name" and e.word in _ALLOWED_NAMES:
            morph = dict(e.morph)
            if "gender" not in morph:
                if "feminine" in e.sense_tags or e.word == "Schweiz":
                    morph["gender"] = "f"
                elif "masculine" in e.sense_tags:
                    morph["gender"] = "m"
                else:
                    morph["gender"] = "n"
                morph.setdefault("uncountable", True)
            normalized.append(
                (
                    WiktionaryEntry(
                        word=e.word,
                        pos="noun",
                        etymology_text=e.etymology_text,
                        etymology_templates=e.etymology_templates,
                        glosses=clean_glosses,
                        ipa=e.ipa,
                        is_archaic=e.is_archaic,
                        is_inflection_only=e.is_inflection_only,
                        morph=morph,
                        sense_tags=e.sense_tags,
                        all_sense_tags=e.all_sense_tags,
                        head_expansion=e.head_expansion,
                        has_clean_bundesdeutsch_sense=e.has_clean_bundesdeutsch_sense,
                    ),
                    True,
                )
            )
        elif clean_glosses != e.glosses:
            normalized.append((_with_glosses(e, clean_glosses), False))
        else:
            normalized.append((e, False))

    if not normalized:
        return []

    # Backfill bracketed grammar-only glosses (e.g. entlang|prep| -> borrow from postp/adv)
    # and pure grammatical-case glosses on standalone closed-class determiners (alle|det|)
    sibling_glosses: list[str] = []
    for e, _ in normalized:
        if not _is_meta_or_grammar_gloss_list(e.glosses):
            sibling_glosses.extend(e.glosses)

    fixed_normalized: list[tuple[WiktionaryEntry, bool]] = []
    for e, from_name in normalized:
        if (
            e.word == "alle"
            and e.pos in {"det", "pron"}
            and _is_meta_or_grammar_gloss_list(e.glosses)
        ):
            fixed_normalized.append(
                (_with_glosses(e, ["all, everyone, everybody"]), from_name)
            )
        elif (
            e.word == "gerne"
            and e.pos == "adv"
            and all(_BAD_GLOSS_RE.match(g) for g in e.glosses)
        ):
            fixed_normalized.append(
                (_with_glosses(e, ["gladly, willingly, with pleasure"]), from_name)
            )
        elif e.pos == "prep" and all(
            _BRACKET_GRAMMAR_GLOSS_RE.match(g.strip()) for g in e.glosses
        ):
            borrowed = sibling_glosses[:3] or e.glosses
            fixed_normalized.append((_with_glosses(e, borrowed), from_name))
        else:
            fixed_normalized.append((e, from_name))

    # Deduplicate by (pos, disambiguator) using strictly deterministic semantic ranking (F17)
    by_slot: dict[tuple[str, str], tuple[tuple[Any, ...], WiktionaryEntry]] = {}
    for e, from_name in fixed_normalized:
        slot = (e.pos, e.disambiguator)
        rank_key = _by_slot_rank_key(e, from_allowed_name=from_name)
        prev = by_slot.get(slot)
        if prev is None or rank_key < prev[0]:
            by_slot[slot] = (rank_key, e)

    deduped = [item[1] for item in by_slot.values()]

    def _entry_det_tiebreak(e: WiktionaryEntry) -> tuple[Any, ...]:
        return (
            -len(e.glosses),
            0 if e.etymology_text else 1,
            e.word,
            e.pos,
            e.disambiguator,
            e.glosses[0] if e.glosses else "",
            e.ipa,
            e.head_expansion,
        )

    if word in _DUAL_POS_LOWER:
        wanted_pos = _DUAL_POS_LOWER[word]
        chosen = []
        for wp in wanted_pos:
            matches = [e for e in deduped if e.pos == wp]
            if matches:
                matches.sort(key=_entry_det_tiebreak)
                chosen.append(matches[0])
        if chosen:
            return chosen

    if word in _DUAL_SEP_VERBS:
        verbs = [e for e in deduped if e.pos == "verb"]
        if len(verbs) >= 2:
            pref_sep = _PREFERRED_VERB_SEP.get(word, False)
            verbs.sort(
                key=lambda e: (
                    0 if e.separable == pref_sep else 1,
                    *_entry_det_tiebreak(e),
                )
            )
            return verbs[:2]

    if word in _MULTI_GENDER_NOUNS:
        nouns = [e for e in deduped if e.pos == "noun" and e.gender in {"m", "f", "n"}]
        nouns = [
            n
            for n in nouns
            if not (set(n.all_sense_tags) & {"dated", "literary", "archaic"})
        ]
        if len(nouns) >= 2:
            pref_g = _PREFERRED_NOUN_GENDER.get(word)
            nouns.sort(
                key=lambda n: (
                    0 if (pref_g and n.gender == pref_g) else 1,
                    *_entry_det_tiebreak(n),
                )
            )
            return nouns

    override_pos = _PREFERRED_POS_OVERRIDE.get(word)
    if override_pos:
        matches = [e for e in deduped if e.pos == override_pos]
        if matches:
            matches.sort(key=_entry_det_tiebreak)
            return [matches[0]]

    # Pick single best entry with zero uncountable penalty and full deterministic tiebreaking (F16, F22#6)
    pref_g = _PREFERRED_NOUN_GENDER.get(word)
    deduped.sort(
        key=lambda e: (
            _POS_PRIORITY.get(e.pos, 99),
            0 if (pref_g and e.pos == "noun" and e.gender == pref_g) else 1,
            1 if (set(e.all_sense_tags) & {"literary", "dated", "formal"}) else 0,
            *_entry_det_tiebreak(e),
        )
    )
    return [deduped[0]]


def make_lexicon_entry_from_wiki(
    e: WiktionaryEntry,
    *,
    rank: int,
    zipf: float,
    score: float,
) -> LexiconEntry:
    """Build a fully populated LexiconEntry with deterministic morphology and grammar HTML."""
    disamb = e.disambiguator
    ckey = make_canonical_key(e.word, e.pos, disamb)
    display_word, tts_word = format_display_word(e.word, e.pos, e.morph)

    word_sub = ""
    grammar_html = ""
    if e.pos == "noun":
        word_sub = format_noun_sub(e.word, e.morph)
    elif e.pos == "verb":
        grammar_html = render_verb_table_html(e.word, e.morph)
        if (
            e.morph.get("separable")
            and e.morph.get("sep_prefix")
            and e.morph.get("sep_stem")
        ):
            word_sub = f"{e.morph['sep_prefix']}·{e.morph['sep_stem']}"
    elif e.pos in {"adj", "adv", "det"}:
        word_sub = format_adj_sub(e.word, e.morph)
        if e.pos == "det":
            grammar_html = render_case_table_html(e.word, e.pos)
    elif e.pos in {"pron", "article"}:
        grammar_html = render_case_table_html(e.word, e.pos)
    elif e.pos == "contraction":
        word_sub = _CONTRACTION_SUBS.get(e.word, "")

    make_prod = True
    if e.pos in {"particle", "intj", "adv"} and e.word.lower() in UNTESTABLE_PROD_WORDS:
        make_prod = False

    return LexiconEntry(
        canonical_key=ckey,
        lemma=e.word,
        pos=e.pos,
        disambiguator=disamb,
        rank=rank,
        zipf=round(zipf, 3),
        score=round(score, 4),
        display_word=display_word,
        tts_word=tts_word,
        word_sub=word_sub,
        ipa=e.ipa.strip(),
        glosses=e.glosses[:5],
        morph=e.morph,
        grammar_html=grammar_html,
        etymology_text=e.etymology_text,
        etymology_templates=e.etymology_templates,
        make_prod=make_prod,
    )


def _is_fem_adjectival_noun(e: WiktionaryEntry) -> bool:
    """True if this entry is a feminine -e adjectival noun (e.g. Deutsche, Verletzte, Jugendliche)."""
    if (
        e.pos != "noun"
        or e.gender != "f"
        or not e.word.endswith("e")
        or e.word == "Gerade"
    ):
        return False
    if e.morph.get("adjectival"):
        return True
    g0 = (e.glosses[0] if e.glosses else "").lower()
    return "female equivalent of" in g0 or (
        g0.startswith("female ")
        and "adjectival" in set(e.all_sense_tags) | set(e.sense_tags)
    )


def _has_independent_verb_paradigm(
    tok: str,
    entry: WiktionaryEntry,
    adj_targets: list[str],
    leipzig_prob: dict[str, float],
    wiki: WiktionaryIndex,
) -> bool:
    """True if a lowercase -en verb colliding with a declined adjective has independent verb-form usage."""
    p_tok = leipzig_prob.get(tok, 0.0)
    if p_tok <= 0.0:
        return True
    ambiguous: set[str] = {tok}
    for adj in adj_targets:
        ambiguous.update(
            {adj, f"{adj}e", f"{adj}en", f"{adj}er", f"{adj}es", f"{adj}em"}
        )
    morph = entry.morph
    forms: set[str] = set()
    pres = morph.get("present")
    if isinstance(pres, dict):
        for k in ("ich", "du", "er"):
            val = str(pres.get(k) or "").strip()
            if val and " " not in val:
                forms.add(val)
    for k in ("preterite", "participle"):
        val = str(morph.get(k) or "").strip()
        if val and " " not in val:
            forms.add(val)
    # Fallback synthetic 3sg/past forms when morph is sparse
    if not forms and tok.endswith("en") and len(tok) > 3:
        stem = tok[:-2]
        forms.update({f"{stem}t", f"{stem}te", f"ge{stem}t"})
    non_ambig: set[str] = set()
    for f in forms - ambiguous:
        # Exclude forms belonging to another higher-frequency verb (e.g. 'weißt' from 'wissen'!)
        f_fofs = wiki.resolve_form_of_exact(f, skip_archaic=True)
        if any(cf.pos == "verb" and cf.lemma != tok for cf in f_fofs):
            continue
        non_ambig.add(f)
    verb_ev = sum(leipzig_prob.get(f, 0.0) for f in non_ambig)
    return verb_ev >= 0.12 * p_tok


def _is_proper_name_homograph_collision(
    tok: str,
    raw_entries: list[WiktionaryEntry],
    selected: list[WiktionaryEntry],
    leipzig_prob: dict[str, float],
) -> bool:
    """Detect capitalized common nouns whose frequency is hijacked by a proper-name homograph (F06)."""
    if (
        not tok[0].isupper()
        or tok in _ALLOWED_NAMES
        or tok in _A1_CLOSED_SET_FLOOR
        or tok in _EVERYDAY_SURNAME_COMMON_NOUNS
        or not selected
        or not all(e.pos == "noun" for e in selected)
    ):
        return False
    name_entries = [e for e in raw_entries if e.pos == "name"]
    if not name_entries:
        return False
    has_name_cue = any(
        any(cue in g.lower() for cue in _PROPER_NAME_COLLISION_CUES)
        for ne in name_entries
        for g in ne.glosses
    )
    if not has_name_cue:
        return False
    p_tok = leipzig_prob.get(tok, 0.0)
    if p_tok <= 0.0:
        return False
    # Check independent non-s plural evidence for the common noun
    own_pl = str(selected[0].morph.get("plural") or "").strip()
    if own_pl and own_pl != tok and own_pl != f"{tok}s":
        return leipzig_prob.get(own_pl, 0.0) < 0.01 * p_tok
    return False


def build_lexicon(
    wiki: WiktionaryIndex,
    leipzig_files: list[tuple[Path, float]],
    *,
    target_size: int = 5000,
    output_path: Path | None = None,
) -> list[LexiconEntry]:
    """Build the clean-room case-preserving top-N German lexicon."""
    leipzig_prob = load_leipzig_frequencies(leipzig_files)

    wf_top = top_n_list("de", 45_000)
    top_leipzig = sorted(leipzig_prob.items(), key=lambda x: -x[1])[:55_000]

    candidate_surfaces: set[str] = set()
    for tok, _ in top_leipzig:
        if _GERMAN_WORD_RE.match(tok):
            candidate_surfaces.add(tok)
    for w in wf_top:
        if _GERMAN_WORD_RE.match(w):
            candidate_surfaces.add(w)
            candidate_surfaces.add(w.capitalize())
    for core in (
        CORE_CONTRACTIONS
        | _ALLOWED_NAMES
        | _MULTI_GENDER_NOUNS
        | _DUAL_SEP_VERBS
        | _A1_CLOSED_SET_FLOOR
        | _EVERYDAY_LEARNER_CORE
        | {"Mal"}
    ):
        candidate_surfaces.add(core)

    standalone_cache: dict[str, list[WiktionaryEntry]] = {}
    fem_adj_fold_target: dict[str, str] = {}
    folded_prob: dict[str, float] = {}

    def _synthesize_einige() -> list[WiktionaryEntry]:
        """Build canonical standalone determiner/pronoun entry for 'einige' (F13/F15)."""
        base_entries = wiki.lookup_exact("einig", include_inflections=False)
        pron_src = next((e for e in base_entries if e.pos == "pron"), None)
        if pron_src is None:
            raw_einige = wiki.lookup_exact("einige", include_inflections=True)
            pron_src = next((e for e in raw_einige if e.pos == "pron"), None)
        if pron_src is None:
            return []
        return [
            WiktionaryEntry(
                word="einige",
                pos="pron",
                etymology_text=pron_src.etymology_text,
                etymology_templates=pron_src.etymology_templates,
                glosses=["some, several, a few"],
                ipa=pron_src.ipa,
                morph={},
                sense_tags=[],
                all_sense_tags=[],
                head_expansion="einige",
                has_clean_bundesdeutsch_sense=True,
            )
        ]

    def get_standalone(tok: str) -> list[WiktionaryEntry]:
        if tok in standalone_cache:
            return standalone_cache[tok]

        if tok in _FORCE_FOLD_INFLECTIONS or tok in _SENTENCE_INITIAL_FOLD_TO_LOWER:
            standalone_cache[tok] = []
            return []

        if tok == "einige":
            syn = _synthesize_einige()
            standalone_cache[tok] = syn
            return syn

        # Explicit Swiss ss -> ß duplicate guard (F04)
        if "ss" in tok and tok.replace("ss", "ß") != tok:
            eszett = tok.replace("ss", "ß")
            raw_ss = wiki.lookup_exact(tok, include_inflections=False)
            if (
                raw_ss
                and all(
                    (not r.has_clean_bundesdeutsch_sense)
                    or ("alt-of" in r.all_sense_tags)
                    or any("switzerland" in g.lower() for g in r.glosses)
                    for r in raw_ss
                )
                and wiki.lookup_exact(eszett, include_inflections=False)
            ):
                standalone_cache[tok] = []
                return []

        raw = wiki.lookup_exact(tok, include_inflections=False)
        selected = _select_entries_for_surface(tok, raw)
        if not selected:
            standalone_cache[tok] = []
            return []

        # Dynamic proper-name homograph collision guard (F06)
        if _is_proper_name_homograph_collision(tok, raw, selected, leipzig_prob):
            standalone_cache[tok] = []
            return []

        # F08: Canonicalize feminine -e adjectival nouns to their masculine/gender-neutral -er twin
        if len(selected) == 1 and _is_fem_adjectival_noun(selected[0]):
            standalone_cache[tok] = []
            masc_twin = f"{tok}r"
            masc_raw = wiki.lookup_exact(masc_twin, include_inflections=False)
            masc_sel = _select_entries_for_surface(masc_twin, masc_raw)
            if any(
                m.pos == "noun" and m.gender == "m" and m.morph.get("adjectival")
                for m in masc_sel
            ):
                fem_adj_fold_target[tok] = masc_twin
            return []

        # F07(a): Lowercase -en verb colliding with a declined adjective requires verb-paradigm evidence
        if (
            len(selected) == 1
            and selected[0].pos == "verb"
            and tok.islower()
            and tok.endswith("en")
        ):
            fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
            adj_targets = [
                m.lemma
                for m in fofs
                if m.pos == "adj" and m.lemma != tok and m.lemma.islower()
            ]
            if adj_targets and not _has_independent_verb_paradigm(
                tok, selected[0], adj_targets, leipzig_prob, wiki
            ):
                standalone_cache[tok] = []
                return []

        # F11: Narrowed participial & finite-verb filter for lowercase adjectives
        if (
            len(selected) == 1
            and selected[0].pos == "adj"
            and tok.islower()
            and tok not in _TRUE_PARTICIPIAL_ADJS
        ):
            fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
            part_fof = [
                m for m in fofs if m.pos == "verb" and "participle" in set(m.tags)
            ]
            p_tok = leipzig_prob.get(tok, 0.0)
            if part_fof:
                attr_prob = sum(
                    leipzig_prob.get(f"{tok}{suf}", 0.0)
                    for suf in ("e", "en", "er", "es")
                )
                has_comp_and_attr = bool(selected[0].morph.get("comparative")) and (
                    p_tok <= 0.0 or attr_prob >= 0.15 * p_tok
                )
                all_verbs_rarer = p_tok > 0.0 and all(
                    leipzig_prob.get(m.lemma, 0.0) < 0.25 * p_tok for m in part_fof
                )
                if not (has_comp_and_attr or all_verbs_rarer):
                    standalone_cache[tok] = []
                    return []
            else:
                finite_fof = [
                    m
                    for m in fofs
                    if m.pos == "verb"
                    and (
                        set(m.tags)
                        & {"preterite", "imperative", "third-person", "second-person"}
                    )
                ]
                is_predicative_only = bool(
                    set(selected[0].all_sense_tags) & {"predicative", "indeclinable"}
                )
                if finite_fof and p_tok > 0.0 and not is_predicative_only:
                    verb_lemmas = {m.lemma for m in finite_fof}
                    verb_dominant = any(
                        leipzig_prob.get(vl, 0.0) >= 0.25 * p_tok for vl in verb_lemmas
                    )
                    # Only reject non-participial finite-verb homograph if it lacks independent declined adj forms
                    # (excluding forms that are themselves the verb lemma or inflections of that verb!)
                    attr_prob = 0.0
                    for suf in ("e", "en", "er", "es"):
                        cand_form = f"{tok}{suf}"
                        if cand_form in verb_lemmas:
                            continue
                        cand_fofs = wiki.resolve_form_of_exact(
                            cand_form, skip_archaic=True
                        )
                        if any(
                            cf.pos == "verb" and cf.lemma in verb_lemmas
                            for cf in cand_fofs
                        ):
                            continue
                        attr_prob += leipzig_prob.get(cand_form, 0.0)
                    if verb_dominant and attr_prob < 0.05 * p_tok:
                        standalone_cache[tok] = []
                        return []

        # F07(c): Pure comparatives / superlatives / declined adjectives & finite-verb intj/adv/particle leaks
        if (
            len(selected) == 1
            and selected[0].pos in {"adj", "adv"}
            and tok.islower()
            and tok not in _LEXICALIZED_COMPARATIVES_AND_ORDINALS
        ):
            fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
            # For adv (e.g. lange = 'for a long time'), only filter comparatives/superlatives,
            # NOT feminine/plural adjective declensions of lang!
            if selected[0].pos == "adv":
                infl_tags = {"comparative", "superlative"}
            else:
                infl_tags = {
                    "comparative",
                    "superlative",
                    "masculine",
                    "feminine",
                    "neuter",
                    "nominative",
                    "accusative",
                    "dative",
                    "genitive",
                    "inflection",
                }
            adj_infl = [
                m
                for m in fofs
                if m.pos in {"adj", "adv", "num"}
                and m.lemma != tok
                and m.lemma.islower()
                and (set(m.tags) & infl_tags)
            ]
            p_tok = leipzig_prob.get(tok, 0.0)
            if adj_infl and any(
                leipzig_prob.get(m.lemma, 0.0) >= 0.25 * p_tok for m in adj_infl
            ):
                standalone_cache[tok] = []
                return []

        if (
            len(selected) == 1
            and selected[0].pos in {"intj", "adv", "particle"}
            and tok.islower()
            and tok not in _STANDALONE_VERB_FORM_FUNCTION_EXEMPT
        ):
            fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
            vfof = [
                m
                for m in fofs
                if m.pos == "verb"
                and m.lemma != tok
                and (
                    set(m.tags)
                    & {
                        "participle",
                        "imperative",
                        "third-person",
                        "second-person",
                        "preterite",
                    }
                )
            ]
            p_tok = leipzig_prob.get(tok, 0.0)
            if vfof and any(
                leipzig_prob.get(m.lemma, 0.0) >= 0.1 * p_tok
                and get_standalone(m.lemma)
                for m in vfof
            ):
                standalone_cache[tok] = []
                return []

        # F07(b): Reject pure gerund/meta-gloss nouns (including lowercase verb targets: Wählen, Treiben)
        # and obscure capitalized nouns hijacking plural of a common singular noun (never singular genitive like Eis,
        # and never canonical masculine adjectival nouns like Deutscher/Beamter/Jugendlicher!)
        if (
            len(selected) == 1
            and selected[0].pos == "noun"
            and tok[0].isupper()
            and tok not in _TRUE_GERUND_NOUNS
            and tok not in _STANDALONE_NOUN_PLURAL_ALLOWLIST
            and not selected[0].morph.get("adjectival")
        ):
            fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
            if selected[0].glosses and all(
                _META_NOUN_GLOSS_RE.match(g.strip()) for g in selected[0].glosses
            ):
                any_fof = [
                    m
                    for m in fofs
                    if m.pos in {"noun", "adj", "verb"} and m.lemma != tok
                ]
                if any_fof:
                    standalone_cache[tok] = []
                    return []
            noun_pl_fof = [
                m
                for m in fofs
                if m.pos == "noun"
                and m.lemma != tok
                and m.lemma[0].isupper()
                and "plural" in set(m.tags)
            ]
            p_tok = leipzig_prob.get(tok, 0.0)
            pl_bases = {m.lemma for m in noun_pl_fof}
            if (
                pl_bases
                and p_tok > 0.0
                and any(leipzig_prob.get(b, 0.0) >= 0.15 * p_tok for b in pl_bases)
            ):
                own_pl = str(selected[0].morph.get("plural") or "").strip()
                own_pl_prob = 0.0
                if own_pl and own_pl != tok and own_pl != f"{tok}n":
                    # Exclude plural forms that are themselves inflections of the base noun (e.g. Zwecken -> Zweck)
                    pl_fofs = wiki.resolve_form_of_exact(own_pl, skip_archaic=True)
                    if not any(
                        cf.pos == "noun" and cf.lemma in pl_bases for cf in pl_fofs
                    ):
                        own_pl_prob = leipzig_prob.get(own_pl, 0.0)
                if selected[0].morph.get("uncountable") or own_pl_prob < 0.08 * p_tok:
                    standalone_cache[tok] = []
                    return []

        standalone_cache[tok] = selected
        return selected

    real_cap_cache: dict[str, bool] = {}

    def is_real_capitalized_word(cap: str) -> bool:
        """True if capitalized token `cap` is an actual Wiktionary noun/name or inflected noun form
        (e.g. Polen, Firmen, Stunden), False if it is purely sentence-initial capitalization (e.g. Woher, Drinnen)."""
        if cap not in real_cap_cache:
            raw_c = wiki.lookup_exact(cap, include_inflections=True)
            if any(r.pos in {"noun", "name"} for r in raw_c):
                real_cap_cache[cap] = True
            else:
                fofs_c = wiki.resolve_form_of_exact(cap, skip_archaic=True)
                real_cap_cache[cap] = any(
                    m.pos in {"noun", "name"} and m.lemma[0].isupper() for m in fofs_c
                )
        return real_cap_cache[cap]

    # Pass 1: Fold inflected forms case-sensitively into their modern base lemmas
    # Restrict standalone lookups to candidate_surfaces or tokens above 0.1 ppm (F22#5)
    for tok, prob in leipzig_prob.items():
        if not _GERMAN_WORD_RE.match(tok):
            continue

        # Explicit closed-class inflection folding (einen -> ein, habe -> haben, etc.)
        if tok in _FORCE_FOLD_INFLECTIONS:
            tgt = _FORCE_FOLD_INFLECTIONS[tok]
            folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob
            continue

        # F10: Sentence-initial capitalized greetings/adverbs/numerals fold directly to lowercase
        if tok in _SENTENCE_INITIAL_FOLD_TO_LOWER:
            low = tok.lower()
            folded_prob[low] = folded_prob.get(low, 0.0) + prob
            continue

        if tok in candidate_surfaces or prob >= 1e-7:
            entries = get_standalone(tok)
            if entries:
                folded_prob[tok] = folded_prob.get(tok, 0.0) + prob
                continue
            if tok in fem_adj_fold_target:
                tgt = fem_adj_fold_target[tok]
                folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob
                continue

        # Not a standalone lemma -> try case-sensitive form_of folding!
        fofs = wiki.resolve_form_of_exact(tok, skip_archaic=True)
        valid_targets: list[str] = []
        for m in fofs:
            if tok[0].isupper() and not m.lemma[0].isupper():
                continue
            if not tok[0].isupper() and m.lemma[0].isupper():
                continue
            if get_standalone(m.lemma) and m.lemma not in valid_targets:
                valid_targets.append(m.lemma)

        if len(valid_targets) == 1:
            tgt = valid_targets[0]
            folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob
        elif len(valid_targets) > 1:
            # F09 / F22#4: Weight multi-target form_of splits using CASE-PRESERVING Leipzig prob!
            weights = [max(1e-12, leipzig_prob.get(t, 0.0)) for t in valid_targets]
            wsum = sum(weights)
            for tgt, w in zip(valid_targets, weights):
                folded_prob[tgt] = folded_prob.get(tgt, 0.0) + prob * (w / wsum)
        elif tok[0].isupper() and not is_real_capitalized_word(tok):
            # Pure sentence-initial capitalization of a lowercase word (e.g. Woher -> woher, Drinnen -> drinnen)
            low = tok.lower()
            if get_standalone(low):
                folded_prob[low] = folded_prob.get(low, 0.0) + prob

    # Ensure all candidate surfaces are resolved into standalone_cache before Pass 2/3
    for tok in list(candidate_surfaces):
        get_standalone(tok)

    # Pass 2: Sentence-initial capitalization correction for capitalized nouns colliding with lowercase words
    corrected_prob: dict[str, float] = {}
    score_candidates = candidate_surfaces | set(folded_prob.keys())
    for tok in list(score_candidates):
        entries = get_standalone(tok)
        if not entries:
            continue
        p = folded_prob.get(tok, 0.0)
        if tok[0].isupper() and tok not in {"Sie", "Ihr"}:
            low = tok.lower()
            p_low = leipzig_prob.get(low, 0.0)
            if p_low > 0:
                low_entries = get_standalone(low)
                is_low_func = any(
                    e.pos
                    in {
                        "pron",
                        "article",
                        "det",
                        "conj",
                        "prep",
                        "adv",
                        "num",
                        "particle",
                        "contraction",
                        "intj",
                    }
                    for e in low_entries
                ) or (low in _FORCE_FOLD_INFLECTIONS)
                discount = 0.45 if is_low_func else 0.15
                p = max(0.0, p - discount * p_low)
        corrected_prob[tok] = p

    # Pass 3: Score every valid standalone entry combining wordfreq + Leipzig
    scored_items: list[tuple[float, float, WiktionaryEntry]] = []
    seen_canonical: set[str] = set()

    for tok in list(score_candidates):
        entries = standalone_cache.get(tok) or []
        if not entries:
            continue
        wf_z = zipf_frequency(tok.lower(), "de")
        if (
            wf_z < 2.2
            and tok not in _ALLOWED_NAMES
            and tok not in _A1_CLOSED_SET_FLOOR
            and tok not in _EVERYDAY_LEARNER_CORE
        ):
            continue

        p_self = corrected_prob.get(tok, 0.0)
        other_case = tok.lower() if tok[0].isupper() else tok.capitalize()

        # F09 & F10: Symmetric raw Leipzig p_other for BOTH upper & lower case
        # (exempting always-capitalized Sie/Ihr and lowercase words whose sentence-initial Cap folded into them)
        is_sep_verb = any(e.pos == "verb" and e.separable for e in entries)
        other_entries = standalone_cache.get(other_case) or []
        other_is_nominalized_inf = (
            is_sep_verb
            and tok.islower()
            and tok.endswith("en")
            and any(oe.pos == "noun" and oe.gender == "n" for oe in other_entries)
        )
        if (
            tok in {"Sie", "Ihr"}
            or (tok.islower() and tok.capitalize() in _SENTENCE_INITIAL_FOLD_TO_LOWER)
            or (tok.islower() and not is_real_capitalized_word(other_case))
            or other_is_nominalized_inf
        ):
            p_other = 0.0
        elif is_sep_verb and tok.islower():
            p_other = 0.10 * leipzig_prob.get(other_case, 0.0)
        else:
            p_other = leipzig_prob.get(other_case, 0.0)

        # F09: NEVER resurrect p_self == 0 entries when opposite-case p_other > 0 (polen, firmen, Werden, Haben)
        if (
            p_self == 0.0
            and p_other > 0.0
            and tok not in _A1_CLOSED_SET_FLOOR
            and tok not in _EVERYDAY_LEARNER_CORE
        ):
            continue

        if p_self > 0 and p_other > 0:
            case_share = p_self / (p_self + p_other)
            wf_z_adj = wf_z + math.log10(max(1e-4, case_share))
        else:
            wf_z_adj = wf_z

        leip_z = (math.log10(p_self) + 9.0) if p_self > 0 else max(0.5, wf_z_adj - 2.0)
        base_score = 0.65 * wf_z_adj + 0.35 * leip_z

        if tok in CORE_CONTRACTIONS:
            base_score += 0.15
        if tok in _EVERYDAY_SURNAME_COMMON_NOUNS:
            base_score -= 0.30
        if is_sep_verb:
            # Q2 / F22#7: Compensate for main-clause prefix splitting in unigram corpora
            base_score += 0.25

        for idx, e in enumerate(entries):
            ckey = make_canonical_key(e.word, e.pos, e.disambiguator)
            if ckey in seen_canonical:
                continue
            seen_canonical.add(ckey)
            # Keep paired multi-entry lemmas (dual-sep verbs, multi-gender nouns, dual-POS)
            # cleanly ordered without knocking the secondary entry below target_size (F01, F22#3)
            penalty = (
                0.02 * idx
                if tok in (_DUAL_SEP_VERBS | _MULTI_GENDER_NOUNS | set(_DUAL_POS_LOWER))
                else 0.35 * idx
            )
            item_score = base_score - penalty
            scored_items.append((item_score, wf_z, e))

    scored_items.sort(
        key=lambda x: (-x[0], -x[1], x[2].word, x[2].pos, x[2].disambiguator)
    )

    selected_items = list(scored_items[:target_size])
    remainder = list(scored_items[target_size:])

    def _is_protected(e: WiktionaryEntry) -> bool:
        return (
            (e.word in _A1_CLOSED_SET_FLOOR)
            or (e.word in _EVERYDAY_LEARNER_CORE)
            or (e.pos == "verb" and e.word in _DUAL_SEP_VERBS)
            or (e.word in _ALLOWED_NAMES)
        )

    def _promote_from_remainder(
        items_to_promote: list[tuple[float, float, WiktionaryEntry]],
    ) -> None:
        selected_keys = {
            make_canonical_key(x[2].word, x[2].pos, x[2].disambiguator)
            for x in selected_items
        }
        for item in items_to_promote:
            ckey = make_canonical_key(item[2].word, item[2].pos, item[2].disambiguator)
            if ckey in selected_keys:
                continue
            for drop_idx in range(len(selected_items) - 1, -1, -1):
                if not _is_protected(selected_items[drop_idx][2]):
                    selected_items.pop(drop_idx)
                    selected_items.append(item)
                    selected_keys.add(ckey)
                    break

    if remainder:
        # 1. F13: Guarantee 100% inclusion of all 11 closed A1 sets (REQ-VOC-05)
        missing_a1 = [
            item for item in remainder if item[2].word in _A1_CLOSED_SET_FLOOR
        ]
        if missing_a1:
            _promote_from_remainder(missing_a1)

        # 2. F14 / Q2: Promote everyday elementary learner thematic vocabulary undercounted by news corpora
        missing_everyday = [
            item for item in remainder if item[2].word in _EVERYDAY_LEARNER_CORE
        ]
        if missing_everyday:
            _promote_from_remainder(missing_everyday)

        # 3. F01 / REQ-AUDI-06: Protect paired dual-separability verbs when primary enters
        selected_dual_counts: dict[str, int] = {}
        for _, _, e in selected_items:
            if e.pos == "verb" and e.word in _DUAL_SEP_VERBS:
                selected_dual_counts[e.word] = selected_dual_counts.get(e.word, 0) + 1
        needed_partners = {w for w, cnt in selected_dual_counts.items() if cnt == 1}
        if needed_partners:
            partners_to_add = [
                item
                for item in remainder
                if item[2].pos == "verb" and item[2].word in needed_partners
            ]
            _promote_from_remainder(partners_to_add)

        selected_items.sort(
            key=lambda x: (-x[0], -x[1], x[2].word, x[2].pos, x[2].disambiguator)
        )

    top_entries: list[LexiconEntry] = []
    for rank, (score, wf_z, e) in enumerate(selected_items[:target_size], start=1):
        top_entries.append(
            make_lexicon_entry_from_wiki(e, rank=rank, zipf=wf_z, score=score)
        )

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = output_path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(
                [x.to_dict() for x in top_entries], ensure_ascii=False, indent=2
            ),
            encoding="utf-8",
        )
        tmp.replace(output_path)

    return top_entries
