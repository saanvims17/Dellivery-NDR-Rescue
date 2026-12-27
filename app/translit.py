"""Read English date words typed on a Kannada transliteration keyboard."""
import re

_LETTERS = dict(zip(
    "ಕಖಗಘಚಛಜಝಟಠಡಢಣತಥದಧನಪಫಬಭಮಯರಲವಶಷಸಹಳ",
    "k k g g c c j j t th d d n t th d d n p f b b m y r l v s s s h l".split()))
_LETTERS["ಂ"] = "n"

_WORDS = ("monday tuesday wednesday thursday friday saturday sunday "
          "tomorrow today morning afternoon evening december january").split()


def _skeleton(word):
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[aeiouy]", "", word))


_BY_SKELETON = {_skeleton(w): w for w in _WORDS if len(_skeleton(w)) >= 3}


def english_words(text):
    def swap(match):
        token = match.group()
        skeleton = _skeleton("".join(_LETTERS.get(c, "") for c in token))
        return _BY_SKELETON.get(skeleton, token)

    text = re.sub(r"(?<=\d)\s*ತಹ", "th", text)
    return re.sub(r"[\u0C80-\u0CE5\u200c\u200d]+", swap, text)
