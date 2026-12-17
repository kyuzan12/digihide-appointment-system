"""Small text helpers."""
import re

_SMALL = {"a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "at", "by", "vs", "with", "from", "as", "but", "nor"}


def _cap_word(word, first):
    if word.isupper() and len(word) > 1:                 # OPD, FAQ, DDE stay as they are
        return word
    if not first and word.lower() in _SMALL:
        return word.lower()
    parts = re.split(r"(-)", word)                       # No-show -> No-Show
    out = []
    for i, p in enumerate(parts):
        m = re.search(r"[A-Za-z]", p)
        out.append(p if not m or (i > 0 and p.lower() in _SMALL) else p[:m.start()] + p[m.start()].upper() + p[m.start() + 1:])
    return "".join(out)


def title_case(text, first=True):
    """'weekly working hours' -> 'Weekly Working Hours' (small words such as 'of' and 'for' stay lowercase)."""
    words = str(text).split(" ")
    return " ".join(_cap_word(w, first and i == 0) if w else w for i, w in enumerate(words))
