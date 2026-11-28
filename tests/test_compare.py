from evals.compare import results_match


def test_order_and_names_ignored_with_tolerance():
    assert results_match([("ES", 1052), ("MX", 329)], [["mx", 329], ["es", 1052.0]])
    assert results_match([(79810.23,)], [[79810.0, "extra"]])


def test_rate_as_percent_and_zero_rows():
    assert results_match([(0.015,)], [[1.5]])
    assert results_match([("Dress", 10.0)], [["Dress", 10.0], ["Gift Tote Bag", 0.0]])


def test_mismatch():
    assert not results_match([(785,)], [[1983]])
    assert not results_match([(1,), (2,)], [[1]])
