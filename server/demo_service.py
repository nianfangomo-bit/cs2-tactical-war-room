import hashlib
import json
import math
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
from demoparser2 import DemoParser

TICK_RATE = 64
SAMPLE_STEP = 4  # 16 fps base sampling; frontend interpolates smoothly to 60 fps
OPENING_WINDOW_SEC = 25


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return default if math.isnan(f) or math.isinf(f) else round(f, 1)
    except Exception:
        return default


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        f = float(val)
        return default if math.isnan(f) or math.isinf(f) else int(f)
    except Exception:
        return default


def _safe_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    try:
        if isinstance(val, float) and math.isnan(val):
            return default
    except Exception:
        pass
    return str(val)


def _normalize_team(team_num: Any) -> str:
    t = _safe_int(team_num, 0)
    if t == 2:
        return "T"
    if t == 3:
        return "CT"
    return ""


def _short_weapon(name: Any) -> str:
    w = _safe_str(name, "")
    if not w:
        return ""
    for prefix in ("weapon_", "CWeapon"):
        if w.startswith(prefix):
            w = w[len(prefix):]
    return w


def _parse_event_safe(parser: DemoParser, event_name: str, **kwargs) -> pd.DataFrame:
    try:
        df = parser.parse_event(event_name, **kwargs)
        if isinstance(df, pd.DataFrame):
            return df
    except Exception:
        pass
    return pd.DataFrame()


def _detect_rounds(parser: DemoParser) -> List[Dict[str, Any]]:
    ms_df = _parse_event_safe(parser, "round_announce_match_start")
    rf_df = _parse_event_safe(parser, "round_freeze_end")
    re_df = _parse_event_safe(parser, "round_end")
    roe_df = _parse_event_safe(parser, "round_officially_ended")

    match_start_tick = 0
    if not ms_df.empty and "tick" in ms_df.columns:
        match_start_tick = int(ms_df["tick"].max())

    freeze_ticks: List[int] = []
    if not rf_df.empty and "tick" in rf_df.columns:
        freeze_ticks = sorted(int(t) for t in rf_df["tick"].dropna().tolist() if int(t) >= match_start_tick - 64)

    # Filter round_end rows after match start with valid winner/round
    round_ends: List[Dict[str, Any]] = []
    if not re_df.empty and "tick" in re_df.columns:
        for _, row in re_df.sort_values("tick").iterrows():
            t = _safe_int(row.get("tick"), 0)
            if t < match_start_tick:
                continue
            winner = _safe_str(row.get("winner"), "")
            reason = _safe_str(row.get("reason"), "")
            rnum = _safe_int(row.get("round"), 0)
            if not winner and rnum == 0:
                continue
            round_ends.append({
                "tick": t,
                "winner": winner,
                "reason": reason,
                "raw_round": rnum,
            })

    officially_ended = sorted(int(t) for t in roe_df["tick"].dropna().tolist()) if (not roe_df.empty and "tick" in roe_df.columns) else []

    rounds: List[Dict[str, Any]] = []
    ct_score = 0
    t_score = 0

    for idx, re_info in enumerate(round_ends):
        end_tick = re_info["tick"]
        prev_end = round_ends[idx - 1]["tick"] if idx > 0 else max(0, match_start_tick - 128)

        # Find the latest freeze_end tick between prev_end and end_tick
        candidates = [ft for ft in freeze_ticks if prev_end <= ft < end_tick]
        if candidates:
            freeze_end = candidates[-1]
        else:
            freeze_end = max(prev_end + 128, end_tick - TICK_RATE * 60)

        # Include a short post-round tail up to officially ended or +3s
        post_candidates = [ot for ot in officially_ended if end_tick <= ot <= end_tick + TICK_RATE * 6]
        tail_tick = post_candidates[0] if post_candidates else end_tick + TICK_RATE * 3

        round_num = idx + 1
        is_pistol = round_num in (1, 13)

        winner = re_info["winner"].upper()
        if winner == "CT":
            ct_score += 1
        elif winner == "T":
            t_score += 1

        rounds.append({
            "round": round_num,
            "is_pistol": is_pistol,
            "freeze_end_tick": freeze_end,
            "end_tick": end_tick,
            "tail_tick": tail_tick,
            "winner": winner,
            "reason": re_info["reason"],
            "score_ct": ct_score,
            "score_t": t_score,
        })

    return rounds


