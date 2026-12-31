def test_fails_on_purpose():
    # This branch tests the scheduled-issue job and is never merged.
    raise AssertionError("fails on purpose")
