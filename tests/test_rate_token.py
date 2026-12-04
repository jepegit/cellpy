"""C-rate token grammar (cellpy.utils.rate_token): AcB / cN / Nc."""

from fractions import Fraction

import pytest

from cellpy.utils.rate_token import (
    format_rate_token,
    is_rate_token,
    parse_rate_token,
    rate_token_label,
)


@pytest.mark.parametrize(
    "token, rate",
    [
        ("c4", Fraction(1, 4)),
        ("c20", Fraction(1, 20)),
        ("1c", Fraction(1, 1)),
        ("2c", Fraction(2, 1)),
        ("3c4", Fraction(3, 4)),
        ("3c2", Fraction(3, 2)),
        ("4c5", Fraction(4, 5)),
        ("1c4", Fraction(1, 4)),
    ],
)
def test_parse_accepts_reduced_tokens(token, rate):
    assert parse_rate_token(token) == rate
    assert is_rate_token(token)


@pytest.mark.parametrize(
    "token",
    [
        "",
        None,
        12,
        "0c75",
        "0c4",
        "6c8",
        "2c4",
        "c0",
        "0c",
        "c",
        "cc4",
        "3c4c",
        "capacity_c4",
        "C4",
        "3C4",
    ],
)
def test_parse_rejects_invalid_or_unreduced(token):
    assert parse_rate_token(token) is None
    assert not is_rate_token(token)


@pytest.mark.parametrize(
    "rate, token",
    [
        (Fraction(1, 4), "c4"),
        (0.25, "c4"),
        (Fraction(1, 1), "1c"),
        (1, "1c"),
        (2, "2c"),
        (Fraction(3, 4), "3c4"),
        (0.75, "3c4"),
        (Fraction(3, 2), "3c2"),
        (1.5, "3c2"),
        (Fraction(4, 5), "4c5"),
        (0.8, "4c5"),
    ],
)
def test_format_prefers_shorthand(rate, token):
    assert format_rate_token(rate) == token


@pytest.mark.parametrize(
    "token, label",
    [
        ("c4", "C/4"),
        ("1c", "1C"),
        ("2c", "2C"),
        ("3c4", "3/4C"),
        ("3c2", "3/2C"),
        ("4c5", "4/5C"),
        ("1c4", "C/4"),
    ],
)
def test_labels(token, label):
    assert rate_token_label(token) == label


@pytest.mark.parametrize("token", ["c4", "c20", "1c", "3c4", "3c2", "4c5", "1c4"])
def test_round_trip(token):
    assert format_rate_token(parse_rate_token(token)) == (token if token != "1c4" else "c4")


def test_format_rejects_non_positive():
    with pytest.raises(ValueError):
        format_rate_token(0)
    with pytest.raises(ValueError):
        format_rate_token(-1)
    with pytest.raises(ValueError):
        format_rate_token(float("nan"))
