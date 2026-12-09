import sqlite3
import itertools
import random
import pandas as pd
from opentt_sync import init_opentt_tables

DB_NAME = "kozts.db"
CURRENT_SEASON = "2026/2027"

SINGLES_SCHEDULE = [
    (1, "A", "W"), (2, "B", "X"), (3, "C", "Y"), (4, "D", "Z"),
    (7, "A", "X"), (8, "B", "W"), (9, "D", "Y"), (10, "C", "Z"),
    (11, "A", "Y"), (12, "C", "W"), (13, "B", "Z"), (14, "D", "X"),
]

SEASON_WEIGHTS = {
    "2022/2023": 0.30,
    "2023/2024": 0.42,
    "2024/2025": 0.58,
    "2025/2026": 0.95,
    "2026/2027": 1.50,
}


def load_data():
    init_opentt_tables().close()
    conn = sqlite3.connect(DB_NAME)
    players = pd.read_sql_query("SELECT * FROM players", conn)
    matches = pd.read_sql_query(
        "SELECT * FROM matches ORDER BY match_date ASC, match_id ASC", conn
    )
    games = pd.read_sql_query(
        """
        SELECT g.*, m.season, m.league_name, m.match_date, m.home_team, m.away_team
        FROM games g
        JOIN matches m ON g.match_id = m.match_id
        ORDER BY m.match_date ASC, m.match_id ASC, g.game_no ASC
        """,
        conn,
    )
    opentt = pd.read_sql_query("SELECT * FROM opentt_profiles", conn)
    try:
        ott_h2h = pd.read_sql_query("SELECT * FROM opentt_h2h", conn)
    except Exception:
        ott_h2h = pd.DataFrame(
            columns=["p1_kozts_id", "p2_kozts_id", "p1_wins", "p2_wins"]
        )
    try:
        rosters = pd.read_sql_query("SELECT * FROM team_rosters", conn)
    except Exception:
        rosters = pd.DataFrame(
            columns=["season", "league_name", "team_name", "player_id"]
        )
    conn.close()
    return players, matches, games, opentt, ott_h2h, rosters


