import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


NADE_WEAPON_CMD = {
    "smoke": ("weapon_smokegrenade", "slot8", "SMOKE"),
    "flash": ("weapon_flashbang", "slot7", "FLASH"),
    "he": ("weapon_hegrenade", "slot6", "HE"),
    "molotov": ("weapon_molotov", "slot10", "MOLOTOV"),
}


def find_ffmpeg_binary() -> Optional[str]:
    in_path = shutil.which("ffmpeg")
    if in_path:
        return in_path
    known = [
        r"D:\AI-Voice\GPT-SoVITS\GPT-SoVITS-v2pro-20250604\runtime\ffmpeg.exe",
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"D:\ffmpeg\bin\ffmpeg.exe",
    ]
    for p in known:
        if Path(p).exists():
            return p
    return None


def generate_practice_cfg(
    map_name: str,
    round_num: int,
    lineups: List[Dict[str, Any]],
    team_filter: str = "ALL",
) -> Dict[str, Any]:
    """
    Generate an interactive CS2 in-game utility trainer CFG.
    In CS2 local practice server (`map de_mirage`), run `exec cs2_tactic_trainer`:
      - Automatically enables cheats, infinite ammo, grenade trajectory & PIP landing preview.
      - Press `]` for next lineup, `[` for previous lineup, or type `u1`, `u2`, ... in console.
      - Press `n` to rethrow last grenade.
      - Teleports player to exact stand coordinates (`setpos`), locks exact crosshair angle (`setang`),
        equips the exact grenade, and prints throw instructions (Stand / Jumpthrow / Runthrow).
    """
    filtered = [
        lu for lu in lineups
        if team_filter == "ALL" or lu.get("team") == team_filter
    ]

    lines = [
        "// ==========================================================================",
        f"// CS2 游戏内交互式道具教学脚本 | 地图: {map_name} | 回合: R{round_num} | 阵营: {team_filter}",
        "// 使用方法：",
        f"//   1. 在 CS2 控制台进入跑图服: map {map_name}",
        "//   2. 加载本教学脚本: exec cs2_tactic_trainer",
        "//   3. 游戏内按 ] 切换下一颗道具，按 [ 切换上一颗，按 n 重放上次道具",
        "//   4. 也可以在控制台直接输入 u1 / u2 / u3 ... 跳到指定道具",
        "// ==========================================================================",
        "",
        "sv_cheats 1",
        "bot_kick",
        "mp_limitteams 0",
        "mp_autoteambalance 0",
        "mp_roundtime 60",
        "mp_roundtime_defuse 60",
        "mp_freezetime 0",
        "mp_maxmoney 60000",
        "mp_startmoney 60000",
        "mp_buytime 9999",
        "mp_buy_anywhere 1",
        "sv_infinite_ammo 1",
        "ammo_grenade_limit_total 5",
        "sv_grenade_trajectory_prac_pipreview 1",
        "sv_grenade_trajectory_prac_trailtime 6",
        "mp_warmup_end",
        "mp_restartgame 1",
        "",
        'bind "n" "sv_rethrow_last_grenade"',
        'echo "=========================================="',
        f'echo "[Tactical Trainer] 已加载 {map_name} R{round_num} 共 {len(filtered)} 颗道具教学！"',
        'echo "按 ] 下一颗 | 按 [ 上一颗 | 按 n 重放道具 | 输入 u1..uN 跳转"',
        'echo "=========================================="',
        "",
    ]

    if not filtered:
        lines.append('echo "[Tactical Trainer] 当前筛选条件下没有道具记录。"')
        return {
            "filename": "cs2_tactic_trainer.cfg",
            "count": 0,
            "content": "\n".join(lines),
        }

    total = len(filtered)
    for idx, lu in enumerate(filtered, start=1):
        weapon_give, slot_cmd, kind_en = NADE_WEAPON_CMD.get(
            lu.get("kind", "smoke"), ("weapon_smokegrenade", "slot8", "SMOKE")
        )
        # Note: CS2 setpos uses feet Z, while demo player Z is feet Z; setang is pitch yaw 0
        x = lu["x"]
        y = lu["y"]
        z = lu["z"]
        pitch = lu["pitch"]
        yaw = lu["yaw"]
        thrower = str(lu.get("thrower", "")).replace('"', "").replace(";", "")
        style = lu.get("style", "站投")
        sec = lu.get("sec", 0.0)
        team = lu.get("team", "")
        next_idx = idx + 1 if idx < total else 1
        prev_idx = idx - 1 if idx > 1 else total

        # Alias u1..uN
        cmd_body = (
            f"setpos {x:.2f} {y:.2f} {z:.2f}; "
            f"setang {pitch:.2f} {yaw:.2f} 0.00; "
            f"give {weapon_give}; {slot_cmd}; "
            f'say_team "[教学 {idx}/{total}] {kind_en} ({style}) | {team} {thrower} @{sec}s"; '
            f'echo ">>> [教学 {idx}/{total}] {kind_en} | 动作: {style} | 选手: {thrower} ({team}) | 时间: {sec}s <<<"; '
            f'alias tactic_next "u{next_idx}"; '
            f'alias tactic_prev "u{prev_idx}"'
        )
        lines.append(f'alias "u{idx}" "{cmd_body}"')

    lines.extend([
        "",
        'alias "tactic_next" "u1"',
        f'alias "tactic_prev" "u{total}"',
        'bind "]" "tactic_next"',
        'bind "[" "tactic_prev"',
        "",
        "// 自动跳转到第 1 颗道具",
        "u1",
    ])

    return {
        "filename": "cs2_tactic_trainer.cfg",
        "count": total,
        "content": "\n".join(lines),
    }


