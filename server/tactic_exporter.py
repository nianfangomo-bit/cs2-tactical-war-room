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
    """Probe and select the first H.264 encoder that actually works on this machine."""
    candidates = [
        ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"],
        ["-c:v", "h264_mf", "-b:v", "4000k", "-pix_fmt", "nv12"],
        ["-c:v", "h264_nvenc", "-preset", "fast", "-pix_fmt", "yuv420p"],
        ["-c:v", "mpeg4", "-q:v", "4"],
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
    Automated unattended tactical video recorder:
    Drives CS2 client via `-netconport` (`demo_gototick`, `spec_player`, `demo_resume/pause`)
    and captures each grenade lineup / duel clip with local `ffmpeg.exe`, burns in a clean
    title banner, and concatenates all clips into one ready-to-share team tactical MP4.
    """

    def __init__(self, bridge, exports_dir: Path):
        self.bridge = bridge
        self.exports_dir = exports_dir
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
        window_title: str = "Counter-Strike 2",
        fps: int = 30,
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
            out_dir = self.exports_dir / f"{map_name}_R{round_num}_{ts_tag}"
            out_dir.mkdir(parents=True, exist_ok=True)

            self._stop_flag = False
            self._status = {
                "running": True,
                "ffmpeg_path": ffmpeg,
                "total": len(clips_spec),
                "current": 0,
                "current_label": "准备连接 CS2...",
                "clips": [],
                "merged_video": "",
                "output_dir": str(out_dir),
                "error": "",
                "done": False,
            }

        t = threading.Thread(
            target=self._run_worker,
            args=(ffmpeg, out_dir, map_name, round_num, clips_spec, window_title, fps, timescale),
            daemon=True,
        )
        self._thread = t
        t.start()
        return {"ok": True, "status": self.get_status()}

    def _run_worker(
        self,
        ffmpeg: str,
        out_dir: Path,
        map_name: str,
        round_num: int,
        clips_spec: List[Dict[str, Any]],
        window_title: str,
        fps: int,
        timescale: float,
    ):
        recorded_files: List[Path] = []
        try:
            # Ensure netcon connected
            conn_res = self.bridge.connect_netcon()
            if not conn_res.get("netcon_connected"):
                raise RuntimeError(
                    f"无法连接 CS2 netcon ({self.bridge.netcon_host}:{self.bridge.netcon_port})，"
                    "请确认 CS2 已加启动项 -netconport 2121 并已载入当前 Demo。"
                )

            for idx, clip in enumerate(clips_spec, start=1):
                with self._lock:
                    if self._stop_flag:
                        break
                    self._status["current"] = idx
                    self._status["current_label"] = clip.get("label", f"片段 #{idx}")

                start_tick = int(clip["start_tick"])
                duration_sec = float(clip.get("duration_sec", 4.8))
                player_name = str(clip.get("player_name", "")).replace('"', "")
                safe_slug = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in clip.get("slug", f"clip_{idx}"))
                out_file = out_dir / f"{idx:02d}_{safe_slug}.mp4"

                # 1. Jump CS2 to start tick, switch POV, pause briefly to settle, then resume
                self.bridge.send_commands(
                    [
                        f"demo_gototick {max(0, start_tick)}",
                        f'spec_player "{player_name}"' if player_name else "",
                        f"demo_timescale {timescale:.2f}",
                        "demo_pause",
                    ],
                    force=True,
                )
                time.sleep(0.9)
                self.bridge.send_command("demo_resume", force=True)

                # 2. Record window (ensure even dimensions + explicit CJK font for fast, crisp Chinese subtitles)
                banner_text = clip.get("banner", f"#{idx} {player_name}").replace(":", " ").replace("'", "").replace("%", "")
                font_opt = find_cjk_fontfile()
                font_part = f"fontfile='{font_opt}':" if font_opt else ""
                vf = (
                    f"scale=trunc(iw/2)*2:trunc(ih/2)*2,"
                    f"drawbox=x=0:y=0:w=iw:h=52:color=black@0.65:t=fill,"
                    f"drawtext={font_part}text='{banner_text}':fontcolor=white:fontsize=24:x=20:y=14"
                )
                record_dur = max(2.0, duration_sec / max(0.25, timescale))
                input_target = f"title={window_title}" if window_title else "desktop"

                enc_args = pick_video_encoder(ffmpeg)
                cmd = [
                    ffmpeg, "-y",
                    "-f", "gdigrab",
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
                    # Fallback to desktop capture if CS2 window title didn't match
                    cmd[cmd.index(input_target)] = "desktop"
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=int(record_dur) + 25)

                self.bridge.send_command("demo_pause", force=True)

                if out_file.exists() and out_file.stat().st_size > 1000:
                    recorded_files.append(out_file)
                    with self._lock:
                        self._status["clips"].append(str(out_file))

            # 3. Concatenate all clips into one team tactical guide MP4
            merged_path = ""
            if recorded_files:
                concat_txt = out_dir / "concat.txt"
                concat_lines = [f"file '{str(p.resolve()).replace(chr(92), '/')}'" for p in recorded_files]
                concat_txt.write_text("\n".join(concat_lines), encoding="utf-8")
                merged_file = out_dir / f"{map_name}_R{round_num}_战术道具合集.mp4"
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
                    merged_path = str(merged_file)

            with self._lock:
                self._status["running"] = False
                self._status["done"] = True
                self._status["merged_video"] = merged_path
                self._status["current_label"] = "批量录制完成！" if recorded_files else "已停止"
        except Exception as e:
            with self._lock:
                self._status["running"] = False
                self._status["error"] = str(e)
                self._status["current_label"] = "录制中断"
