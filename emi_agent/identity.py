"""Strict demo verification parsing and redaction, shared by text and voice."""

import re

from .provider import redact


DIGITS = dict(zip("zero one two three four five six seven eight nine".split(), "0123456789"))
DIGITS.update({"oh": "0", "nought": "0"})
# Hindi digit words (Devanagari and romanized) for multilingual ASR.
for _word, _value in (("शून्य", "0"), ("ज़ीरो", "0"), ("जीरो", "0"), ("एक", "1"), ("दो", "2"), ("तीन", "3"),
                      ("चार", "4"), ("पाँच", "5"), ("पांच", "5"), ("छह", "6"), ("छः", "6"), ("छे", "6"),
                      ("सात", "7"), ("आठ", "8"), ("नौ", "9"),
                      ("shunya", "0"), ("ek", "1"), ("do", "2"), ("teen", "3"), ("char", "4"), ("chaar", "4"),
                      ("paanch", "5"), ("panch", "5"), ("chhe", "6"), ("chhah", "6"), ("saat", "7"),
                      ("aath", "8"), ("nau", "9")):
    DIGITS[_word] = _value
_DEVANAGARI_NUMERALS = str.maketrans("०१२३४५६७८९", "0123456789")


def redact_speech(text, secret):
    if not secret:
        return text
    text = redact(text, secret)
    words = []
    for digit in secret:
        alternatives = [word for word, value in DIGITS.items() if value == digit] + [re.escape(digit)]
        words.append("(?:" + "|".join(alternatives) + ")")
    return re.sub(r"(?<!\w)" + r"[\s,.-]+".join(words) + r"(?!\w)", "[verification redacted]", text, flags=re.IGNORECASE)


def digit_fragment(text):
    """Digits in an utterance made only of digit words or digit characters, else ''.

    Lets the caller join a number the ASR split across two final transcripts.
    """
    value = text.lower().strip().strip(".!?").translate(_DEVANAGARI_NUMERALS)
    parts = re.findall(r"[^\s,.\-!?;:]+", value)
    if not parts or not all(part in DIGITS or part.isdigit() for part in parts):
        return ""
    return "".join(DIGITS.get(part, part) for part in parts)


def verification_digits(text):
    """Accept four digits only, never extract them from mixed intent or full numbers."""
    value = text.lower().strip().strip(".!?")
    value = re.sub(r"^(?:my last four digits are|the last four digits are|the digits are|"
                   r"my number is|my phone number is|it is|it's)\s+", "", value)
    value = value.translate(_DEVANAGARI_NUMERALS)
    # Not \w: Devanagari vowel signs are not word characters and would split words.
    parts = re.findall(r"[^\s,.\-!?;:]+", value)
    normalized = "".join(DIGITS.get(part, part) for part in parts)
    return normalized if re.fullmatch(r"[0-9]{4}", normalized) else text
