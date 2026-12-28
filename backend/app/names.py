"""Look-alike checks for display names.

Display names are what people see on rooms, games, photos and announcements,
so two accounts must not be able to show names that *look* the same. Case is
not enough: "Dirk" with a Cyrillic "і", a zero-width space, a full-width "Ｄ",
an accent ("Dírk"), "DlRK" or "rn" for "m" all read as the same name on a
phone. The price is the odd false match ("Ali" and "All"), which only means
someone adds a last initial.

skeleton() reduces a name to the letters a reader would see; two names with
the same skeleton are treated as the same name.
"""
import unicodedata

# Characters that render like a Latin letter or digit in common fonts.
# Applied before lower-casing, so upper and lower forms are both listed.
_CONFUSABLE = {
    # Cyrillic
    "А": "a", "а": "a", "В": "b", "Е": "e", "е": "e", "Ё": "e", "ё": "e", "К": "k", "к": "k",
    "М": "m", "м": "m", "Н": "h", "н": "h", "О": "o", "о": "o", "Р": "p", "р": "p",
    "С": "c", "с": "c", "Т": "t", "т": "t", "Х": "x", "х": "x", "У": "y", "у": "y",
    "І": "l", "і": "l", "Ї": "l", "ї": "l", "Ј": "j", "ј": "j", "Ѕ": "s", "ѕ": "s",
    "Ԁ": "d", "ԁ": "d", "Ү": "y", "ү": "y", "Һ": "h", "һ": "h", "Ӏ": "l", "ӏ": "l",
    "Ԛ": "q", "ԛ": "q", "Ԝ": "w", "ԝ": "w", "ɡ": "g", "Ь": "b", "Ꮃ": "w",
    # Greek
    "Α": "a", "α": "a", "Β": "b", "β": "b", "Ε": "e", "ε": "e", "Ζ": "z", "Η": "h",
    "Ι": "l", "ι": "l", "Κ": "k", "κ": "k", "Μ": "m", "Ν": "n", "ν": "v", "Ο": "o",
    "ο": "o", "Ρ": "p", "ρ": "p", "Τ": "t", "τ": "t", "Υ": "y", "υ": "u", "Χ": "x",
    "χ": "x", "ϲ": "c", "Ϲ": "c", "ϳ": "j",
    # Latin and symbols that pass for other letters
    # I, i, l, 1 and | are one shape in many fonts, so they all count as "l".
    "I": "l", "i": "l", "1": "l", "|": "l", "ǀ": "l", "ı": "l", "0": "o", "ȷ": "j",
    "ſ": "s", "ß": "ss", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "ø": "o", "Ø": "o",
    "đ": "d", "Đ": "d", "ł": "l", "Ł": "l",
}
# Letter pairs that read as one letter at small sizes (applied after lower-casing).
_DIGRAPHS = (("rn", "m"), ("vv", "w"))
# Separators that don't change how a name reads.
_SEPARATORS = set(" .-_'’‘`·•")


def has_hidden_characters(name: str) -> bool:
    """Control, format (zero-width, direction overrides) or private-use characters."""
    return any(unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs") for ch in name)


def skeleton(name: str) -> str:
    s = unicodedata.normalize("NFKC", name or "")          # full-width, ligatures, ...
    s = "".join(_CONFUSABLE.get(ch, ch) for ch in s)
    s = unicodedata.normalize("NFKD", s)                    # split off accents
    s = "".join(ch for ch in s
                if unicodedata.category(ch) not in ("Mn", "Me", "Cf", "Cc") and ch not in _SEPARATORS)
    s = s.casefold()
    s = "".join(_CONFUSABLE.get(ch, ch) for ch in s)       # forms produced by casefold
    for pair, single in _DIGRAPHS:
        s = s.replace(pair, single)
    return s