def compute_ratings_and_trends(
    players_df, games_df, opentt_df, use_opentt=False, base_elo=1500.0
):
    singles_elo = {int(pid): base_elo for pid in players_df["player_id"]}
    doubles_elo = {int(pid): base_elo for pid in players_df["player_id"]}
    elo_history = {int(pid): [base_elo] for pid in players_df["player_id"]}
    recent_results = {int(pid): [] for pid in players_df["player_id"]}
    surprise_residuals = {int(pid): [] for pid in players_df["player_id"]}
    games_played = {int(pid): 0 for pid in players_df["player_id"]}
    games_26_27 = {int(pid): 0 for pid in players_df["player_id"]}
    pair_bonus = {}

    for _, row in games_df.iterrows():
        s_weight = SEASON_WEIGHTS.get(row["season"], 0.7)
        h_sets = int(row["home_sets"])
        a_sets = int(row["away_sets"])
        h_pts = int(row["home_points"]) if ("home_points" in row and pd.notna(row["home_points"])) else 0
        a_pts = int(row["away_points"]) if ("away_points" in row and pd.notna(row["away_points"])) else 0

        set_mult = 1.0 + 0.12 * (abs(h_sets - a_sets) - 1)
        pts_mult = 1.0
        if (h_pts + a_pts) > 0:
            pts_ratio = abs(h_pts - a_pts) / float(h_pts + a_pts)
            pts_mult = 1.0 + min(0.25, pts_ratio * 0.6)
        margin_mult = set_mult * pts_mult

        if row["is_doubles"] == 0:
            if pd.isna(row["home_p1_id"]) or pd.isna(row["away_p1_id"]):
                continue
            p1 = int(row["home_p1_id"])
            p2 = int(row["away_p1_id"])
            r1 = singles_elo.get(p1, base_elo)
            r2 = singles_elo.get(p2, base_elo)

            exp1 = 1.0 / (1.0 + 10.0 ** ((r2 - r1) / 400.0))
            act1 = 1.0 if h_sets > a_sets else 0.0

            k1 = (30.0 if games_played.get(p1, 0) < 35 else 22.0) * s_weight * margin_mult
            k2 = (30.0 if games_played.get(p2, 0) < 35 else 22.0) * s_weight * margin_mult

            singles_elo[p1] = r1 + k1 * (act1 - exp1)
            singles_elo[p2] = r2 + k2 * ((1.0 - act1) - (1.0 - exp1))

            games_played[p1] = games_played.get(p1, 0) + 1
            games_played[p2] = games_played.get(p2, 0) + 1
            if row["season"] == CURRENT_SEASON:
                games_26_27[p1] = games_26_27.get(p1, 0) + 1
                games_26_27[p2] = games_26_27.get(p2, 0) + 1

            elo_history.setdefault(p1, []).append(singles_elo[p1])
            elo_history.setdefault(p2, []).append(singles_elo[p2])
            recent_results.setdefault(p1, []).append((act1 == 1.0, h_sets, a_sets))
            recent_results.setdefault(p2, []).append((act1 == 0.0, a_sets, h_sets))

            surprise_residuals.setdefault(p1, []).append(abs(act1 - exp1))
            surprise_residuals.setdefault(p2, []).append(abs((1.0 - act1) - (1.0 - exp1)))
        else:
            req = ["home_p1_id", "home_p2_id", "away_p1_id", "away_p2_id"]
            if any(pd.isna(row[col]) for col in req):
                continue
            hp1 = int(row["home_p1_id"])
            hp2 = int(row["home_p2_id"])
            ap1 = int(row["away_p1_id"])
            ap2 = int(row["away_p2_id"])

            r_home = (doubles_elo.get(hp1, base_elo) + doubles_elo.get(hp2, base_elo)) / 2.0
            r_away = (doubles_elo.get(ap1, base_elo) + doubles_elo.get(ap2, base_elo)) / 2.0

            exp_h = 1.0 / (1.0 + 10.0 ** ((r_away - r_home) / 400.0))
            act_h = 1.0 if h_sets > a_sets else 0.0
            delta = 22.0 * s_weight * margin_mult * (act_h - exp_h)

            doubles_elo[hp1] = doubles_elo.get(hp1, base_elo) + delta
            doubles_elo[hp2] = doubles_elo.get(hp2, base_elo) + delta
            doubles_elo[ap1] = doubles_elo.get(ap1, base_elo) - delta
            doubles_elo[ap2] = doubles_elo.get(ap2, base_elo) - delta

            h_pair = tuple(sorted((hp1, hp2)))
            a_pair = tuple(sorted((ap1, ap2)))
            pair_bonus[h_pair] = pair_bonus.get(h_pair, 0.0) + (
                9.0 * s_weight if act_h == 1.0 else -6.0 * s_weight
            )
            pair_bonus[a_pair] = pair_bonus.get(a_pair, 0.0) + (
                9.0 * s_weight if act_h == 0.0 else -6.0 * s_weight
            )

    opentt_map = {}
    if use_opentt and not opentt_df.empty:
        opentt_map = dict(zip(opentt_df["kozts_id"], opentt_df["skill_points"]))

    elo_trend = {}
    effective_elo = {}
    style_volatility = {}

    for pid, cur_r in singles_elo.items():
        hist = elo_history.get(pid, [cur_r])
        past_r = hist[-10] if len(hist) > 10 else hist[0]
        trend = cur_r - past_r
        elo_trend[pid] = trend

        res_list = surprise_residuals.get(pid, [])[-15:]
        style_volatility[pid] = (sum(res_list) / len(res_list)) if len(res_list) >= 5 else 0.30

        kozts_proj = cur_r + (0.30 * trend if trend > 0 else 0.18 * trend)

        if games_26_27.get(pid, 0) == 0:
            kozts_proj -= 25.0

        # Zbalansowany, symetryczny OpenTT (waga 0.15-0.25 w obie strony)
        if use_opentt and pid in opentt_map and pd.notna(opentt_map[pid]):
            ott_scaled = 1500.0 + (float(opentt_map[pid]) - 1350.0) * 0.65
            gp26 = games_26_27.get(pid, 0)
            ott_weight = 0.25 if gp26 < 4 else 0.15
            effective_elo[pid] = (1.0 - ott_weight) * kozts_proj + ott_weight * ott_scaled
        else:
            effective_elo[pid] = kozts_proj

    return effective_elo, singles_elo, doubles_elo, elo_trend, pair_bonus, recent_results, style_volatility


