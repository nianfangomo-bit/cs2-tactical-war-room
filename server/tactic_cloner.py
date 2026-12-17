import itertools
import json
import math
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _sample_pos_at_sec(points: List[List[float]], target_sec: float) -> Optional[Tuple[float, float]]:
    """Interpolate (x, y) from an opening_path points list [[x, y, z, sec, yaw], ...]."""
    if not points:
        return None
    if target_sec <= points[0][3]:
        return (float(points[0][0]), float(points[0][1]))
    if target_sec >= points[-1][3]:
        return (float(points[-1][0]), float(points[-1][1]))
    for i in range(len(points) - 1):
        p0, p1 = points[i], points[i + 1]
        if p0[3] <= target_sec <= p1[3]:
            span = max(1e-4, float(p1[3] - p0[3]))
            u = (target_sec - p0[3]) / span
            return (p0[0] + (p1[0] - p0[0]) * u, p0[1] + (p1[1] - p0[1]) * u)
    return (float(points[-1][0]), float(points[-1][1]))


def _formation_distance(pts_a: List[Tuple[float, float]], pts_b: List[Tuple[float, float]]) -> float:
    """
    Permutation-invariant distance between two 5-player formations using exact optimal assignment
    (5! = 120 permutations -> sub-millisecond in Python).
    """
    n = min(len(pts_a), len(pts_b))
    if n == 0:
        return 999.0
    a = pts_a[:n]
    b = pts_b[:n]
    if n <= 5:
        best = 1e9
        for perm in itertools.permutations(range(n)):
            tot = 0.0
            for i in range(n):
                dx = a[i][0] - b[perm[i]][0]
                dy = a[i][1] - b[perm[i]][1]
                tot += math.hypot(dx, dy)
            avg = tot / n
            if avg < best:
                best = avg
        return best
    # Fallback greedy for >5
    used = set()
    tot = 0.0
    for p in a:
        best_j = min((j for j in range(n) if j not in used), key=lambda j: math.hypot(p[0] - b[j][0], p[1] - b[j][1]))
        used.add(best_j)
        tot += math.hypot(p[0] - b[best_j][0], p[1] - b[best_j][1])
    return tot / n


def _describe_lane_split(norm_pts: List[Tuple[float, float]]) -> str:
    """
    Summarize a 5-player normalized [0..1, 0..1] radar spread into an intuitive tactical shape tag
    (e.g. '2-1-2 均衡默认', '4人抱团提速', '3-1-1 侧翼重压').
    """
    if not norm_pts:
        return "开局默认"
    # Cluster players into spatial lanes by radar proximity (threshold ~0.18 of map width)
    groups: List[List[Tuple[float, float]]] = []
    for pt in norm_pts:
        placed = False
        for g in groups:
            cx = sum(p[0] for p in g) / len(g)
            cy = sum(p[1] for p in g) / len(g)
            if math.hypot(pt[0] - cx, pt[1] - cy) <= 0.18:
                g.append(pt)
                placed = True
                break
        if not placed:
            groups.append([pt])
    counts = sorted((len(g) for g in groups), reverse=True)
    shape = "-".join(str(c) for c in counts)
    if counts[0] >= 4:
        return f"{shape} 抱团进攻/重防"
    if len(counts) >= 3 and counts[0] == 2 and counts[1] == 2:
        return f"{shape} 双线控图默认"
    if len(counts) >= 3 and counts[0] == 3:
        return f"{shape} 单侧重压默认"
    if len(counts) >= 4:
        return f"{shape} 分散控图默认"
    return f"{shape} 开局阵型"


