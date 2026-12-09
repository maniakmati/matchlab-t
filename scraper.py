import sqlite3
import time
import re
import sys
from urllib.parse import parse_qs, urlparse
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://liga.kozts.pl/index.php"
DB_NAME = "kozts.db"

SEASONS = {
    "14": "2022/2023",
    "15": "2023/2024",
    "16": "2024/2025",
    "17": "2025/2026",
    "18": "2026/2027",
}

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) KOZTS-Personal-Analyzer/3.0"}


def init_db():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS players (
            player_id INTEGER PRIMARY KEY,
            name TEXT,
            birth_year INTEGER
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS team_rosters (
            season TEXT,
            league_name TEXT,
            team_name TEXT,
            player_id INTEGER,
            PRIMARY KEY (season, team_name, player_id)
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS matches (
            match_id INTEGER PRIMARY KEY,
            season TEXT,
            league_name TEXT,
            match_date TEXT,
            home_team TEXT,
            away_team TEXT,
            home_score INTEGER,
            away_score INTEGER
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS games (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id INTEGER,
            game_no INTEGER,
            is_doubles INTEGER,
            home_pos TEXT,
            home_p1_id INTEGER,
            home_p2_id INTEGER,
            away_pos TEXT,
            away_p1_id INTEGER,
            away_p2_id INTEGER,
            home_sets INTEGER,
            away_sets INTEGER,
            home_points INTEGER DEFAULT 0,
            away_points INTEGER DEFAULT 0,
            FOREIGN KEY(match_id) REFERENCES matches(match_id)
        )
    """)
    g_cols = [r[1] for r in c.execute("PRAGMA table_info(games)").fetchall()]
    if "home_points" not in g_cols:
        c.execute("ALTER TABLE games ADD COLUMN home_points INTEGER DEFAULT 0")
        c.execute("ALTER TABLE games ADD COLUMN away_points INTEGER DEFAULT 0")
    conn.commit()
    return conn


def extract_id(href, param="id"):
    if not href:
        return None
    qs = parse_qs(urlparse(href).query)
    val = qs.get(param, [None])[0]
    return int(val) if val and val.isdigit() else None


def scrape_team_roster_and_matches(session, conn, team_id, season_name, league_name):
    """Pobiera oficjalnie zgłoszony skład drużyny na dany sezon oraz jej wszystkie mecze."""
    rt = session.get(f"{BASE_URL}?action=team&id={team_id}", headers=HEADERS, timeout=15)
    rt.encoding = "utf-8"
    soup = BeautifulSoup(rt.text, "html.parser")

    h1 = soup.find("div", id="header_1")
    team_name = h1.get_text(strip=True).replace(" (M)", "").replace(" (K)", "").strip() if h1 else f"Team_{team_id}"

    c = conn.cursor()
    # Wyciągamy tabelę "Obecny skład drużyny" (zawiera Nr KOZTS oraz Rok ur.)
    for table in soup.find_all("table"):
        headers_txt = [th.get_text(strip=True) for th in table.find_all("th")]
        if "Nr KOZTS" in headers_txt and "Zawodnik" in headers_txt:
            idx_name = headers_txt.index("Zawodnik")
            idx_kozts = headers_txt.index("Nr KOZTS")
            idx_year = headers_txt.index("Rok ur.") if "Rok ur." in headers_txt else -1

            for tr in table.find_all("tr")[1:]:
                tds = tr.find_all("td")
                if len(tds) > max(idx_name, idx_kozts):
                    pname = tds[idx_name].get_text(strip=True)
                    pid_txt = tds[idx_kozts].get_text(strip=True)
                    if pid_txt.isdigit():
                        pid = int(pid_txt)
                        byear = int(tds[idx_year].get_text(strip=True)) if (idx_year != -1 and tds[idx_year].get_text(strip=True).isdigit()) else None
                        c.execute("INSERT OR IGNORE INTO players (player_id, name, birth_year) VALUES (?, ?, ?)", (pid, pname, byear))
                        if byear:
                            c.execute("UPDATE players SET birth_year = ? WHERE player_id = ?", (byear, pid))
                        c.execute("""
                            INSERT OR REPLACE INTO team_rosters (season, league_name, team_name, player_id)
                            VALUES (?, ?, ?, ?)
                        """, (season_name, league_name, team_name, pid))

    conn.commit()
    match_ids = set()
    for a in soup.find_all("a", href=True):
        if "action=match&id=" in a["href"]:
            mid = extract_id(a["href"], "id")
            if mid:
                match_ids.add(mid)
    return match_ids


def parse_match(session, conn, match_id, season_name, league_name):
    url = f"{BASE_URL}?action=match&id={match_id}"
    resp = session.get(url, headers=HEADERS, timeout=15)
    resp.encoding = "utf-8"
    soup = BeautifulSoup(resp.text, "html.parser")

    h1 = soup.find("div", id="header_1")
    if not h1:
        return False
    teams = h1.find_all("a")
    if len(teams) < 2:
        return False
    home_team, away_team = teams[0].get_text(strip=True), teams[1].get_text(strip=True)

    score_match = re.search(r"(\d+)\s*:\s*(\d+)", h1.get_text())
    if not score_match:
        return False
    home_score, away_score = int(score_match.group(1)), int(score_match.group(2))

    h3 = soup.find("div", id="header_3")
    date_match = re.search(r"Termin:\s*([0-9\-]+\s*[0-9:]*)", h3.get_text() if h3 else "")
    match_date = date_match.group(1).strip() if date_match else ""

    table_div = soup.find("div", id="table")
    if not table_div:
        return False

    games_data = []
    players_seen = {}

    for row in table_div.find_all("tr"):
        cols = row.find_all("td")
        if len(cols) < 7:
            continue
        lp_text = cols[0].get_text(strip=True)
        if not lp_text.isdigit():
            continue
        game_no = int(lp_text)

        home_pos = cols[2].get_text(strip=True)
        home_links = cols[3].find_all("a")
        away_pos = cols[4].get_text(strip=True)
        away_links = cols[5].find_all("a")
        res_text = cols[6].get_text(strip=True)

        sets_match = re.match(r"(\d+):(\d+)", res_text)
        if not sets_match or not home_links or not away_links:
            continue
        h_sets, a_sets = int(sets_match.group(1)), int(sets_match.group(2))

        # Sumowanie małych piłek z setów np. (11:4, 11:7, 11:5)
        h_pts, a_pts = 0, 0
        for sp_h, sp_a in re.findall(r"(\d+):(\d+)", res_text[sets_match.end():]):
            h_pts += int(sp_h)
            a_pts += int(sp_a)

        h_href, a_href = home_links[0].get("href", ""), away_links[0].get("href", "")
        if "action=pair" in h_href:
            is_doubles = 1
            hp1, hp2 = extract_id(h_href, "id"), extract_id(h_href, "id2")
            ap1, ap2 = extract_id(a_href, "id"), extract_id(a_href, "id2")
            h_names = [t.strip() for t in home_links[0].stripped_strings]
            a_names = [t.strip() for t in away_links[0].stripped_strings]
            if hp1 and len(h_names) >= 1: players_seen[hp1] = h_names[0]
            if hp2 and len(h_names) >= 2: players_seen[hp2] = h_names[1]
            if ap1 and len(a_names) >= 1: players_seen[ap1] = a_names[0]
            if ap2 and len(a_names) >= 2: players_seen[ap2] = a_names[1]
        else:
            is_doubles = 0
            hp1, hp2 = extract_id(h_href, "id"), None
            ap1, ap2 = extract_id(a_href, "id"), None
            if hp1: players_seen[hp1] = home_links[0].get_text(strip=True)
            if ap1: players_seen[ap1] = away_links[0].get_text(strip=True)

        games_data.append((match_id, game_no, is_doubles, home_pos, hp1, hp2, away_pos, ap1, ap2, h_sets, a_sets, h_pts, a_pts))

    if not games_data:
        return False

    c = conn.cursor()
    for pid, pname in players_seen.items():
        c.execute("INSERT OR IGNORE INTO players (player_id, name) VALUES (?, ?)", (pid, pname))
        c.execute("UPDATE players SET name = ? WHERE player_id = ?", (pname, pid))

    c.execute("""
        INSERT OR REPLACE INTO matches
        (match_id, season, league_name, match_date, home_team, away_team, home_score, away_score)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (match_id, season_name, league_name, match_date, home_team, away_team, home_score, away_score))

    c.execute("DELETE FROM games WHERE match_id = ?", (match_id,))
    c.executemany("""
        INSERT INTO games
        (match_id, game_no, is_doubles, home_pos, home_p1_id, home_p2_id, away_pos, away_p1_id, away_p2_id, home_sets, away_sets, home_points, away_points)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, games_data)
    conn.commit()
    return True


def run_scraper(only_current=False):
    conn = init_db()
    c = conn.cursor()
    session = requests.Session()
    target_seasons = {"18": "2026/2027"} if only_current else SEASONS

    for se_id, season_name in target_seasons.items():
        print(f"\n=== Sezon: {season_name} ===")
        resp = session.post(f"{BASE_URL}?action=season", data={"SeId": se_id, "submit": "Wybierz"}, headers=HEADERS)
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        league_links = []
        for a in soup.select("#menubar_vertical a"):
            href = a.get("href", "")
            if "liga.kozts.pl" in href and "action=league&id=" in href:
                lid = extract_id(href, "id")
                lname = a.get_text(strip=True)
                if "Młodzieżowa" not in lname:
                    league_links.append((lid, lname))

        for lid, lname in league_links:
            print(f"  -> Liga: {lname}")
            r1 = session.get(f"{BASE_URL}?action=league&id={lid}", headers=HEADERS, timeout=15)
            r1.encoding = "utf-8"
            s1 = BeautifulSoup(r1.text, "html.parser")

            team_ids = {extract_id(a["href"], "id") for a in s1.find_all("a", href=True) if "action=team&id=" in a["href"]}
            match_ids = {extract_id(a["href"], "id") for a in s1.find_all("a", href=True) if "action=match&id=" in a["href"]}

            for tid in sorted(t for t in team_ids if t):
                time.sleep(0.3)
                m_from_team = scrape_team_roster_and_matches(session, conn, tid, season_name, lname)
                match_ids.update(m_from_team)

            new_count = 0
            for mid in sorted(m for m in match_ids if m):
                c.execute("SELECT 1 FROM matches WHERE match_id = ?", (mid,))
                if c.fetchone():
                    continue
                time.sleep(0.5)
                if parse_match(session, conn, mid, season_name, lname):
                    new_count += 1
                    print(f"     [+] Zapisano mecz ID={mid}")
            print(f"     Nowych meczów: {new_count}")

    conn.close()
    print("\nGotowe!")


if __name__ == "__main__":
    run_scraper(only_current="--nowy" in sys.argv)