def singles_win_prob(p1_id, p2_id, eff_elo, games_df, ott_h2h_df=None, use_opentt=False):
    r1 = eff_elo.get(p1_id, 1500.0)
    r2 = eff_elo.get(p2_id, 1500.0)
    prob_elo = 1.0 / (1.0 + 10.0 ** ((r2 - r1) / 400.0))

    weighted_wins = 0.0
    total_weight = 0.0

    # 1. H2H z ligi KOZTS
    h2h = games_df[
        (games_df["is_doubles"] == 0)
        & (
            ((games_df["home_p1_id"] == p1_id) & (games_df["away_p1_id"] == p2_id))
            | ((games_df["home_p1_id"] == p2_id) & (games_df["away_p1_id"] == p1_id))
        )
    ]
    for _, g in h2h.iterrows():
        w = SEASON_WEIGHTS.get(g["season"], 0.7)
        total_weight += w
        won_as_home = g["home_p1_id"] == p1_id and g["home_sets"] > g["away_sets"]
        won_as_away = g["away_p1_id"] == p1_id and g["away_sets"] > g["home_sets"]
        if won_as_home or won_as_away:
            weighted_wins += w

    # 2. H2H z turniejów OpenTT w bieżącym sezonie 2026/2027 (styl przeciwnika)
    if use_opentt and ott_h2h_df is not None and not ott_h2h_df.empty:
        k_low, k_high = sorted((p1_id, p2_id))
        sub_ott = ott_h2h_df[
            (ott_h2h_df["p1_kozts_id"] == k_low)
            & (ott_h2h_df["p2_kozts_id"] == k_high)
        ]
        if not sub_ott.empty:
            row_o = sub_ott.iloc[0]
            w1 = int(row_o["p1_wins"]) if p1_id == k_low else int(row_o["p2_wins"])
            w2 = int(row_o["p2_wins"]) if p1_id == k_low else int(row_o["p1_wins"])
            ott_matches = w1 + w2
            if ott_matches > 0:
                ott_w = 0.85 * ott_matches
                total_weight += ott_w
                weighted_wins += 0.85 * w1

    if total_weight == 0.0:
        return prob_elo

    prob_h2h = (weighted_wins + 0.5) / (total_weight + 1.0)
    h2h_influence = min(0.55, 0.16 * total_weight)
    return (1.0 - h2h_influence) * prob_elo + h2h_influence * prob_h2h


def doubles_pair_rating(p1_id, p2_id, eff_elo, doubles_elo, pair_bonus):
    p1_str = 0.65 * doubles_elo.get(p1_id, 1500.0) + 0.35 * eff_elo.get(p1_id, 1500.0)
    p2_str = 0.65 * doubles_elo.get(p2_id, 1500.0) + 0.35 * eff_elo.get(p2_id, 1500.0)
    pair_key = tuple(sorted((p1_id, p2_id)))
    raw_chem = pair_bonus.get(pair_key, 0.0)
    chemistry = max(-45.0, min(55.0, raw_chem))
    return (p1_str + p2_str) / 2.0 + chemistry


def best_doubles_split(four_players, eff_elo, doubles_elo, pair_bonus):
    p = list(four_players)
    splits = [
        ((p[0], p[1]), (p[2], p[3])),
        ((p[0], p[2]), (p[1], p[3])),
        ((p[0], p[3]), (p[1], p[2])),
    ]
    best_split = None
    best_sum = -1e9
    for d1, d2 in splits:
        r1 = doubles_pair_rating(d1[0], d1[1], eff_elo, doubles_elo, pair_bonus)
        r2 = doubles_pair_rating(d2[0], d2[1], eff_elo, doubles_elo, pair_bonus)
        if (r1 + r2) > best_sum:
            best_sum = r1 + r2
            best_split = (d1, r1, d2, r2)
    return best_split


