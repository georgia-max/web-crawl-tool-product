from brand_ranking.match import Group, Line, MatchOutput, apply_rules, match_names
from brand_ranking.names import name_key


def rules(groups, names, lines=()):
    keyed = {name_key(n, "Nike"): n for n in names}
    ids = {n: f"N{i}" for i, (_, n) in enumerate(sorted(keyed.items()))}
    out = apply_rules([Group(name=g, ids=[ids.get(m, m) for m in ms]) for g, ms in groups],
                      keyed, list(lines), "Nike")
    return {n: out[name_key(n, "Nike")] for n in names}


def test_nickname_joins_existing_line():
    af1 = Line(7, "Air Force 1")
    assert rules([("Air Force 1", ["L7", "AF1"])], ["AF1"], [af1]) == {"AF1": af1}


def test_different_numbers_are_split():
    got = rules([("Pegasus", ["Pegasus 41", "Pegasus 42"])], ["Pegasus 41", "Pegasus 42"])
    assert {line.name for line in got.values()} == {"Pegasus 41", "Pegasus 42"}


def test_existing_lines_are_never_merged():
    a, b = Line(1, "Kobe 9 Protro"), Line(2, "Kobe 9 EM Protro")
    got = rules([("Kobe 9 Protro", ["L1", "L2", "Kobe 9 Low Protro"])], ["Kobe 9 Low Protro"], [a, b])
    assert got == {"Kobe 9 Low Protro": a}


def test_missing_and_unknown_ids():
    got = rules([("Zegama", ["N99"])], ["Zegama"])
    assert got == {"Zegama": Line(None, "Zegama")}


def test_invented_group_name_is_not_used():
    got = rules([("Super Runner", ["Zegama Hike", "Zegama Hike Boot"])], ["Zegama Hike", "Zegama Hike Boot"])
    assert set(got.values()) == {Line(None, "Zegama Hike")}


def test_two_groups_with_one_name_share_a_line():
    zegama = Line(4, "Zegama")
    got = rules([("Zegama", ["Zegama Low"])], ["Zegama Low"], [zegama])
    assert got == {"Zegama Low": zegama}


async def test_no_names_makes_no_call():
    async def ask(*_):
        raise AssertionError("called")

    assert await match_names(ask, "Nike", {}, [Line(1, "Zegama")]) == {}


async def test_sends_existing_lines_and_new_names():
    sent = []

    async def ask(system, user, schema):
        sent.append(user)
        return MatchOutput(groups=[Group(name="Air Force 1", ids=["L7", "N0"])])

    got = await match_names(ask, "Nike", {"af1": "AF1"}, [Line(7, "Air Force 1")])
    assert sent == ["Brand: Nike\nL7: Air Force 1\nN0: AF1"]
    assert got == {"af1": Line(7, "Air Force 1")}
