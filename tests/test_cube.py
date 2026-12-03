from trs.cube import compress

DOMAINS = {"role": {"Admin", "Editor", "Viewer"}, "op": {"Add", "Change", "Delete"}, "net": {"NetOk", "NetFail"}}


def test_full_column_becomes_wildcard():
    rows = [{"role": "Editor", "op": o, "net": "NetOk"} for o in DOMAINS["op"]]
    assert compress(rows, DOMAINS) == [{"net": "NetOk", "op": "*", "role": "Editor"}]


def test_two_columns_collapse():
    rows = [{"role": "Viewer", "op": o, "net": n} for o in DOMAINS["op"] for n in DOMAINS["net"]]
    assert compress(rows, DOMAINS) == [{"net": "*", "op": "*", "role": "Viewer"}]


def test_partial_column_stays():
    rows = [{"role": "Admin", "op": "Add", "net": "NetOk"}, {"role": "Editor", "op": "Change", "net": "NetOk"}]
    assert compress(rows, DOMAINS) == sorted(rows, key=lambda r: sorted(r.items()))


def test_empty():
    assert compress([], DOMAINS) == []