def get_team_scouting(
    team_name,
    games_df,
    players_df,
    eff_elo,
    doubles_elo,
    elo_trend,
    rosters_df=None,
    opentt_df=None,
    recent_results=None,
    style_volatility=None,
    only_current_roster=True,
):
    name_map = dict(zip(players_df["player_id"], players_df["name"]))
    byear_map = dict(zip(players_df["player_id"], players_df["birth_year"]))
    ott_map = {}
    if opentt_df is not None and not opentt_df.empty:
        ott_map = dict(zip(opentt_df["kozts_id"], opentt_df["skill_points"]))

    allowed_pids = set()
    if rosters_df is not None and not rosters_df.empty:
        sub_r = rosters_df[
            (rosters_df["season"] == CURRENT_SEASON)
            & (rosters_df["team_name"] == team_name)
        ]
        allowed_pids = set(sub_r["player_id"].astype(int))

    cur_games = games_df[games_df["season"] == CURRENT_SEASON]
    for _, g in cur_games[cur_games["home_team"] == team_name].iterrows():
        for col in ["home_p1_id", "home_p2_id"]:
            if pd.notna(g[col]):
                allowed_pids.add(int(g[col]))
    for _, g in cur_games[cur_games["away_team"] == team_name].iterrows():
        for col in ["away_p1_id", "away_p2_id"]:
            if pd.notna(g[col]):
                allowed_pids.add(int(g[col]))

    singles = games_df[games_df["is_doubles"] == 0]
    home_g = singles[singles["home_team"] == team_name]
    away_g = singles[singles["away_team"] == team_name]

    player_stats = {}
    for pid in allowed_pids:
        player_stats[pid] = {
            "wins": 0,
            "losses": 0,
            "wins_26": 0,
            "losses_26": 0,
            "recent_matches": 0,
            "pos_home": {"A": 0, "B": 0, "C": 0, "D": 0},
            "pos_away": {"W": 0, "X": 0, "Y": 0, "Z": 0},
            "matches": set(),
            "matches_26": set(),
        }

    for is_h, df_sub in [(True, home_g), (False, away_g)]:
        p_col = "home_p1_id" if is_h else "away_p1_id"
        pos_col = "home_pos" if is_h else "away_pos"
        pos_dict_key = "pos_home" if is_h else "pos_away"

        for _, g in df_sub.iterrows():
            pid = int(g[p_col])
            if only_current_roster and allowed_pids and pid not in allowed_pids:
                continue
            st = player_stats.setdefault(
                pid,
                {
                    "wins": 0,
                    "losses": 0,
                    "wins_26": 0,
                    "losses_26": 0,
                    "recent_matches": 0,
                    "pos_home": {"A": 0, "B": 0, "C": 0, "D": 0},
                    "pos_away": {"W": 0, "X": 0, "Y": 0, "Z": 0},
                    "matches": set(),
                    "matches_26": set(),
                },
            )
            won = (
                (g["home_sets"] > g["away_sets"])
                if is_h
                else (g["away_sets"] > g["home_sets"])
            )
            st["wins" if won else "losses"] += 1
            if g["season"] == CURRENT_SEASON:
                st["wins_26" if won else "losses_26"] += 1

            if g["match_id"] not in st["matches"]:
                st["matches"].add(g["match_id"])
                if g["season"] == CURRENT_SEASON:
                    st["matches_26"].add(g["match_id"])
                    st["recent_matches"] += 1
                    if g[pos_col] in st[pos_dict_key]:
                        st[pos_dict_key][g[pos_col]] += 2
                else:
                    if g[pos_col] in st[pos_dict_key]:
                        st[pos_dict_key][g[pos_col]] += 1

    for col_team, cols_p in [
        ("home_team", ["home_p1_id", "home_p2_id"]),
        ("away_team", ["away_p1_id", "away_p2_id"]),
    ]:
        sub_d = cur_games[
            (cur_games["is_doubles"] == 1) & (cur_games[col_team] == team_name)
        ]
        for _, g in sub_d.iterrows():
            for cp in cols_p:
                if pd.notna(g[cp]):
                    pid = int(g[cp])
                    if (
                        pid in player_stats
                        and g["match_id"] not in player_stats[pid]["matches_26"]
                    ):
                        player_stats[pid]["matches_26"].add(g["match_id"])
                        player_stats[pid]["recent_matches"] += 1

    rows = []
    for pid, st in player_stats.items():
        total = st["wins"] + st["losses"]
        win_pct = round(100 * st["wins"] / total, 1) if total > 0 else 0
        tr = round(elo_trend.get(pid, 0))
        if tr >= 35:
            trend_str = f"🔥 +{tr}"
        elif tr >= 10:
            trend_str = f"📈 +{tr}"
        elif tr <= -10:
            trend_str = f"📉 {tr}"
        else:
            trend_str = f"➡️ {tr:+d}"

        last_9 = (recent_results or {}).get(pid, [])[-9:]
        l9_w = sum(1 for x in last_9 if x[0])
        l9_str = f"{l9_w}-{len(last_9) - l9_w}" if last_9 else "—"

        vol = (style_volatility or {}).get(pid, 0.30)
        style_flag = "⚠️ Niewygodny/Czop" if vol >= 0.42 else "Klasyczny"

        by = byear_map.get(pid)
        age_str = str(int(by)) if pd.notna(by) and by > 1940 else "—"
        ott_str = (
            str(int(ott_map[pid]))
            if (pid in ott_map and pd.notna(ott_map[pid]))
            else "—"
        )

        h_str = " ".join([f"{k}:{v}" for k, v in st["pos_home"].items() if v > 0])
        a_str = " ".join([f"{k}:{v}" for k, v in st["pos_away"].items() if v > 0])

        rows.append(
            {
                "ID": pid,
                "Zawodnik": name_map.get(pid, f"ID {pid}"),
                "Rocznik": age_str,
                "Siła (Elo)": round(eff_elo.get(pid, 1500)),
                "OpenTT": ott_str,
                "Styl / Ryzyko": style_flag,
                "Trend (ost. 3 mecze)": f"{trend_str} ({l9_str})",
                "Mecze 26/27": st["recent_matches"],
                "Bilans 26/27": f"{st['wins_26']}-{st['losses_26']}",
                "Bilans 5 lat": f"{st['wins']}-{st['losses']} ({win_pct}%)",
                "Tendencja liter": f"Dom[{h_str}] Wyj[{a_str}]",
                "_pos_home": st["pos_home"],
                "_pos_away": st["pos_away"],
                "_attendance_weight": (
                    (st["recent_matches"] * 10 + 1)
                    if st["recent_matches"] > 0
                    else 0.5
                ),
            }
        )

    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).sort_values(
        by=["Mecze 26/27", "Siła (Elo)"], ascending=[False, False]
    )


