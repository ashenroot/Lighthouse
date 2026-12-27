from fresnel.icao import BLOCKS, country


def test_known_blocks():
    assert country("ae57d1") == "United States" and country("43c123") == "United Kingdom" and country("0B0123") == "Cuba"
    assert country("152abc") == "Russia" and country("780123") == "China" and country("3c4dd2") == "Germany"


def test_bad_or_unallocated_addresses_give_nothing():
    assert country(None) is None and country("") is None and country("zzzzzz") is None and country("a") is None and country("ffffff") is None


def test_the_table_is_sorted_and_does_not_overlap():
    assert all(a[1] < b[0] and a[0] <= a[1] for a, b in zip(BLOCKS, BLOCKS[1:]))


def test_the_conus_outline_and_thinning():
    from fresnel.areas import CONUS, inside, thin
    outline = [list(p) for p in CONUS]
    for lat, lon in ((41.9, -87.6), (47.6, -122.3), (40.8, -73.0), (37.77, -122.42), (33.7, -84.4)):
        assert inside(outline, lat, lon)
    for lat, lon in ((43.7, -79.4), (23.1, -82.4), (32.5, -117.0), (27.0, -90.0), (61.2, -149.9), (21.3, -157.9)):
        assert not inside(outline, lat, lon)
    square = [(0, 0), (0, 1), (0.0001, 2), (0, 3), (3, 3), (3, 0)]
    assert thin(square, 0.01) == [(0, 0), (0, 3), (3, 3), (3, 0)]
