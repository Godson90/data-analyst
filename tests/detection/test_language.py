import pytest

from detection.language import AccusatoryLanguageError, assert_neutral


@pytest.mark.parametrize("t", ["FRAUD here", "a kickback", "embezzlement"])
def test_banned_words_rejected(t):
    with pytest.raises(AccusatoryLanguageError):
        assert_neutral(t)


def test_neutral_words_allowed():
    assert_neutral("Potential exception requires verification")


def test_substring_not_banned():
    # whole-word only
    assert assert_neutral("defrauded-free vendor id FRAUDX9") is None