def cluster_opening_defaults(
    demo: Dict[str, Any],
    static_dir: Path,
    team: str = "T",
    econ_filter: str = "all",
    window_sec: float = 16.0,
) -> Dict[str, Any]:
    """
    Pure-math cross-round opening default clustering (zero AI).
    Groups rounds where a team runs the same 5-player spatial default within the opening `window_sec`.
    """
    map_name = demo.get("map_name", "de_mirage")
    map_meta = json.loads((static_dir / "maps" / "map-data.json").read_text(encoding="utf-8"))
    cfg = map_meta.get(map_name)
    if not cfg:
        cfg = {"pos_x": -3000.0, "pos_y": 3000.0, "scale": 6.0}

    def norm_xy(wx: float, wy: float) -> Tuple[float, float]:
        rx = ((wx - cfg["pos_x"]) / cfg["scale"]) / 1024.0
        ry = ((cfg["pos_y"] - wy) / cfg["scale"]) / 1024.0
        return (rx, ry)

    round_sigs: List[Dict[str, Any]] = []
    for rd in demo.get("rounds", []):
        ec = (rd.get("economy") or {}).get(team, {})
        cat = ec.get("category", "full")
        if econ_filter != "all":
            if econ_filter == "pistol" and not rd.get("is_pistol"):
                continue
            elif econ_filter != "pistol" and cat != econ_filter:
                continue

        op = rd.get("opening_paths")
        team_sids = [p.get("steamid", "") for p in (rd.get("players") or []) if p.get("team") == team]
        paths: List[List[List[float]]] = []
        if isinstance(op, dict):
            for sid in team_sids:
                pts_raw = op.get(sid)
                if isinstance(pts_raw, list) and len(pts_raw) >= 2:
                    paths.append(pts_raw)
        elif isinstance(op, list):
            for p in op:
                if isinstance(p, dict) and p.get("team") == team and (p.get("points") or []):
                    paths.append(p["points"])
        if len(paths) < 3:
            continue

        pts_t1: List[Tuple[float, float]] = []
        pts_t2: List[Tuple[float, float]] = []
        t1 = min(9.5, window_sec * 0.6)
        t2 = min(window_sec, max(12.0, window_sec))
        for raw in paths[:5]:
            s1 = _sample_pos_at_sec(raw, t1)
            s2 = _sample_pos_at_sec(raw, t2)
            if s1:
                pts_t1.append(norm_xy(*s1))
            if s2:
                pts_t2.append(norm_xy(*s2))
        if len(pts_t2) < 3:
            continue

        utils_in_win = [
            lu for lu in (rd.get("lineups") or [])
            if lu.get("team") == team and lu.get("sec", 0) <= window_sec + 4.0
        ]
        round_sigs.append({
            "round": rd["round"],
            "is_pistol": bool(rd.get("is_pistol")),
            "winner": rd.get("winner", ""),
            "won": rd.get("winner") == team,
            "econ_label": ec.get("label", "常规"),
            "equip": ec.get("equip", 0),
            "pts_t1": pts_t1,
            "pts_t2": pts_t2,
            "util_count": len(utils_in_win),
            "shape": _describe_lane_split(pts_t2),
        })

    # Greedy radius clustering around medoid signatures
    clusters: List[Dict[str, Any]] = []
    thresh = 0.135  # ~13.5% of map span average per-player formation tolerance
    for sig in round_sigs:
        best_cl = None
        best_d = thresh
        for cl in clusters:
            rep = cl["rep"]
            d1 = _formation_distance(sig["pts_t1"], rep["pts_t1"])
            d2 = _formation_distance(sig["pts_t2"], rep["pts_t2"])
            dist = d1 * 0.35 + d2 * 0.65
            if dist < best_d:
                best_d = dist
                best_cl = cl
        if best_cl is not None:
            best_cl["members"].append(sig)
        else:
            clusters.append({"rep": sig, "members": [sig]})

    # Rank clusters by frequency first, then pistol/utility richness
    clusters.sort(key=lambda c: (len(c["members"]), sum(m["util_count"] for m in c["members"])), reverse=True)

    out_clusters: List[Dict[str, Any]] = []
    for idx, cl in enumerate(clusters, start=1):
        mems = cl["members"]
        # Pick member with most utilities thrown in opening window as best teaching representative
        best_rep = max(mems, key=lambda m: (m["util_count"], m["won"], -m["round"]))
        wins = sum(1 for m in mems if m["won"])
        rounds_list = [m["round"] for m in mems]
        has_pistol = any(m["is_pistol"] for m in mems)
        out_clusters.append({
            "id": f"cl_{team}_{idx}",
            "rank": idx,
            "team": team,
            "shape": best_rep["shape"],
            "count": len(mems),
            "rounds": rounds_list,
            "rep_round": best_rep["round"],
            "has_pistol": has_pistol,
            "win_rate": round(wins / max(1, len(mems)) * 100),
            "avg_utils": round(sum(m["util_count"] for m in mems) / max(1, len(mems)), 1),
            "econ_summary": best_rep["econ_label"],
        })

    return {
        "map_name": map_name,
        "team": team,
        "window_sec": window_sec,
        "total_rounds": len(round_sigs),
        "clusters": out_clusters,
    }


