#!/usr/bin/env python3
"""Holt die U14-Elit- und U14-Top-Spiele (Regular Season) aus dem SIHF Game Center
und schreibt data/stats.json fuer die App.

Ablauf:
  1. Spiel-IDs pruefen (Kurzbericht /GameShort). Beim ersten Lauf wird der ganze
     ID-Bereich der Saison abgesucht, danach nur noch offene Spiele und neue IDs.
  2. Beendete Spiele einmal auswerten (Spielkopf, Aufstellung, Verlauf) und im
     Cache data/cache.json ablegen.
  3. Aus dem Cache Skorerlisten und Tabellen berechnen -> data/stats.json.

Aufruf:  python scraper/update.py            (normaler Lauf)
         FULL_SCAN=1 python scraper/update.py (ganzen ID-Bereich neu absuchen)
"""
import json
import os
import re
import sys
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

BASE = "https://www.sihf.ch"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
CACHE_FILE = os.path.join(DATA, "cache.json")
STATS_FILE = os.path.join(DATA, "stats.json")
JG_AUTO = os.path.join(DATA, "jahrgaenge.json")
JG_MANUAL = os.path.join(DATA, "jahrgaenge_manuell.json")

SEASON_PREFIX = 2027_0009  # Saison 2026/27: IDs 20270009xxxxxx
ID_FIRST = 20270009250000
ID_LAST_INITIAL = 20270009270000
LOOKAHEAD = 1500           # so weit ueber die hoechste bekannte ID hinaus suchen
# Bekannte ID-Bloecke der U14-Spiele 2026/27 (Elit und Top inkl. verschobene Spiele).
# Der "volle" Scan sucht nur hier (+ Reserve) statt 20'000 IDs abzuklappern.
KNOWN_BLOCKS = [(20270009254300, 20270009254900), (20270009256850, 20270009257550),
                (20270009258300, 20270009259350), (20270009262850, 20270009265200)]
TIME_BUDGET = float(os.environ.get("TIME_BUDGET_MIN", "40")) * 60   # danach sauber speichern
T0 = time.time()
LOCK = threading.Lock()
LEAGUES = {"122": "elit", "123": "top"}
VERLAUF_TEAM = "EHC Olten Prospect"   # Team fuer den Reiter "Verlauf"
VERLAUF_LG = "elit"
WORKERS = int(os.environ.get("WORKERS", "10"))

HEADERS = {
    "User-Agent": "U14-Skorerliste (privat, GitHub Action; 1x taeglich)",
    "Accept-Language": "de-CH,de;q=0.9",
}
session = requests.Session()
session.headers.update(HEADERS)


# --------------------------------------------------------------------------- Netz
def get(path, tries=3):
    for i in range(tries):
        try:
            r = session.get(BASE + path, timeout=15)
            if r.status_code == 200:
                return r.text
            if r.status_code in (404, 500):
                return None          # ID existiert nicht
        except requests.RequestException:
            pass
        if i + 1 < tries:
            time.sleep(1.0 * (i + 1))
    return None


def norm(s):
    return unicodedata.normalize("NFC", s or "").strip().lower()


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


# ------------------------------------------------------------------------ Parser
FINAL_RE = re.compile(r"^(Ende|Fin|Fine|Final|Finished)$", re.I)
ABANDONED_RE = re.compile(r"Abgebrochen|Interrompu|Interrotta|Abandoned", re.I)


