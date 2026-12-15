import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


USER_CONFIG_FILENAMES = (
    "config.cfg",
    "autoexec.cfg",
    "cs2_user.cfg",
    "cs2_machine_convars.vcfg",
    "video.txt",
    "cs2_video.txt",
    "user_convars_0_slot0.vcfg",
    "cs2_user_convars_0_slot0.vcfg",
    "cs2_user_keys_0_slot0.vcfg",
    "cs2_user_keys.vcfg",
    "cs2_user_convars.vcfg",
)

USER_CONFIG_GLOBS = (
    "user_convars_0_slot*.vcfg",
    "cs2_user_convars_0_slot*.vcfg",
    "cs2_user_keys*.vcfg",
    "*.vcfg_lastclouded",
)

DEFAULT_RECORDING_CFG = """// CS2 战术复盘台 - 录制专用配置 (cs2_scout_record.cfg)
// 每次启动 CS2 自动录屏时自动加载，不会覆盖你备份的原生游戏配置

spec_autodirector 0
spec_overview_mode 0
spec_show_xray 1
spec_mode 5
tv_nochat 1
cl_showfps 0
cq_netgraph 0
snd_mute_losefocus 0
fps_max 300
// 如需只保留击杀提示隐藏其他 HUD，可取消下面这行注释：
// cl_draw_only_deathnotices 1
"""