def generate_opponent_scenarios(
    opp_scout_df, is_home, name_map, fixed_opp_ids=None, top_k=3
):
    opp_positions = ["W", "X", "Y", "Z"] if is_home else ["A", "B", "C", "D"]
    pos_col = "_pos_away" if is_home else "_pos_home"

    if fixed_opp_ids and len(fixed_opp_ids) >= 4:
        pool_df = opp_scout_df[opp_scout_df["ID"].isin(fixed_opp_ids)].copy()
    else:
        pool_df = opp_scout_df[opp_scout_df["Mecze 26/27"] > 0].copy()
        if len(pool_df) < 4:
            pool_df = opp_scout_df.head(5).copy()

    records = pool_df.to_dict("records")
    if len(records) < 4:
        return []

    combos = []
    for comb in itertools.combinations(records, 4):
        prob_weight = 1.0
        for r in comb:
            prob_weight *= r["Mecze 26/27"] + 0.5

        best_perm = None
        best_pos_score = -1.0
        for perm in itertools.permutations(comb, 4):
            score = 0.0
            for i in range(4):
                p_freq = perm[i][pos_col].get(opp_positions[i], 0)
                elo_tie = 0.1 * (4 - i) * (perm[i]["Siła (Elo)"] / 1500.0)
                score += p_freq + elo_tie
            if score > best_pos_score:
                best_pos_score = score
                best_perm = perm

        lineup_map = {opp_positions[i]: best_perm[i]["ID"] for i in range(4)}
        desc = " | ".join(
            [f"{opp_positions[i]}: {best_perm[i]['Zawodnik']}" for i in range(4)]
        )
        combos.append(
            {"weight": prob_weight, "lineup_map": lineup_map, "desc": desc}
        )

    combos.sort(key=lambda x: x["weight"], reverse=True)
    tot_w = sum(c["weight"] for c in combos[:top_k]) or 1.0
    for c in combos[:top_k]:
        c["share_pct"] = round(100 * c["weight"] / tot_w)
    return combos[:top_k]


