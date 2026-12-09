import streamlit as st
import pandas as pd
from engine import (
    load_data,
    compute_ratings_and_trends,
    get_team_scouting,
    simulate_matchup,
    analyze_negotiation_matrix,
    singles_win_prob,
)
from opentt_sync import auto_sync_krakow_opentt
from eligibility import audit_club_eligibility

st.set_page_config(
    page_title="MatchLab TS", layout="wide"
)
st.title("🏓 MatchLab TS - MKS Centrum Kraków II")


@st.cache_data
def get_cached_data(use_opentt=False):
    players, matches, games, opentt, ott_h2h, rosters = load_data()
    eff_elo, s_elo, d_elo, trend, p_bonus, rec_res, vol = (
        compute_ratings_and_trends(players, games, opentt, use_opentt=use_opentt)
    )
    return (
        players,
        matches,
        games,
        opentt,
        ott_h2h,
        rosters,
        eff_elo,
        s_elo,
        d_elo,
        trend,
        p_bonus,
        rec_res,
        vol,
    )


try:
    players_df, matches_df, games_df, opentt_df, ott_h2h_df, rosters_df, _, _, _, _, _, _, _ = get_cached_data(use_opentt=False)
except Exception as e:
    st.error(
        f"Brak lub nieaktualna baza `kozts.db`. Uruchom `python scraper.py --nowy`! ({e})"
    )
    st.stop()

name_map = dict(zip(players_df["player_id"], players_df["name"]))
all_teams = sorted(
    list(set(matches_df["home_team"]).union(set(matches_df["away_team"])))
)
default_my_idx = (
    all_teams.index("MKS Centrum Kraków II")
    if "MKS Centrum Kraków II" in all_teams
    else 0
)

DEFAULT_CORE_SURNAMES = ("BARCHANOWICZ", "ŁAKOMY", "DIETRICH", "SZOSTEK")

tab1, tab2, tab3, tab4, tab5 = st.tabs(
    [
        "🎲 Symulator Meczu",
        "🤝 Stół Negocjacyjny",
        "🔍 Scouting / V liga",
        "⚖️ Audyt Barażowy (26/27)",
        "⚔️ Pojedynek H2H",
    ]
)