def parse_demo_file(demo_path: str, cache_dir: str, force: bool = False) -> Dict[str, Any]:
    path_obj = Path(demo_path)
    if not path_obj.exists():
        raise FileNotFoundError(f"Demo file not found: {demo_path}")

    stat = path_obj.stat()
    cache_key_raw = f"{path_obj.resolve()}|{stat.st_size}|{int(stat.st_mtime)}|v7"
    demo_id = hashlib.md5(cache_key_raw.encode("utf-8")).hexdigest()[:12]
    cache_file = Path(cache_dir) / f"{demo_id}.json"

    if cache_file.exists() and not force:
        with cache_file.open("r", encoding="utf-8") as f:
            return json.load(f)

    t0 = time.time()
    parser = DemoParser(str(path_obj))
    header = parser.parse_header() or {}
    map_name = _safe_str(header.get("map_name"), "unknown")

    rounds = _detect_rounds(parser)
    if not rounds:
        raise ValueError("未能从该 Demo 中识别到有效正式回合（可能为空 Demo 或仅热身）")

    # Build sampled tick list across all valid rounds
    all_ticks_set = set()
    for r in rounds:
        start_t = max(0, r["freeze_end_tick"] - TICK_RATE * 2)
        end_t = r["tail_tick"]
        for t in range(start_t, end_t + 1, SAMPLE_STEP):
            all_ticks_set.add(t)

    # Also include exact kill ticks for crisp replay
    deaths_df = _parse_event_safe(parser, "player_death", player=["X", "Y", "Z", "team_num"])
    if not deaths_df.empty and "tick" in deaths_df.columns:
        for t in deaths_df["tick"].dropna().tolist():
            ti = int(t)
            if rounds[0]["freeze_end_tick"] - TICK_RATE * 2 <= ti <= rounds[-1]["tail_tick"]:
                all_ticks_set.add(ti)

    sampled_ticks = sorted(all_ticks_set)

    wanted_props = [
        "X", "Y", "Z", "yaw", "health", "is_alive",
        "team_num", "active_weapon_name", "is_walking",
        "has_defuser", "armor_value", "current_equip_value", "balance"
    ]
    ticks_df = parser.parse_ticks(wanted_props, ticks=sampled_ticks)

    # Bomb events
    bomb_planted_df = _parse_event_safe(parser, "bomb_planted", player=["X", "Y", "Z"])
    bomb_defused_df = _parse_event_safe(parser, "bomb_defused", player=["X", "Y", "Z"])
    bomb_exploded_df = _parse_event_safe(parser, "bomb_exploded")

    # Grenade detonation & expiry events
    smoke_df = _parse_event_safe(parser, "smokegrenade_detonate")
    smoke_exp_df = _parse_event_safe(parser, "smokegrenade_expired")
    flash_df = _parse_event_safe(parser, "flashbang_detonate")
    he_df = _parse_event_safe(parser, "hegrenade_detonate")
    inferno_start_df = _parse_event_safe(parser, "inferno_startburn")
    inferno_end_df = _parse_event_safe(parser, "inferno_expire")

    # Grenade throw events (exact stand pos + aim angles + movement physics)
    wf_df = _parse_event_safe(
        parser,
        "weapon_fire",
        player=["X", "Y", "Z", "pitch", "yaw", "velocity_X", "velocity_Y", "velocity_Z", "team_num"],
    )

    # 3D grenade flight trajectories (sampled per 4 ticks for third-person camera tracking)
    nade_traj_by_key: Dict[Any, List[List[float]]] = {}
    try:
        g_df = parser.parse_grenades()
        if isinstance(g_df, pd.DataFrame) and not g_df.empty:
            g_df = g_df.dropna(subset=["x", "y", "z"])
            # Subsample every 4th tick to keep cache fast & compact
            g_df = g_df[g_df["tick"] % 4 == 0]
            for row in g_df.itertuples(index=False):
                gtype = _safe_str(getattr(row, "grenade_type", "")).lower()
                if "smoke" in gtype:
                    gkind = "smoke"
                elif "flash" in gtype:
                    gkind = "flash"
                elif "hegrenade" in gtype:
                    gkind = "he"
                elif "molotov" in gtype or "incendiary" in gtype:
                    gkind = "molotov"
                else:
                    continue
                sid = _safe_str(getattr(row, "steamid", ""))
                eid = _safe_int(getattr(row, "grenade_entity_id", -1), -1)
                if not sid or eid < 0:
                    continue
                nade_traj_by_key.setdefault((sid, gkind, eid), []).append([
                    int(row.tick),
                    round(_safe_float(row.x), 1),
                    round(_safe_float(row.y), 1),
                    round(_safe_float(row.z), 1),
                ])
    except Exception:
        nade_traj_by_key = {}

    # Organize players globally
    player_roster: Dict[str, Dict[str, Any]] = {}
    if not ticks_df.empty:
        # Take first valid row per steamid for name
        for sid, grp in ticks_df.groupby("steamid"):
            sid_str = _safe_str(sid)
            if not sid_str or sid_str == "0":
                continue
            first_name = _safe_str(grp["name"].dropna().iloc[0]) if not grp["name"].dropna().empty else sid_str
            player_roster[sid_str] = {
                "steamid": sid_str,
                "name": first_name,
            }

    # Index tick rows by tick for fast slicing
    ticks_by_tick: Dict[int, List[Dict[str, Any]]] = {}
    if not ticks_df.empty:
        # Convert to records grouped by tick
        for row in ticks_df.itertuples(index=False):
            t = int(row.tick)
            sid = _safe_str(row.steamid)
            team = _normalize_team(row.team_num)
            if not sid or not team:
                continue
            lst = ticks_by_tick.get(t)
            if lst is None:
                lst = []
                ticks_by_tick[t] = lst
            lst.append({
                "sid": sid,
                "name": _safe_str(row.name),
                "team": team,
                "x": _safe_float(row.X),
                "y": _safe_float(row.Y),
                "z": _safe_float(row.Z),
                "yaw": _safe_float(row.yaw),
                "hp": _safe_int(row.health),
                "alive": 1 if bool(row.is_alive) and _safe_int(row.health) > 0 else 0,
                "weapon": _short_weapon(row.active_weapon_name),
                "walk": 1 if bool(row.is_walking) else 0,
                "defuser": 1 if bool(row.has_defuser) else 0,
                "armor": _safe_int(row.armor_value),
                "equip": _safe_int(getattr(row, "current_equip_value", 0)),
                "balance": _safe_int(getattr(row, "balance", 0)),
            })

    # Pre-process kills
    all_kills: List[Dict[str, Any]] = []
    if not deaths_df.empty:
        for _, row in deaths_df.sort_values("tick").iterrows():
            t = _safe_int(row.get("tick"), 0)
            all_kills.append({
                "tick": t,
                "attacker": _safe_str(row.get("attacker_name")),
                "attacker_steamid": _safe_str(row.get("attacker_steamid")),
                "attacker_team": _normalize_team(row.get("attacker_team_num")),
                "victim": _safe_str(row.get("user_name")),
                "victim_steamid": _safe_str(row.get("user_steamid")),
                "victim_team": _normalize_team(row.get("user_team_num")),
                "weapon": _short_weapon(row.get("weapon")),
                "headshot": bool(row.get("headshot", False)),
                "ax": _safe_float(row.get("attacker_X")),
                "ay": _safe_float(row.get("attacker_Y")),
                "vx": _safe_float(row.get("user_X")),
                "vy": _safe_float(row.get("user_Y")),
            })

    # Pre-process grenade detonations (handle entityid reuse across rounds properly!)
    all_nades: List[Dict[str, Any]] = []

    def _build_expire_index(exp_df: pd.DataFrame) -> Dict[int, List[int]]:
        idx: Dict[int, List[int]] = {}
        if not exp_df.empty and "entityid" in exp_df.columns and "tick" in exp_df.columns:
            for _, row in exp_df.sort_values("tick").iterrows():
                eid = _safe_int(row.get("entityid"), -1)
                tk = _safe_int(row.get("tick"), 0)
                if eid >= 0 and tk > 0:
                    idx.setdefault(eid, []).append(tk)
        return idx

    def _find_next_expire(exp_idx: Dict[int, List[int]], eid: int, start_t: int, min_dur: int, max_dur: int, default_dur: int) -> int:
        for tk in exp_idx.get(eid, []):
            dt = tk - start_t
            if min_dur <= dt <= max_dur:
                return tk
        return start_t + default_dur

    smoke_exp_idx = _build_expire_index(smoke_exp_df)
    inferno_exp_idx = _build_expire_index(inferno_end_df)

    def _collect_nades(df: pd.DataFrame, kind: str, default_dur: int, exp_idx: Optional[Dict[int, List[int]]] = None, max_dur: int = 0):
        if df.empty:
            return
        for _, row in df.sort_values("tick").iterrows():
            t = _safe_int(row.get("tick"), 0)
            eid = _safe_int(row.get("entityid"), -1)
            if exp_idx is not None and eid >= 0:
                end_t = _find_next_expire(exp_idx, eid, t, TICK_RATE, max_dur or default_dur + TICK_RATE * 5, default_dur)
            else:
                end_t = t + default_dur
            all_nades.append({
                "kind": kind,
                "entityid": eid,
                "tick": t,
                "end_tick": max(t + TICK_RATE, end_t),
                "x": _safe_float(row.get("x")),
                "y": _safe_float(row.get("y")),
                "z": _safe_float(row.get("z")),
                "thrower": _safe_str(row.get("user_name")),
                "steamid": _safe_str(row.get("user_steamid")),
            })

    _collect_nades(smoke_df, "smoke", TICK_RATE * 18, smoke_exp_idx, TICK_RATE * 23)
    _collect_nades(flash_df, "flash", int(TICK_RATE * 2.5))
    _collect_nades(he_df, "he", int(TICK_RATE * 2.5))
    _collect_nades(inferno_start_df, "molotov", TICK_RATE * 7, inferno_exp_idx, TICK_RATE * 10)

    # Pre-process grenade throw lineups
    all_lineups: List[Dict[str, Any]] = []
    if not wf_df.empty and "weapon" in wf_df.columns:
        nade_mask = wf_df["weapon"].astype(str).str.contains(
            "smoke|flash|hegrenade|molotov|incgrenade", case=False, na=False
        )
        for _, row in wf_df[nade_mask].sort_values("tick").iterrows():
            t = _safe_int(row.get("tick"), 0)
            w_raw = _short_weapon(row.get("weapon")).lower()
            if "smoke" in w_raw:
                kind, kind_cn = "smoke", "烟雾弹"
            elif "flash" in w_raw:
                kind, kind_cn = "flash", "闪光弹"
            elif "hegrenade" in w_raw:
                kind, kind_cn = "he", "高爆手雷"
            else:
                kind, kind_cn = "molotov", "燃烧瓶"

            vx = _safe_float(row.get("user_velocity_X"), 0.0)
            vy = _safe_float(row.get("user_velocity_Y"), 0.0)
            vz = _safe_float(row.get("user_velocity_Z"), 0.0)
            hspeed = math.hypot(vx, vy)
            if abs(vz) > 25:
                throw_style = "跳投"
            elif hspeed > 45:
                throw_style = "跑投"
            else:
                throw_style = "站投"

            all_lineups.append({
                "tick": t,
                "kind": kind,
                "kind_cn": kind_cn,
                "weapon": w_raw,
                "thrower": _safe_str(row.get("user_name")),
                "steamid": _safe_str(row.get("user_steamid")),
                "team": _normalize_team(row.get("user_team_num")),
                "x": round(_safe_float(row.get("user_X")), 2),
                "y": round(_safe_float(row.get("user_Y")), 2),
                "z": round(_safe_float(row.get("user_Z")), 2),
                "pitch": round(_safe_float(row.get("user_pitch")), 2),
                "yaw": round(_safe_float(row.get("user_yaw")), 2),
                "style": throw_style,
            })

    # Pre-process bomb events
    bomb_events: List[Dict[str, Any]] = []
    for df_b, btype in ((bomb_planted_df, "planted"), (bomb_defused_df, "defused"), (bomb_exploded_df, "exploded")):
        if df_b.empty:
            continue
        for _, row in df_b.iterrows():
            bomb_events.append({
                "type": btype,
                "tick": _safe_int(row.get("tick"), 0),
                "player": _safe_str(row.get("user_name")),
                "x": _safe_float(row.get("user_X", row.get("x", 0))),
                "y": _safe_float(row.get("user_Y", row.get("y", 0))),
            })

    # Assemble per-round structured data
    rounds_out: List[Dict[str, Any]] = []
    for r in rounds:
        r_start = max(0, r["freeze_end_tick"] - TICK_RATE * 2)
        r_freeze = r["freeze_end_tick"]
        r_tail = r["tail_tick"]

        r_ticks = [t for t in sampled_ticks if r_start <= t <= r_tail]
        round_players_map: Dict[str, int] = {}
        round_players_list: List[Dict[str, Any]] = []

        frames_compact: List[Any] = []
        # Opening path: sampled every 0.5s (32 ticks) from freeze_end to freeze_end + 25s
        opening_end_tick = r_freeze + TICK_RATE * OPENING_WINDOW_SEC
        opening_paths: Dict[str, List[List[float]]] = {}
        last_path_tick: Dict[str, int] = {}

        for t in r_ticks:
            p_rows = ticks_by_tick.get(t)
            if not p_rows:
                continue
            compact_players = []
            for pr in p_rows:
                sid = pr["sid"]
                slot = round_players_map.get(sid)
                if slot is None:
                    slot = len(round_players_list)
                    round_players_map[sid] = slot
                    round_players_list.append({
                        "slot": slot,
                        "steamid": sid,
                        "name": pr["name"] or player_roster.get(sid, {}).get("name", sid),
                        "team": pr["team"],
                    })
                compact_players.append([
                    slot,
                    pr["x"], pr["y"], pr["z"],
                    pr["yaw"],
                    pr["hp"],
                    pr["alive"],
                    pr["weapon"],
                    pr["walk"],
                    pr["defuser"],
                    pr["armor"],
                ])

                # Record opening route point with real player yaw
                if pr["alive"] and r_freeze <= t <= opening_end_tick:
                    lt = last_path_tick.get(sid, -999999)
                    if t - lt >= 16:  # every 0.25s
                        sec = round((t - r_freeze) / TICK_RATE, 2)
                        opening_paths.setdefault(sid, []).append([pr["x"], pr["y"], pr["z"], sec, pr["yaw"]])
                        last_path_tick[sid] = t

            frames_compact.append([t, compact_players])

        # Slice kills, grenades, bomb for this round
        r_kills = []
        for k in all_kills:
            if r_start <= k["tick"] <= r_tail:
                k_copy = dict(k)
                k_copy["sec"] = round((k["tick"] - r_freeze) / TICK_RATE, 1)
                r_kills.append(k_copy)

        # Enrich round grenades with team & round-relative seconds
        team_by_sid = {p["steamid"]: p["team"] for p in round_players_list}
        r_nades = []
        for n in all_nades:
            if r_start <= n["tick"] <= r_tail:
                nc = dict(n)
                nc["team"] = team_by_sid.get(nc["steamid"], "")
                nc["sec"] = round(max(0.0, (nc["tick"] - r_freeze) / TICK_RATE), 2)
                nc["end_sec"] = round(max(nc["sec"] + 1.0, (nc["end_tick"] - r_freeze) / TICK_RATE), 2)
                r_nades.append(nc)

        r_bomb = [b for b in bomb_events if r_start <= b["tick"] <= r_tail]

        # Match throw lineups with detonation points in this round
        r_lineups = []
        used_nade_idx = set()
        for lu in all_lineups:
            if not (r_start <= lu["tick"] <= r_tail):
                continue
            item = dict(lu)
            item["sec"] = round(max(0.0, (lu["tick"] - r_freeze) / TICK_RATE), 1)
            # Find matching detonation by same steamid + kind within 0.15s ~ 8s after throw
            det_match = None
            for ni, nd in enumerate(r_nades):
                if ni in used_nade_idx:
                    continue
                if nd["kind"] == lu["kind"] and nd["steamid"] == lu["steamid"]:
                    dt_ticks = nd["tick"] - lu["tick"]
                    if 8 <= dt_ticks <= TICK_RATE * 8:
                        det_match = (ni, nd)
                        break
            if det_match is not None:
                used_nade_idx.add(det_match[0])
                nd = det_match[1]
                item["det_tick"] = nd["tick"]
                item["det_x"] = nd["x"]
                item["det_y"] = nd["y"]
                item["det_z"] = nd["z"]
                item["entityid"] = nd.get("entityid", -1)
                nd["throw_sec"] = item["sec"]
                nd["throw_x"] = item["x"]
                nd["throw_y"] = item["y"]

                # Attach exact 3D grenade flight trajectory for third-person camera planning
                eid = nd.get("entityid", -1)
                raw_pts = nade_traj_by_key.get((lu["steamid"], lu["kind"], eid), [])
                seg_pts = [pt for pt in raw_pts if lu["tick"] - 4 <= pt[0] <= nd["tick"] + 8] if raw_pts else []
                # Molotov/incendiary spawns a separate CInferno entity on detonate, so match by (steamid, kind) + tick window
                if not seg_pts:
                    for (k_sid, k_kind, _k_eid), pts_list in nade_traj_by_key.items():
                        if k_sid == lu["steamid"] and k_kind == lu["kind"]:
                            cand = [pt for pt in pts_list if lu["tick"] - 4 <= pt[0] <= nd["tick"] + 8]
                            if len(cand) > len(seg_pts):
                                seg_pts = cand
                if seg_pts:
                    item["trajectory"] = seg_pts[:64]
                    item["apex_z"] = max(pt[3] for pt in seg_pts)
            r_lineups.append(item)

        # Compute team economy at freeze_end (or closest tick >= freeze_end)
        econ_tick = next((t for t in r_ticks if t >= r_freeze and t in ticks_by_tick), r_ticks[0] if r_ticks else None)
        econ_info = {"CT": {"equip": 0, "avg": 0, "type": "unknown", "label": "-"},
                     "T": {"equip": 0, "avg": 0, "type": "unknown", "label": "-"}}
        if econ_tick is not None:
            for side in ("CT", "T"):
                side_rows = [pr for pr in ticks_by_tick.get(econ_tick, []) if pr["team"] == side]
                if side_rows:
                    eq_sum = sum(pr.get("equip", 0) for pr in side_rows)
                    avg = eq_sum / len(side_rows)
                    if r["is_pistol"]:
                        etype, elabel = "pistol", "手枪局"
                    elif avg < 1600:
                        etype, elabel = "eco", "ECO"
                    elif avg < 3600:
                        etype, elabel = "force", "强起/半起"
                    else:
                        etype, elabel = "full", "长枪局"
                    econ_info[side] = {
                        "equip": int(eq_sum),
                        "avg": int(round(avg)),
                        "type": etype,
                        "label": elabel,
                    }

        rounds_out.append({
            **r,
            "start_tick": r_start,
            "duration_sec": round(max(1.0, (r["end_tick"] - r_freeze) / TICK_RATE), 1),
            "economy": econ_info,
            "players": round_players_list,
            "frames": frames_compact,
            "kills": r_kills,
            "grenades": r_nades,
            "lineups": r_lineups,
            "bomb": r_bomb,
            "opening_paths": opening_paths,
        })

    # Determine first-half team composition for easy grouping
    r1_players = rounds_out[0]["players"] if rounds_out else []
    team_a = [p for p in r1_players if p["team"] == "CT"]
    team_b = [p for p in r1_players if p["team"] == "T"]

    result = {
        "id": demo_id,
        "filename": path_obj.name,
        "filepath": str(path_obj.resolve()),
        "map_name": map_name,
        "tick_rate": TICK_RATE,
        "parsed_in_sec": round(time.time() - t0, 2),
        "total_rounds": len(rounds_out),
        "pistol_rounds": [r["round"] for r in rounds_out if r["is_pistol"]],
        "final_score": {
            "ct": rounds_out[-1]["score_ct"] if rounds_out else 0,
            "t": rounds_out[-1]["score_t"] if rounds_out else 0,
        },
        "players": list(player_roster.values()),
        "half1_ct": [{"steamid": p["steamid"], "name": p["name"]} for p in team_a],
        "half1_t": [{"steamid": p["steamid"], "name": p["name"]} for p in team_b],
        "rounds": rounds_out,
    }

    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    with cache_file.open("w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)

    return result


def scan_local_demos(extra_dirs: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    default_dirs = [
        r"C:\csgodemocache",
        r"D:\csgodemocache",
        r"C:\5EDemocache",
        r"D:\5EDemocache",
        r"E:\5EDemocache",
        str(Path.home() / "Downloads"),
    ]
    if extra_dirs:
        default_dirs = extra_dirs + default_dirs

    seen = set()
    found: List[Dict[str, Any]] = []
    for d in default_dirs:
        p = Path(d)
        if not p.exists() or not p.is_dir():
            continue
        try:
            for item in p.iterdir():
                if item.is_file() and item.suffix.lower() == ".dem":
                    key = str(item.resolve()).lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    st = item.stat()
                    found.append({
                        "name": item.name,
                        "path": str(item.resolve()),
                        "dir": str(p),
                        "size_mb": round(st.st_size / (1024 * 1024), 1),
                        "mtime": int(st.st_mtime),
                    })
        except Exception:
            continue

    found.sort(key=lambda x: x["mtime"], reverse=True)
    return found[:80]