def build_round_team_blueprint(
    demo: Dict[str, Any],
    round_num: int,
    team: str = "T",
    start_sec: float = 0.0,
    end_sec: float = 24.0,
) -> Dict[str, Any]:
    """Build a 5-player opening tactic breakdown for a given round & side."""
    rd = next((r for r in demo.get("rounds", []) if r["round"] == round_num), None)
    if not rd:
        return {"ok": False, "error": f"未找到第 R{round_num} 回合"}

    team_players = [p for p in (rd.get("players") or []) if p.get("team") == team]
    lineups = [
        lu for lu in (rd.get("lineups") or [])
        if lu.get("team") == team and start_sec <= lu.get("sec", 0.0) <= end_sec
    ]
    kills = [
        k for k in (rd.get("kills") or [])
        if start_sec <= k.get("sec", 0.0) <= end_sec
        and (k.get("attacker_team") == team or k.get("victim_team") == team)
    ]

    roles: List[Dict[str, Any]] = []
    for idx, p in enumerate(team_players[:5], start=1):
        sid = p.get("steamid", "")
        pname = p.get("name", f"Player{idx}")
        p_utils = [lu for lu in lineups if lu.get("steamid") == sid or lu.get("thrower") == pname]
        p_utils.sort(key=lambda u: u.get("sec", 0.0))
        p_kills = [k for k in kills if k.get("attacker_steamid") == sid]
        roles.append({
            "role_index": idx,
            "role_tag": f"{idx}号位",
            "steamid": sid,
            "name": pname,
            "team": team,
            "util_count": len(p_utils),
            "kill_count": len(p_kills),
            "utilities": p_utils,
            "summary": (
                " / ".join(f"{u['sec']:.1f}s {u['kind_cn']}({u['style']})" for u in p_utils[:3])
                if p_utils else "无道具 · 架枪/干摸控图"
            ),
        })

    # Sort utility-heavy players first so 1~5 numbering follows tactical utility leadership
    roles.sort(key=lambda r: (-r["util_count"], -r["kill_count"], r["name"]))
    for i, r in enumerate(roles, start=1):
        r["role_index"] = i
        r["role_tag"] = f"{i}号位"

    ec = (rd.get("economy") or {}).get(team, {})
    return {
        "ok": True,
        "map_name": demo.get("map_name", "de_mirage"),
        "round_num": round_num,
        "is_pistol": bool(rd.get("is_pistol")),
        "team": team,
        "econ_label": ec.get("label", "常规"),
        "winner": rd.get("winner", ""),
        "freeze_end_tick": rd.get("freeze_end_tick", rd.get("start_tick", 0)),
        "duration_sec": rd.get("duration_sec", 60.0),
        "start_sec": start_sec,
        "end_sec": end_sec,
        "roles": roles,
        "total_utilities": len(lineups),
    }


