import sqlite3
import re
import time
import unicodedata
import requests
from bs4 import BeautifulSoup

DB_NAME = "kozts.db"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MatchLab-TS/2.2"
}


def init_opentt_tables():
    conn = sqlite3.connect(DB_NAME)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS opentt_profiles (
            kozts_id INTEGER PRIMARY KEY,
            opentt_id INTEGER,
            opentt_url TEXT,
            skill_points INTEGER,
            ranked_matches INTEGER,
            win_rate REAL,
            last_updated TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS opentt_h2h (
            p1_kozts_id INTEGER,
            p2_kozts_id INTEGER,
            p1_wins INTEGER,
            p2_wins INTEGER,
            last_updated TEXT,
            PRIMARY KEY (p1_kozts_id, p2_kozts_id)
        )
        """
    )
    conn.commit()
    return conn


def _normalize_name(name_str):
    if not name_str:
        return ""
    s = unicodedata.normalize("NFKD", str(name_str))
    s = "".join(c for c in s if not unicodedata.combining(c))
    tokens = re.findall(r"[a-z]+", s.lower())
    return " ".join(sorted(tokens))


def auto_sync_krakow_opentt(target_kozts_ids=None):
    """
    1. Dopasowuje graczy z bazy KOZTS do rankingu OpenTT (rejon Kraków).
    2. Dla dopasowanych graczy pobiera ich bezpośrednie pojedynki (H2H) z sezonu 2026/2027.
    """
    conn = init_opentt_tables()
    if target_kozts_ids:
        placeholders = ",".join("?" for _ in target_kozts_ids)
        players = conn.execute(
            f"SELECT player_id, name FROM players WHERE player_id IN ({placeholders})",
            list(target_kozts_ids),
        ).fetchall()
    else:
        players = conn.execute("SELECT player_id, name FROM players").fetchall()

    norm_to_kozts = {}
    for pid, name in players:
        n = _normalize_name(name)
        if n:
            norm_to_kozts.setdefault(n, []).append(int(pid))

    scraped_krakow = {}
    for page in range(1, 15):
        url = f"https://opentt.pl/ranking?city=Krak%C3%B3w&page={page}"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=12)
            if resp.status_code != 200:
                break
            resp.encoding = "utf-8"
            soup = BeautifulSoup(resp.text, "html.parser")

            found_on_page = 0
            for a in soup.find_all("a", href=True):
                m = re.search(r"/player/(\d+)", a["href"])
                if not m:
                    continue
                oid = int(m.group(1))
                p_name = a.get_text(" ", strip=True)
                row_parent = a.find_parent("tr") or a.find_parent("div")
                row_txt = row_parent.get_text(" ", strip=True) if row_parent else ""

                sp_m = re.search(r"\b([89]\d{2}|1\d{3}|2\d{3})\b", row_txt)
                if sp_m and len(p_name.split()) >= 2:
                    norm_p = _normalize_name(p_name)
                    scraped_krakow[norm_p] = (
                        oid,
                        int(sp_m.group(1)),
                        f"https://opentt.pl/player/{oid}",
                    )
                    found_on_page += 1
            if found_on_page == 0:
                break
        except Exception:
            break

    matched_profiles = []
    for norm_p, (oid, sp, purl) in scraped_krakow.items():
        if norm_p in norm_to_kozts:
            for kid in norm_to_kozts[norm_p]:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO opentt_profiles
                    (kozts_id, opentt_id, opentt_url, skill_points, ranked_matches, win_rate, last_updated)
                    VALUES (?, ?, ?, ?, 0, 50.0, datetime('now'))
                    """,
                    (kid, oid, purl, sp),
                )
                matched_profiles.append((kid, oid, purl))

    # Pobieramy bezpośrednie mecze z sezonu 2026/2027 dla zsynchronizowanych graczy
    oid_to_kid = {oid: kid for kid, oid, _ in matched_profiles}
    pair_wins = {}  # (kid1, kid2) -> [w1, w2]

    for kid, oid, purl in matched_profiles:
        try:
            time.sleep(0.25)
            r = requests.get(purl, headers=HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            r.encoding = "utf-8"
            s = BeautifulSoup(r.text, "html.parser")
            for tr in s.find_all("tr"):
                row_str = tr.get_text(" ", strip=True)
                # Filtrujemy wyłącznie mecze rozegrane od września 2026 (sezon 26/27)
                if not re.search(r"(2026-09|2026-10|2026-11|2026-12|2027-0[1-6]|\.\s*(09|10|11|12)\.2026|\.\s*0[1-6]\.2027)", row_str):
                    continue
                opp_links = tr.find_all("a", href=True)
                opp_oid = None
                for a in opp_links:
                    mm = re.search(r"/player/(\d+)", a["href"])
                    if mm and int(mm.group(1)) != oid:
                        opp_oid = int(mm.group(1))
                        break
                if not opp_oid or opp_oid not in oid_to_kid:
                    continue

                opp_kid = oid_to_kid[opp_oid]
                score_m = re.search(r"\b([0-4])\s*:\s*([0-4])\b", row_str)
                if not score_m:
                    continue
                s1, s2 = int(score_m.group(1)), int(score_m.group(2))
                if s1 == s2:
                    continue

                k_low, k_high = sorted((kid, opp_kid))
                rec = pair_wins.setdefault((k_low, k_high), [0, 0])
                p1_won = s1 > s2
                if (kid == k_low and p1_won) or (kid == k_high and not p1_won):
                    rec[0] += 1
                else:
                    rec[1] += 1
        except Exception:
            continue

    # Zapisujemy unikalne bilanse H2H z OpenTT (dzielimy przez 2, bo mecz widnieje w obu profilach)
    for (k_low, k_high), (w_low, w_high) in pair_wins.items():
        real_w1 = max(1, round(w_low / 2)) if w_low > 0 else 0
        real_w2 = max(1, round(w_high / 2)) if w_high > 0 else 0
        conn.execute(
            """
            INSERT OR REPLACE INTO opentt_h2h (p1_kozts_id, p2_kozts_id, p1_wins, p2_wins, last_updated)
            VALUES (?, ?, ?, ?, datetime('now'))
            """,
            (k_low, k_high, real_w1, real_w2),
        )

    conn.commit()
    conn.close()
    return len(matched_profiles)