import asyncio
from datetime import date

import pytest

from app.agent import explicit_date_offset, handle
from app.translit import english_words


@pytest.mark.parametrize("text", ["29", "29th", "29 december", "29/12"])
def test_explicit_dates(text):
    assert explicit_date_offset(text, date(2026, 12, 27)) == 2


def test_kannada_keyboard_english():
    assert english_words("ತುೇಸದಾಯ") == "tuesday"
    assert english_words("೨೯ತಹ ದೇಚೇಮಬೇರ").endswith("december")
    assert english_words("ನಾಳೆ ಸಂಜೆ") == "ನಾಳೆ ಸಂಜೆ"
