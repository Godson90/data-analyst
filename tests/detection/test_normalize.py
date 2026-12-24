import pytest

from detection.normalize import norm_digits, norm_invoice, norm_text


@pytest.mark.parametrize("s", ["INV-00123", "inv 123", "000123", "123"])
def test_norm_invoice_variants(s):
    assert norm_invoice(s) == "123"


def test_norm_invoice_empty():
    assert norm_invoice("") is None
    assert norm_invoice(None) is None
    assert norm_invoice("---") is None


def test_norm_text_addresses():
    assert norm_text("12 Main St.") == norm_text("12  main street")
    assert norm_text("5 Oak Ave, Ste 4") == norm_text("5 oak avenue suite 4")
    assert norm_text("  ") is None
    assert norm_text(None) is None


def test_norm_digits():
    assert norm_digits("(555) 123-4567") == "5551234567"
    assert norm_digits("abc") is None
    assert norm_digits(None) is None