def simulate_matchup(
    our_candidate_ids,
    opp_scout_df,
    is_home,
    eff_elo,
    doubles_elo,
    pair_bonus,
    games_df,
    name_map,
    fixed_opp_ids=None,
    ott_h2h_df=None,
    use_opentt=False,
    n_sims=1000,
):
    our_positions = ["A", "B", "C", "D"] if is_home else ["W", "X", "Y", "Z"]
    opp_positions = ["W", "X", "Y", "Z"] if is_home else ["A", "B", "C", "D"]
    pos_col = "_pos_away" if is_home else "_pos_home"

    if fixed_opp_ids and len(fixed_opp_ids) >= 4:
        active_opp = opp_scout_df[opp_scout_df["ID"].isin(fixed_opp_ids)]
    else:
        active_opp = opp_scout_df[opp_scout_df["Mecze 26/27"] > 0]
        if len(active_opp) < 4:
            active_opp = opp_scout_df.head(6)

    opp_records = active_opp.to_dict("records")
    rng = random.Random(42)
    opp_scenarios = []

    for _ in range(n_sims):
        pool = list(opp_records)
        chosen_four = []
        for _ in range(4):
            weights = [r["_attendance_weight"] for r in pool]
            pick = rng.choices(pool, weights=weights, k=1)[0]
            chosen_four.append(pick)
            pool.remove(pick)

        opp_map = {}
        rem = list(chosen_four)
        for pos in opp_positions:
            pos_weights = [r[pos_col].get(pos, 0) + 0.5 for r in rem]
            pick_p = rng.choices(rem, weights=pos_weights, k=1)[0]
            opp_map[pos] = pick_p["ID"]
            rem.remove(pick_p)
        opp_scenarios.append(opp_map)

    all_opp_ids = list(active_opp["ID"])
    prob_cache = {}
    for m_id in our_candidate_ids:
        for o_id in all_opp_ids:
            prob_cache[(m_id, o_id)] = singles_win_prob(
                m_id,
                o_id,
                eff_elo,
                games_df,
                ott_h2h_df=ott_h2h_df,
                use_opentt=use_opentt,
            )

    top_opp_scenarios = generate_opponent_scenarios(
        opp_scout_df, is_home, name_map, fixed_opp_ids=fixed_opp_ids, top_k=3
    )
    primary_opp_map = (
        top_opp_scenarios[0]["lineup_map"]
        if top_opp_scenarios
        else opp_scenarios[0]
    )

    results = []
    for perm in itertools.permutations(our_candidate_ids, 4):
        my_map = dict(zip(our_positions, perm))
        benched = [
            name_map[pid] for pid in our_candidate_ids if pid not in perm
        ]
        my_d1, my_r1, my_d2, my_r2 = best_doubles_split(
            perm, eff_elo, doubles_elo, pair_bonus
        )

        sim_exact_points = []
        expected_sum_list = []

        for opp_map in opp_scenarios:
            actual_pts = 0
            exp_pts = 0.0

            for _, h_pos, a_pos in SINGLES_SCHEDULE:
                p_win = (
                    prob_cache[(my_map[h_pos], opp_map[a_pos])]
                    if is_home
                    else prob_cache[(my_map[a_pos], opp_map[h_pos])]
                )
                exp_pts += p_win
                if rng.random() < p_win:
                    actual_pts += 1

            _, op_r1, _, op_r2 = best_doubles_split(
                list(opp_map.values()), eff_elo, doubles_elo, pair_bonus
            )
            p_d1_a = 1.0 / (1.0 + 10.0 ** ((op_r1 - my_r1) / 400.0))
            p_d2_a = 1.0 / (1.0 + 10.0 ** ((op_r2 - my_r2) / 400.0))
            p_d1_b = 1.0 / (1.0 + 10.0 ** ((op_r1 - my_r2) / 400.0))
            p_d2_b = 1.0 / (1.0 + 10.0 ** ((op_r2 - my_r1) / 400.0))

            if (p_d1_a + p_d2_a) >= (p_d1_b + p_d2_b):
                pd1, pd2 = p_d1_a, p_d2_a
            else:
                pd1, pd2 = p_d1_b, p_d2_b

            exp_pts += pd1 + pd2
            if rng.random() < pd1:
                actual_pts += 1
            if rng.random() < pd2:
                actual_pts += 1

            sim_exact_points.append(actual_pts)
            expected_sum_list.append(exp_pts)

        sim_exact_points.sort()
        avg_pts = sum(expected_sum_list) / n_sims
        worst_case_10 = sim_exact_points[int(0.10 * n_sims)]
        wins_pct = sum(1 for sc in sim_exact_points if sc >= 8) / n_sims
        draws_pct = sum(1 for sc in sim_exact_points if sc == 7) / n_sims
        not_lose_pct = wins_pct + draws_pct

        h2h_breakdown = []
        for g_no, h_pos, a_pos in SINGLES_SCHEDULE:
            if is_home:
                mp = my_map[h_pos]
                op = primary_opp_map[a_pos]
            else:
                mp = my_map[a_pos]
                op = primary_opp_map[h_pos]
            pr = prob_cache[(mp, op)]
            h2h_breakdown.append(
                {
                    "Gra": f"#{g_no:02d} ({h_pos}-{a_pos})",
                    "MKS Centrum": name_map[mp],
                    "Przeciwnik": name_map[op],
                    "Szansa MKS": f"{pr*100:.0f}%",
                }
            )

        results.append(
            {
                "Rozstawienie MKS": " | ".join(
                    [f"{pos}: {name_map[pid]}" for pos, pid in my_map.items()]
                ),
                "Ławka": ", ".join(benched) if benched else "—",
                "Średnie pkt (na 14)": round(avg_pts, 2),
                "Minimum (10%)": f"{worst_case_10}:{14 - worst_case_10}",
                "Wygrana (>=8:6)": f"{wins_pct*100:.0f}%",
                "Remis (7:7)": f"{draws_pct*100:.0f}%",
                "Szansa >=7:7": f"{not_lose_pct*100:.0f}%",
                "Sugerowane deble MKS": (
                    f"{name_map[my_d1[0]]}/{name_map[my_d1[1]]} oraz "
                    f"{name_map[my_d2[0]]}/{name_map[my_d2[1]]}"
                ),
                "_breakdown": h2h_breakdown,
            }
        )

    df_res = pd.DataFrame(results).sort_values(
        by=["Średnie pkt (na 14)", "Wygrana (>=8:6)"], ascending=False
    )
    return df_res, top_opp_scenarios


