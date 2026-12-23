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
    try:
        import imageio_ffmpeg  # type: ignore
        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).is_file():
            return bundled
    except Exception:
        pass
    known = [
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


def set_cs2_window_topmost(topmost: bool = True) -> bool:
    """Bring CS2 borderless window cleanly over all windows & taskbar during capture, and release afterwards."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass

        user32.SetWindowPos.argtypes = [
            wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT
        ]
        user32.SetWindowPos.restype = wt.BOOL
        user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [wt.HWND]
        user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        user32.IsWindowVisible.argtypes = [wt.HWND]

        # Resolve cs2.exe PIDs
        cs2_pids = set()
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", "IMAGENAME eq cs2.exe", "/FO", "CSV", "/NH"],
                text=True, stderr=subprocess.DEVNULL, timeout=3,
            )
            for line in out.splitlines():
                parts = [p.strip().strip('"') for p in line.split(",")]
                if len(parts) >= 2 and parts[0].lower() == "cs2.exe" and parts[1].isdigit():
                    cs2_pids.add(int(parts[1]))
        except Exception:
            pass

        found_hwnd = []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def _enum_cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            title = buf.value or ""
            if (pid.value in cs2_pids and title) or ("Counter-Strike" in title) or ("反恐精英" in title):
                found_hwnd.append(hwnd)
                return False
            return True

        user32.EnumWindows(_enum_cb, 0)
        if not found_hwnd:
            return False

        hwnd = found_hwnd[0]
        if topmost:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            sw = user32.GetSystemMetrics(0)
            sh = user32.GetSystemMetrics(1)
            # Proper 64-bit HWND_TOPMOST (-1) and SWP_SHOWWINDOW (0x0040)
            ok = bool(user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, sw, sh, 0x0040))
            user32.SetForegroundWindow(hwnd)
            return ok
        else:
            # Proper 64-bit HWND_NOTOPMOST (-2)
            return bool(user32.SetWindowPos(hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010))
    except Exception:
        return False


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
    One-click automated tactical video recorder supporting four modes:
      1. 'radar2d': zero-game 2D tactical replay MP4 via Pillow + FFmpeg.
      2. 'cs2': CS2 1st-person POV capture via netcon + FFmpeg.
      3. 'hlae_3p': Third-person wall-occlusion-avoiding utility recording via HLAE mirv_campath
         (or native CS2 spec_mode 1 + smooth interpolated spec_goto fallback when HLAE is absent),
         automatically pushed into the Human Review Queue.
      4. 'dual_1p_3p': 1st-person lineup aim + 3rd-person wall-free trajectory/landing stitched
         into a single teaching clip and pushed into the Human Review Queue.
    """

    def __init__(
        self,
        bridge,
        exports_dir: Path,
        static_dir: Optional[Path] = None,
        cache_dir: Optional[Path] = None,
        cfg_manager=None,
        camera_planner=None,
        review_manager=None,
    ):
        self.bridge = bridge
        self.exports_dir = exports_dir
        self.static_dir = static_dir or (exports_dir.parent / "static")
        self.cache_dir = cache_dir or (exports_dir.parent / "cache")
        self.cfg_manager = cfg_manager
        self.camera_planner = camera_planner
        self.review_manager = review_manager
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._stop_flag = False
        self._thread: Optional[threading.Thread] = None
        self._status: Dict[str, Any] = {
            "running": False,
            "ffmpeg_path": find_ffmpeg_binary() or "",
            "record_mode": "radar2d",
            "total": 0,
            "current": 0,
            "current_label": "",
            "clips": [],
            "review_ids": [],
            "merged_video": "",
            "six_grid_video": "",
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
            mode_tags = {
                "radar2d": "2D",
                "cs2": "1P",
                "hlae_3p": "3P",
                "dual_1p_3p": "DUAL",
                "preview_3p": "3P_PREVIEW",
            }
            mode_tag = mode_tags.get(record_mode, "CS2")
            out_dir = self.exports_dir / f"{map_name}_R{round_num}_{mode_tag}_{ts_tag}"
            out_dir.mkdir(parents=True, exist_ok=True)

            label_map = {
                "radar2d": "准备渲染 2D 战术视频...",
                "preview_3p": "准备渲染第三人称机位校验预览...",
                "cs2": "准备启动 CS2 第一视角录制...",
                "hlae_3p": "准备计算避墙机位并启动第三人称录制...",
                "dual_1p_3p": "准备计算避墙机位并启动双视角录制...",
            }

            self._stop_flag = False
            self._status = {
                "running": True,
                "ffmpeg_path": ffmpeg,
                "record_mode": record_mode,
                "total": len(clips_spec),
                "current": 0,
                "current_label": label_map.get(record_mode, "准备启动录制..."),
                "clips": [],
                "review_ids": [],
                "merged_video": "",
                "output_dir": str(out_dir),
                "error": "",
                "done": False,
            }

        if record_mode == "radar2d":
            target = self._run_radar2d_worker
        elif record_mode == "preview_3p":
            target = self._run_preview3p_worker
        elif record_mode in ("hlae_3p", "dual_1p_3p"):
            target = self._run_third_person_worker
        else:
            target = self._run_cs2_worker

        t = threading.Thread(
            target=target,
            args=(ffmpeg, out_dir, map_name, round_num, clips_spec, demo_id, demo_filepath, window_title, fps, timescale, record_mode),
            daemon=True,
        )
        self._thread = t
        t.start()
        return {"ok": True, "status": self.get_status()}

    def re_record_review_item(self, review_id: str, camera_id: str = "", record_mode: str = "") -> Dict[str, Any]:
        """Re-record a queued clip using an alternate wall-checked camera angle."""
        if not self.review_manager:
            return {"ok": False, "error": "审核队列未初始化"}
        item = self.review_manager.get_item(review_id)
        if not item:
            return {"ok": False, "error": "未找到对应的审核条目"}

        lu = item.get("lineup") or {}
        plan = item.get("camera_plan") or {}
        cands = plan.get("candidates") or []
        chosen_cam = camera_id
        if not chosen_cam and cands:
            # Automatically pick the next candidate after current selected_cam_id
            cur_id = item.get("selected_cam_id", "")
            cur_idx = next((i for i, c in enumerate(cands) if c.get("id") == cur_id), -1)
            next_idx = (cur_idx + 1) % len(cands)
            chosen_cam = cands[next_idx]["id"]

        throw_tick = int(lu.get("tick", item.get("start_tick", 0)))
        det_tick = int(lu.get("det_tick", throw_tick + 115))
        dur_sec = max(4.2, min(8.5, (det_tick - throw_tick) / 64.0 + 3.0))
        clip = {
            "label": item.get("label", "道具重录"),
            "slug": f"rerecord_{review_id}",
            "banner": item.get("banner", item.get("label", "道具重录")),
            "round_num": int(item.get("round_num", 1)),
            "start_tick": max(0, throw_tick - 96),
            "duration_sec": dur_sec,
            "player_name": lu.get("thrower", ""),
            "player_steamid": lu.get("steamid", ""),
            "lineup": lu,
            "camera_id": chosen_cam,
            "replace_id": review_id,
        }
        mode = record_mode or item.get("record_mode") or "hlae_3p"
        return self.start_batch(
            map_name=str(item.get("map_name", "de_mirage")),
            round_num=int(item.get("round_num", 1)),
            clips_spec=[clip],
            record_mode=mode,
            demo_id=str(item.get("demo_id", "")),
            demo_filepath=str(item.get("demo_filepath", "")),
            fps=60,
            timescale=float(item.get("timescale", 1.0)),
        )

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
        record_mode: str = "radar2d",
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
        record_mode: str = "cs2",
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

            topmost_ok = set_cs2_window_topmost(True)
            time.sleep(0.25)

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
                input_target = "desktop" if (topmost_ok or not window_title) else f"title={window_title}"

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
        finally:
            try:
                self.bridge.send_commands(
                    ["cl_demo_freecam 1", "cl_drawhud 1", "cl_draw_only_deathnotices 0"],
                    force=True,
                )
            except Exception:
                pass
            set_cs2_window_topmost(False)

    def _capture_gdigrab(
        self,
        ffmpeg: str,
        enc_args: List[str],
        font_part: str,
        window_title: str,
        fps: int,
        record_dur: float,
        banner_text: str,
        out_file: Path,
        use_desktop_direct: bool = False,
        throw_cues: Optional[List[Dict[str, Any]]] = None,
    ) -> bool:
        import unicodedata
        clean_banner = unicodedata.normalize("NFKD", banner_text)
        clean_banner = clean_banner.replace(":", " ").replace("'", "").replace("%", "")
        vf_parts = [
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "drawbox=x=0:y=0:w=iw:h=58:color=black@0.68:t=fill",
            f"drawtext={font_part}text='{clean_banner}':fontcolor=white:fontsize=28:x=24:y=15",
        ]
        # Optional amber throw-instant cue banner so learners instantly spot release timing
        for cue in (throw_cues or [])[:4]:
            t0 = max(0.0, float(cue.get("t_start", 0.0)))
            t1 = min(record_dur, float(cue.get("t_end", t0 + 1.5)))
            if t1 <= t0 + 0.15:
                continue
            ctext = unicodedata.normalize("NFKD", str(cue.get("text", "")))
            ctext = ctext.replace(":", " ").replace("'", "").replace("%", "")
            vf_parts.append(
                f"drawbox=x=24:y=72:w=560:h=46:color=0xd97706@0.88:t=fill:enable='between(t,{t0:.2f},{t1:.2f})'"
            )
            vf_parts.append(
                f"drawtext={font_part}text='{ctext}':fontcolor=white:fontsize=24:x=40:y=82:enable='between(t,{t0:.2f},{t1:.2f})'"
            )
        vf = ",".join(vf_parts)
        input_target = "desktop" if (use_desktop_direct or not window_title) else f"title={window_title}"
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
        return out_file.exists() and out_file.stat().st_size > 1000

    def _drive_native_campath(
        self,
        keyframes: List[Dict[str, Any]],
        clip_start_tick: int,
        timescale: float,
        stop_event: threading.Event,
    ):
        """
        Zero-HLAE native CS2 third-person smooth camera driver.
        Interpolates (x, y, z, pitch, yaw) with smoothstep easing across keyframes at ~18Hz
        and sends `spec_goto` over netcon so the camera tracks the grenade throw & landing smoothly.
        """
        if not keyframes:
            return

        def lerp_angle(a: float, b: float, u: float) -> float:
            diff = (((b - a) % 360.0) + 540.0) % 360.0 - 180.0
            return a + diff * u

        t0_wall = time.monotonic()
        end_tick = keyframes[-1]["tick"]
        hz_interval = 1.0 / 35.0

        while not stop_event.is_set():
            elapsed = time.monotonic() - t0_wall
            cur_tick = clip_start_tick + elapsed * 64.0 * timescale
            if cur_tick <= keyframes[0]["tick"]:
                kf = keyframes[0]
                cx, cy, cz, cp, cyaw = kf["x"], kf["y"], kf["z"], kf["pitch"], kf["yaw"]
            elif cur_tick >= end_tick:
                kf = keyframes[-1]
                cx, cy, cz, cp, cyaw = kf["x"], kf["y"], kf["z"], kf["pitch"], kf["yaw"]
            else:
                k0 = keyframes[0]
                k1 = keyframes[-1]
                for i in range(len(keyframes) - 1):
                    if keyframes[i]["tick"] <= cur_tick <= keyframes[i + 1]["tick"]:
                        k0 = keyframes[i]
                        k1 = keyframes[i + 1]
                        break
                span = max(1.0, float(k1["tick"] - k0["tick"]))
                u = max(0.0, min(1.0, (cur_tick - k0["tick"]) / span))
                # Smoothstep ease for cinematic pan without robotic jerk
                su = u * u * (3.0 - 2.0 * u)
                cx = k0["x"] + (k1["x"] - k0["x"]) * su
                cy = k0["y"] + (k1["y"] - k0["y"]) * su
                cz = k0["z"] + (k1["z"] - k0["z"]) * su
                cp = k0["pitch"] + (k1["pitch"] - k0["pitch"]) * su
                cyaw = lerp_angle(k0["yaw"], k1["yaw"], su)

            self.bridge.send_command(
                f"spec_goto {cx:.2f} {cy:.2f} {cz:.2f} {cp:.2f} {cyaw:.2f}",
                force=True,
            )
            if cur_tick > end_tick + 32:
                break
            time.sleep(hz_interval)

    def _run_third_person_worker(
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
        record_mode: str = "hlae_3p",
    ):
        recorded_files: List[Path] = []
        try:
            # 0. Auto-backup player's native CS2 CFG + sync recording CFG + install GSI
            if self.cfg_manager is not None:
                with self._lock:
                    self._status["current_label"] = "正在备份原生 CFG 并检查 HLAE 环境..."
                self.cfg_manager.backup_player_cfg(force=False)
                self.cfg_manager.save_recording_cfg(self.cfg_manager.get_recording_cfg(), sync_to_cs2=True)
                self.cfg_manager.write_recording_state("recording", "第三人称道具录制中，玩家原生配置已自动备份")
            try:
                self.bridge.install_gsi_cfg()
            except Exception:
                pass

            hlae_info = self.bridge.find_hlae()
            use_hlae = bool(hlae_info.get("found") and hlae_info.get("hook_dll"))

            # 1. Connect netcon or auto-launch CS2 (via HLAE if available, else native CS2)
            conn_res = self.bridge.connect_netcon()
            auto_launched = False
            if not conn_res.get("netcon_connected"):
                if self.bridge.is_cs2_running():
                    raise RuntimeError(
                        "检测到 CS2 正在运行但未开启 -netconport 2121。请关闭当前 CS2 后重试，程序将自动拉起录制环境。"
                    )
                with self._lock:
                    self._status["current_label"] = (
                        "正在通过 HLAE 启动 CS2（支持 mirv_campath 第三人称）..."
                        if use_hlae
                        else "未检测到 HLAE.exe，正在自动启动原生 CS2 自由机位追踪模式..."
                    )
                lres = self.bridge.launch_cs2_via_hlae() if use_hlae else self.bridge.launch_cs2_with_netcon()
                if not lres.get("ok"):
                    raise RuntimeError(lres.get("error", "无法自动启动 CS2"))
                auto_launched = True
                for sec in range(1, 80):
                    with self._lock:
                        if self._stop_flag:
                            return
                        self._status["current_label"] = f"正在等待 CS2 启动就绪 ({sec}s)..."
                    time.sleep(1.0)
                    if self.bridge.connect_netcon().get("netcon_connected"):
                        break
                else:
                    raise RuntimeError("等待 CS2 启动超时，请确认 Steam 已登录且 CS2 可正常启动")

            # 2. Auto-load demo if auto-launched OR if CS2 is not already playing this demo
            need_playdemo = bool(demo_filepath and auto_launched)
            if demo_filepath and not need_playdemo:
                dinfo = self.bridge.send_and_read("demo_info", wait_sec=0.22).get("output", "")
                if "_scout_rec" not in dinfo and map_name not in dinfo:
                    need_playdemo = True
            if need_playdemo:
                with self._lock:
                    self._status["current_label"] = "CS2 已就绪，正在载入 Demo..."
                staged = self.bridge.stage_demo_for_playdemo(demo_filepath)
                self.bridge.send_commands(
                    ["exec cs2_scout_record", "demo_ui_mode 0", f'playdemo "{staged}"'],
                    force=True,
                )
                for sec in range(1, 15):
                    with self._lock:
                        if self._stop_flag:
                            return
                        self._status["current_label"] = f"正在等待 CS2 加载地图与 Demo ({sec}/14s)..."
                    time.sleep(1.0)
                self.bridge.send_commands(["exec cs2_scout_record", "demo_ui_mode 0"], force=True)
            else:
                self.bridge.send_commands(["exec cs2_scout_record", "demo_ui_mode 0"], force=True)

            # Bring borderless CS2 cleanly over desktop & taskbar so capture is 100% pure 1080p!
            topmost_ok = set_cs2_window_topmost(True)
            time.sleep(0.25)

            enc_args = pick_video_encoder(ffmpeg)
            font_opt = find_cjk_fontfile()
            font_part = f"fontfile='{font_opt}':" if font_opt else ""
            is_dual = record_mode == "dual_1p_3p"

            for idx, clip in enumerate(clips_spec, start=1):
                with self._lock:
                    if self._stop_flag:
                        break
                    self._status["current"] = idx
                    self._status["current_label"] = f"正在计算避墙机位: {clip.get('label', f'#{idx}')}"

                lu = clip.get("lineup") or {}
                clip_round = int(clip.get("round_num", round_num))
                player_name = str(clip.get("player_name", lu.get("thrower", ""))).replace('"', "")
                player_steamid = str(clip.get("player_steamid", lu.get("steamid", "")))
                safe_slug = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in clip.get("slug", f"clip_{idx}"))
                banner_base = clip.get("banner", f"#{idx} {clip.get('label', player_name)}")

                # Step A: Plan wall-occlusion-free third-person camera
                plan = self.camera_planner.plan_cameras(map_name, lu) if (self.camera_planner and lu) else None
                selected_cam = None
                if plan and plan.get("candidates"):
                    req_cam_id = str(clip.get("camera_id", ""))
                    if req_cam_id:
                        selected_cam = next((c for c in plan["candidates"] if c["id"] == req_cam_id), None)
                    if not selected_cam:
                        selected_cam = plan["candidates"][0]

                xml_path = ""
                cfg_path = ""
                keyframes = selected_cam["keyframes"] if selected_cam else []
                if self.camera_planner and keyframes:
                    xml_file = out_dir / f"{idx:02d}_{safe_slug}_campath.xml"
                    xml_file.write_text(self.camera_planner.export_hlae_campath_xml(keyframes), encoding="utf-8")
                    xml_path = str(xml_file)
                    cfg_file = out_dir / f"{idx:02d}_{safe_slug}_hlae.cfg"
                    cfg_file.write_text(self.camera_planner.export_hlae_script_cfg(xml_path, keyframes), encoding="utf-8")
                    cfg_path = str(cfg_file)

                throw_tick = int(lu.get("tick", clip.get("start_tick", 0)))
                det_tick = int(lu.get("det_tick", throw_tick + 115))
                if det_tick <= throw_tick + 16:
                    det_tick = throw_tick + 115

                segment_files: List[Path] = []

                # Step B (Optional for dual_1p_3p): Capture 1st-person aim & throw setup first
                if is_dual:
                    with self._lock:
                        self._status["current_label"] = f"[{idx}/{len(clips_spec)}] 录制 1P 瞄点: {clip.get('label', '')}"
                    p1_start = max(0, throw_tick - int(64 * 2.5))
                    # Pre-lock player POV while playing, then seek cleanly to exact p1_start so release is never missed!
                    warmup_tick = max(0, p1_start - int(64 * 1.5))
                    self.bridge.send_commands(
                        [
                            "sv_cheats 1",
                            "cl_demo_freecam 0",
                            "demo_ui_mode 0",
                            "cl_drawhud 1",
                            "cl_draw_only_deathnotices 1",
                            "sv_grenade_trajectory_time_spectator 6",
                            "mirv_campath enable 0" if use_hlae else "spec_autodirector 0",
                            "spec_overview_mode 0",
                            f"demo_gototick {warmup_tick}",
                            "demo_timescale 1.00",
                            "demo_resume",
                        ],
                        force=True,
                    )
                    time.sleep(0.95)
                    self.bridge.switch_to_first_person(steamid=player_steamid, player_name=player_name, force=True, retries=3)
                    self.bridge.send_commands([f"demo_gototick {p1_start}", "demo_pause"], force=True)
                    time.sleep(0.9)
                    self.bridge.send_commands(["spec_mode 5", f"demo_timescale {timescale:.2f}", "demo_resume"], force=True)
                    p1_file = out_dir / f"{idx:02d}_{safe_slug}_1p.mp4"
                    p1_dur = max(2.8, 3.6 / max(0.25, timescale))
                    t_throw_rel = max(0.3, (throw_tick - p1_start) / (64.0 * max(0.25, timescale)))
                    cue = [{
                        "t_start": max(0.0, t_throw_rel - 0.35),
                        "t_end": t_throw_rel + 1.15,
                        "text": f"出手: {lu.get('kind_cn', '道具')} [{lu.get('style', '站投')}]",
                    }]
                    if self._capture_gdigrab(
                        ffmpeg, enc_args, font_part, window_title, fps, p1_dur,
                        f"[1P 瞄点] {banner_base}", p1_file,
                        use_desktop_direct=topmost_ok,
                        throw_cues=cue,
                    ):
                        segment_files.append(p1_file)

                # Step C: Capture 3rd-person wall-free tracking view (pure cinematic HUD off + glowing nade trail)
                cam_label = selected_cam["label"] if selected_cam else "自由视角"
                cam_score = selected_cam["score"] if selected_cam else 0.0
                with self._lock:
                    self._status["current_label"] = (
                        f"[{idx}/{len(clips_spec)}] 录制 3P ({cam_label} · 避墙{cam_score:.0f}分): {clip.get('label', '')}"
                    )

                kf_start_tick = keyframes[0]["tick"] if keyframes else max(0, throw_tick - 96)
                kf_end_tick = keyframes[-1]["tick"] if keyframes else (det_tick + 128)
                rec_game_sec = max(3.8, min(9.5, (kf_end_tick - kf_start_tick) / 64.0))
                rec_wall_dur = max(3.0, rec_game_sec / max(0.25, timescale))

                # CRITICAL CS2 Source 2 discovery: `cl_demo_freecam 0` + `spec_mode 6` enables exact
                # millimeter `spec_goto x y z pitch yaw` positioning while demo plays smoothly at 60 FPS!
                self.bridge.send_commands(
                    [
                        "sv_cheats 1",
                        "cl_demo_freecam 0",
                        "demo_ui_mode 0",
                        "cl_drawhud 0",
                        "sv_grenade_trajectory_time_spectator 6",
                        "spec_show_xray 1",
                        "spec_autodirector 0",
                        "spec_overview_mode 0",
                        f"demo_gototick {kf_start_tick}",
                        "demo_pause",
                    ],
                    force=True,
                )
                time.sleep(1.25)

                driver_stop = threading.Event()
                driver_thread = None

                if use_hlae and xml_path:
                    posix_xml = xml_path.replace("\\", "/")
                    hlae_cmds = [
                        "spec_mode 6",
                        "mirv_campath clear",
                        f'mirv_campath load "{posix_xml}"',
                        "mirv_campath enable 1",
                    ]
                    if keyframes:
                        k0 = keyframes[0]
                        hlae_cmds.append(f"spec_goto {k0['x']:.2f} {k0['y']:.2f} {k0['z']:.2f} {k0['pitch']:.2f} {k0['yaw']:.2f}")
                    self.bridge.send_commands(hlae_cmds, force=True)
                    time.sleep(0.18)
                    self.bridge.send_commands([f"demo_timescale {timescale:.2f}", "demo_resume"], force=True)
                elif keyframes:
                    k0 = keyframes[0]
                    self.bridge.send_command("spec_mode 6", force=True)
                    time.sleep(0.15)
                    self.bridge.send_command(
                        f"spec_goto {k0['x']:.2f} {k0['y']:.2f} {k0['z']:.2f} {k0['pitch']:.2f} {k0['yaw']:.2f}",
                        force=True,
                    )
                    time.sleep(0.15)
                    self.bridge.send_commands([f"demo_timescale {timescale:.2f}", "demo_resume"], force=True)
                    driver_thread = threading.Thread(
                        target=self._drive_native_campath,
                        args=(keyframes, kf_start_tick, timescale, driver_stop),
                        daemon=True,
                    )
                    driver_thread.start()
                else:
                    self.bridge.send_commands([f"demo_timescale {timescale:.2f}", "demo_resume"], force=True)

                p3_file = out_dir / (f"{idx:02d}_{safe_slug}_3p.mp4" if is_dual else f"{idx:02d}_{safe_slug}.mp4")
                p3_banner = f"[3P {cam_label} · 避墙{cam_score:.0f}分] {banner_base}"
                ok_3p = self._capture_gdigrab(
                    ffmpeg, enc_args, font_part, window_title, fps, rec_wall_dur,
                    p3_banner, p3_file,
                    use_desktop_direct=topmost_ok,
                )

                driver_stop.set()
                if driver_thread:
                    driver_thread.join(timeout=1.5)
                if use_hlae:
                    self.bridge.send_command("mirv_campath enable 0", force=True)

                if ok_3p:
                    segment_files.append(p3_file)

                # Step D: Merge 1P+3P if dual mode
                final_clip = None
                if is_dual and len(segment_files) == 2:
                    merged_dual = out_dir / f"{idx:02d}_{safe_slug}_dual.mp4"
                    c_txt = out_dir / f"{idx:02d}_{safe_slug}_dual_concat.txt"
                    c_txt.write_text(
                        "\n".join(f"file '{str(p.resolve()).replace(chr(92), '/')}'" for p in segment_files),
                        encoding="utf-8",
                    )
                    mproc = subprocess.run(
                        [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(c_txt), "-c", "copy", "-movflags", "+faststart", str(merged_dual)],
                        capture_output=True, text=True, timeout=45,
                    )
                    final_clip = merged_dual if (mproc.returncode == 0 and merged_dual.exists()) else segment_files[-1]
                elif segment_files:
                    final_clip = segment_files[-1]

                if final_clip and final_clip.exists():
                    recorded_files.append(final_clip)
                    with self._lock:
                        self._status["clips"].append(str(final_clip))

                    # Push into Human Review Queue for approval / camera swap!
                    if self.review_manager is not None:
                        rev_item = self.review_manager.add_or_update_item(
                            {
                                "label": clip.get("label", f"R{clip_round} 道具 #{idx}"),
                                "banner": banner_base,
                                "map_name": map_name,
                                "round_num": clip_round,
                                "demo_id": demo_id,
                                "demo_filepath": demo_filepath,
                                "record_mode": record_mode,
                                "timescale": timescale,
                                "video_path": str(final_clip),
                                "hlae_used": use_hlae,
                                "hlae_xml_path": xml_path,
                                "hlae_cfg_path": cfg_path,
                                "selected_cam_id": selected_cam["id"] if selected_cam else "",
                                "selected_cam_label": cam_label,
                                "cam_score": cam_score,
                                "occluded": bool(selected_cam["occluded"]) if selected_cam else False,
                                "needs_human_review": bool(plan["needs_human_review"]) if plan else True,
                                "camera_plan": plan,
                                "lineup": lu,
                            },
                            replace_id=clip.get("replace_id") or None,
                        )
                        with self._lock:
                            self._status["review_ids"].append(rev_item["id"])

            merged_path = self._concat_clips(ffmpeg, out_dir, map_name, round_num, recorded_files)
            with self._lock:
                self._status["running"] = False
                self._status["done"] = True
                self._status["merged_video"] = merged_path
                self._status["current_label"] = (
                    f"第三人称录制完成（{len(recorded_files)} 个片段已进入审核队列）！"
                    if recorded_files else "已停止"
                )
        except Exception as e:
            with self._lock:
                self._status["running"] = False
                self._status["error"] = str(e)
                self._status["current_label"] = "录制中断"
        finally:
            try:
                self.bridge.send_commands(
                    ["cl_demo_freecam 1", "cl_drawhud 1", "cl_draw_only_deathnotices 0"],
                    force=True,
                )
            except Exception:
                pass
            set_cs2_window_topmost(False)

    def _run_preview3p_worker(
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
        record_mode: str = "preview_3p",
    ):
        """
        Fast offline 3P camera & wall-occlusion preview video renderer (no CS2 window required).
        Renders the throw trajectory + selected 3P camera position + LOS wall-occlusion rays onto
        the map radar into an MP4 and pushes it directly into the Human Review Queue.
        """
        import json
        import math
        from PIL import Image, ImageDraw, ImageFont

        recorded_files: List[Path] = []
        try:
            map_meta_all = json.loads((self.static_dir / "maps" / "map-data.json").read_text(encoding="utf-8"))
            map_cfg = map_meta_all.get(map_name)
            if not map_cfg:
                raise RuntimeError(f"地图 {map_name} 缺少坐标标定")

            W, H = 1280, 720
            RSIZE = 620
            RX0 = 40
            RY0 = 64
            fps = 24
            radar_png = self.static_dir / "maps" / f"{map_name}.png"
            radar_img = Image.open(radar_png).convert("RGBA").resize((RSIZE, RSIZE), Image.Resampling.LANCZOS) if radar_png.exists() else None

            try:
                font_lg = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 20)
                font_md = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 15)
                font_sm = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 13)
            except Exception:
                font_lg = font_md = font_sm = ImageFont.load_default()

            def w2s(wx, wy):
                rx = (wx - map_cfg["pos_x"]) / map_cfg["scale"]
                ry = (map_cfg["pos_y"] - wy) / map_cfg["scale"]
                return RX0 + (rx / 1024.0) * RSIZE, RY0 + (ry / 1024.0) * RSIZE

            enc_args = pick_video_encoder(ffmpeg)

            for idx, clip in enumerate(clips_spec, start=1):
                with self._lock:
                    if self._stop_flag:
                        break
                    self._status["current"] = idx
                    self._status["current_label"] = f"正在渲染避墙机位预览: {clip.get('label', f'#{idx}')}"

                lu = clip.get("lineup") or {}
                clip_round = int(clip.get("round_num", round_num))
                plan = self.camera_planner.plan_cameras(map_name, lu) if (self.camera_planner and lu) else None
                selected_cam = None
                if plan and plan.get("candidates"):
                    req_cam_id = str(clip.get("camera_id", ""))
                    if req_cam_id:
                        selected_cam = next((c for c in plan["candidates"] if c["id"] == req_cam_id), None)
                    if not selected_cam:
                        selected_cam = plan["candidates"][0]

                safe_slug = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in clip.get("slug", f"preview_{idx}"))
                out_file = out_dir / f"{idx:02d}_{safe_slug}_3p_preview.mp4"
                xml_path = ""
                cfg_path = ""
                keyframes = selected_cam["keyframes"] if selected_cam else []
                if self.camera_planner and keyframes:
                    xml_file = out_dir / f"{idx:02d}_{safe_slug}_campath.xml"
                    xml_file.write_text(self.camera_planner.export_hlae_campath_xml(keyframes), encoding="utf-8")
                    xml_path = str(xml_file)
                    cfg_file = out_dir / f"{idx:02d}_{safe_slug}_hlae.cfg"
                    cfg_file.write_text(self.camera_planner.export_hlae_script_cfg(xml_path, keyframes), encoding="utf-8")
                    cfg_path = str(cfg_file)

                traj = self.camera_planner._get_trajectory(lu) if self.camera_planner else []
                total_f = fps * 3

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
                    u = fi / max(1, total_f - 1)
                    canvas = Image.new("RGBA", (W, H), (11, 18, 32, 255))
                    if radar_img:
                        canvas.paste(radar_img, (RX0, RY0), radar_img)
                    draw = ImageDraw.Draw(canvas, "RGBA")

                    # Header bar
                    draw.rectangle([0, 0, W, 52], fill=(15, 23, 42, 245))
                    cam_lbl = selected_cam["label"] if selected_cam else "默认机位"
                    cam_sc = selected_cam["score"] if selected_cam else 0.0
                    draw.text((20, 14), f"[3P 避墙机位预览] {clip.get('label', '')}  |  {cam_lbl} ({cam_sc:.0f}分)", fill=(248, 250, 252, 255), font=font_lg)

                    # Right telemetry panel
                    px_panel = RX0 + RSIZE + 34
                    draw.rounded_rectangle([px_panel, RY0, W - 30, RY0 + RSIZE], radius=12, fill=(18, 28, 48, 255), outline=(51, 65, 85, 255), width=1)
                    draw.text((px_panel + 20, RY0 + 20), f"地图: {map_name}   回合: R{clip_round}", fill=(226, 232, 240, 255), font=font_md)
                    draw.text((px_panel + 20, RY0 + 52), f"道具: {lu.get('kind_cn', '')} ({lu.get('style', '站投')}) · {lu.get('thrower', '')}", fill=(251, 191, 36, 255), font=font_md)
                    if selected_cam:
                        occ_txt = "存在遮挡风险（建议换机位）" if selected_cam["occluded"] else "视线无遮挡（安全机位）"
                        occ_col = (248, 113, 113, 255) if selected_cam["occluded"] else (74, 222, 128, 255)
                        draw.text((px_panel + 20, RY0 + 96), f"当前机位: {cam_lbl}", fill=(248, 250, 252, 255), font=font_md)
                        draw.text((px_panel + 20, RY0 + 126), f"避墙评分: {cam_sc:.1f} / 100  |  离墙净空: {selected_cam['clearance_u']:.0f}u", fill=(148, 163, 184, 255), font=font_sm)
                        draw.text((px_panel + 20, RY0 + 154), occ_txt, fill=occ_col, font=font_md)
                        draw.text((px_panel + 20, RY0 + 196), f"HLAE XML: {'已生成' if xml_path else '无'}", fill=(148, 163, 184, 255), font=font_sm)
                        draw.text((px_panel + 20, RY0 + 224), f"投掷坐标: ({lu.get('x', 0):.0f}, {lu.get('y', 0):.0f}, {lu.get('z', 0):.0f})", fill=(148, 163, 184, 255), font=font_sm)
                        draw.text((px_panel + 20, RY0 + 250), f"瞄点角度: Pitch {lu.get('pitch', 0):.2f} / Yaw {lu.get('yaw', 0):.2f}", fill=(148, 163, 184, 255), font=font_sm)

                    # Draw trajectory on radar
                    if len(traj) >= 2:
                        pts = [w2s(pt[1], pt[2]) for pt in traj]
                        draw.line(pts, fill=(250, 204, 21, 210), width=3)
                        # Animated grenade marker
                        gi = min(len(pts) - 1, int(u * (len(pts) - 1)))
                        gx, gy = pts[gi]
                        draw.ellipse([gx - 7, gy - 7, gx + 7, gy + 7], fill=(254, 240, 138, 255), outline=(255, 255, 255, 255), width=2)
                        ex, ey = pts[-1]
                        draw.ellipse([ex - 16, ey - 16, ex + 16, ey + 16], fill=(226, 232, 240, 110), outline=(255, 255, 255, 220), width=2)

                    # Draw thrower, camera & LOS rays
                    if plan and selected_cam:
                        tx, ty = w2s(plan["thrower_pos"][0], plan["thrower_pos"][1])
                        mx, my = w2s(plan["mid_pos"][0], plan["mid_pos"][1])
                        ex, ey = w2s(plan["end_pos"][0], plan["end_pos"][1])
                        cx, cy = w2s(selected_cam["cam_pos"][0], selected_cam["cam_pos"][1])
                        rays = selected_cam.get("rays", {})
                        for r_key, tgt_pt in (("thrower", (tx, ty)), ("mid", (mx, my)), ("end", (ex, ey))):
                            ok_r = rays.get(r_key, {}).get("clear", True)
                            rcol = (74, 222, 128, 210) if ok_r else (248, 113, 113, 220)
                            draw.line([(cx, cy), tgt_pt], fill=rcol, width=2)
                        draw.ellipse([tx - 7, ty - 7, tx + 7, ty + 7], fill=(59, 130, 246, 255), outline=(255, 255, 255, 255), width=2)
                        draw.polygon([(cx, cy - 9), (cx + 9, cy), (cx, cy + 9), (cx - 9, cy)], fill=(16, 185, 129, 255), outline=(255, 255, 255, 255))

                    proc.stdin.write(canvas.convert("RGB").tobytes())

                proc.stdin.close()
                proc.wait()

                if out_file.exists() and out_file.stat().st_size > 1000:
                    recorded_files.append(out_file)
                    with self._lock:
                        self._status["clips"].append(str(out_file))
                    if self.review_manager is not None:
                        rev_item = self.review_manager.add_or_update_item(
                            {
                                "label": clip.get("label", f"R{clip_round} 道具 #{idx}"),
                                "banner": clip.get("banner", clip.get("label", "")),
                                "map_name": map_name,
                                "round_num": clip_round,
                                "demo_id": demo_id,
                                "demo_filepath": demo_filepath,
                                "record_mode": "preview_3p",
                                "timescale": timescale,
                                "video_path": str(out_file),
                                "hlae_used": False,
                                "hlae_xml_path": xml_path,
                                "hlae_cfg_path": cfg_path,
                                "selected_cam_id": selected_cam["id"] if selected_cam else "",
                                "selected_cam_label": selected_cam["label"] if selected_cam else "",
                                "cam_score": selected_cam["score"] if selected_cam else 0.0,
                                "occluded": bool(selected_cam["occluded"]) if selected_cam else False,
                                "needs_human_review": bool(plan["needs_human_review"]) if plan else True,
                                "camera_plan": plan,
                                "lineup": lu,
                            },
                            replace_id=clip.get("replace_id") or None,
                        )
                        with self._lock:
                            self._status["review_ids"].append(rev_item["id"])

            merged_path = self._concat_clips(ffmpeg, out_dir, map_name, round_num, recorded_files)
            with self._lock:
                self._status["running"] = False
                self._status["done"] = True
                self._status["merged_video"] = merged_path
                self._status["current_label"] = "避墙机位预览已生成并推送至审核队列！" if recorded_files else "已停止"
        except Exception as e:
            with self._lock:
                self._status["running"] = False
                self._status["error"] = str(e)
                self._status["current_label"] = "录制中断"

    def start_team_clone(
        self,
        map_name: str,
        round_num: int,
        team: str,
        roles: List[Dict[str, Any]],
        start_sec: float,
        end_sec: float,
        freeze_end_tick: int,
        demo_id: str,
        demo_filepath: str,
        include_6grid: bool = False,
        tactic_name: str = "",
        fps: int = 30,
        timescale: float = 1.0,
    ) -> Dict[str, Any]:
        """
        One-Click Team Tactic Cloner (clean per-Demo / per-Tactic folder layout):
          - Saves under `exports/tactic_packs/<demo_folder>/<tactic_name>/` with `tactic_meta.json`.
          - Records each selected player's clean 1st-person POV (`01_..._1P.mp4` .. `05_..._1P.mp4`)
            without distracting timestamp popups so every file can be sent directly to teammates.
          - Optionally (`include_6grid=True`) renders the 2D radar + 1920x1080 6-panel showcase MP4.
        """
        import json as _json
        ffmpeg = find_ffmpeg_binary()
        if not ffmpeg:
            return {"ok": False, "error": "未找到 ffmpeg.exe"}
        if not roles:
            return {"ok": False, "error": "请至少勾选 1 名选手"}

        def _safe_dir(s: str, fallback: str) -> str:
            cleaned = "".join(c if (c.isalnum() or c in ("_", "-", " ", "（", "）") or ("\u4e00" <= c <= "\u9fff")) else "_" for c in str(s or "").strip())
            cleaned = cleaned.strip(" _")[:48]
            return cleaned or fallback

        with self._lock:
            if self._status["running"]:
                return {"ok": False, "error": "当前已有录制任务正在运行"}
            demo_stem = Path(demo_filepath).stem if demo_filepath else f"{map_name}_{demo_id[:8]}"
            demo_folder = _safe_dir(demo_stem, map_name)
            default_tactic = f"R{round_num}_{team}_战术"
            tactic_folder = _safe_dir(tactic_name or default_tactic, default_tactic)
            out_dir = self.exports_dir / "tactic_packs" / demo_folder / tactic_folder
            if out_dir.exists() and any(out_dir.glob("*.mp4")):
                out_dir = self.exports_dir / "tactic_packs" / demo_folder / f"{tactic_folder}_{time.strftime('%H%M%S')}"
            out_dir.mkdir(parents=True, exist_ok=True)
            meta = {
                "demo_name": demo_folder,
                "demo_filepath": demo_filepath,
                "demo_id": demo_id,
                "map_name": map_name,
                "round_num": round_num,
                "team": team,
                "tactic_name": tactic_name or default_tactic,
                "start_sec": start_sec,
                "end_sec": end_sec,
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "players": [{"role_tag": r.get("role_tag", ""), "name": r.get("name", ""), "steamid": r.get("steamid", "")} for r in roles[:5]],
            }
            (out_dir / "tactic_meta.json").write_text(_json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

            self._stop_flag = False
            self._status = {
                "running": True,
                "ffmpeg_path": ffmpeg,
                "record_mode": "team_clone",
                "total": len(roles) + (2 if include_6grid else 0),
                "current": 0,
                "current_label": f"正在准备 {map_name} R{round_num} ({team}) 5人第一视角...",
                "clips": [],
                "review_ids": [],
                "merged_video": "",
                "six_grid_video": "",
                "output_dir": str(out_dir),
                "error": "",
                "done": False,
            }

        t = threading.Thread(
            target=self._run_team_clone_worker,
            args=(ffmpeg, out_dir, map_name, round_num, team, roles, start_sec, end_sec, freeze_end_tick, demo_id, demo_filepath, include_6grid, fps, timescale),
            daemon=True,
        )
        self._thread = t
        t.start()
        return {"ok": True, "status": self.get_status()}

    def _render_sync_radar_mp4(
        self,
        ffmpeg: str,
        enc_args: List[str],
        demo_id: str,
        map_name: str,
        round_num: int,
        team: str,
        start_tick: int,
        dur_game_sec: float,
        timescale: float,
        fps: int,
        out_file: Path,
    ) -> bool:
        """Render a crisp 640x360 (16:9) synchronized 2D tactical radar MP4 for the 6-panel master grid."""
        import json
        import math
        from PIL import Image, ImageDraw, ImageFont

        cache_file = self.cache_dir / f"{demo_id}.json"
        if not cache_file.exists():
            return False
        demo = json.loads(cache_file.read_text(encoding="utf-8"))
        r_obj = next((r for r in demo.get("rounds", []) if r["round"] == round_num), None)
        if not r_obj:
            return False

        map_meta_all = json.loads((self.static_dir / "maps" / "map-data.json").read_text(encoding="utf-8"))
        map_cfg = map_meta_all.get(map_name)
        if not map_cfg:
            return False

        W, H = 640, 360
        RSIZE = 340
        RX0 = 16
        RY0 = 10
        radar_png = self.static_dir / "maps" / f"{map_name}.png"
        radar_img = Image.open(radar_png).convert("RGBA").resize((RSIZE, RSIZE), Image.Resampling.LANCZOS) if radar_png.exists() else None
        try:
            font_md = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 16)
            font_sm = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 11)
        except Exception:
            font_md = font_sm = ImageFont.load_default()

        def w2s(wx, wy):
            rx = (wx - map_cfg["pos_x"]) / map_cfg["scale"]
            ry = (map_cfg["pos_y"] - wy) / map_cfg["scale"]
            return RX0 + (rx / 1024.0) * RSIZE, RY0 + (ry / 1024.0) * RSIZE

        def lerp_ang(a, b, u):
            diff = (((b - a) % 360.0) + 540.0) % 360.0 - 180.0
            return a + diff * u

        frames = r_obj["frames"]
        p_meta = {p["slot"]: p for p in r_obj["players"]}
        out_dur = max(2.0, dur_game_sec / max(0.25, timescale))
        total_f = max(24, int(out_dur * fps))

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
            cur_sec = max(0.0, (cur_tick - r_obj["freeze_end_tick"]) / 64.0)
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

            # Right info strip inside 640x360 cell
            ix = RX0 + RSIZE + 14
            draw.rounded_rectangle([ix, 12, W - 12, H - 12], radius=10, fill=(18, 28, 48, 255), outline=(51, 65, 85, 255), width=1)
            draw.text((ix + 12, 22), f"2D 全局同步", fill=(248, 250, 252, 255), font=font_md)
            draw.text((ix + 12, 48), f"{map_name.upper()} · R{round_num}", fill=(148, 163, 184, 255), font=font_sm)
            draw.text((ix + 12, 70), f"阵营: {team}  |  {cur_sec:04.1f}s", fill=(250, 204, 21, 255), font=font_md)

            # Active utilities summary on right strip
            y_u = 108
            for lu in (r_obj.get("lineups") or []):
                if lu.get("team") != team:
                    continue
                if lu["tick"] - 64 <= cur_tick <= lu.get("det_tick", lu["tick"] + 120) + 96:
                    draw.text((ix + 12, y_u), f"● {lu['sec']:.1f}s {lu['kind_cn']} ({lu['style']})", fill=(254, 240, 138, 255), font=font_sm)
                    draw.text((ix + 24, y_u + 15), f"{lu['thrower'][:12]}", fill=(148, 163, 184, 255), font=font_sm)
                    y_u += 36
                    if y_u > H - 40:
                        break

            # Trails for cloned team
            t_start = cur_tick - 64 * 4.5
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
                is_team = m["team"] == team
                col = ((251, 191, 36, 210) if team == "T" else (56, 189, 248, 210)) if is_team else (148, 163, 184, 60)
                draw.line(pts, fill=col, width=2 if is_team else 1)

            # In-flight & active grenades
            for lu in (r_obj.get("lineups") or []):
                det_t = lu.get("det_tick", lu["tick"] + 115)
                if lu["tick"] <= cur_tick < det_t and "det_x" in lu:
                    p0 = w2s(lu["x"], lu["y"])
                    p1 = w2s(lu["det_x"], lu["det_y"])
                    draw.line([p0, p1], fill=(253, 224, 71, 200), width=2)
                    prog = (cur_tick - lu["tick"]) / max(1, det_t - lu["tick"])
                    gx, gy = p0[0] + (p1[0] - p0[0]) * prog, p0[1] + (p1[1] - p0[1]) * prog
                    draw.ellipse([gx - 3, gy - 3, gx + 3, gy + 3], fill=(254, 240, 138, 255))

            for g in (r_obj.get("grenades") or []):
                end_t = max(g["end_tick"], g["tick"] + 150) if g["kind"] in ("flash", "he") else g["end_tick"]
                if g["tick"] <= cur_tick <= end_t:
                    gx, gy = w2s(g["x"], g["y"])
                    if g["kind"] == "smoke":
                        draw.ellipse([gx - 10, gy - 10, gx + 10, gy + 10], fill=(226, 232, 240, 145), outline=(255, 255, 255, 220), width=1)
                    elif g["kind"] == "molotov":
                        draw.ellipse([gx - 9, gy - 9, gx + 9, gy + 9], fill=(239, 68, 68, 140), outline=(251, 146, 60, 240), width=1)
                    elif g["kind"] == "flash":
                        draw.ellipse([gx - 8, gy - 8, gx + 8, gy + 8], fill=(254, 249, 195, 190), outline=(250, 204, 21, 240), width=1)
                    elif g["kind"] == "he":
                        draw.ellipse([gx - 8, gy - 8, gx + 8, gy + 8], fill=(244, 63, 94, 140), outline=(244, 63, 94, 240), width=1)

            # Players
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
                is_team = m["team"] == team
                col = (59, 130, 246, 255) if m["team"] == "CT" else (245, 158, 11, 255)
                if not alive:
                    draw.line([sx - 3, sy - 3, sx + 3, sy + 3], fill=(col[0], col[1], col[2], 140), width=1)
                    draw.line([sx + 3, sy - 3, sx - 3, sy + 3], fill=(col[0], col[1], col[2], 140), width=1)
                    continue
                rad = math.radians(-yaw)
                flen = 22 if is_team else 14
                poly = [(sx, sy), (sx + math.cos(rad - 0.35) * flen, sy + math.sin(rad - 0.35) * flen), (sx + math.cos(rad + 0.35) * flen, sy + math.sin(rad + 0.35) * flen)]
                draw.polygon(poly, fill=(col[0], col[1], col[2], 85 if is_team else 40))
                rp = 5 if is_team else 4
                draw.ellipse([sx - rp, sy - rp, sx + rp, sy + rp], fill=col, outline=(255, 255, 255, 255), width=1)
                if is_team:
                    draw.text((sx - 16, sy - rp - 13), m["name"][:6], fill=(254, 249, 195, 240), font=font_sm)

            proc.stdin.write(canvas.convert("RGB").tobytes())

        proc.stdin.close()
        proc.wait()
        return out_file.exists() and out_file.stat().st_size > 1000

    def _run_team_clone_worker(
        self,
        ffmpeg: str,
        out_dir: Path,
        map_name: str,
        round_num: int,
        team: str,
        roles: List[Dict[str, Any]],
        start_sec: float,
        end_sec: float,
        freeze_end_tick: int,
        demo_id: str,
        demo_filepath: str,
        include_6grid: bool,
        fps: int,
        timescale: float,
    ):
        from tactic_cloner import compose_six_grid_master_video

        pov_files: List[tuple] = []
        recorded_files: List[Path] = []
        topmost_ok = False
        try:
            start_tick = max(0, int(freeze_end_tick + round(start_sec * 64.0)))
            dur_game_sec = max(4.0, min(40.0, end_sec - start_sec))
            rec_wall_dur = max(3.0, dur_game_sec / max(0.25, timescale))
            enc_args = pick_video_encoder(ffmpeg)
            font_opt = find_cjk_fontfile()
            font_part = f"fontfile='{font_opt}':" if font_opt else ""

            # Step 1: Only render 2D global radar when optional 6-grid showcase is requested
            radar_file = out_dir / f"00_{map_name}_R{round_num}_{team}_2D雷达.mp4"
            radar_ok = False
            if include_6grid:
                with self._lock:
                    self._status["current"] = 1
                    self._status["current_label"] = "正在渲染同步 2D 全局战术雷达..."
                radar_ok = self._render_sync_radar_mp4(
                    ffmpeg, enc_args, demo_id, map_name, round_num, team,
                    start_tick, dur_game_sec, timescale, min(30, fps), radar_file,
                )

            # Step 2: Backup CFG + ensure CS2 is running & demo loaded
            if self.cfg_manager is not None:
                self.cfg_manager.backup_player_cfg(force=False)
                self.cfg_manager.save_recording_cfg(self.cfg_manager.get_recording_cfg(), sync_to_cs2=True)
                self.cfg_manager.write_recording_state("recording", "5人整队战术包录制中，玩家原生配置已自动备份")
            try:
                self.bridge.install_gsi_cfg()
            except Exception:
                pass

            conn_res = self.bridge.connect_netcon()
            auto_launched = False
            if not conn_res.get("netcon_connected"):
                if self.bridge.is_cs2_running():
                    raise RuntimeError("检测到 CS2 正在运行但未开启 -netconport 2121，请先关闭 CS2 后重试。")
                with self._lock:
                    self._status["current_label"] = "正在自动启动 CS2 客户端（带同步端口）..."
                lres = self.bridge.launch_cs2_with_netcon()
                if not lres.get("ok"):
                    raise RuntimeError(lres.get("error", "无法启动 CS2"))
                auto_launched = True
                for sec in range(1, 80):
                    with self._lock:
                        if self._stop_flag:
                            return
                        self._status["current_label"] = f"正在等待 CS2 启动就绪 ({sec}s)..."
                    time.sleep(1.0)
                    if self.bridge.connect_netcon().get("netcon_connected"):
                        break
                else:
                    raise RuntimeError("等待 CS2 启动超时")

            need_playdemo = bool(demo_filepath and auto_launched)
            if demo_filepath and not need_playdemo:
                dinfo = self.bridge.send_and_read("demo_info", wait_sec=0.22).get("output", "")
                if "_scout_rec" not in dinfo and map_name not in dinfo:
                    need_playdemo = True
            if need_playdemo:
                with self._lock:
                    self._status["current_label"] = "CS2 已就绪，正在载入 Demo..."
                staged = self.bridge.stage_demo_for_playdemo(demo_filepath)
                self.bridge.send_commands(["exec cs2_scout_record", "demo_ui_mode 0", f'playdemo "{staged}"'], force=True)
                for sec in range(1, 15):
                    with self._lock:
                        if self._stop_flag:
                            return
                        self._status["current_label"] = f"正在等待 CS2 加载地图与 Demo ({sec}/14s)..."
                    time.sleep(1.0)

            self.bridge.send_commands(
                [
                    "exec cs2_scout_record",
                    "sv_cheats 1",
                    "cl_demo_freecam 0",
                    "demo_ui_mode 0",
                    "cl_drawhud 1",
                    "cl_draw_only_deathnotices 1",
                    "sv_grenade_trajectory_time_spectator 6",
                    "spec_autodirector 0",
                    "spec_overview_mode 0",
                ],
                force=True,
            )
            topmost_ok = set_cs2_window_topmost(True)
            time.sleep(0.25)

            # Step 3: Record each player's frame-synchronized 1P POV!
            for idx, role in enumerate(roles[:5], start=1):
                with self._lock:
                    if self._stop_flag:
                        break
                    self._status["current"] = idx + 1
                    self._status["current_label"] = f"[{idx}/{len(roles[:5])}] 正在录制 {role['role_tag']} {role['name']} 第一视角 ({start_sec:.0f}s~{end_sec:.0f}s)..."

                pname = str(role.get("name", f"P{idx}")).replace('"', "")
                sid = str(role.get("steamid", ""))
                safe_p = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in pname)[:16] or f"p{idx}"
                out_p = out_dir / f"{idx:02d}_{role['role_tag']}_{safe_p}_1P.mp4"

                # Warmup pre-lock POV while demo is playing so GSI verifies exact observer_slot
                warmup_tick = max(0, start_tick - 128)
                self.bridge.send_commands(
                    [f"demo_gototick {warmup_tick}", "demo_timescale 1.00", "demo_resume"],
                    force=True,
                )
                time.sleep(0.95)
                self.bridge.switch_to_first_person(steamid=sid, player_name=pname, force=True, retries=4)

                # Pause cleanly on exact start_tick so all 5 POVs start on the exact same frame!
                self.bridge.send_commands([f"demo_gototick {start_tick}", "demo_pause"], force=True)
                time.sleep(0.95)
                self.bridge.send_commands(["spec_mode 5", f"demo_timescale {timescale:.2f}", "demo_resume"], force=True)

                # Clean 1P POV without distracting timestamp popups so teammates focus purely on aim & pathing
                banner = f"[{role['role_tag']}] {pname} ({team}) | {map_name} R{round_num}"
                if self._capture_gdigrab(
                    ffmpeg, enc_args, font_part, "Counter-Strike 2", min(60, fps), rec_wall_dur,
                    banner, out_p,
                    use_desktop_direct=topmost_ok,
                    throw_cues=None,
                ):
                    pov_files.append((pname, out_p))
                    recorded_files.append(out_p)
                    with self._lock:
                        self._status["clips"].append(str(out_p))

            # Release topmost early so desktop returns cleanly while FFmpeg stitches the 6-grid master
            set_cs2_window_topmost(False)
            topmost_ok = False

            # Step 4: Compose 1920x1080 6-Panel Synced Master Video (5x 1P + 2D Radar + bottom role cards)
            six_grid_path = ""
            if include_6grid and pov_files and not self._stop_flag:
                with self._lock:
                    self._status["current"] = len(roles[:5]) + 2
                    self._status["current_label"] = "正在用 FFmpeg 合成 6 宫格同步战术大片 (5人1P + 2D全局)..."
                grid_out = out_dir / f"{map_name}_R{round_num}_{team}_6宫格同步战术大片.mp4"
                role_lines = []
                for role in roles[:5]:
                    lines = [f"{role['role_tag']} · {role['name']}"]
                    u_list = role.get("utilities") or []
                    if u_list:
                        for lu in u_list[:4]:
                            lines.append(f"• {lu['sec']:.1f}s {lu['kind_cn']} ({lu['style']})")
                    else:
                        lines.append("• 开局架枪 / 控图突破")
                    role_lines.append("\n".join(lines))

                side_cn = "进攻方 (T)" if team == "T" else "防守方 (CT)"
                header = f"{map_name.upper()} R{round_num} · {side_cn} 开局战术复刻 ({start_sec:.0f}s ~ {end_sec:.0f}s)"
                if compose_six_grid_master_video(
                    ffmpeg, enc_args, pov_files, radar_file if radar_ok else None,
                    grid_out, header, role_lines, fps=min(30, fps),
                ):
                    six_grid_path = str(grid_out)

            with self._lock:
                self._status["running"] = False
                self._status["done"] = True
                self._status["six_grid_video"] = six_grid_path
                self._status["merged_video"] = six_grid_path or (str(recorded_files[0]) if recorded_files else "")
                self._status["current_label"] = (
                    f"5人战术复刻包已完成（{len(pov_files)} 条独立第一视角"
                    + (" + 1 条 6 宫格同步大片）！" if six_grid_path else "）！")
                )
        except Exception as e:
            with self._lock:
                self._status["running"] = False
                self._status["error"] = str(e)
                self._status["current_label"] = "战术复刻录制中断"
        finally:
            try:
                self.bridge.send_commands(
                    ["cl_demo_freecam 1", "cl_drawhud 1", "cl_draw_only_deathnotices 0"],
                    force=True,
                )
            except Exception:
                pass
            if topmost_ok:
                set_cs2_window_topmost(False)