def parse_short(html):
    """Kurzbericht -> dict oder None (wenn kein Spiel / andere Liga)."""
    if not html:
        return None
    s = BeautifulSoup(html, "html.parser")
    el = s.select_one("[data-game-id]")
    if not el:
        return None
    lg = el.get("data-league-id", "")
    phase = clean((s.select_one(".c-game-preview__phase-name") or s).get_text(" "))
    times = [clean(t.get_text(" ")) for t in s.select(".c-game-preview__time")]
    teams = [clean(t.get_text(" ")) for t in s.select(".c-game-preview__team-name")]
    scores = [clean(t.get_text(" ")) for t in s.select(".c-game-preview__team-score")]
    status = "open"
    if any(ABANDONED_RE.search(t) for t in times):
        status = "abandoned"
    elif times and FINAL_RE.match(times[0]):
        status = "final"
    elif el.get("data-is-live") == "true":
        status = "live"
    gr = re.search(r"Gr\.\s*(\d+)", phase)
    return {
        "id": el.get("data-game-id"),
        "lg": LEAGUES.get(lg),
        "league_id": lg,
        "region": el.get("data-region-name", ""),
        "phase": phase,
        "rs": phase.lower().startswith("regular season"),
        "gr": gr.group(1) if gr else "",
        "status": status,
        "home": teams[0] if len(teams) > 0 else "",
        "away": teams[1] if len(teams) > 1 else "",
        "score": [int(x) for x in scores[:2]] if len(scores) >= 2 and all(x.isdigit() for x in scores[:2]) else None,
    }


def parse_header(html):
    s = BeautifulSoup(html or "", "html.parser")
    date = clean((s.select_one(".c-game-detail-header__date") or s).get_text(" "))
    m = re.search(r"(\d\d)\.(\d\d)\.(\d{4})", date)
    iso = f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else ""
    periods = [clean(p.get_text(" ")) for p in s.select(".c-game-detail-header__period")]
    periods = [p for p in periods if re.fullmatch(r"\d+:\d+", p)]
    labels = " ".join(clean(l.get_text(" ")) for l in s.select(".c-game-detail-header__period-label")).upper()
    return {"date": iso, "periods": periods, "extra": labels}


POS_MAP = [
    (re.compile(r"goalie|gardien|portiere|torh", re.I), "G"),
    (re.compile(r"verteid|d[ée]fens|difens", re.I), "D"),
    (re.compile(r"st[üu]rm|attaqu|attacc|forward", re.I), "F"),
]


def pos_of(title):
    for rx, p in POS_MAP:
        if rx.search(title):
            return p
    return ""


def parse_lineup(html):
    """-> {team: {name: {"num":..,"pos":..}}}"""
    s = BeautifulSoup(html or "", "html.parser")
    btns = [clean(b.get_text(" ")) for b in s.select(".js-lineup-filter-btn")]
    out = {}
    for i, sec in enumerate(s.select("section.js-lineup-team")):
        team = btns[i] if i < len(btns) else f"Team {i+1}"
        players = out.setdefault(team, {})
        for grp in sec.select(".c-lineup-group"):
            t = grp.select_one(".c-lineup-group__title")
            title = clean(t.get_text(" ")) if t else ""
            pos = pos_of(title)
            if not pos:
                continue  # Coach / Staff
            for pl in grp.select(".c-lineup-player"):
                if "c-lineup-player--coach" in (pl.get("class") or []):
                    continue
                fn = pl.select_one(".c-lineup-player__first-name")
                ln = pl.select_one(".c-lineup-player__last-name")
                name = clean(f"{fn.get_text(' ') if fn else ''} {ln.get_text(' ') if ln else ''}")
                if not name:
                    continue
                num = pl.select_one(".c-lineup-player__number")
                num = clean(num.get_text(" ")).lstrip("#") if num else ""
                prev = players.get(name)
                if prev and prev["pos"] != "G":
                    continue
                players[name] = {"num": num, "pos": pos}
    return out


ASSIST_RE = re.compile(r"[\s,]*(.+?)\s*\((\d+)\)")