with tab1:
    col1, col2, col3, col4 = st.columns([2, 2, 1.3, 1.3])
    with col1:
        my_team = st.selectbox("Twoja drużyna:", all_teams, index=default_my_idx)
    with col2:
        opp_candidates = [t for t in all_teams if t != my_team]
        opp_team = st.selectbox("Przeciwnik:", opp_candidates, index=0)
    with col3:
        venue = st.radio(
            "Miejsce meczu:", ["U siebie (A-B-C-D)", "Na wyjeździe (W-X-Y-Z)"]
        )
        is_home = "U siebie" in venue
    with col4:
        ott_choice = st.radio(
            "OpenTT 26/27 (ranking + H2H):", ["Nie (tylko KOZTS)", "Tak (zbalansowany)"]
        )
        use_opentt = ott_choice.startswith("Tak")

    if use_opentt and st.session_state.get("ott_krakow_synced") is not True:
        with st.spinner("Pobieranie rankingu i pojedynków H2H z OpenTT (sezon 26/27)..."):
            matched_cnt = auto_sync_krakow_opentt()
            st.session_state["ott_krakow_synced"] = True
            st.cache_data.clear()
            st.toast(f"Zsynchronizowano {matched_cnt} profili i mecze H2H z OpenTT 26/27.")

    (
        players_df,
        matches_df,
        games_df,
        opentt_df,
        ott_h2h_df,
        rosters_df,
        eff_elo,
        singles_elo,
        doubles_elo,
        elo_trend,
        pair_bonus,
        recent_results,
        style_vol,
    ) = get_cached_data(use_opentt=use_opentt)

    my_scout = get_team_scouting(
        my_team,
        games_df,
        players_df,
        eff_elo,
        doubles_elo,
        elo_trend,
        rosters_df,
        opentt_df,
        recent_results,
        style_vol,
        only_current_roster=True,
    )
    opp_scout = get_team_scouting(
        opp_team,
        games_df,
        players_df,
        eff_elo,
        doubles_elo,
        elo_trend,
        rosters_df,
        opentt_df,
        recent_results,
        style_vol,
        only_current_roster=True,
    )

    c_left, c_right = st.columns(2)
    my_ids = []
    with c_left:
        with st.expander(f"👥 Wybór kadry {my_team} (kliknij, aby rozwinąć)", expanded=False):
            if not my_scout.empty:
                for pos_i, (_, r) in enumerate(my_scout.iterrows()):
                    pid = int(r["ID"])
                    pname_upper = str(r["Zawodnik"]).upper()
                    if my_team == "MKS Centrum Kraków II":
                        is_default = any(s in pname_upper for s in DEFAULT_CORE_SURNAMES)
                    else:
                        is_default = pos_i < 4

                    label = (
                        f"**{r['Zawodnik']}** — Elo: `{r['Siła (Elo)']}` | "
                        f"Ost. 3 m.: {r['Trend (ost. 3 mecze)']} | m. 26/27: **{r['Mecze 26/27']}**"
                    )
                    if st.checkbox(label, value=is_default, key=f"chk_my_{my_team}_{pid}"):
                        my_ids.append(pid)
            else:
                st.warning("Brak zawodników w zgłoszeniu 26/27.")

    opp_selected_ids = []
    with c_right:
        with st.expander(f"🎯 Wybór kadry {opp_team} — opcjonalnie (kliknij, aby rozwinąć)", expanded=False):
            st.caption("Zaznacz min. 4 osoby, jeśli znasz skład rywala, lub zostaw puste dla auto-predykcji.")
            if not opp_scout.empty:
                for _, r in opp_scout.iterrows():
                    pid = int(r["ID"])
                    label = (
                        f"**{r['Zawodnik']}** — Elo: `{r['Siła (Elo)']}` | "
                        f"m. 26/27: **{r['Mecze 26/27']}** | {r['Tendencja liter']}"
                    )
                    if st.checkbox(label, value=False, key=f"chk_opp_{opp_team}_{pid}"):
                        opp_selected_ids.append(pid)
            else:
                st.warning("Brak zawodników w zgłoszeniu 26/27.")

    selected_my_names = [name_map[p] for p in my_ids]
    selected_opp_names = [name_map[p] for p in opp_selected_ids] if len(opp_selected_ids) >= 4 else ["Auto-predykcja (sezon 26/27)"]
    st.caption(
        f"**Wybrani ({len(my_ids)} os.):** {', '.join(selected_my_names)}  |  "
        f"**Rywal:** {', '.join(selected_opp_names)}"
    )

    fixed_opp_ids = opp_selected_ids if len(opp_selected_ids) >= 4 else None
    if 0 < len(opp_selected_ids) < 4:
        st.warning("Zaznacz min. 4 zawodników rywala lub odznacz wszystkich.")

    if st.button("🚀 Uruchom symulację (1000 wariantów)", type="primary"):
        if len(my_ids) < 4 or len(my_ids) > 6:
            st.error(f"Wybrano {len(my_ids)} zawodników z {my_team}. Zaznacz od 4 do 6 osób.")
        else:
            res_df, opp_scenarios = simulate_matchup(
                my_ids,
                opp_scout,
                is_home,
                eff_elo,
                doubles_elo,
                pair_bonus,
                games_df,
                name_map,
                fixed_opp_ids=fixed_opp_ids,
                ott_h2h_df=ott_h2h_df,
                use_opentt=use_opentt,
                n_sims=1000,
            )

            best = res_df.iloc[0]
            top_opp_desc = opp_scenarios[0]["desc"] if opp_scenarios else "—"

            st.markdown("### 📊 Podsumowanie taktyczne meczu")
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Prognozowany wynik", f"{best['Średnie pkt (na 14)']} : {round(14 - best['Średnie pkt (na 14)'], 2)}")
            m2.metric("Szansa na wygraną (>=8:6)", best["Wygrana (>=8:6)"])
            m3.metric("Remis (7:7)", best["Remis (7:7)"])
            m4.metric("Bezpieczne min. (10%)", best["Minimum (10%)"])

            st.success(
                f"🏆 **Optymalny skład {my_team}:** `{best['Rozstawienie MKS']}`  \n"
                f"👥 **Ławka / Rezerwa:** {best['Ławka']}  |  **Deble:** {best['Sugerowane deble MKS']}  \n"
                f"🔮 **Najbardziej prawdopodobny rywal ({opp_scenarios[0]['share_pct']}%):** `{top_opp_desc}`"
            )

            with st.expander("📋 Szczegółowe zestawienie 12 pojedynków (Wariant #1 vs Rywal #1)", expanded=True):
                st.dataframe(pd.DataFrame(best["_breakdown"]), use_container_width=True)

            with st.expander("🎲 Pozostałe scenariusze składu rywala (sezon 26/27)", expanded=False):
                for idx, sc in enumerate(opp_scenarios, 1):
                    st.write(f"**Scenariusz #{idx} (~{sc['share_pct']}%):** `{sc['desc']}`")

            with st.expander("📈 Ranking wszystkich kombinacji rozstawienia Twojej drużyny", expanded=False):
                show_cols = [
                    "Rozstawienie MKS",
                    "Ławka",
                    "Średnie pkt (na 14)",
                    "Wygrana (>=8:6)",
                    "Remis (7:7)",
                    "Szansa >=7:7",
                    "Minimum (10%)",
                    "Sugerowane deble MKS",
                ]
                st.dataframe(res_df[show_cols].head(15), use_container_width=True)

