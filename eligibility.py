import sqlite3
import pandas as pd

DB_NAME = "kozts.db"
CURRENT_SEASON = "2026/2027"

LEAGUE_TIER = {
    "III liga mężczyzn": 3,
    "IV liga mężczyzn wschód": 4,
    "IV liga mężczyzn zachód": 4,
    "V liga rejon Kraków": 5,
    "V liga rejon Nowy Sącz": 5,
    "V liga rejon Nowy Targ A": 5,
    "V liga rejon Nowy Targ B": 5,
    "V liga rejon Tarnów": 5,
    "VI liga rejon Kraków A": 6,
    "VI liga rejon Kraków B": 6,
}


def audit_club_eligibility(
    team_name,
    rosters_df=None,
    season=CURRENT_SEASON,
    higher_league_limit=3,
    baraz_min_games=5,
):
    """
    Audyt barażowy wyłącznie na bazie sezonu 2026/2027 (od września 2026):
    - uwzględnia zawodników zgłoszonych do wybranej drużyny (oraz ewentualnie powiązanych),
    - sortuje po liczbie rozegranych meczów w aktualnym sezonie (26/27),
    - odsuwa na dół tabeli zawodników przypisanych do innych zespołów tej samej klasy (np. III zespół w VI lidze).
    """
    conn = sqlite3.connect(DB_NAME)
    query = """
        SELECT DISTINCT
            m.match_id,
            m.league_name,
            m.match_date,
            m.home_team,
            m.away_team,
            g.home_p1_id, g.home_p2_id,
            g.away_p1_id, g.away_p2_id
        FROM matches m
        JOIN games g ON m.match_id = g.match_id
        WHERE m.season = ?
    """
    df = pd.read_sql_query(query, conn, params=(season,))
    players_df = pd.read_sql_query(
        "SELECT player_id, name, birth_year FROM players", conn
    )
    if rosters_df is None:
        try:
            rosters_df = pd.read_sql_query(
                "SELECT * FROM team_rosters WHERE season = ?",
                conn,
                params=(season,),
            )
        except Exception:
            rosters_df = pd.DataFrame()
    conn.close()

    if df.empty:
        return pd.DataFrame()

    # Oficjalnie zgłoszeni do wybranej drużyny w sezonie 2026/2027
    official_team_pids = set()
    if rosters_df is not None and not rosters_df.empty:
        sub_r = rosters_df[
            (rosters_df["season"] == season)
            & (rosters_df["team_name"] == team_name)
        ]
        official_team_pids = set(sub_r["player_id"].astype(int))

    # Rdzeń nazwy klubu (np. "MKS Centrum Kraków")
    tokens = (
        team_name.replace(" IV", "")
        .replace(" III", "")
        .replace(" II", "")
        .split()
    )
    club_root = " ".join(tokens[:2]) if len(tokens) >= 2 else tokens[0]

    # Zbieramy mecze wyłącznie z sezonu 2026/2027
    player_matches = {}  # pid -> {match_id: (tier, league_name, team_played)}
    for _, row in df.iterrows():
        tier = LEAGUE_TIER.get(row["league_name"], 6)
        mid = int(row["match_id"])

        for side_team, cols in [
            (row["home_team"], ["home_p1_id", "home_p2_id"]),
            (row["away_team"], ["away_p1_id", "away_p2_id"]),
        ]:
            if club_root.lower() in side_team.lower():
                for c in cols:
                    if pd.notna(row[c]):
                        pid = int(row[c])
                        player_matches.setdefault(pid, {})[mid] = (
                            tier,
                            row["league_name"],
                            side_team,
                        )

    # Bierzemy osoby z oficjalnego składu wybranej drużyny + ewentualnie grających w tym klubie w 26/27
    target_pids = official_team_pids.union(set(player_matches.keys()))
    name_map = dict(zip(players_df["player_id"], players_df["name"]))
    byear_map = dict(zip(players_df["player_id"], players_df["birth_year"]))

    rows = []
    for pid in target_pids:
        m_dict = player_matches.get(pid, {})
        in_selected_team_games = [
            v for v in m_dict.values() if v[2] == team_name
        ]
        higher_league_games = [v for v in m_dict.values() if v[0] < 6]
        other_same_tier_games = [
            v for v in m_dict.values() if v[0] == 6 and v[2] != team_name
        ]

        cnt_selected = len(in_selected_team_games)
        cnt_higher = len(higher_league_games)
        cnt_other_t6 = len(other_same_tier_games)
        cnt_total_26_27 = len(m_dict)

        is_official = (
            (pid in official_team_pids) if official_team_pids else True
        )

        # Pomijamy graczy z wyższej ligi, którzy w ogóle nie są zgłoszeni do tego zespołu
        if not is_official and cnt_selected == 0 and cnt_other_t6 == 0:
            continue

        # Określenie grupy sortowania (0 = właściwa kadra zespołu, 1 = gracze z III zespołu / innej drużyny VI ligi)
        if cnt_other_t6 > 0 and cnt_selected == 0:
            group_priority = 1
            other_teams_str = ", ".join(
                sorted(list(set(v[2] for v in other_same_tier_games)))
            )
            status_baraz = (
                f"🟣 Inny zespół VI ligi ({other_teams_str}) — gra w tej samej klasie"
            )
        elif cnt_higher >= higher_league_limit:
            group_priority = 0
            status_baraz = (
                f"🔴 ZABLOKOWANY ({cnt_higher} m. w wyższej lidze)"
            )
        elif cnt_total_26_27 >= baraz_min_games:
            group_priority = 0
            if cnt_higher == higher_league_limit - 1:
                status_baraz = (
                    f"🟡 MOŻE GRAĆ (uwaga: {cnt_higher}/{higher_league_limit} m. wyżej)"
                )
            else:
                status_baraz = (
                    f"🟢 UPRAWNIONY DO BARAŻY ({cnt_total_26_27}/{baraz_min_games} m.)"
                )
        else:
            group_priority = 0
            brakuje = baraz_min_games - cnt_total_26_27
            status_baraz = (
                f"🟠 JESZCZE NIE (brakuje {brakuje} m. do min. {baraz_min_games} w 26/27)"
            )

        by = byear_map.get(pid)
        age_str = str(int(by)) if pd.notna(by) and by > 1940 else "—"
        other_leagues_str = (
            ", ".join(
                sorted(
                    list(
                        set(
                            f"{v[2]} ({v[1]})"
                            for v in m_dict.values()
                            if v[2] != team_name
                        )
                    )
                )
            )
            or "—"
        )

        rows.append(
            {
                "Zawodnik": name_map.get(pid, f"ID {pid}"),
                "Rocznik": age_str,
                "Mecze w tym zespole (26/27)": cnt_selected,
                "Wszystkie mecze 26/27": cnt_total_26_27,
                "Mecze wyżej (III-V)": cnt_higher,
                "Analiza barażowa (sezon 26/27)": status_baraz,
                "Występy w innych zespołach": other_leagues_str,
                "_group": group_priority,
            }
        )

    if not rows:
        return pd.DataFrame()

    df_out = pd.DataFrame(rows).sort_values(
        by=["_group", "Mecze w tym zespole (26/27)", "Wszystkie mecze 26/27"],
        ascending=[True, False, False],
    )
    return df_out.drop(columns=["_group"])