def parse_timeline(html):
    """-> Liste von Toren: {"team","tags","scorer","assists":[...]}; Penaltys ausgenommen."""
    s = BeautifulSoup(html or "", "html.parser")
    goals = []
    for ev in s.select(".c-game-stream__event"):
        if not ev.select_one(".c-game-stream__tag--goal"):
            continue
        logo = ev.select_one("img.c-game-stream__team-logo")
        team = clean(logo.get("alt", "")) if logo else ""
        d = ev.select_one(".c-game-stream__event-description")
        if not d:
            continue
        strongs = [clean(x.get_text(" ")) for x in d.select("strong")]
        if not strongs or strongs[0] == "SO" or len(strongs) != 3:
            continue  # Penaltyschiessen
        full = clean(d.get_text(" "))
        sc = strongs[2]
        scorer = re.sub(r"\s*\(\d+\)\s*$", "", sc).strip()
        rest = full[full.find(sc) + len(sc):] if sc in full else ""
        # SIHF zeigt seit Dez. 2026 keine Zaehler "(n)" mehr hinter den Namen
        assists = [re.sub(r"\(\d+\)", "", a).strip() for a in rest.split(",")]
        assists = [a for a in assists if a]
        goals.append({"team": team, "tags": strongs[0], "scorer": scorer, "assists": assists})
    return goals


# ----------------------------------------------------------------- Spielauswertung
def evaluate_game(g):
    """Holt Kopf, Aufstellung und Verlauf eines beendeten Spiels."""
    gid = g["id"]
    head = parse_header(get(f"/umbraco/GameCenter/GameDetail/GetGameDetailHeader?gameId={gid}"))
    lineup_html = get(f"/umbraco/GameCenter/GameDetail/GetGameLineup?gameId={gid}")
    tl_html = get(f"/umbraco/GameCenter/GameDetail/GetTimeline?gameId={gid}")
    if lineup_html is None or tl_html is None:
        return None  # spaeter nochmals versuchen
    return apply_parsed(g, head, parse_lineup(lineup_html), parse_timeline(tl_html))


def apply_parsed(g, head, lineup, goals):
    """Wertet bereits gelesene Daten (Kopf, Aufstellung, Tore) eines Spiels aus."""
    stats = {}  # (team,name) -> [num,pos,gp,g,a,pp,sh,gw]

    def row(team, name):
        key = f"{team}|{name}"
        if key not in stats:
            info = lineup.get(team, {}).get(name, {"num": "", "pos": ""})
            stats[key] = [info["num"], info["pos"], 0, 0, 0, 0, 0, 0]
        return stats[key]

    for team, players in lineup.items():
        for name in players:
            row(team, name)[2] = 1
    problems = []
    for gl in goals:
        if gl["scorer"] not in lineup.get(gl["team"], {}):
            problems.append(f"Torschuetze nicht in Aufstellung: {gl['team']} / {gl['scorer']}")
        r = row(gl["team"], gl["scorer"])
        r[3] += 1
        if "PP" in gl["tags"]:
            r[5] += 1
        if "SH" in gl["tags"]:
            r[6] += 1
        if "GWG" in gl["tags"]:
            r[7] += 1
        for a in gl["assists"]:
            row(gl["team"], a)[4] += 1
    p = [tuple(map(int, x.split(":"))) for x in head["periods"]]
    score = (sum(a for a, b in p), sum(b for a, b in p)) if p else (None, None)
    reg = (sum(a for a, b in p[:3]), sum(b for a, b in p[:3])) if p else (0, 0)
    kind = "reg"
    if p and score[0] == score[1] or re.search(r"\b(SO|PS)\b", head["extra"]):
        kind = "so"  # nach Penaltyschiessen
    elif len(p) >= 4 or "OT" in head["extra"]:
        kind = "ot"
    if score[0] is not None and kind != "so" and score[0] + score[1] != len(goals):
        problems.append(f"Tore im Verlauf ({len(goals)}) passen nicht zum Resultat {score}")
    with LOCK:
        g.update({"date": head["date"], "periods": head["periods"], "kind": kind,
                  "teams": list(lineup.keys()), "stats": stats, "problems": problems, "done": True})
    return g


# --------------------------------------------------------------------- Scan & Cache
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def elapsed():
    return time.time() - T0