with tab2:
    st.subheader("Stół negocjacyjny: oczekiwane punkty w 3 singlach z danej litery")
    if len(my_ids) >= 4:
        neg_df = analyze_negotiation_matrix(
            my_ids,
            opp_scout,
            is_home,
            eff_elo,
            games_df,
            name_map,
            fixed_opp_ids=fixed_opp_ids,
            ott_h2h_df=ott_h2h_df,
            use_opentt=use_opentt,
        )
        st.dataframe(neg_df, use_container_width=True)
    else:
        st.warning("Zaznacz min. 4 zawodników w pierwszej zakładce.")

with tab3:
    scout_team = st.selectbox(
        "Drużyna (zgłoszenie 26/27):",
        all_teams,
        index=default_my_idx,
        key="scout_tab",
    )
    df_sc = get_team_scouting(
        scout_team,
        games_df,
        players_df,
        eff_elo,
        doubles_elo,
        elo_trend,
        rosters_df,
        opentt_df,
        recent_results,
        style_vol,
        only_current_roster=True,
    )
    if not df_sc.empty:
        cols = [
            "Zawodnik",
            "Rocznik",
            "Siła (Elo)",
            "OpenTT",
            "Styl / Ryzyko",
            "Trend (ost. 3 mecze)",
            "Mecze 26/27",
            "Bilans 26/27",
            "Bilans 5 lat",
            "Tendencja liter",
        ]
        st.dataframe(df_sc[cols], use_container_width=True)

with tab4:
    st.subheader("Audyt barażowy — wyłącznie sezon 2026/2027 (od września 2026)")
    audit_team = st.selectbox(
        "Wybierz drużynę:",
        all_teams,
        index=default_my_idx,
        key="audit_select",
    )
    df_audit = audit_club_eligibility(audit_team, rosters_df=rosters_df)
    if not df_audit.empty:
        st.dataframe(df_audit, use_container_width=True)

with tab5:
    p_names = sorted(players_df["name"].dropna().unique())
    c1, c2 = st.columns(2)
    with c1:
        p1_name = st.selectbox("Zawodnik 1:", p_names, index=0)
    with c2:
        p2_name = st.selectbox(
            "Zawodnik 2:", p_names, index=min(1, len(p_names) - 1)
        )

    p1_id = int(players_df[players_df["name"] == p1_name]["player_id"].iloc[0])
    p2_id = int(players_df[players_df["name"] == p2_name]["player_id"].iloc[0])
    prob = singles_win_prob(
        p1_id, p2_id, eff_elo, games_df, ott_h2h_df=ott_h2h_df, use_opentt=use_opentt
    )
    st.metric(
        label=f"Szansa na zwycięstwo: {p1_name}",
        value=f"{prob*100:.1f}%",
        delta=f"Siła: {round(eff_elo.get(p1_id, 1500))} vs {round(eff_elo.get(p2_id, 1500))}",
    )

    h2h = games_df[
        (games_df["is_doubles"] == 0)
        & (
            ((games_df["home_p1_id"] == p1_id) & (games_df["away_p1_id"] == p2_id))
            | ((games_df["home_p1_id"] == p2_id) & (games_df["away_p1_id"] == p1_id))
        )
    ]
    for _, m in h2h.iterrows():
        st.write(
            f"• {m['match_date']} ({m['season']}): **{m['home_team']}** vs **{m['away_team']}** — sety **{m['home_sets']}:{m['away_sets']}**"
        )

    if use_opentt and not ott_h2h_df.empty:
        k_low, k_high = sorted((p1_id, p2_id))
        sub_o = ott_h2h_df[
            (ott_h2h_df["p1_kozts_id"] == k_low) & (ott_h2h_df["p2_kozts_id"] == k_high)
        ]
        if not sub_o.empty:
            ro = sub_o.iloc[0]
            w1 = int(ro["p1_wins"]) if p1_id == k_low else int(ro["p2_wins"])
            w2 = int(ro["p2_wins"]) if p1_id == k_low else int(ro["p1_wins"])
            st.info(f"🌐 **Bilans bezpośredni OpenTT (sezon 2026/2027):** {p1_name} **{w1} : {w2}** {p2_name}")