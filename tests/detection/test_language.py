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


@pytest.mark.parametrize(
    "t",
    [
        "fraud", "fraudulent", "theft", "stolen", "embezzle", "embezzled", "embezzlement",
        "kickback", "criminal", "frauds", "fraudulently", "criminals", "criminally",
        "thefts", "stealing", "steals", "bribed", "laundered", "scams", "crimes",
    ],
)
def test_spec_words_and_inflections_rejected(t):
    with pytest.raises(AccusatoryLanguageError):
        assert_neutral(f"Payment flagged as {t.upper()} today")
    with pytest.raises(AccusatoryLanguageError):
        assert_neutral(t)


@pytest.mark.parametrize("t", ["defrauded", "FRAUDX9", "prefraud-id", "scampi order"])
def test_embedded_not_banned(t):
    assert assert_neutral(t) is None
