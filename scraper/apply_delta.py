"""Neue Spiele (vom Browser ausgewertet) in data/stats.json einrechnen.

Aufruf:  python scraper/apply_delta.py delta.json

delta.json = Liste von Spielen:
  {"id","lg":"e"|"t","h","a","sc":"x:y","k":"reg"|"ot"|"so","d":"MM-DD",
   "gp":[Zeilenindex,...],            # gespielt, ohne Punkte
   "pts":[[idx,gp,g,a,pp,sh,gw],...], # mit Skorerpunkten
   "neu":[[team,name,num,pos,gp,g,a,pp,sh,gw],...]}  # noch nicht in der Liste
Die Zeilenindizes beziehen sich auf players[lg] der aktuellen stats.json.
Bereits eingerechnete Spiel-IDs stehen in data/applied.json (kein Doppelzaehlen).
"""
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(__file__))
from update import DATA, STATS_FILE, VERLAUF_TEAM, VERLAUF_LG, jahrgaenge, norm  # noqa: E402

APPLIED = os.path.join(DATA, "applied.json")
SEASON_YEAR = {"09": "2026", "10": "2026", "11": "2026", "12": "2026"}  # sonst 2027


def num(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return 0


def add(row, i, d):
    row[i] = str(num(row[i]) + d) if isinstance(row[i], str) else num(row[i]) + d


def main(path):
    delta = json.load(open(path, encoding="utf-8"))
    S = json.load(open(STATS_FILE, encoding="utf-8"))
    applied = set(json.load(open(APPLIED))) if os.path.exists(APPLIED) else set()
    jg = jahrgaenge()
    base_len = {lg: len(S["players"][lg]) for lg in ("elit", "top")}
    newkeys = {}
    n = 0
    for g in delta:
        if g["id"] in applied:
            print("schon eingerechnet:", g["id"])
            continue
        lg = "elit" if g["lg"] == "e" else "top"
        P = S["players"][lg]
        team_reg = {}
        for r in P[:base_len[lg]]:
            team_reg.setdefault(r[2], Counter())[(r[0], r[1])] += 1
        game_pl = {}  # (team,name) -> [gp,g,a]
        for i in g["gp"]:
            assert 0 <= i < base_len[lg], (g["id"], i)
            add(P[i], 6, 1)
            game_pl[(P[i][2], P[i][3])] = [1, 0, 0]
        for i, gp, gl, a, pp, sh, gw in g["pts"]:
            assert 0 <= i < base_len[lg], (g["id"], i)
            r = P[i]
            for col, v in ((6, gp), (7, gl), (8, a), (9, gl + a), (10, pp), (11, sh), (12, gw)):
                add(r, col, v)
            game_pl[(r[2], r[3])] = [gp, gl, a]
        for team, name, nr, pos, gp, gl, a, pp, sh, gw in g["neu"]:
            key = (lg, team, name)
            if key in newkeys:
                r = newkeys[key]
                for col, v in ((6, gp), (7, gl), (8, a), (9, gl + a), (10, pp), (11, sh), (12, gw)):
                    add(r, col, v)
            else:
                reg, gr = team_reg.get(team, Counter({("", ""): 1})).most_common(1)[0][0]
                j = jg.get(norm(name), ["", ""])
                r = [reg, gr, team, name, nr, pos] + [str(v) for v in (gp, gl, a, gl + a, pp, sh, gw)] + [j[0], j[1]]
                P.append(r)
                newkeys[key] = r
            game_pl[(team, name)] = [gp, gl, a]
        # Tabellen
        x, y = map(int, g["sc"].split(":"))
        for grp in S["tables"].get(lg, {}).values():
            for t in grp:
                if t["team"] not in (g["h"], g["a"]):
                    continue
                f, ag = (x, y) if t["team"] == g["h"] else (y, x)
                t["sp"] += 1; t["gf"] += f; t["ga"] += ag
                t["open"] = max(0, t.get("open", 0) - 1)
                if f > ag:
                    if g["k"] == "reg":
                        t["w"] += 1; t["pts"] += 3
                    else:
                        t["otw"] += 1; t["pts"] += 2
                elif g["k"] == "reg":
                    t["l"] += 1
                else:
                    t["otl"] += 1; t["pts"] += 1
        # Verlauf
        date = f"{SEASON_YEAR.get(g['d'][:2], '2027')}-{g['d']}"
        if lg == VERLAUF_LG and VERLAUF_TEAM in (g["h"], g["a"]):
            home = g["h"] == VERLAUF_TEAM
            pos_of = {(r[2], r[3]): r[5] for r in P}
            Pv = {name: [gl, a] for (team, name), (gp, gl, a) in game_pl.items()
                  if team == VERLAUF_TEAM and gp and pos_of.get((team, name)) != "G"}
            S["verlauf"]["games"].append({"d": date, "opp": g["a"] if home else g["h"], "home": home,
                                          "sc": f"{x}:{y}" if home else f"{y}:{x}", "P": Pv})
            S["verlauf"]["games"].sort(key=lambda v: v["d"])
        S["games"][lg] = S["games"].get(lg, 0) + 1
        S["stand"] = max(S["stand"], date)
        applied.add(g["id"])
        n += 1
    for lg, groups in S["tables"].items():
        for k in groups:
            groups[k].sort(key=lambda t: (-t["pts"], -(t["gf"] - t["ga"]), -t["gf"]))
    S["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with open(STATS_FILE, "w", encoding="utf-8") as f:
        json.dump(S, f, ensure_ascii=False, separators=(",", ":"))
    with open(APPLIED, "w") as f:
        json.dump(sorted(applied), f)
    print(f"{n} Spiele eingerechnet, {len(newkeys)} neue Spieler. Elit {S['games']['elit']}, "
          f"Top {S['games']['top']}, Stand {S['stand']}")


if __name__ == "__main__":
    main(sys.argv[1])