def analyze_negotiation_matrix(
    our_candidate_ids,
    opp_scout_df,
    is_home,
    eff_elo,
    games_df,
    name_map,
    fixed_opp_ids=None,
    ott_h2h_df=None,
    use_opentt=False,
):
    our_positions = ["A", "B", "C", "D"] if is_home else ["W", "X", "Y", "Z"]
    opp_positions = ["W", "X", "Y", "Z"] if is_home else ["A", "B", "C", "D"]
    pos_col = "_pos_away" if is_home else "_pos_home"

    if fixed_opp_ids and len(fixed_opp_ids) >= 4:
        active_opp = opp_scout_df[opp_scout_df["ID"].isin(fixed_opp_ids)]
    else:
        active_opp = opp_scout_df[opp_scout_df["Mecze 26/27"] > 0]
        if len(active_opp) < 4:
            active_opp = opp_scout_df.head(5)

    opp_pos_dists = {}
    for opos in opp_positions:
        weights = [
            (
                int(r["ID"]),
                (r[pos_col].get(opos, 0) + 0.5) * r["_attendance_weight"],
            )
            for _, r in active_opp.iterrows()
        ]
        tot_w = sum(w for _, w in weights) or 1.0
        opp_pos_dists[opos] = [(pid, w / tot_w) for pid, w in weights]

    rows = []
    for my_id in our_candidate_ids:
        row_data = {"Zawodnik (MKS)": name_map[my_id]}
        for mpos in our_positions:
            expected_3 = 0.0
            for _, h_pos, a_pos in SINGLES_SCHEDULE:
                target_opp_pos = None
                if is_home and h_pos == mpos:
                    target_opp_pos = a_pos
                elif (not is_home) and a_pos == mpos:
                    target_opp_pos = h_pos

                if target_opp_pos:
                    for op_id, prob_op_here in opp_pos_dists[target_opp_pos]:
                        expected_3 += prob_op_here * singles_win_prob(
                            my_id,
                            op_id,
                            eff_elo,
                            games_df,
                            ott_h2h_df=ott_h2h_df,
                            use_opentt=use_opentt,
                        )
            row_data[f"Litera {mpos} (pkt/3)"] = round(expected_3, 2)
        rows.append(row_data)

    return pd.DataFrame(rows)