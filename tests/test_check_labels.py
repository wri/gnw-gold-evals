"""goldset.check_labels: a plain-language name for every check the harness scores."""

from goldset.buckets import DEDICATED, INFO_ONLY, SHARED
from goldset.check_labels import CHECK_LABELS


def test_every_check_has_a_label():
    checks = set(DEDICATED) | set(SHARED) | set(INFO_ONLY)
    missing = sorted(checks - set(CHECK_LABELS))
    assert not missing, f"add these to goldset/check_labels.py: {missing}"


def test_labels_are_complete():
    for key, entry in CHECK_LABELS.items():
        assert entry.label and entry.what, key
        assert entry.scored_by in ("code", "ai"), key