def compose_six_grid_master_video(
    ffmpeg: str,
    enc_args: List[str],
    pov_files: List[Tuple[str, Path]],
    radar_file: Optional[Path],
    out_mp4: Path,
    header_title: str,
    role_lines: List[str],
    fps: int = 30,
) -> bool:
    """
    Compose up to 5 synchronized 1P POV MP4s + 1 synchronized 2D tactical radar MP4 into
    a crisp 1920x1080 3x2 multi-POV tactical blueprint video:
      - Top bar (64px): broadcast title header
      - Middle (728px): 2 rows x 3 cols of pure 16:9 (640x360) feeds (5x 1P + 1x 2D Radar)
      - Bottom (288px): clean 5-player role & utility timeline summary card
    """
    from PIL import Image, ImageDraw, ImageFont

    W, H = 1920, 1080
    CW, CH = 640, 360
    bg_png = out_mp4.with_suffix(".bg.png")

    canvas = Image.new("RGB", (W, H), (11, 18, 32))
    draw = ImageDraw.Draw(canvas)
    # Top header bar
    draw.rectangle([0, 0, W, 62], fill=(15, 23, 42))
    draw.rectangle([0, 62, W, 64], fill=(37, 99, 235))

    # Bottom 5-player分工卡 panel
    draw.rectangle([0, 794, W, H], fill=(15, 23, 42))
    draw.line([(0, 794), (W, 794)], fill=(51, 65, 85), width=2)

    try:
        f_title = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 28)
        f_sub = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 19)
        f_body = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 16)
    except Exception:
        f_title = f_sub = f_body = ImageFont.load_default()

    draw.text((28, 14), header_title, fill=(248, 250, 252), font=f_title)
    draw.text((W - 410, 20), "5 人同步第一视角 + 2D 全局战术复刻", fill=(148, 163, 184), font=f_sub)

    # Render 5 crisp role cards side-by-side in the bottom 286px band
    card_w = (W - 48 - 4 * 12) // 5
    for i in range(5):
        cx0 = 24 + i * (card_w + 12)
        cy0 = 812
        draw.rounded_rectangle([cx0, cy0, cx0 + card_w, H - 18], radius=12, fill=(22, 33, 56), outline=(51, 65, 85), width=1)
        if i < len(role_lines):
            parts = role_lines[i].split("\n")
            draw.text((cx0 + 14, cy0 + 12), parts[0][:22], fill=(250, 204, 21), font=f_sub)
            y_cur = cy0 + 48
            for line in parts[1:6]:
                draw.text((cx0 + 14, y_cur), line[:28], fill=(226, 232, 240), font=f_body)
                y_cur += 32

    canvas.save(bg_png)

    # Build FFmpeg filter_complex overlaying 5 POVs + 1 radar onto the 1920x1080 template
    inputs = ["-loop", "1", "-i", str(bg_png)]
    slots = [
        (0, 64),
        (640, 64),
        (1280, 64),
        (0, 430),
        (640, 430),
        (1280, 430),
    ]
    media_list: List[Optional[Path]] = []
    for i in range(5):
        media_list.append(pov_files[i][1] if i < len(pov_files) else None)
    media_list.append(radar_file if (radar_file and radar_file.exists()) else None)

    valid_streams: List[Tuple[int, int, int]] = []  # (ffmpeg_input_idx, x, y)
    for slot_idx, mp in enumerate(media_list):
        if mp and mp.exists():
            in_idx = len(valid_streams) + 1
            inputs.extend(["-i", str(mp)])
            sx, sy = slots[slot_idx]
            valid_streams.append((in_idx, sx, sy))

    if not valid_streams:
        return False

    fc_parts = []
    for in_idx, _, _ in valid_streams:
        fc_parts.append(
            f"[{in_idx}:v]scale={CW}:{CH}:force_original_aspect_ratio=decrease,"
            f"pad={CW}:{CH}:(ow-iw)/2:(oh-ih)/2:color=0x0b1220,fps={fps},setpts=PTS-STARTPTS[v{in_idx}]"
        )

    cur_base = "[0:v]"
    for k, (in_idx, sx, sy) in enumerate(valid_streams):
        out_lbl = "[vout]" if k == len(valid_streams) - 1 else f"[tmp{k}]"
        # Use shortest=1 on the first real video overlay so duration matches the recorded clips
        short_opt = ":shortest=1" if k == 0 else ":eof_action=repeat"
        fc_parts.append(f"{cur_base}[v{in_idx}]overlay=x={sx}:y={sy}{short_opt}{out_lbl}")
        cur_base = out_lbl

    cmd = [
        ffmpeg, "-y",
        *inputs,
        "-filter_complex", ";".join(fc_parts),
        "-map", "[vout]",
        "-r", str(fps),
        *enc_args,
        "-movflags", "+faststart",
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    try:
        bg_png.unlink(missing_ok=True)
    except Exception:
        pass
    return proc.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 10000