def scan(ids):
    with ThreadPoolExecutor(WORKERS) as ex:
        it = ex.map(lambda i: get(f"/umbraco/GameCenter/GameShort/Get?gameId={i}&displayStyle=compact", tries=2), ids)
        for n, (gid, html) in enumerate(zip(ids, it), 1):
            if n % 500 == 0:
                print(f"  {n}/{len(ids)} IDs geprueft ({elapsed()/60:.1f} min)", flush=True)
            yield gid, parse_short(html)


def save(cache):
    os.makedirs(DATA, exist_ok=True)
    tmp = CACHE_FILE + ".tmp"
    with LOCK, open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, CACHE_FILE)


def probe():
    """Kurzer Test mit einem bekannten Spiel, damit Abrufprobleme im Log sichtbar sind."""
    url = BASE + "/umbraco/GameCenter/GameShort/Get?gameId=20270009254400&displayStyle=compact"
    try:
        r = session.get(url, timeout=20)
        body = r.text[:300].replace("\n", " ")
        print(f"Test-Abruf: HTTP {r.status_code}, {len(r.text)} Zeichen, Server={r.headers.get('server')}", flush=True)
        print(f"  Anfang: {body}", flush=True)
        return r.status_code == 200 and "data-game-id" in r.text
    except requests.RequestException as e:
        print(f"Test-Abruf fehlgeschlagen: {e!r}", flush=True)
        return False