class CS2ConfigManager:
    """
    Manages two separated CFG profiles inspired by CS2 Insight's safe backup architecture:
      1. Player Native Game CFG backup & restore (covers Steam userdata/*/730/local/cfg,
         userdata/*/730/remote to prevent Steam Cloud pollution, and game/csgo/cfg).
      2. Persistent Recording CFG (`cs2_scout_record.cfg`) synced to CS2 cfg folder before capture.
    """

    def __init__(self, base_dir: Path, bridge):
        self.base_dir = base_dir
        self.bridge = bridge
        self.profiles_dir = base_dir / "cfg_profiles"
        self.backup_dir = self.profiles_dir / "player_backup"
        self.manifest_path = self.backup_dir / "manifest.json"
        self.state_path = self.backup_dir / "recording_state.json"
        self.recording_cfg_path = self.profiles_dir / "recording_preset.cfg"
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        if not self.recording_cfg_path.exists():
            self.recording_cfg_path.write_text(DEFAULT_RECORDING_CFG, encoding="utf-8")

    def _find_steam_root(self) -> Optional[Path]:
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")
            sp, _ = winreg.QueryValueEx(key, "SteamPath")
            if sp and Path(sp).exists():
                return Path(sp)
        except Exception:
            pass
        for cand in (r"C:\Steam", r"C:\Program Files (x86)\Steam", r"D:\Steam", r"E:\Steam"):
            p = Path(cand)
            if p.exists():
                return p
        return None

    def _collect_player_config_files(self) -> List[Path]:
        found: List[Path] = []
        seen = set()

        def _scan_dir(d: Path):
            if not d.exists() or not d.is_dir():
                return
            for name in USER_CONFIG_FILENAMES:
                f = d / name
                if f.is_file():
                    key = str(f.resolve()).lower()
                    if key not in seen:
                        seen.add(key)
                        found.append(f.resolve())
            for pat in USER_CONFIG_GLOBS:
                for f in d.glob(pat):
                    if f.is_file():
                        key = str(f.resolve()).lower()
                        if key not in seen:
                            seen.add(key)
                            found.append(f.resolve())

        steam_root = self._find_steam_root()
        if steam_root:
            userdata = steam_root / "userdata"
            if userdata.exists():
                for acc_dir in userdata.iterdir():
                    if acc_dir.is_dir() and acc_dir.name.isdigit():
                        _scan_dir(acc_dir / "730" / "local" / "cfg")
                        _scan_dir(acc_dir / "730" / "remote")

        info = self.bridge.find_steam_and_cs2()
        if info.get("cfg_dir"):
            _scan_dir(Path(info["cfg_dir"]))

        return found

    def read_recording_state(self) -> Dict[str, Any]:
        if not self.state_path.is_file():
            return {"status": "idle"}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {"status": "idle"}

    def write_recording_state(self, status: str, message: str = ""):
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "status": status,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "message": message,
        }
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def read_manifest(self) -> Dict[str, Any]:
        if not self.manifest_path.is_file():
            return {}
        try:
            return json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def backup_player_cfg(self, force: bool = False) -> Dict[str, Any]:
        """Backup player's native CS2 configs (local + Steam Cloud remote + csgo/cfg)."""
        st = self.read_recording_state()
        if st.get("status") == "recording" and not force and self.manifest_path.is_file():
            # Do not overwrite clean backup with potentially polluted recording-state config
            m = self.read_manifest()
            return {
                "ok": True,
                "skipped": True,
                "reason": "当前处于待恢复录制态，已保留原有干净备份",
                "count": len(m.get("files", [])),
                "backup_time": m.get("backup_time", ""),
            }

        files = self._collect_player_config_files()
        if not files:
            return {"ok": False, "error": "未检测到 Steam/CS2 玩家配置文件"}

        files_root = self.backup_dir / "files"
        if files_root.exists():
            shutil.rmtree(files_root, ignore_errors=True)
        files_root.mkdir(parents=True, exist_ok=True)

        entries = []
        used_rel = set()
        for src in files:
            parts = src.parts
            acc = "csgo_cfg"
            for i, p in enumerate(parts):
                if p.lower() == "userdata" and i + 1 < len(parts):
                    sub = parts[i + 3] if i + 3 < len(parts) else "local"
                    acc = f"steam_{parts[i + 1]}_{sub}"
                    break
            rel = f"{acc}/{src.name}"
            n = 0
            while rel.lower() in used_rel:
                n += 1
                rel = f"{acc}/{src.stem}_{n}{src.suffix}"
            used_rel.add(rel.lower())

            dst = files_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            entries.append({
                "original": str(src),
                "backup_rel": rel,
                "size": src.stat().st_size,
            })

        manifest = {
            "version": 1,
            "backup_time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "backup_dir": str(self.backup_dir.resolve()),
            "files": entries,
        }
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.manifest_path)

        return {
            "ok": True,
            "count": len(entries),
            "backup_time": manifest["backup_time"],
            "backup_dir": manifest["backup_dir"],
        }

    def restore_player_cfg(self) -> Dict[str, Any]:
        """Restore player's native CS2 configs from backup (requires CS2 closed to avoid overwrite)."""
        if self.bridge.is_cs2_running():
            return {"ok": False, "error": "请先关闭 CS2 客户端再恢复玩家配置，避免被运行中的游戏覆盖"}

        manifest = self.read_manifest()
        entries = manifest.get("files") or []
        if not entries:
            return {"ok": False, "error": "尚未找到玩家配置备份，请先执行一次备份"}

        files_root = self.backup_dir / "files"
        restored = 0
        for item in entries:
            src = files_root / item["backup_rel"]
            dst = Path(item["original"])
            if not src.is_file():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored += 1

        self.write_recording_state("restored", f"已恢复 {restored} 个玩家配置文件")
        return {
            "ok": True,
            "restored": restored,
            "backup_time": manifest.get("backup_time", ""),
        }

    def get_recording_cfg(self) -> str:
        if not self.recording_cfg_path.is_file():
            self.recording_cfg_path.write_text(DEFAULT_RECORDING_CFG, encoding="utf-8")
        return self.recording_cfg_path.read_text(encoding="utf-8")

    def save_recording_cfg(self, content: str, sync_to_cs2: bool = True) -> Dict[str, Any]:
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self.recording_cfg_path.write_text(content, encoding="utf-8")
        cs2_written = ""
        if sync_to_cs2:
            dirs = self.bridge.find_cs2_cfg_dirs()
            if dirs:
                out_p = Path(dirs[0]) / "cs2_scout_record.cfg"
                out_p.write_text(content, encoding="utf-8")
                cs2_written = str(out_p)
        return {
            "ok": True,
            "saved_path": str(self.recording_cfg_path),
            "cs2_cfg_path": cs2_written,
        }

    def get_status(self) -> Dict[str, Any]:
        manifest = self.read_manifest()
        state = self.read_recording_state()
        return {
            "has_backup": bool(manifest.get("files")),
            "backup_count": len(manifest.get("files", [])),
            "backup_time": manifest.get("backup_time", ""),
            "backup_dir": str(self.backup_dir.resolve()),
            "recording_state": state.get("status", "idle"),
            "restore_recommended": state.get("status") == "recording",
            "cs2_running": self.bridge.is_cs2_running(),
            "recording_cfg": self.get_recording_cfg(),
        }
