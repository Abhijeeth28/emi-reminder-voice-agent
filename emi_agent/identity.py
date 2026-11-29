"""Strict demo verification parsing and redaction, shared by text and voice."""

import re

from .provider import redact


DIGITS = dict(zip("zero one two three four five six seven eight nine".split(), "0123456789"))
DIGITS.update({"oh": "0", "nought": "0"})


def redact_speech(text, secret):
    if not secret:
        return text
    text = redact(text, secret)
    words = []
    for digit in secret:
        alternatives = [word for word, value in DIGITS.items() if value == digit] + [re.escape(digit)]
        words.append("(?:" + "|".join(alternatives) + ")")
    return re.sub(r"\b" + r"[\s,.-]+".join(words) + r"\b", "[verification redacted]", text, flags=re.IGNORECASE)


def verification_digits(text):
    """Accept four digits only, never extract them from mixed intent or full numbers."""
    value = text.lower().strip().strip(".!?")
    value = re.sub(r"^(?:my last four digits are|the last four digits are|the digits are|"
                   r"my number is|my phone number is|it is|it's)\s+", "", value)
    parts = re.findall(r"[\w']+", value)
    normalized = "".join(DIGITS.get(part, part) for part in parts)
    return normalized if re.fullmatch(r"[0-9]{4}", normalized) else text
