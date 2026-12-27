from fresnel.icao import BLOCKS, country


def test_known_blocks():
    assert country("ae57d1") == "United States" and country("43c123") == "United Kingdom" and country("0B0123") == "Cuba"
    assert country("152abc") == "Russia" and country("780123") == "China" and country("3c4dd2") == "Germany"


def test_bad_or_unallocated_addresses_give_nothing():
    assert country(None) is None and country("") is None and country("zzzzzz") is None and country("a") is None and country("ffffff") is None


def test_the_table_is_sorted_and_does_not_overlap():
    assert all(a[1] < b[0] and a[0] <= a[1] for a, b in zip(BLOCKS, BLOCKS[1:]))
