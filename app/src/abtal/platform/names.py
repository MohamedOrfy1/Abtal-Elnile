"""Name normalization and slugs, shared by athletes, matching and search (ADR-006).

``normalize_name`` turns a name into the form used for comparing and indexing, so spelling
variants of the same name compare equal:

- Arabic: أ إ آ ٱ → ا, ة → ه, ى → ي, and tashkeel (short-vowel marks) and tatweel (ـ) removed.
- Latin: accents removed and case folded, so "Hélène" and "HELENE" match.
- Both: punctuation becomes a space and runs of spaces collapse.

Transliteration variants (Mohamed, Mohammed) are a search concern, added there as synonyms.
"""

import re
import unicodedata

_ALEF_VARIANTS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي"})
_TASHKEEL = re.compile("[ً-ٰٟۖ-ۭ]")  # harakat, tanween, shadda, sukun, ...
_TATWEEL = "ـ"
_NOT_WORD = re.compile(r"[^\w]+")
_SLUG_JUNK = re.compile(r"[^a-z0-9]+")


def normalize_name(name: str) -> str:
    """The comparable form of a name, in Arabic or Latin script."""
    # Decompose first: compatibility forms (the ligature ﶠ, presentation forms, black-letter
    # capitals) become plain letters, which the folding below then sees. Folding first left them
    # for a second pass, so normalizing twice gave a different answer.
    decomposed = unicodedata.normalize("NFKD", unicodedata.normalize("NFKD", name).casefold())
    text = "".join(char for char in decomposed if not unicodedata.combining(char))  # accents
    text = _TASHKEEL.sub("", text.replace(_TATWEEL, "")).translate(_ALEF_VARIANTS)
    text = unicodedata.normalize("NFC", text)
    return " ".join(_NOT_WORD.sub(" ", text).replace("_", " ").split())


def slugify(text: str) -> str:
    """A URL slug from Latin text: "Mariam  Adel-Ibrahim" -> "mariam-adel-ibrahim"."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return _SLUG_JUNK.sub("-", ascii_text.lower()).strip("-")