def find_cjk_fontfile() -> str:
    for p in (
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\arial.ttf",
    ):
        if Path(p).exists():
            # Escape drive colon for FFmpeg drawtext filter syntax
            return p.replace("\\", "/").replace(":", r"\:")
    return ""


def pick_video_encoder(ffmpeg: str) -> List[str]:
    """Probe and select the best high-bitrate crisp H.264 encoder available on this machine."""
    candidates = [
        ["-c:v", "libx264", "-crf", "16", "-preset", "fast", "-pix_fmt", "yuv420p"],
        ["-c:v", "h264_mf", "-b:v", "18000k", "-maxrate", "24000k", "-bufsize", "36000k", "-pix_fmt", "nv12"],
        ["-c:v", "h264_nvenc", "-preset", "fast", "-b:v", "18000k", "-pix_fmt", "yuv420p"],
        ["-c:v", "mpeg4", "-q:v", "2"],
    ]
    for cand in candidates:
        try:
            r = subprocess.run(
                [ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=black:s=160x120:d=0.1", *cand, "-f", "mp4", os.devnull],
                capture_output=True,
                timeout=8,
            )
            if r.returncode == 0:
                return cand
        except Exception:
            continue
    return ["-c:v", "mpeg4", "-q:v", "4"]


class FFmpegBatchRecorder:
    """
    One-click automated tactical video recorder supporting two seamless modes:
      1. 'radar2d' (zero game required, instant MP4): renders crisp 2D tactical replay clips
         with player FOV cones, real aim pointers, grenade flight/bursts, and CJK title banners
         directly from the parsed demo cache via Pillow + local FFmpeg.
      2. 'cs2' (auto-launches CS2 if needed, auto-loads demo via playdemo, captures 3D POV):
         drives CS2 via `-netconport` and captures each clip with FFmpeg, then concatenates.
    """

    def __init__(self, bridge, exports_dir: Path, static_dir: Optional[Path] = None, cache_dir: Optional[Path] = None, cfg_manager=None):
        self.bridge = bridge
        self.exports_dir = exports_dir
        self.static_dir = static_dir or (exports_dir.parent / "static")
        self.cache_dir = cache_dir or (exports_dir.parent / "cache")
        self.cfg_manager = cfg_manager
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._stop_flag = False
        self._thread: Optional[threading.Thread] = None
        self._status: Dict[str, Any] = {
            "running": False,
            "ffmpeg_path": find_ffmpeg_binary() or "",
            "total": 0,
            "current": 0,
            "current_label": "",
            "clips": [],
            "merged_video": "",
            "output_dir": "",
            "error": "",
            "done": False,
        }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            st = dict(self._status)
            st["ffmpeg_path"] = find_ffmpeg_binary() or st.get("ffmpeg_path", "")
            return st

    def stop(self):
        with self._lock:
            self._stop_flag = True

    def start_batch(
        self,
        map_name: str,
        round_num: int,
        clips_spec: List[Dict[str, Any]],
        record_mode: str = "radar2d",
        demo_id: str = "",
        demo_filepath: str = "",
        window_title: str = "Counter-Strike 2",
        fps: int = 60,
        timescale: float = 1.0,
    ) -> Dict[str, Any]:
        ffmpeg = find_ffmpeg_binary()
        if not ffmpeg:
            return {"ok": False, "error": "未找到 ffmpeg.exe，请安装 FFmpeg 或检查路径"}

        with self._lock:
            if self._status["running"]:
                return {"ok": False, "error": "当前已有批量录制任务正在运行"}
            if not clips_spec:
                return {"ok": False, "error": "没有可录制的片段"}

            ts_tag = time.strftime("%Y%m%d_%H%M%S")
            mode_tag = "2D" if record_mode == "radar2d" else "CS2"
            out_dir = self.exports_dir / f"{map_name}_R{round_num}_{mode_tag}_{ts_tag}"
            out_dir.mkdir(parents=True, exist_ok=True)

            self._stop_flag = False
            self._status = {
                "running": True,
                "ffmpeg_path": ffmpeg,
                "total": len(clips_spec),
                "current": 0,
                "current_label": "准备启动录制..." if record_mode == "cs2" else "准备渲染 2D 战术视频...",
                "clips": [],
                "merged_video": "",
                "output_dir": str(out_dir),
                "error": "",
                "done": False,
            }

        target = self._run_radar2d_worker if record_mode == "radar2d" else self._run_cs2_worker
        t = threading.Thread(
            target=target,
            args=(ffmpeg, out_dir, map_name, round_num, clips_spec, demo_id, demo_filepath, window_title, fps, timescale),
            daemon=True,
        )
        self._thread = t
        t.start()
        return {"ok": True, "status": self.get_status()}

    def _concat_clips(self, ffmpeg: str, out_dir: Path, map_name: str, round_num: int, recorded_files: List[Path]) -> str:
        if not recorded_files:
            return ""
        concat_txt = out_dir / "concat.txt"
        concat_lines = [f"file '{str(p.resolve()).replace(chr(92), '/')}'" for p in recorded_files]
        concat_txt.write_text("\n".join(concat_lines), encoding="utf-8")
        merged_file = out_dir / f"{map_name}_R{round_num}_战术合集.mp4"
        merge_cmd = [
            ffmpeg, "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_txt),
            "-c", "copy",
            "-movflags", "+faststart",
            str(merged_file),
        ]
        mproc = subprocess.run(merge_cmd, capture_output=True, text=True, timeout=60)
        if mproc.returncode == 0 and merged_file.exists():
            return str(merged_file)
        return str(recorded_files[0])

    def _run_radar2d_worker(
        self,
        ffmpeg: str,
        out_dir: Path,
        map_name: str,
        round_num: int,
        clips_spec: List[Dict[str, Any]],
        demo_id: str,
        demo_filepath: str,
        window_title: str,
        fps: int,
        timescale: float,
    ):
        import json
        import math
        from PIL import Image, ImageDraw, ImageFont

        recorded_files: List[Path] = []
        try:
            cache_file = self.cache_dir / f"{demo_id}.json"
            if not cache_file.exists():
                raise RuntimeError("未找到该 Demo 的本地缓存，请重新载入 Demo 后再录制")
            demo = json.loads(cache_file.read_text(encoding="utf-8"))
            rounds_by_num = {r["round"]: r for r in demo.get("rounds", [])}
            r_obj = rounds_by_num.get(round_num)
            if not r_obj:
                raise RuntimeError(f"未找到第 R{round_num} 回合数据")

            map_meta_all = json.loads((self.static_dir / "maps" / "map-data.json").read_text(encoding="utf-8"))
            map_cfg = map_meta_all.get(map_name)
            if not map_cfg:
                xs = [p[1] for fr in r_obj["frames"] for p in fr[1] if p[6] == 1]
                ys = [p[2] for fr in r_obj["frames"] for p in fr[1] if p[6] == 1]
                span = max(max(xs) - min(xs), max(ys) - min(ys)) * 1.18
                map_cfg = {"pos_x": (min(xs) + max(xs)) / 2 - span / 2, "pos_y": (min(ys) + max(ys)) / 2 + span / 2, "scale": span / 1024}

            W, H = 1440, 1080
            RSIZE = 940
            RX0 = (W - RSIZE) // 2
            RY0 = 86
            fps = min(30, fps)
            radar_png = self.static_dir / "maps" / f"{map_name}.png"
            radar_img = Image.open(radar_png).convert("RGBA").resize((RSIZE, RSIZE), Image.Resampling.LANCZOS) if radar_png.exists() else None

            try:
                font_lg = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 20)
                font_sm = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 12)
            except Exception:
                font_lg = font_sm = ImageFont.load_default()

            def w2s(wx, wy):
                rx = (wx - map_cfg["pos_x"]) / map_cfg["scale"]
                ry = (map_cfg["pos_y"] - wy) / map_cfg["scale"]
                return RX0 + (rx / 1024.0) * RSIZE, RY0 + (ry / 1024.0) * RSIZE

            def lerp_ang(a, b, t):
                diff = (((b - a) % 360.0) + 540.0) % 360.0 - 180.0
                return a + diff * t

            enc_args = pick_video_encoder(ffmpeg)
            frames = r_obj["frames"]
            p_meta = {p["slot"]: p for p in r_obj["players"]}
            sid_by_name = {p["name"]: p["steamid"] for p in r_obj["players"]}

            for idx, clip in enumerate(clips_spec, start=1):
                with self._lock:
                    if self._stop_flag:
                        break
                    self._status["current"] = idx
                    self._status["current_label"] = f"正在渲染 2D 片段: {clip.get('label', f'#{idx}')}"

                clip_round_num = int(clip.get("round_num", round_num))
                cur_r = rounds_by_num.get(clip_round_num, r_obj)
                frames = cur_r["frames"]
                p_meta = {p["slot"]: p for p in cur_r["players"]}
                sid_by_name = {p["name"]: p["steamid"] for p in cur_r["players"]}

                start_tick = int(clip["start_tick"])
                dur_game_sec = float(clip.get("duration_sec", 5.0))
                out_dur_sec = max(2.0, dur_game_sec / max(0.25, timescale))
                total_f = max(24, int(out_dur_sec * fps))
                focus_sid = sid_by_name.get(clip.get("player_name", ""), "")
                banner = clip.get("banner", f"#{idx} {clip.get('label', '')}")
                safe_slug = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in clip.get("slug", f"clip_{idx}"))
                out_file = out_dir / f"{idx:02d}_{safe_slug}.mp4"

                proc = subprocess.Popen(
                    [
                        ffmpeg, "-y",
                        "-f", "rawvideo", "-vcodec", "rawvideo",
                        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(fps),
                        "-i", "-",
                        *enc_args,
                        "-movflags", "+faststart",
                        str(out_file),
                    ],
                    stdin=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )

                for fi in range(total_f):
                    cur_tick = start_tick + (fi / fps) * 64.0 * timescale
                    cur_sec = max(0.0, (cur_tick - cur_r["freeze_end_tick"]) / 64.0)
                    lo, hi = 0, len(frames) - 1
                    while lo < hi:
                        mid = (lo + hi + 1) >> 1
                        if frames[mid][0] <= cur_tick:
                            lo = mid
                        else:
                            hi = mid - 1
                    f0 = frames[lo]
                    f1 = frames[min(lo + 1, len(frames) - 1)]
                    span = max(1.0, f1[0] - f0[0])
                    alpha = 0.0 if f1[0] == f0[0] else max(0.0, min(1.0, (cur_tick - f0[0]) / span))
                    f1_map = {row[0]: row for row in f1[1]}

                    canvas = Image.new("RGBA", (W, H), (11, 18, 32, 255))
                    if radar_img:
                        canvas.paste(radar_img, (RX0, RY0), radar_img)
                    draw = ImageDraw.Draw(canvas, "RGBA")

                    # Top banner
                    draw.rectangle([0, 0, W, 54], fill=(15, 23, 42, 235))
                    draw.text((18, 14), f"{banner}   |   {cur_sec:04.1f}s", fill=(248, 250, 252, 255), font=font_lg)

                    # Trails
                    t_start = cur_tick - 64 * 4.0
                    trails = {}
                    for ti in range(max(0, lo - 70), lo + 1):
                        if frames[ti][0] < t_start:
                            continue
                        for pr in frames[ti][1]:
                            if pr[6] == 1:
                                trails.setdefault(pr[0], []).append(w2s(pr[1], pr[2]))
                    for slot, pts in trails.items():
                        if len(pts) < 2:
                            continue
                        m = p_meta.get(slot)
                        if not m:
                            continue
                        is_f = focus_sid and m["steamid"] == focus_sid
                        col = (251, 191, 36, 220) if is_f else ((59, 130, 246, 110) if m["team"] == "CT" else (245, 158, 11, 110))
                        draw.line(pts, fill=col, width=3 if is_f else 2)

                    # In-flight lineups
                    for lu in cur_r.get("lineups", []):
                        det_t = lu.get("det_tick", lu["tick"] + 115)
                        if lu["tick"] <= cur_tick < det_t and "det_x" in lu:
                            p0 = w2s(lu["x"], lu["y"])
                            p1 = w2s(lu["det_x"], lu["det_y"])
                            draw.line([p0, p1], fill=(253, 224, 71, 180), width=2)
                            prog = (cur_tick - lu["tick"]) / max(1, det_t - lu["tick"])
                            cx = p0[0] + (p1[0] - p0[0]) * prog
                            cy = p0[1] + (p1[1] - p0[1]) * prog
                            draw.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], fill=(254, 240, 138, 255))

                    # Active grenades
                    for g in cur_r.get("grenades", []):
                        end_t = max(g["end_tick"], g["tick"] + 165) if g["kind"] in ("flash", "he") else g["end_tick"]
                        if g["tick"] <= cur_tick <= end_t:
                            gx, gy = w2s(g["x"], g["y"])
                            if g["kind"] == "smoke":
                                draw.ellipse([gx - 22, gy - 22, gx + 22, gy + 22], fill=(226, 232, 240, 145), outline=(255, 255, 255, 220), width=2)
                            elif g["kind"] == "molotov":
                                draw.ellipse([gx - 20, gy - 20, gx + 20, gy + 20], fill=(239, 68, 68, 130), outline=(251, 146, 60, 240), width=2)
                            elif g["kind"] == "he":
                                draw.ellipse([gx - 18, gy - 18, gx + 18, gy + 18], fill=(244, 63, 94, 120), outline=(244, 63, 94, 240), width=2)
                            elif g["kind"] == "flash":
                                draw.ellipse([gx - 16, gy - 16, gx + 16, gy + 16], fill=(254, 249, 195, 190), outline=(250, 204, 21, 240), width=2)

                    # Kill lines
                    for k in cur_r.get("kills", []):
                        if k["tick"] <= cur_tick <= k["tick"] + 160:
                            draw.line([w2s(k["ax"], k["ay"]), w2s(k["vx"], k["vy"])], fill=(244, 63, 94, 230), width=3)

                    # Players with real yaw pointer
                    for r0 in f0[1]:
                        slot = r0[0]
                        m = p_meta.get(slot)
                        if not m:
                            continue
                        r1row = f1_map.get(slot, r0)
                        alive = r0[6] == 1
                        wx = r0[1] + (r1row[1] - r0[1]) * alpha if alive else r0[1]
                        wy = r0[2] + (r1row[2] - r0[2]) * alpha if alive else r0[2]
                        yaw = lerp_ang(r0[4], r1row[4], alpha) if alive else r0[4]
                        sx, sy = w2s(wx, wy)
                        is_f = focus_sid and m["steamid"] == focus_sid
                        col = (59, 130, 246, 255) if m["team"] == "CT" else (245, 158, 11, 255)
                        if not alive:
                            draw.line([sx - 4, sy - 4, sx + 4, sy + 4], fill=(col[0], col[1], col[2], 140), width=2)
                            draw.line([sx + 4, sy - 4, sx - 4, sy + 4], fill=(col[0], col[1], col[2], 140), width=2)
                            continue

                        rad = math.radians(-yaw)
                        flen = 64 if is_f else 36
                        poly = [(sx, sy), (sx + math.cos(rad - 0.32) * flen, sy + math.sin(rad - 0.32) * flen), (sx + math.cos(rad + 0.32) * flen, sy + math.sin(rad + 0.32) * flen)]
                        draw.polygon(poly, fill=(251, 191, 36, 90) if is_f else ((59, 130, 246, 55) if m["team"] == "CT" else (245, 158, 11, 55)))
                        rp = 8 if is_f else 6
                        draw.ellipse([sx - rp, sy - rp, sx + rp, sy + rp], fill=col, outline=(255, 255, 255, 255), width=2)
                        tri = [
                            (sx + math.cos(rad) * (rp + 7), sy + math.sin(rad) * (rp + 7)),
                            (sx + math.cos(rad - 0.45) * (rp + 1), sy + math.sin(rad - 0.45) * (rp + 1)),
                            (sx + math.cos(rad + 0.45) * (rp + 1), sy + math.sin(rad + 0.45) * (rp + 1)),
                        ]
                        draw.polygon(tri, fill=(253, 224, 71, 255) if is_f else (255, 255, 255, 255))
                        draw.text((sx - 24, sy - rp - 16), m["name"][:9], fill=(253, 224, 71, 255) if is_f else (248, 250, 252, 230), font=font_sm)

                    proc.stdin.write(canvas.convert("RGB").tobytes())

                proc.stdin.close()
                proc.wait()
                if out_file.exists() and out_file.stat().st_size > 1000:
                    recorded_files.append(out_file)
                    with self._lock:
                        self._status["clips"].append(str(out_file))

            merged_path = self._concat_clips(ffmpeg, out_dir, map_name, round_num, recorded_files)
            with self._lock:
                self._status["running"] = False
                self._status["done"] = True
                self._status["merged_video"] = merged_path
                self._status["current_label"] = "2D 战术视频已生成！" if recorded_files else "已停止"
        except Exception as e:
            with self._lock:
                self._status["running"] = False
                self._status["error"] = str(e)
                self._status["current_label"] = "录制中断"

    def _run_cs2_worker(
        self,
        ffmpeg: str,
        out_dir: Path,
        map_name: str,
        round_num: int,
        clips_spec: List[Dict[str, Any]],
        demo_id: str,
        demo_filepath: str,
        window_title: str,
        fps: int,
        timescale: float,
    ):
        recorded_files: List[Path] = []
        try:
            # 0. Auto-backup player's native CS2 CFG + sync recording CFG + install GSI CFG!
            if self.cfg_manager is not None:
                with self._lock:
                    self._status["current_label"] = "正在自动备份你的游戏原生 CFG 并同步录制配置..."
                self.cfg_manager.backup_player_cfg(force=False)
                self.cfg_manager.save_recording_cfg(self.cfg_manager.get_recording_cfg(), sync_to_cs2=True)
                self.cfg_manager.write_recording_state("recording", "CS2 录制中，玩家原生配置已自动备份")
            try:
                self.bridge.install_gsi_cfg()
            except Exception:
                pass

            # 1. Connect netcon, or auto-launch CS2 with -netconport automatically!
            conn_res = self.bridge.connect_netcon()
            auto_launched = False
            if not conn_res.get("netcon_connected"):
                if self.bridge.is_cs2_running():
                    raise RuntimeError(
                        "检测到 CS2 正在运行但未开启 -netconport 2121。请关闭当前 CS2 后再点「开始录制」（程序会自动拉起带同步端口的 CS2），或切换为「2D 战术雷达」免开游戏直接出片。"
                    )
                with self._lock:
                    self._status["current_label"] = "正在自动启动 CS2 客户端（带同步端口）..."
                lres = self.bridge.launch_cs2_with_netcon()
                if not lres.get("ok"):
                    raise RuntimeError(lres.get("error", "无法自动启动 CS2"))
                auto_launched = True
                # Poll netcon up to 75 seconds until CS2 boots
                for sec in range(1, 76):
                    with self._lock:
                        if self._stop_flag:
                            return
                        self._status["current_label"] = f"正在等待 CS2 启动就绪 ({sec}s)..."
                    time.sleep(1.0)
                    if self.bridge.connect_netcon().get("netcon_connected"):
                        break
                else:
                    raise RuntimeError("等待 CS2 启动超时，请确认 Steam 已登录且 CS2 可正常启动")

            # 2. If we auto-launched CS2 (or demo filepath given), auto-load the demo via playdemo
            if demo_filepath and auto_launched:
                with self._lock:
                    self._status["current_label"] = "CS2 已就绪，正在载入录制 CFG 与 Demo..."
                staged = self.bridge.stage_demo_for_playdemo(demo_filepath)
                self.bridge.send_commands(
                    ["exec cs2_scout_record", f'playdemo "{staged}"'],
                    force=True,
                )
                for sec in range(1, 15):
                    with self._lock:
                        if self._stop_flag:
                            return
                        self._status["current_label"] = f"正在等待 CS2 加载地图与 Demo ({sec}/14s)..."
                    time.sleep(1.0)
                self.bridge.send_command("exec cs2_scout_record", force=True)
            else:
                self.bridge.send_command("exec cs2_scout_record", force=True)

            enc_args = pick_video_encoder(ffmpeg)
            font_opt = find_cjk_fontfile()
            font_part = f"fontfile='{font_opt}':" if font_opt else ""

            for idx, clip in enumerate(clips_spec, start=1):
                with self._lock:
                    if self._stop_flag:
                        break
                    self._status["current"] = idx
                    self._status["current_label"] = f"正在切换第一视角并录制: {clip.get('label', f'#{idx}')}"

                start_tick = int(clip["start_tick"])
                duration_sec = float(clip.get("duration_sec", 4.8))
                player_name = str(clip.get("player_name", "")).replace('"', "")
                player_steamid = str(clip.get("player_steamid", ""))
                safe_slug = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in clip.get("slug", f"clip_{idx}"))
                out_file = out_dir / f"{idx:02d}_{safe_slug}.mp4"

                # Step A: Seek smoothly to lead_tick, let CS2 settle, lock POV cleanly WITHOUT pausing mid-playback
                lead_ticks = int(64 * 1.1 * timescale)
                seek_tick = max(0, start_tick - lead_ticks)
                self.bridge.send_commands(
                    [
                        f"demo_gototick {seek_tick}",
                        f"demo_timescale {timescale:.2f}",
                        "demo_resume",
                    ],
                    force=True,
                )
                time.sleep(0.95)
                self.bridge.switch_to_first_person(
                    steamid=player_steamid,
                    player_name=player_name,
                    force=True,
                )
                time.sleep(0.15)

                import unicodedata
                banner_text = unicodedata.normalize("NFKD", clip.get("banner", f"#{idx} {player_name}"))
                banner_text = banner_text.replace(":", " ").replace("'", "").replace("%", "")
                vf = (
                    f"scale=trunc(iw/2)*2:trunc(ih/2)*2,"
                    f"drawbox=x=0:y=0:w=iw:h=58:color=black@0.68:t=fill,"
                    f"drawtext={font_part}text='{banner_text}':fontcolor=white:fontsize=28:x=24:y=15"
                )
                record_dur = max(2.0, duration_sec / max(0.25, timescale))
                input_target = f"title={window_title}" if window_title else "desktop"

                cmd = [
                    ffmpeg, "-y",
                    "-f", "gdigrab",
                    "-draw_mouse", "0",
                    "-framerate", str(fps),
                    "-i", input_target,
                    "-t", f"{record_dur:.2f}",
                    "-vf", vf,
                    *enc_args,
                    "-movflags", "+faststart",
                    str(out_file),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=int(record_dur) + 25)
                if proc.returncode != 0 and input_target != "desktop":
                    cmd[cmd.index(input_target)] = "desktop"
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=int(record_dur) + 25)

                if out_file.exists() and out_file.stat().st_size > 1000:
                    recorded_files.append(out_file)
                    with self._lock:
                        self._status["clips"].append(str(out_file))

            merged_path = self._concat_clips(ffmpeg, out_dir, map_name, round_num, recorded_files)
            with self._lock:
                self._status["running"] = False
                self._status["done"] = True
                self._status["merged_video"] = merged_path
                self._status["current_label"] = "CS2 第一视角批量录制完成！" if recorded_files else "已停止"
        except Exception as e:
            with self._lock:
                self._status["running"] = False
                self._status["error"] = str(e)
                self._status["current_label"] = "录制中断"