def main():
    if not probe():
        print("SIHF liefert keine Spieldaten - Abbruch, bisherige Daten bleiben.")
        sys.exit(0)
    cache = load_json(CACHE_FILE, {"meta": {}, "games": {}})
    games = cache["games"]
    meta = cache["meta"]
    full = os.environ.get("FULL_SCAN") == "1" or not games
    max_seen = int(meta.get("max_seen", ID_FIRST))

    if full:
        ids = set()
        for a, b in KNOWN_BLOCKS:
            ids |= set(range(a, b + 1))
        ids |= set(range(max_seen - 200, max_seen + LOOKAHEAD + 1))
        ids |= {int(i) for i in games}
        ids = sorted(ids)
    else:
        recheck = [int(i) for i, g in games.items() if g["status"] not in ("final", "abandoned")]
        ids = sorted(set(recheck) | set(range(max_seen - 200, max_seen + LOOKAHEAD + 1)))
    print(f"Pruefe {len(ids)} IDs ({'voller Scan' if full else 'offene + neue'}) ...", flush=True)

    found = 0
    missing = set()
    ids_set = set(ids)
    for gid, sh in scan(ids):
        if not sh:
            missing.add(gid)
            continue
        max_seen = max(max_seen, gid)
        if not sh["lg"] or not sh["rs"]:
            continue
        found += 1
        old = games.get(sh["id"], {})
        if old.get("done") and sh["status"] == "final":
            continue
        old.pop("missing", None)
        old.update(sh)
        games[sh["id"]] = old
    meta["max_seen"] = max_seen
    # Spiele, die nicht mehr existieren (gestrichen), aus dem Cache entfernen
    for gid, g in list(games.items()):
        if g.get("done") or int(gid) not in ids_set:
            continue
        if int(gid) in missing:
            g["missing"] = g.get("missing", 0) + 1
            if g["missing"] >= 2:
                del games[gid]
        else:
            g.pop("missing", None)

    todo = [g for g in games.values() if g["status"] == "final" and not g.get("done")]
    print(f"{found} U14-Spiele gefunden, {len(todo)} neue beendete Spiele werden ausgewertet ...", flush=True)
    meta["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save(cache)
    print(f"Scan fertig nach {elapsed()/60:.1f} min", flush=True)
    done_n = 0
    with ThreadPoolExecutor(max(2, WORKERS // 2)) as ex:
        futs = []
        for g in todo:
            futs.append(ex.submit(lambda g=g: None if elapsed() > TIME_BUDGET else evaluate_game(g)))
        for fu in futs:
            res = fu.result()
            if res is None:
                continue
            done_n += 1
            if res.get("problems"):
                print("  Hinweis", res["id"], "; ".join(res["problems"]))
            if done_n % 25 == 0:
                save(cache)
                print(f"  {done_n}/{len(todo)} Spiele ausgewertet ({elapsed()/60:.1f} min)", flush=True)
    if done_n < len(todo):
        print(f"{len(todo)-done_n} Spiele noch nicht ausgewertet (Zeitbudget/Abruffehler) - folgen beim naechsten Lauf.")

    save(cache)
    stats = build_stats(cache)
    old = load_json(STATS_FILE, {}).get("games", {})
    new_n = stats["games"]["elit"] + stats["games"]["top"]
    if new_n < old.get("elit", 0) + old.get("top", 0):
        # Cache noch im Aufbau (erster Lauf) oder SIHF nicht erreichbar:
        # bisherige App-Daten nicht durch eine kuerzere Liste ersetzen.
        print(f"Erst {new_n} Spiele im Cache - stats.json bleibt vorerst unveraendert.")
        return
    with open(STATS_FILE, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Fertig: Elit {stats['games']['elit']} Spiele, Top {stats['games']['top']} Spiele, Stand {stats['stand']}")


# ----------------------------------------------------------------- Auswertung gesamt
def jahrgaenge():
    auto = {norm(k): v for k, v in load_json(JG_AUTO, {}).items()}
    for k, v in load_json(JG_MANUAL, {}).items():
        if k.startswith("_"):
            continue
        auto[norm(k)] = [str(v), "Geburtsjahrgang laut eigener Angabe"]
    return auto


def build_stats(cache):
    jg = jahrgaenge()
    games = [g for g in cache["games"].values() if g.get("done")]
    out = {"stand": max((g["date"] for g in games if g.get("date")), default=""),
           "updated": cache["meta"].get("updated", ""), "games": {}, "players": {}, "tables": {},
           "open": {}}
    for lg in ("elit", "top"):
        lg_games = [g for g in games if g["lg"] == lg]
        out["games"][lg] = len(lg_games)
        out["open"][lg] = sum(1 for g in cache["games"].values()
                              if g["lg"] == lg and g["status"] in ("open", "live"))
        # Region und Gruppe pro Team: haeufigster Wert
        team_reg, team_gr = defaultdict(Counter), defaultdict(Counter)
        for g in cache["games"].values():
            if g["lg"] != lg:
                continue
            for t in (g.get("home"), g.get("away")):
                if t:
                    team_reg[t][g["region"]] += 1
                    if g.get("gr"):
                        team_gr[t][g["gr"]] += 1
        agg = {}
        for g in lg_games:
            for key, s in g["stats"].items():
                team, name = key.split("|", 1)
                a = agg.setdefault(key, [team, name, s[0], s[1], 0, 0, 0, 0, 0, 0])
                if s[0]:
                    a[2] = s[0]
                if s[1] and (not a[3] or a[3] == "G"):
                    a[3] = s[1]
                for i in range(6):
                    a[4 + i] += s[2 + i]
        rows = []
        for team, name, num, pos, gp, gl, asst, pp, sh, gw in agg.values():
            reg = team_reg[team].most_common(1)[0][0] if team_reg[team] else ""
            gr = team_gr[team].most_common(1)[0][0] if (lg == "top" and team_gr[team]) else ""
            j = jg.get(norm(name), ["", ""])
            rows.append([reg, gr, team, name, num, pos, gp, gl, asst, gl + asst, pp, sh, gw, j[0], j[1]])
        out["players"][lg] = rows
        out["tables"][lg] = tables(cache, lg, team_reg, team_gr)
    out["verlauf"] = verlauf(games)
    return out


def verlauf(games):
    """Punkte pro Spiel fuer ein Team (Feldspieler), chronologisch."""
    res = []
    for g in sorted((g for g in games if g["lg"] == VERLAUF_LG and VERLAUF_TEAM in (g.get("home"), g.get("away"))),
                    key=lambda g: (g.get("date", ""), g["id"])):
        home = g.get("home") == VERLAUF_TEAM
        sc = g.get("score") or [0, 0]
        P = {}
        for key, s in g["stats"].items():
            team, name = key.split("|", 1)
            if team == VERLAUF_TEAM and s[1] != "G" and s[2]:
                P[name] = [s[3], s[4]]
        res.append({"d": g.get("date", ""), "opp": g.get("away") if home else g.get("home"), "home": home,
                    "sc": f"{sc[0]}:{sc[1]}" if home else f"{sc[1]}:{sc[0]}", "P": P})
    return {"team": VERLAUF_TEAM, "lg": VERLAUF_LG, "games": res}


def tables(cache, lg, team_reg, team_gr):
    st = {}

    def S(t):
        if t not in st:
            st[t] = {"team": t, "reg": team_reg[t].most_common(1)[0][0] if team_reg[t] else "",
                     "gr": team_gr[t].most_common(1)[0][0] if team_gr[t] else "",
                     "sp": 0, "w": 0, "otw": 0, "otl": 0, "l": 0, "gf": 0, "ga": 0, "pts": 0, "open": 0}
        return st[t]

    for g in cache["games"].values():
        if g["lg"] != lg or not g.get("home") or not g.get("away"):
            continue
        A, B = S(g["home"]), S(g["away"])
        if not g.get("done"):
            if g["status"] in ("open", "live"):
                A["open"] += 1
                B["open"] += 1
            continue
        p = [tuple(map(int, x.split(":"))) for x in g.get("periods", [])]
        if not p:
            continue
        ga, gb = sum(x[0] for x in p), sum(x[1] for x in p)
        if g.get("kind") == "so" and g.get("score"):
            ga, gb = g["score"]  # Endresultat inkl. Siegtreffer im Penaltyschiessen
        for X, f, a in ((A, ga, gb), (B, gb, ga)):
            X["sp"] += 1
            X["gf"] += f
            X["ga"] += a
            if f > a:
                if g.get("kind") == "reg":
                    X["w"] += 1; X["pts"] += 3
                else:
                    X["otw"] += 1; X["pts"] += 2
            else:
                if g.get("kind") == "reg":
                    X["l"] += 1
                else:
                    X["otl"] += 1; X["pts"] += 1
    groups = defaultdict(list)
    for t in st.values():
        groups[f"{t['reg']}|{t['gr']}"].append(t)
    return {k: sorted(v, key=lambda x: (-x["pts"], -(x["gf"] - x["ga"]), -x["gf"])) for k, v in groups.items()}


if __name__ == "__main__":
    sys.exit(main())


# ------------------------------------------------- Import aus dem Browser (Claude)
def import_browser(path):
    """Liest eine vom Browser erzeugte JSON-Datei {"short":[...], "detail":{id:{head,lineup,goals}}}
    und aktualisiert Cache und stats.json."""
    data = load_json(path, {})
    cache = load_json(CACHE_FILE, {"meta": {}, "games": {}})
    games = cache["games"]
    n_new = 0
    for sh in data.get("short", []):
        if not sh.get("lg") or not sh.get("rs"):
            continue
        old = games.get(sh["id"], {})
        if old.get("done") and sh["status"] == "final":
            continue
        old.update(sh)
        games[sh["id"]] = old
    for gid, d in data.get("detail", {}).items():
        g = games.get(gid)
        if g and not g.get("done"):
            apply_parsed(g, d["head"], d["lineup"], d["goals"])
            n_new += 1
            if g.get("problems"):
                print("  Hinweis", gid, "; ".join(g["problems"]))
    for gid in data.get("gone", []):
        if gid in games and not games[gid].get("done"):
            del games[gid]
    ids = [int(i) for i in games]
    cache["meta"]["max_seen"] = max(ids + [int(cache["meta"].get("max_seen", ID_FIRST))])
    cache["meta"]["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save(cache)
    stats = build_stats(cache)
    with open(STATS_FILE, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{n_new} Spiele neu ausgewertet. Elit {stats['games']['elit']}, Top {stats['games']['top']}, Stand {stats['stand']}")
