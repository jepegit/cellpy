"""C-rate token grammar for check-up / RPT reading names.

**Single place** for the token pattern, parser and formatter. Every cellpy
caller (``checkup_readings`` rated names, future #888 filters) goes through
this module. Change the format later (e.g. to ``0_75c``) by editing here and
the tests — not by scattering regexes.

Meaning: absolute C-rate = numerator / denominator.

| Form | Meaning | Examples |
| --- | --- | --- |
| ``AcB`` | A/B × C | ``3c4`` = 0.75C, ``3c2`` = 1.5C, ``4c5`` = 0.8C |
| ``cN`` | shorthand for ``1cN`` (C/N) | ``c4`` = C/4 |
| ``Nc`` | shorthand for ``Nc1`` (N×C) | ``1c`` = 1C |

Canonical form uses a **reduced** fraction. Unreduced tokens such as ``6c8``
are **rejected**. Zero numerator or denominator is rejected. ``0c75`` is
invalid (zero numerator); it is not an alternate spelling of 0.75C.

Semantics match BatBase ``runs.rate_token`` (ife-bat/batbase PR #1276).
"""

from __future__ import annotations

import math
import re
from fractions import Fraction

__all__ = [
    "rate_token_pattern",
    "parse_rate_token",
    "format_rate_token",
    "rate_token_label",
    "is_rate_token",
]

# Width of each integer side. Widen here (+ tests) if tokens need more digits.
_DIGITS = r"\d{1,3}"

# Full ``AcB`` is tried first so ``1c4`` is not parsed as shorthand ``1c``.
_TOKEN_RE = re.compile(
    rf"^(?:(?P<a>{_DIGITS})c(?P<b>{_DIGITS})"
    rf"|c(?P<c_only>{_DIGITS})"
    rf"|(?P<n_only>{_DIGITS})c)$"
)


def rate_token_pattern() -> str:
    """Regex fragment for a rate token (no anchors). For rated reading names."""
    return rf"(?:{_DIGITS}c{_DIGITS}|c{_DIGITS}|{_DIGITS}c)"


def parse_rate_token(token: object) -> Fraction | None:
    """Parse a rate token to a reduced ``Fraction`` (absolute C-rate), or None.

    Accepts ``AcB``, ``cN`` and ``Nc``. Rejects unreduced fractions, zeros,
    and anything that does not match the pattern.
    """
    if not isinstance(token, str) or not token:
        return None
    found = _TOKEN_RE.fullmatch(token)
    if found is None:
        return None
    if found["a"] is not None:
        numerator, denominator = int(found["a"]), int(found["b"])
    elif found["c_only"] is not None:
        numerator, denominator = 1, int(found["c_only"])
    else:
        numerator, denominator = int(found["n_only"]), 1
    if numerator == 0 or denominator == 0:
        return None
    if math.gcd(numerator, denominator) != 1:
        return None
    return Fraction(numerator, denominator)


def format_rate_token(rate: Fraction | float | int) -> str:
    """Canonical token for an absolute C-rate (reduced; prefers ``cN`` / ``Nc``).

    Raises ``ValueError`` when the rate is not a positive finite value that
    fits the digit budget as a reduced fraction.
    """
    try:
        if isinstance(rate, Fraction):
            frac = rate
        else:
            number = float(rate)
            if not math.isfinite(number) or number <= 0:
                raise ValueError(rate)
            frac = Fraction(number).limit_denominator(10**3 - 1)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Not a positive C-rate: {rate!r}") from exc
    if frac.numerator <= 0 or frac.denominator <= 0:
        raise ValueError(f"Not a positive C-rate: {rate!r}")
    numerator, denominator = frac.numerator, frac.denominator
    # Matches ``_DIGITS = \d{1,3}``; raise when the reduced form cannot be spelled.
    max_n = 999
    if numerator > max_n or denominator > max_n:
        raise ValueError(f"C-rate {frac} does not fit the token digit budget")
    if numerator == 1 and denominator > 1:
        return f"c{denominator}"
    if denominator == 1:
        return f"{numerator}c"
    return f"{numerator}c{denominator}"


def rate_token_label(token: object) -> str:
    """Human label: ``c4`` → ``C/4``, ``1c`` → ``1C``, ``3c4`` → ``3/4C``."""
    frac = parse_rate_token(token)
    if frac is None:
        return str(token or "")
    numerator, denominator = frac.numerator, frac.denominator
    if numerator == 1 and denominator > 1:
        return f"C/{denominator}"
    if denominator == 1:
        return f"{numerator}C"
    return f"{numerator}/{denominator}C"


def is_rate_token(token: object) -> bool:
    """True when ``token`` is a valid (reduced) rate token."""
    return parse_rate_token(token) is not None
