"""Testet den Parser mit echten, gespeicherten SIHF-Antworten (ohne Netz)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scraper"))
import update as U  # noqa: E402

FX = os.path.join(HERE, "fixtures")


def fx(name):
    with open(os.path.join(FX, name + ".html"), encoding="utf-8") as f:
        return f.read()


def test_short():
    s = U.parse_short(fx("short_elit_done"))
    assert s["lg"] == "elit" and s["status"] == "final" and s["rs"] and s["region"] == "Zentralschweiz", s
    assert s["home"] == "EHC Olten Prospect" and s["score"] == [5, 1], s
    t = U.parse_short(fx("short_top_ot"))
    assert t["lg"] == "top" and t["gr"] == "1" and t["status"] == "final" and t["region"] == "Ostschweiz", t
    assert U.parse_short(fx("short_abg"))["status"] == "abandoned"
    assert U.parse_short(fx("short_open"))["status"] == "open"
    assert U.parse_short(fx("short_other"))["lg"] is None          # U14-A wird ignoriert
    assert U.parse_short(fx("short_none")) is None                  # Fehlerseite


def test_header():
    h = U.parse_header(fx("header"))
    assert h["date"] == "2026-10-03" and h["periods"] == ["0:1", "2:4", "4:1", "0:1"] and "OT" in h["extra"], h


def test_lineup_timeline():
    lu = U.parse_lineup(fx("lineup"))
    assert set(lu) == {"EHC Olten Prospect", "Hockey Innerschwyz HCI"}, lu.keys()
    olten = lu["EHC Olten Prospect"]
    assert olten["Raphael Giger"]["pos"] == "F" and olten["Leon Flury"]["pos"] == "G", olten
    goals = U.parse_timeline(fx("timeline"))
    assert len(goals) == 6, len(goals)                               # 5:1
    rg = [g for g in goals if g["scorer"] == "Raphael Giger"]
    assert len(rg) == 1 and rg[0]["team"] == "EHC Olten Prospect", rg
    for g in goals:                                                  # alle Namen in der Aufstellung
        assert g["scorer"] in lu[g["team"]], g
        for a in g["assists"]:
            assert a in lu[g["team"]], (a, g)


def test_shootout_excluded():
    lu = U.parse_lineup(fx("lineup_so"))
    goals = U.parse_timeline(fx("timeline_so"))
    assert len(goals) == 12, len(goals)                              # 6:6 nach 60 Min, Penalty-Sieg zaehlt nicht
    for g in goals:
        assert g["scorer"] in lu[g["team"]], g


def test_evaluate(monkeypatch=None):
    pages = {
        "GetGameDetailHeader": fx("header").replace("03.10.2026", "05.12.2026")
        .replace("0:1</div>", "X", 0),
        "GetGameLineup": fx("lineup"),
        "GetTimeline": fx("timeline"),
    }
    orig = U.get
    U.get = lambda path, tries=3: next(v for k, v in pages.items() if k in path)
    try:
        # Kopf eines 5:1-Spiels nachbilden
        pages["GetGameDetailHeader"] = (
            '<span class="c-game-detail-header__date">05.12.2026 - Ende</span>'
            '<div class="c-game-detail-header__period">2:0</div>'
            '<div class="c-game-detail-header__period">2:1</div>'
            '<div class="c-game-detail-header__period">1:0</div>')
        g = U.evaluate_game({"id": "x", "lg": "elit"})
    finally:
        U.get = orig
    assert g["kind"] == "reg" and not g["problems"], g["problems"]
    r = g["stats"]["EHC Olten Prospect|Raphael Giger"]
    assert r[2] == 1 and r[3] == 1, r                                # 1 Spiel, 1 Tor


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
