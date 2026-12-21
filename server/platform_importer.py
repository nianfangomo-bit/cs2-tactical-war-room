import bz2
import gzip
import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from cs2_bridge import CS2SyncBridge
    from demo_service import parse_demo_file
except ImportError:  # pragma: no cover - package-relative fallback
    from .cs2_bridge import CS2SyncBridge
    from .demo_service import parse_demo_file


DEMO_EXTENSIONS = (".dem", ".dem.gz", ".dem.bz2", ".zip")

PWA_DEFAULT_DIRS = (
    r"C:\csgodemocache",
    r"D:\csgodemocache",
    r"E:\csgodemocache",
    r"F:\csgodemocache",
)

FIVE_E_DEFAULT_DIRS = (
    r"C:\5EDemocache",
    r"D:\5EDemocache",
    r"E:\5EDemocache",
    r"F:\5EDemocache",
)

LOCAL_DEFAULT_DIRS = (
    r"D:\demo总计",
)

MAP_ALIASES: Dict[str, str] = {
    "mirage": "de_mirage",
    "de_mirage": "de_mirage",
    "荒漠迷城": "de_mirage",
    "inferno": "de_inferno",
    "de_inferno": "de_inferno",
    "炼狱小镇": "de_inferno",
    "dust2": "de_dust2",
    "dust 2": "de_dust2",
    "dust ii": "de_dust2",
    "de_dust2": "de_dust2",
    "炙热沙城": "de_dust2",
    "nuke": "de_nuke",
    "de_nuke": "de_nuke",
    "核子危机": "de_nuke",
    "ancient": "de_ancient",
    "de_ancient": "de_ancient",
    "远古遗迹": "de_ancient",
    "anubis": "de_anubis",
    "de_anubis": "de_anubis",
    "阿努比斯": "de_anubis",
    "overpass": "de_overpass",
    "de_overpass": "de_overpass",
    "死亡游乐园": "de_overpass",
    "vertigo": "de_vertigo",
    "de_vertigo": "de_vertigo",
    "殒命大厦": "de_vertigo",
    "train": "de_train",
    "de_train": "de_train",
    "列车停放站": "de_train",
    "cache": "de_cache",
    "de_cache": "de_cache",
}

KNOWN_MAPS = (
    "de_mirage",
    "de_inferno",
    "de_dust2",
    "de_nuke",
    "de_ancient",
    "de_anubis",
    "de_overpass",
    "de_vertigo",
    "de_train",
    "de_cache",
)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def _mask_secret(secret: str) -> str:
    """Return a non-sensitive masked preview of a secret token."""
    s = str(secret or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}...{s[-4:]}"


def _normalize_map_name(raw: Any) -> str:
    """Normalize map filters and platform map strings to canonical de_* names."""
    txt = str(raw or "").strip().lower()
    if not txt or txt in ("all", "全部", "*"):
        return ""
    if txt in MAP_ALIASES:
        return MAP_ALIASES[txt]
    compact = re.sub(r"[^a-z0-9_]", "", txt)
    if compact in MAP_ALIASES:
        return MAP_ALIASES[compact]
    if f"de_{compact}" in KNOWN_MAPS:
        return f"de_{compact}"
    return txt


def _infer_map_from_filename(filename: str) -> str:
    """Best-effort map inference from a demo filename."""
    low = filename.lower()
    for m in KNOWN_MAPS:
        if m in low:
            return m
    for alias, canonical in MAP_ALIASES.items():
        if len(alias) >= 4 and re.search(rf"(?:^|[_\-\s]){re.escape(alias)}(?:[_\-\.\s]|$)", low):
            return canonical
    return "unknown"


def _demo_stem(filename: str) -> str:
    """Strip demo and archive extensions to get a stable match stem for deduplication."""
    low = Path(filename).name.lower()
    for ext in (".dem.gz", ".dem.bz2", ".dem.zip", ".dem", ".gz", ".bz2", ".zip"):
        if low.endswith(ext):
            low = low[: -len(ext)]
            break
    return low


def _is_demo_filename(filename: str) -> bool:
    low = filename.lower()
    return any(low.endswith(ext) for ext in DEMO_EXTENSIONS)


def _extract_steamid64(text: str) -> str:
    """Extract a 17-digit SteamID64 from a raw ID or Steam community profile URL."""
    s = str(text or "").strip()
    m = re.search(r"(7656119\d{10})", s)
    return m.group(1) if m else ""


def _sanitize_tag(tag: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]", "_", str(tag or "demo"))
    return cleaned.strip("_")[:48] or "demo"


def _format_timestamp(ts: Any) -> str:
    """Format epoch seconds/milliseconds or ISO strings cleanly."""
    if ts is None or ts == "":
        return ""
    if isinstance(ts, (int, float)):
        val = float(ts)
        if val > 1e12:
            val /= 1000.0
        if val > 1e8:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(val))
        return str(ts)
    s = str(ts).strip()
    if s.isdigit():
        return _format_timestamp(int(s))
    return s


def _summarize_parsed_demo(data: Dict[str, Any]) -> Dict[str, Any]:
    """Return a compact metadata summary of a parsed demo dict."""
    return {
        "id": data.get("id", ""),
        "filename": data.get("filename", ""),
        "filepath": data.get("filepath", ""),
        "map_name": data.get("map_name", "unknown"),
        "total_rounds": data.get("total_rounds", 0),
        "final_score": data.get("final_score", {"ct": 0, "t": 0}),
        "players": data.get("players", []),
        "parsed_in_sec": data.get("parsed_in_sec", 0),
    }


class PlatformImportManager:
    """
    Sanctioned Multi-Platform CS2 Demo Importer.

    Supports:
      - Persistent masked auth & directory config (`data/platform_auth.json`)
      - Unified local & cached demo inventory across Perfect World, 5EPlay,
        Valve official replays, custom directories, and `cache/`
      - Perfect World Arena (完美世界竞技平台) & FACEIT Data API v4 queries
        using documented user-provided credentials
      - Background batch download, decompression (.gz/.bz2/.zip), and parsing
    """

    def __init__(
        self,
        base_dir: Optional[Path] = None,
        data_dir: Optional[Path] = None,
        cache_dir: Optional[Path] = None,
        upload_dir: Optional[Path] = None,
        on_demo_ingested=None,
    ):
        self.base_dir = Path(base_dir) if base_dir else Path(__file__).resolve().parent.parent
        self.data_dir = Path(data_dir) if data_dir else (self.base_dir / "data")
        self.cache_dir = Path(cache_dir) if cache_dir else (self.base_dir / "cache")
        self.upload_dir = Path(upload_dir) if upload_dir else (self.base_dir / "uploads")
        self._on_demo_ingested = on_demo_ingested

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)

        self.auth_path = self.data_dir / "platform_auth.json"
        self._lock = threading.Lock()
        self._config: Dict[str, Any] = self._load_config()

        # Cache metadata index keyed by resolved json path -> (mtime_ns, size, meta_dict)
        self._cache_index_lock = threading.Lock()
        self._cache_meta_index: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}

        # Async batch import job state
        self._job_lock = threading.Lock()
        self._job_state: Dict[str, Any] = {
            "running": False,
            "total": 0,
            "current": 0,
            "current_label": "",
            "imported_demo_ids": [],
            "imported_demos": [],
            "errors": [],
            "done": False,
        }

        # Real-time local cache auto-watcher (Perfect World / 5E / Valve replays)
        self._watch_lock = threading.Lock()
        self._watch_thread: Optional[threading.Thread] = None
        self._watch_stop = threading.Event()
        self._watch_baseline_paths: set = set()
        self._watch_pending: Dict[str, Tuple[int, int, int]] = {}  # path -> (size, mtime_ns, stable_hits)
        self._watch_recent: List[Dict[str, Any]] = []
        self._watch_last_error: str = ""
        self._watch_parsing_file: str = ""

    # ------------------------------------------------------------------
    # 1. Persistent Auth & Settings
    # ------------------------------------------------------------------

    def _default_config(self) -> Dict[str, Any]:
        return {
            "pwa_token": "",
            "pwa_steamid": "",
            "faceit_api_key": "",
            "custom_dirs": [],
            "pwa_cache_dir": "",
            "fivee_cache_dir": "",
            "auto_watch": True,
        }

    def _load_config(self) -> Dict[str, Any]:
        cfg = self._default_config()
        if not self.auth_path.is_file():
            return cfg
        try:
            raw = json.loads(self.auth_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in cfg:
                    if key in raw and raw[key] is not None:
                        cfg[key] = raw[key]
        except Exception:
            pass
        if not isinstance(cfg.get("custom_dirs"), list):
            cfg["custom_dirs"] = []
        return cfg

    def _detect_first_existing_dir(self, candidates: Tuple[str, ...], fallback: str) -> str:
        for d in candidates:
            if Path(d).exists():
                return d
        return fallback

    def get_config(self, masked: bool = True) -> Dict[str, Any]:
        """Return saved platform config; sensitive tokens are masked by default."""
        with self._lock:
            cfg = dict(self._config)
            custom_dirs = list(cfg.get("custom_dirs") or [])

        pwa_token = str(cfg.get("pwa_token") or "").strip()
        faceit_key = str(cfg.get("faceit_api_key") or "").strip()
        pwa_cache_dir = str(cfg.get("pwa_cache_dir") or "").strip() or self._detect_first_existing_dir(
            PWA_DEFAULT_DIRS, PWA_DEFAULT_DIRS[0]
        )
        fivee_cache_dir = str(cfg.get("fivee_cache_dir") or "").strip() or self._detect_first_existing_dir(
            FIVE_E_DEFAULT_DIRS, FIVE_E_DEFAULT_DIRS[0]
        )

        result: Dict[str, Any] = {
            "has_pwa_token": bool(pwa_token),
            "pwa_token_masked": _mask_secret(pwa_token),
            "pwa_steamid": str(cfg.get("pwa_steamid") or "").strip(),
            "has_faceit_key": bool(faceit_key),
            "faceit_key_masked": _mask_secret(faceit_key),
            "custom_dirs": custom_dirs,
            "pwa_cache_dir": pwa_cache_dir,
            "fivee_cache_dir": fivee_cache_dir,
            "auto_watch": bool(cfg.get("auto_watch", True)),
        }
        if not masked:
            result["pwa_token"] = pwa_token
            result["faceit_api_key"] = faceit_key
        return result

    def save_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Atomically persist platform auth tokens and custom scan directories."""
        if not isinstance(payload, dict):
            raise ValueError("配置 payload 必须为 JSON 对象")

        with self._lock:
            updated = dict(self._config)

            if "pwa_token" in payload and payload["pwa_token"] is not None:
                updated["pwa_token"] = str(payload["pwa_token"]).strip()
            if payload.get("clear_pwa_token"):
                updated["pwa_token"] = ""

            if "pwa_steamid" in payload and payload["pwa_steamid"] is not None:
                raw_sid = str(payload["pwa_steamid"]).strip()
                updated["pwa_steamid"] = _extract_steamid64(raw_sid) or raw_sid

            if "faceit_api_key" in payload and payload["faceit_api_key"] is not None:
                updated["faceit_api_key"] = str(payload["faceit_api_key"]).strip()
            if payload.get("clear_faceit_key"):
                updated["faceit_api_key"] = ""

            if "pwa_cache_dir" in payload and payload["pwa_cache_dir"] is not None:
                updated["pwa_cache_dir"] = str(payload["pwa_cache_dir"]).strip()

            if "fivee_cache_dir" in payload and payload["fivee_cache_dir"] is not None:
                updated["fivee_cache_dir"] = str(payload["fivee_cache_dir"]).strip()

            if "auto_watch" in payload and payload["auto_watch"] is not None:
                updated["auto_watch"] = bool(payload["auto_watch"])

            if "custom_dirs" in payload and payload["custom_dirs"] is not None:
                raw_dirs = payload["custom_dirs"]
                if isinstance(raw_dirs, str):
                    raw_dirs = [line.strip() for line in re.split(r"[\r\n;]+", raw_dirs)]
                cleaned_dirs: List[str] = []
                seen = set()
                for d in raw_dirs:
                    ds = str(d or "").strip()
                    if ds and ds.lower() not in seen:
                        seen.add(ds.lower())
                        cleaned_dirs.append(ds)
                updated["custom_dirs"] = cleaned_dirs

            tmp_path = self.auth_path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp_path, self.auth_path)
            self._config = updated

        return self.get_config(masked=True)

    # ------------------------------------------------------------------
    # 2. Local & Cached Inventory
    # ------------------------------------------------------------------

    def _read_cache_metadata(self) -> List[Dict[str, Any]]:
        """Read lightweight metadata from all cached JSON files in `cache/`."""
        if not self.cache_dir.is_dir():
            return []

        items: List[Dict[str, Any]] = []
        active_keys = set()

        for json_file in self.cache_dir.glob("*.json"):
            try:
                st = json_file.stat()
            except OSError:
                continue

            key = str(json_file.resolve())
            active_keys.add(key)

            with self._cache_index_lock:
                cached_entry = self._cache_meta_index.get(key)
                if cached_entry and cached_entry[0] == st.st_mtime_ns and cached_entry[1] == st.st_size:
                    items.append(cached_entry[2])
                    continue

            try:
                data = json.loads(json_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, dict) or not data.get("id"):
                continue

            players_clean = [
                {
                    "steamid": str(p.get("steamid", "")).strip(),
                    "name": str(p.get("name", "")).strip(),
                }
                for p in (data.get("players") or [])
                if isinstance(p, dict)
            ]
            filename = str(data.get("filename") or f"{data['id']}.dem")
            meta = {
                "demo_id": str(data.get("id") or json_file.stem),
                "filename": filename,
                "filepath": str(data.get("filepath") or str(json_file.resolve())),
                "cache_file": str(json_file.resolve()),
                "stem": _demo_stem(filename),
                "map_name": str(data.get("map_name") or "unknown"),
                "players": players_clean,
                "final_score": data.get("final_score"),
                "total_rounds": data.get("total_rounds", 0),
                "size_mb": round(st.st_size / (1024 * 1024), 1),
                "mtime": int(st.st_mtime),
            }
            with self._cache_index_lock:
                self._cache_meta_index[key] = (st.st_mtime_ns, st.st_size, meta)
            items.append(meta)

        with self._cache_index_lock:
            stale = [k for k in self._cache_meta_index if k not in active_keys]
            for k in stale:
                self._cache_meta_index.pop(k, None)

        return items

    def _resolve_steamid_from_cache(self, nickname: str) -> str:
        """Resolve a player's SteamID64 by nickname from cached demos."""
        q = str(nickname or "").strip().lower()
        if not q:
            return ""

        exact_counts: Dict[str, int] = {}
        partial_counts: Dict[str, int] = {}

        for meta in self._read_cache_metadata():
            for p in meta.get("players", []):
                pname = str(p.get("name") or "").strip().lower()
                sid = str(p.get("steamid") or "").strip()
                if not sid or not pname:
                    continue
                if pname == q:
                    exact_counts[sid] = exact_counts.get(sid, 0) + 1
                elif q in pname:
                    partial_counts[sid] = partial_counts.get(sid, 0) + 1

        if exact_counts:
            return max(exact_counts.items(), key=lambda kv: kv[1])[0]
        if partial_counts:
            return max(partial_counts.items(), key=lambda kv: kv[1])[0]
        return ""

    def _iter_demo_files(self, root_dir: Path, max_depth: int = 2) -> List[Path]:
        """Safely scan a directory up to `max_depth` levels for demo/archive files."""
        if not root_dir.exists() or not root_dir.is_dir():
            return []

        results: List[Path] = []
        root_depth = len(root_dir.parts)
        try:
            for dirpath, dirnames, filenames in os.walk(root_dir):
                cur = Path(dirpath)
                if len(cur.parts) - root_depth >= max_depth:
                    dirnames[:] = []
                for fn in filenames:
                    if _is_demo_filename(fn):
                        results.append(cur / fn)
        except Exception:
            pass
        return results

    def _build_scan_dirs(self) -> List[Tuple[str, Path]]:
        """Collect all platform local directories paired with their Chinese source tag."""
        cfg = self.get_config(masked=True)
        dirs: List[Tuple[str, Path]] = []

        # Perfect World Arena default dirs
        if cfg.get("pwa_cache_dir"):
            dirs.append(("完美本地缓存", Path(cfg["pwa_cache_dir"])))
        for d in PWA_DEFAULT_DIRS:
            dirs.append(("完美本地缓存", Path(d)))

        # 5EPlay default dirs
        if cfg.get("fivee_cache_dir"):
            dirs.append(("5E本地缓存", Path(cfg["fivee_cache_dir"])))
        for d in FIVE_E_DEFAULT_DIRS:
            dirs.append(("5E本地缓存", Path(d)))

        # Valve CS2 official replays
        try:
            cs2_info = CS2SyncBridge.find_steam_and_cs2()
            csgo_dir = cs2_info.get("csgo_dir")
            if csgo_dir:
                dirs.append(("官匹回放", Path(csgo_dir) / "replays"))
        except Exception:
            pass

        # General local directories & uploads
        for d in LOCAL_DEFAULT_DIRS:
            dirs.append(("本地导入", Path(d)))
        dirs.append(("本地导入", self.upload_dir))

        for d in cfg.get("custom_dirs") or []:
            low = d.lower()
            if "csgodemocache" in low:
                tag = "完美本地缓存"
            elif "5edemocache" in low:
                tag = "5E本地缓存"
            else:
                tag = "本地导入"
            dirs.append((tag, Path(d)))

        # Deduplicate scan directories by resolved path while preserving priority
        unique: List[Tuple[str, Path]] = []
        seen_paths = set()
        for tag, path_obj in dirs:
            try:
                norm = str(path_obj.resolve()).lower()
            except Exception:
                norm = str(path_obj).lower()
            if norm not in seen_paths:
                seen_paths.add(norm)
                unique.append((tag, path_obj))
        return unique

    def scan_all_sources(self, map_filter: str = "ALL", query: str = "") -> List[Dict[str, Any]]:
        """
        Scan local platform cache folders, Valve replays, user folders, and parsed cache JSONs.
        Deduplicates identical matches by filename stem so demos on unplugged drives stay discoverable.
        """
        cache_entries = self._read_cache_metadata()
        cache_by_stem: Dict[str, Dict[str, Any]] = {}
        cache_by_path: Dict[str, Dict[str, Any]] = {}
        for cm in cache_entries:
            if cm["stem"] and cm["stem"] not in cache_by_stem:
                cache_by_stem[cm["stem"]] = cm
            if cm["filepath"]:
                cache_by_path[cm["filepath"].lower()] = cm

        seen_stems = set()
        seen_paths = set()
        matched_cache_ids = set()
        items: List[Dict[str, Any]] = []

        for source_tag, root_dir in self._build_scan_dirs():
            max_depth = 3 if root_dir == self.upload_dir else 2
            for file_path in self._iter_demo_files(root_dir, max_depth=max_depth):
                try:
                    resolved = str(file_path.resolve())
                    st = file_path.stat()
                except OSError:
                    continue

                stem = _demo_stem(file_path.name)
                if resolved.lower() in seen_paths or (stem and stem in seen_stems):
                    continue

                seen_paths.add(resolved.lower())
                if stem:
                    seen_stems.add(stem)

                cached = cache_by_path.get(resolved.lower()) or cache_by_stem.get(stem)
                if cached:
                    matched_cache_ids.add(cached["demo_id"])

                map_name = cached["map_name"] if cached else _infer_map_from_filename(file_path.name)
                items.append({
                    "name": file_path.name,
                    "filename": file_path.name,
                    "filepath": resolved,
                    "source": source_tag,
                    "map_name": map_name,
                    "size_mb": round(st.st_size / (1024 * 1024), 1),
                    "mtime": int(st.st_mtime),
                    "demo_id": cached["demo_id"] if cached else "",
                    "cached": bool(cached),
                    "players": cached["players"] if cached else [],
                    "final_score": cached.get("final_score") if cached else None,
                    "total_rounds": cached.get("total_rounds", 0) if cached else 0,
                })

        # Add cached demos whose source files aren't currently present on mounted drives
        for cm in cache_entries:
            if cm["demo_id"] in matched_cache_ids:
                continue
            if cm["stem"] and cm["stem"] in seen_stems:
                continue
            if cm["stem"]:
                seen_stems.add(cm["stem"])
            items.append({
                "name": cm["filename"],
                "filename": cm["filename"],
                "filepath": cm["filepath"],
                "cache_file": cm["cache_file"],
                "source": "已解析缓存",
                "map_name": cm["map_name"],
                "size_mb": cm["size_mb"],
                "mtime": cm["mtime"],
                "demo_id": cm["demo_id"],
                "cached": True,
                "players": cm["players"],
                "final_score": cm.get("final_score"),
                "total_rounds": cm.get("total_rounds", 0),
            })

        # Apply map and query filters
        norm_map = _normalize_map_name(map_filter)
        q_low = str(query or "").strip().lower()
        q_sid = _extract_steamid64(query)

        filtered: List[Dict[str, Any]] = []
        for item in items:
            if norm_map:
                item_map = _normalize_map_name(item.get("map_name", ""))
                if item_map != norm_map and norm_map not in item_map:
                    continue

            if q_low:
                haystack = " ".join([
                    str(item.get("filename", "")),
                    str(item.get("filepath", "")),
                    str(item.get("demo_id", "")),
                    str(item.get("source", "")),
                ]).lower()
                player_match = any(
                    q_low in str(p.get("name", "")).lower()
                    or q_low in str(p.get("steamid", "")).lower()
                    or (q_sid and q_sid == str(p.get("steamid", "")))
                    for p in (item.get("players") or [])
                )
                if q_low not in haystack and (not q_sid or q_sid not in haystack) and not player_match:
                    continue

            filtered.append(item)

        filtered.sort(key=lambda x: x.get("mtime", 0), reverse=True)
        return filtered

    # ------------------------------------------------------------------
    # 3. HTTP Helpers & Player Target Resolution
    # ------------------------------------------------------------------

    def _http_json(
        self,
        url: str,
        method: str = "GET",
        headers: Optional[Dict[str, str]] = None,
        body: Optional[Dict[str, Any]] = None,
        timeout: int = 15,
    ) -> Tuple[int, Any]:
        req_headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}
        if headers:
            req_headers.update(headers)

        data_bytes = None
        if body is not None:
            data_bytes = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")

        req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            try:
                parsed = json.loads(raw) if raw.strip() else {"message": exc.reason}
            except Exception:
                parsed = {"message": raw or str(exc.reason)}
            return exc.code, parsed

    def _resolve_steam_vanity(self, vanity: str) -> str:
        """Resolve a Steam community /id/<vanity> URL via public XML endpoint."""
        url = f"https://steamcommunity.com/id/{urllib.parse.quote(vanity)}/?xml=1"
        req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                xml_txt = resp.read().decode("utf-8", errors="ignore")
            m = re.search(r"<steamID64>(\d{17})</steamID64>", xml_txt)
            return m.group(1) if m else ""
        except Exception:
            return ""

    def _resolve_target_steamid(self, query: str) -> Tuple[str, str]:
        """
        Resolve SteamID64 from a raw ID, Steam profile URL, or cached player nickname.
        Returns `(steamid64, resolved_via)`.
        """
        q = str(query or "").strip()
        if not q:
            return "", ""

        direct = _extract_steamid64(q)
        if direct:
            return direct, "direct"

        vanity_match = re.search(r"steamcommunity\.com/id/([^/?#]+)", q, re.IGNORECASE)
        if vanity_match:
            vanity = vanity_match.group(1)
            sid = self._resolve_steam_vanity(vanity)
            if sid:
                return sid, "steam_vanity"
            cached_sid = self._resolve_steamid_from_cache(vanity)
            if cached_sid:
                return cached_sid, "local_cache"
            return "", ""

        cached_sid = self._resolve_steamid_from_cache(q)
        if cached_sid:
            return cached_sid, "local_cache"
        return "", ""

    # ------------------------------------------------------------------
    # 4. Perfect World Arena (完美世界竞技平台) Connector
    # ------------------------------------------------------------------

    def _fetch_pwa_detail_demo_url(
        self, match_id: str, my_sid: str, headers: Dict[str, str]
    ) -> str:
        if not match_id:
            return ""
        try:
            status, payload = self._http_json(
                "https://api.wmpvp.com/api/csgo/home/pvp/detailStats",
                method="POST",
                headers=headers,
                body={"matchId": match_id, "mySteamId": my_sid},
                timeout=10,
            )
            if status != 200 or not isinstance(payload, dict):
                return ""
            data = payload.get("data") or payload.get("result") or {}
            if isinstance(data, dict):
                base = data.get("baseInfo") or data.get("matchInfo") or data
                if isinstance(base, dict):
                    return str(base.get("demoUrl") or base.get("demo_url") or base.get("replayUrl") or "").strip()
        except Exception:
            pass
        return ""

    def query_pwa_matches(
        self, query: str, map_filter: str = "ALL", limit: int = 10
    ) -> Dict[str, Any]:
        """Query Perfect World Arena match history using the user's accessToken."""
        limit = max(1, min(30, int(limit or 10)))
        cfg = self.get_config(masked=False)
        raw_token = str(cfg.get("pwa_token", "") or "").strip()
        if raw_token.lower().startswith("bearer "):
            raw_token = raw_token[7:].strip()
        # Allow pasting either a bare token or a Cookie string containing access_token / steam_cn_token
        token = raw_token
        cookie_hdr = ""
        if "=" in raw_token and (";" in raw_token or "token" in raw_token.lower()):
            cookie_hdr = raw_token
            m_tk = re.search(r"(?:access_token|steam_cn_token|token)\s*=\s*([^;\s]+)", raw_token, re.IGNORECASE)
            if m_tk:
                token = m_tk.group(1).strip()
        elif token:
            cookie_hdr = f"access_token={token}; steam_cn_token={token}; token={token}"
        my_sid = cfg.get("pwa_steamid", "")

        target_sid, resolved_via = self._resolve_target_steamid(query)
        if not target_sid and not str(query or "").strip() and my_sid:
            target_sid, resolved_via = my_sid, "self_config"

        local_query = target_sid or query
        local_matches = self.scan_all_sources(map_filter=map_filter, query=local_query)
        if not local_matches and target_sid and query and target_sid != query:
            local_matches = self.scan_all_sources(map_filter=map_filter, query=query)

        if not token:
            return {
                "ok": False,
                "platform": "pwa",
                "needs_auth": True,
                "target_steamid": target_sid,
                "resolved_via": resolved_via,
                "error": "请先填写你的完美平台 accessToken（或直接点击「扫描本机所有平台 Demo」读取 C:\\csgodemocache）",
                "local_matches": local_matches,
            }

        if not target_sid:
            return {
                "ok": False,
                "platform": "pwa",
                "target_steamid": "",
                "error": f"未能从本机缓存解析出「{query}」的 SteamID64，请直接输入 17 位 SteamID64（7656119...）或 Steam 主页链接。",
                "local_matches": local_matches,
            }

        headers = {
            "accessToken": token,
            "token": token,
            "appversion": "3.5.4.172",
            "platform": "android",
            "User-Agent": DEFAULT_USER_AGENT,
        }
        if cookie_hdr:
            headers["Cookie"] = cookie_hdr
        req_body = {
            "toSteamId": target_sid,
            "mySteamId": my_sid or target_sid,
            "csgoSeasonId": "",
            "pvpType": -1,
            "page": 1,
            "pageSize": 30,
        }

        try:
            status, payload = self._http_json(
                "https://api.wmpvp.com/api/csgo/home/match/list",
                method="POST",
                headers=headers,
                body=req_body,
                timeout=15,
            )
        except Exception as exc:
            return {
                "ok": False,
                "platform": "pwa",
                "target_steamid": target_sid,
                "error": f"连接完美平台接口失败（{exc}）。请检查网络，或直接将 .dem 放入 C:\\csgodemocache 后使用本机扫描。",
                "local_matches": local_matches,
            }

        if status in (401, 403):
            return {
                "ok": False,
                "platform": "pwa",
                "needs_auth": True,
                "target_steamid": target_sid,
                "error": "完美平台 accessToken 已过期或无权限，请从已登录浏览器/客户端重新复制 accessToken 并保存，或将 .dem 放入 C:\\csgodemocache。",
                "local_matches": local_matches,
            }

        if status >= 400 or not isinstance(payload, dict):
            msg = payload.get("message") or payload.get("errorMessage") if isinstance(payload, dict) else str(status)
            return {
                "ok": False,
                "platform": "pwa",
                "target_steamid": target_sid,
                "error": f"完美平台返回异常 ({status}: {msg})。可尝试重新粘贴 accessToken 或改用本机 C:\\csgodemocache 扫描。",
                "local_matches": local_matches,
            }

        code = payload.get("statusCode", payload.get("code", 0))
        if code not in (0, 200, None, "0", "200"):
            err_msg = payload.get("errorMessage") or payload.get("message") or f"code={code}"
            needs_reauth = any(k in str(err_msg).lower() for k in ("token", "auth", "登录", "过期", "失效"))
            return {
                "ok": False,
                "platform": "pwa",
                "needs_auth": needs_reauth,
                "target_steamid": target_sid,
                "error": f"完美平台接口提示：{err_msg}。如 Token 已过期请重新粘贴，或直接将 .dem 放入 C:\\csgodemocache。",
                "local_matches": local_matches,
            }

        data_node = payload.get("data") or payload.get("result") or {}
        if isinstance(data_node, list):
            raw_matches = data_node
        elif isinstance(data_node, dict):
            raw_matches = (
                data_node.get("matchList")
                or data_node.get("list")
                or data_node.get("matches")
                or []
            )
        else:
            raw_matches = []

        norm_filter = _normalize_map_name(map_filter)
        matches: List[Dict[str, Any]] = []
        for m in raw_matches:
            if not isinstance(m, dict):
                continue
            raw_map = m.get("mapName") or m.get("map") or m.get("mapEnName") or ""
            norm_map = _normalize_map_name(raw_map)
            if norm_filter and norm_map != norm_filter:
                continue

            match_id = str(m.get("matchId") or m.get("id") or "").strip()
            score = m.get("score")
            if not score and ("team1Score" in m or "team2Score" in m):
                score = f"{m.get('team1Score', 0)}:{m.get('team2Score', 0)}"
            elif not score and ("myScore" in m or "enemyScore" in m):
                score = f"{m.get('myScore', 0)}:{m.get('enemyScore', 0)}"

            demo_url = str(m.get("demoUrl") or m.get("demo_url") or m.get("replayUrl") or "").strip()
            if not demo_url and match_id:
                demo_url = self._fetch_pwa_detail_demo_url(match_id, my_sid or target_sid, headers)

            matches.append({
                "match_id": match_id,
                "map_name": norm_map or str(raw_map),
                "score": str(score or "-"),
                "time": _format_timestamp(m.get("endTime") or m.get("startTime") or m.get("createTime") or m.get("matchTime")),
                "demo_url": demo_url,
                "platform": "pwa",
            })
            if len(matches) >= limit:
                break

        return {
            "ok": True,
            "platform": "pwa",
            "target_steamid": target_sid,
            "resolved_via": resolved_via,
            "matches": matches,
            "local_matches": local_matches,
        }

    # ------------------------------------------------------------------
    # 5. FACEIT Official Data API v4 Connector
    # ------------------------------------------------------------------

    def query_faceit_matches(
        self, query: str, map_filter: str = "ALL", limit: int = 10
    ) -> Dict[str, Any]:
        """Query FACEIT CS2 match history using the user's FACEIT Data API v4 key."""
        limit = max(1, min(30, int(limit or 10)))
        cfg = self.get_config(masked=False)
        api_key = cfg.get("faceit_api_key", "")
        local_matches = self.scan_all_sources(map_filter=map_filter, query=query)

        if not api_key:
            return {
                "ok": False,
                "platform": "faceit",
                "needs_auth": True,
                "error": "请先填写 FACEIT Data API Key（免费申请于 developers.faceit.com）",
                "local_matches": local_matches,
            }

        q = str(query or "").strip()
        if not q:
            return {
                "ok": False,
                "platform": "faceit",
                "error": "请输入 FACEIT 玩家昵称、SteamID64 或 Steam 主页链接。",
                "local_matches": local_matches,
            }

        headers = {"Authorization": f"Bearer {api_key}"}
        sid = _extract_steamid64(q)
        if not sid:
            vanity_match = re.search(r"steamcommunity\.com/id/([^/?#]+)", q, re.IGNORECASE)
            if vanity_match:
                sid = self._resolve_steam_vanity(vanity_match.group(1)) or self._resolve_steamid_from_cache(vanity_match.group(1))

        player_data: Optional[Dict[str, Any]] = None
        last_status = 0
        last_err: Any = {}

        try:
            lookup_urls: List[str] = []
            if sid:
                lookup_urls.append(f"https://open.faceit.com/data/v4/players?game=cs2&game_player_id={urllib.parse.quote(sid)}")
                lookup_urls.append(f"https://open.faceit.com/data/v4/players?game=csgo&game_player_id={urllib.parse.quote(sid)}")
            else:
                lookup_urls.append(f"https://open.faceit.com/data/v4/players?nickname={urllib.parse.quote(q)}")
                cached_sid = self._resolve_steamid_from_cache(q)
                if cached_sid:
                    lookup_urls.append(
                        f"https://open.faceit.com/data/v4/players?game=cs2&game_player_id={urllib.parse.quote(cached_sid)}"
                    )

            for url in lookup_urls:
                st, body = self._http_json(url, headers=headers, timeout=15)
                last_status, last_err = st, body
                if st == 200 and isinstance(body, dict) and body.get("player_id"):
                    player_data = body
                    break
                if st in (401, 403):
                    return {
                        "ok": False,
                        "platform": "faceit",
                        "needs_auth": True,
                        "error": "FACEIT API Key 无效或权限不足，请检查在 developers.faceit.com 申请的 Server/Client API Key。",
                        "local_matches": local_matches,
                    }
        except Exception as exc:
            return {
                "ok": False,
                "platform": "faceit",
                "error": f"请求 FACEIT 玩家信息失败：{exc}",
                "local_matches": local_matches,
            }

        if not player_data:
            msg = last_err.get("message") if isinstance(last_err, dict) else str(last_status)
            return {
                "ok": False,
                "platform": "faceit",
                "error": f"未在 FACEIT 找到玩家「{q}」（{last_status}: {msg}）。",
                "local_matches": local_matches,
            }

        player_id = player_data["player_id"]
        try:
            st, hist = self._http_json(
                f"https://open.faceit.com/data/v4/players/{urllib.parse.quote(player_id)}/history?game=cs2&limit=30",
                headers=headers,
                timeout=15,
            )
            if st != 200 or not isinstance(hist, dict):
                return {
                    "ok": False,
                    "platform": "faceit",
                    "error": f"获取 FACEIT 对局历史失败（HTTP {st}）。",
                    "local_matches": local_matches,
                }
        except Exception as exc:
            return {
                "ok": False,
                "platform": "faceit",
                "error": f"获取 FACEIT 对局历史失败：{exc}",
                "local_matches": local_matches,
            }

        norm_filter = _normalize_map_name(map_filter)
        matches: List[Dict[str, Any]] = []

        for item in hist.get("items") or []:
            if not isinstance(item, dict):
                continue
            match_id = str(item.get("match_id") or "").strip()
            if not match_id:
                continue

            # Fetch match details for map pick & demo_url
            detail: Dict[str, Any] = {}
            try:
                dst, dbody = self._http_json(
                    f"https://open.faceit.com/data/v4/matches/{urllib.parse.quote(match_id)}",
                    headers=headers,
                    timeout=12,
                )
                if dst == 200 and isinstance(dbody, dict):
                    detail = dbody
            except Exception:
                detail = {}

            raw_map = ""
            voting = detail.get("voting") or {}
            if isinstance(voting, dict):
                mp = voting.get("map") or {}
                picks = mp.get("pick") if isinstance(mp, dict) else []
                if isinstance(picks, list) and picks:
                    raw_map = str(picks[0])

            norm_map = _normalize_map_name(raw_map)
            if norm_filter and norm_map != norm_filter:
                continue

            demo_urls = detail.get("demo_url") or item.get("demo_url") or []
            if isinstance(demo_urls, list):
                demo_url = str(demo_urls[0]).strip() if demo_urls else ""
            else:
                demo_url = str(demo_urls).strip()

            results = detail.get("results") or item.get("results") or {}
            score_map = results.get("score") if isinstance(results, dict) else {}
            if isinstance(score_map, dict) and ("faction1" in score_map or "faction2" in score_map):
                score_str = f"{score_map.get('faction1', 0)}:{score_map.get('faction2', 0)}"
            else:
                score_str = "-"

            matches.append({
                "match_id": match_id,
                "map_name": norm_map or raw_map or "unknown",
                "score": score_str,
                "time": _format_timestamp(detail.get("finished_at") or item.get("finished_at") or item.get("started_at")),
                "demo_url": demo_url,
                "competition_name": detail.get("competition_name") or item.get("competition_name") or "FACEIT CS2",
                "platform": "faceit",
            })
            if len(matches) >= limit:
                break

        return {
            "ok": True,
            "platform": "faceit",
            "player_id": player_id,
            "nickname": player_data.get("nickname", q),
            "matches": matches,
            "local_matches": local_matches,
        }

    # ------------------------------------------------------------------
    # 6. Async Batch Download + Decompress + Parse Job
    # ------------------------------------------------------------------

    def get_job_status(self) -> Dict[str, Any]:
        """Return a thread-safe snapshot of the current batch import job."""
        with self._job_lock:
            return {
                "running": self._job_state["running"],
                "total": self._job_state["total"],
                "current": self._job_state["current"],
                "current_label": self._job_state["current_label"],
                "imported_demo_ids": list(self._job_state["imported_demo_ids"]),
                "imported_demos": list(self._job_state["imported_demos"]),
                "errors": list(self._job_state["errors"]),
                "done": self._job_state["done"],
            }

    def _update_job(self, **kwargs):
        with self._job_lock:
            self._job_state.update(kwargs)

    def _decompress_if_needed(self, src_path: Path, work_dir: Path) -> Path:
        """Decompress .gz, .bz2, or .zip into a .dem file in `work_dir`."""
        name_low = src_path.name.lower()
        if name_low.endswith(".dem"):
            return src_path

        work_dir.mkdir(parents=True, exist_ok=True)
        stem = _demo_stem(src_path.name) or "imported_demo"
        out_dem = work_dir / f"{stem}.dem"

        if name_low.endswith(".gz"):
            with gzip.open(src_path, "rb") as fin, out_dem.open("wb") as fout:
                shutil.copyfileobj(fin, fout, length=1024 * 256)
            return out_dem

        if name_low.endswith(".bz2"):
            with bz2.open(src_path, "rb") as fin, out_dem.open("wb") as fout:
                shutil.copyfileobj(fin, fout, length=1024 * 256)
            return out_dem

        if name_low.endswith(".zip"):
            with zipfile.ZipFile(src_path, "r") as zf:
                dem_members = [m for m in zf.infolist() if not m.is_dir() and m.filename.lower().endswith(".dem")]
                if not dem_members:
                    raise ValueError(f"ZIP 压缩包内未找到 .dem 文件: {src_path.name}")
                member = dem_members[0]
                safe_name = Path(member.filename).name
                if not safe_name.lower().endswith(".dem"):
                    safe_name = f"{stem}.dem"
                extracted_path = work_dir / safe_name
                with zf.open(member, "r") as fin, extracted_path.open("wb") as fout:
                    shutil.copyfileobj(fin, fout, length=1024 * 256)
            return extracted_path

        raise ValueError(f"不支持的 Demo 文件格式: {src_path.name}")

    def _get_faceit_signed_url(self, resource_url: str, api_key: str) -> str:
        """Exchange a FACEIT demo resource_url for a signed download URL."""
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        st, payload = self._http_json(
            "https://api.faceit.com/download/v2/demos/download",
            method="POST",
            headers=headers,
            body={"resource_url": resource_url},
            timeout=15,
        )
        if st >= 400 or not isinstance(payload, dict):
            raise RuntimeError(f"FACEIT 签名下载链接申请失败 (HTTP {st})")
        inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
        signed = str(inner.get("download_url") or payload.get("download_url") or "").strip()
        if not signed:
            raise RuntimeError("FACEIT 签名接口未返回 download_url")
        return signed

    def _download_url_to_file(
        self,
        url: str,
        dest_dir: Path,
        filename_hint: str = "",
        platform: str = "",
        headers: Optional[Dict[str, str]] = None,
    ) -> Path:
        """Stream a demo URL to `dest_dir`, supporting FACEIT signed URL fallback on 403."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        cfg = self.get_config(masked=False)

        req_headers: Dict[str, str] = {"User-Agent": DEFAULT_USER_AGENT}
        if headers and isinstance(headers, dict):
            req_headers.update({str(k): str(v) for k, v in headers.items()})
        if platform == "pwa" and cfg.get("pwa_token") and "accessToken" not in req_headers:
            req_headers["accessToken"] = cfg["pwa_token"]

        def _do_download(target_url: str, hdrs: Dict[str, str]) -> Path:
            req = urllib.request.Request(target_url, headers=hdrs, method="GET")
            with urllib.request.urlopen(req, timeout=120) as resp:
                fname = filename_hint
                if not fname:
                    cd = resp.headers.get("Content-Disposition", "")
                    m_cd = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd, re.IGNORECASE)
                    if m_cd:
                        fname = Path(urllib.parse.unquote(m_cd.group(1))).name
                if not fname:
                    url_path = urllib.parse.urlparse(target_url).path
                    fname = Path(urllib.parse.unquote(url_path)).name
                if not fname:
                    fname = f"demo_{hashlib.md5(target_url.encode('utf-8')).hexdigest()[:10]}.dem"

                fname = re.sub(r'[<>:"/\\|?*]', "_", fname)
                first_chunk = resp.read(64 * 1024)
                if not _is_demo_filename(fname):
                    if first_chunk.startswith(b"\x1f\x8b"):
                        fname += ".dem.gz"
                    elif first_chunk.startswith(b"BZh"):
                        fname += ".dem.bz2"
                    elif first_chunk.startswith(b"PK\x03\x04"):
                        fname += ".zip"
                    else:
                        fname += ".dem"

                out_path = dest_dir / fname
                with out_path.open("wb") as fout:
                    if first_chunk:
                        fout.write(first_chunk)
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        fout.write(chunk)
                return out_path

        try:
            return _do_download(url, req_headers)
        except urllib.error.HTTPError as exc:
            if exc.code == 403 and (platform == "faceit" or "faceit" in url.lower()):
                signed_url = self._get_faceit_signed_url(url, cfg.get("faceit_api_key", ""))
                return _do_download(signed_url, {"User-Agent": DEFAULT_USER_AGENT})
            raise

    def _run_import_worker(self, items: List[Dict[str, Any]]):
        total = len(items)
        try:
            for idx, item in enumerate(items, start=1):
                itype = str(item.get("type") or "").strip().lower()
                label = (
                    item.get("filename")
                    or item.get("path")
                    or item.get("filepath")
                    or item.get("demo_id")
                    or item.get("url")
                    or f"Item #{idx}"
                )
                self._update_job(current=idx, current_label=f"({idx}/{total}) {Path(str(label)).name}")

                try:
                    if itype == "cached":
                        demo_id = str(item.get("demo_id") or "").strip()
                        cache_file = self.cache_dir / f"{demo_id}.json"
                        if not demo_id or not cache_file.is_file():
                            raise FileNotFoundError(f"未找到缓存文件: {demo_id}")
                        parsed = json.loads(cache_file.read_text(encoding="utf-8"))
                        summary = _summarize_parsed_demo(parsed)

                    elif itype == "local_path":
                        raw_path = str(item.get("path") or item.get("filepath") or "").strip()
                        src_path = Path(raw_path)
                        if not src_path.is_file():
                            raise FileNotFoundError(f"本地 Demo 文件不存在: {raw_path}")
                        work_dir = self.upload_dir / "imported" / f"local_{int(time.time())}"
                        dem_path = self._decompress_if_needed(src_path, work_dir)
                        parsed = parse_demo_file(str(dem_path), str(self.cache_dir))
                        summary = _summarize_parsed_demo(parsed)

                    elif itype == "url":
                        url = str(item.get("url") or "").strip()
                        if not url:
                            raise ValueError("下载链接为空")
                        platform = _sanitize_tag(item.get("platform") or "web")
                        tag = hashlib.md5(f"{url}|{time.time()}".encode("utf-8")).hexdigest()[:8]
                        dl_dir = self.upload_dir / "imported" / f"{platform}_{tag}"
                        downloaded = self._download_url_to_file(
                            url=url,
                            dest_dir=dl_dir,
                            filename_hint=str(item.get("filename") or "").strip(),
                            platform=platform,
                            headers=item.get("headers"),
                        )
                        dem_path = self._decompress_if_needed(downloaded, dl_dir)
                        parsed = parse_demo_file(str(dem_path), str(self.cache_dir))
                        summary = _summarize_parsed_demo(parsed)

                    else:
                        raise ValueError(f"未知导入类型: {itype}")

                    with self._job_lock:
                        did = summary.get("id", "")
                        if did and did not in self._job_state["imported_demo_ids"]:
                            self._job_state["imported_demo_ids"].append(did)
                        self._job_state["imported_demos"].append(summary)

                    if callable(self._on_demo_ingested):
                        try:
                            self._on_demo_ingested(summary)
                        except Exception:
                            pass

                except Exception as exc:
                    with self._job_lock:
                        self._job_state["errors"].append(f"{Path(str(label)).name}: {exc}")
        finally:
            self._update_job(running=False, done=True, current_label="导入任务完成")

    def start_import_job(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Start an asynchronous batch download/decompress/parse job."""
        if not isinstance(items, list) or not items:
            return {"ok": False, "error": "请至少选择一个 Demo 进行导入"}

        with self._job_lock:
            if self._job_state["running"]:
                return {"ok": False, "error": "当前已有导入任务正在运行，请等待完成"}
            self._job_state = {
                "running": True,
                "total": len(items),
                "current": 0,
                "current_label": "准备导入...",
                "imported_demo_ids": [],
                "imported_demos": [],
                "errors": [],
                "done": False,
            }

        worker = threading.Thread(target=self._run_import_worker, args=(list(items),), daemon=True)
        worker.start()
        return {"ok": True, "status": self.get_job_status()}

    # ------------------------------------------------------------------
    # 7. Real-Time Auto-Watch for Perfect World / 5E / Valve Caches
    # ------------------------------------------------------------------

    def _get_watched_dirs(self) -> List[Tuple[str, Path]]:
        """Return existing local platform cache directories eligible for real-time watching."""
        imported_root = str((self.upload_dir / "imported").resolve()).lower()
        out: List[Tuple[str, Path]] = []
        for tag, path_obj in self._build_scan_dirs():
            if not path_obj.exists() or not path_obj.is_dir():
                continue
            try:
                norm = str(path_obj.resolve()).lower()
            except Exception:
                norm = str(path_obj).lower()
            if norm.startswith(imported_root):
                continue
            out.append((tag, path_obj))
        return out

    def _collect_cached_keys(self) -> Tuple[set, set]:
        """Return sets of cached normalized stems and filepaths."""
        stems = set()
        paths = set()
        for meta in self._read_cache_metadata():
            fn = meta.get("filename") or ""
            fp = meta.get("filepath") or ""
            if fn:
                stems.add(_demo_stem(fn))
            if fp:
                paths.add(str(fp).lower())
        return stems, paths

    def _snapshot_existing_unparsed(self) -> set:
        """Record pre-existing demo files so startup only auto-parses newly arriving downloads."""
        existing = set()
        imported_root = str((self.upload_dir / "imported").resolve()).lower()
        for _, root_dir in self._get_watched_dirs():
            for fp in self._iter_demo_files(root_dir, max_depth=2):
                try:
                    norm = str(fp.resolve()).lower()
                except Exception:
                    norm = str(fp).lower()
                if norm.startswith(imported_root):
                    continue
                existing.add(norm)
        return existing

    def start_auto_watch(self) -> Dict[str, Any]:
        """Start the lightweight background watcher if enabled in config."""
        with self._watch_lock:
            if self._watch_thread and self._watch_thread.is_alive():
                return self.get_watch_status()
            if not self.get_config(masked=True).get("auto_watch", True):
                return self.get_watch_status()
            self._watch_stop.clear()
            self._watch_baseline_paths = self._snapshot_existing_unparsed()
            self._watch_pending.clear()
            self._watch_thread = threading.Thread(
                target=self._auto_watch_loop, name="DemoAutoWatcher", daemon=True
            )
            self._watch_thread.start()
        return self.get_watch_status()

    def stop_auto_watch(self) -> None:
        self._watch_stop.set()

    def set_auto_watch(self, enabled: bool) -> Dict[str, Any]:
        """Enable or disable real-time local demo cache watching and persist setting."""
        self.save_config({"auto_watch": bool(enabled)})
        if enabled:
            return self.start_auto_watch()
        self.stop_auto_watch()
        return self.get_watch_status()

    def get_watch_status(self) -> Dict[str, Any]:
        """Return live status of the real-time demo cache watcher and unparsed local count."""
        watched = self._get_watched_dirs()
        all_items = self.scan_all_sources(map_filter="ALL", query="")
        unparsed = [x for x in all_items if not x.get("demo_id") and x.get("filepath")]
        with self._watch_lock:
            running = bool(self._watch_thread and self._watch_thread.is_alive() and not self._watch_stop.is_set())
            recent = list(self._watch_recent[-10:])
            parsing = self._watch_parsing_file
            last_err = self._watch_last_error
        return {
            "enabled": bool(self.get_config(masked=True).get("auto_watch", True)),
            "running": running,
            "watched_dirs": [{"source": tag, "path": str(p)} for tag, p in watched],
            "unparsed_count": len(unparsed),
            "parsing_file": parsing,
            "recent": list(reversed(recent)),
            "last_error": last_err,
        }

    def sync_all_unparsed(self, map_filter: str = "ALL", max_count: int = 30) -> Dict[str, Any]:
        """Batch-parse all currently unparsed local demos discovered across platform caches."""
        all_items = self.scan_all_sources(map_filter=map_filter, query="")
        unparsed = [
            {"type": "local_path", "path": x["filepath"], "filename": x.get("filename", "")}
            for x in all_items
            if not x.get("demo_id") and x.get("filepath")
        ][: max(1, min(60, int(max_count or 30)))]
        if not unparsed:
            return {"ok": True, "already_synced": True, "count": 0, "message": "本机平台目录中的所有 Demo 均已入库"}
        res = self.start_import_job(unparsed)
        res["count"] = len(unparsed)
        return res

    def _auto_watch_loop(self):
        """Poll local platform cache dirs every 3s; auto-parse newly downloaded files once stable."""
        imported_root = str((self.upload_dir / "imported").resolve()).lower()
        while not self._watch_stop.wait(3.0):
            try:
                if not self.get_config(masked=True).get("auto_watch", True):
                    break
                # Avoid racing with an active manual batch import job
                with self._job_lock:
                    if self._job_state.get("running"):
                        continue

                cached_stems, cached_paths = self._collect_cached_keys()
                ready_candidates: List[Tuple[str, Path]] = []

                for tag, root_dir in self._get_watched_dirs():
                    for fp in self._iter_demo_files(root_dir, max_depth=2):
                        try:
                            norm = str(fp.resolve()).lower()
                            st = fp.stat()
                        except OSError:
                            continue
                        if norm.startswith(imported_root):
                            continue
                        if norm in self._watch_baseline_paths or norm in cached_paths:
                            self._watch_pending.pop(norm, None)
                            continue
                        if _demo_stem(fp.name) in cached_stems:
                            self._watch_baseline_paths.add(norm)
                            self._watch_pending.pop(norm, None)
                            continue
                        # Wait for file size > 64KB and stable across 2 consecutive polls
                        if st.st_size < 64 * 1024:
                            continue
                        prev = self._watch_pending.get(norm)
                        if prev and prev[0] == st.st_size and prev[1] == st.st_mtime_ns:
                            hits = prev[2] + 1
                            if hits >= 2:
                                ready_candidates.append((tag, fp))
                                self._watch_pending.pop(norm, None)
                            else:
                                self._watch_pending[norm] = (st.st_size, st.st_mtime_ns, hits)
                        else:
                            self._watch_pending[norm] = (st.st_size, st.st_mtime_ns, 1)

                for tag, fp in ready_candidates:
                    if self._watch_stop.is_set():
                        break
                    norm = str(fp.resolve()).lower()
                    with self._watch_lock:
                        self._watch_parsing_file = fp.name
                        self._watch_last_error = ""
                    try:
                        work_dir = self.upload_dir / "imported" / f"watch_{int(time.time())}"
                        dem_path = self._decompress_if_needed(fp, work_dir)
                        parsed = parse_demo_file(str(dem_path), str(self.cache_dir))
                        summary = _summarize_parsed_demo(parsed)
                        summary["source"] = tag
                        summary["ingested_at"] = time.strftime("%H:%M:%S")
                        with self._watch_lock:
                            self._watch_baseline_paths.add(norm)
                            self._watch_recent.append(summary)
                            self._watch_recent = self._watch_recent[-20:]
                        if callable(self._on_demo_ingested):
                            try:
                                self._on_demo_ingested(summary)
                            except Exception:
                                pass
                    except Exception as exc:
                        with self._watch_lock:
                            self._watch_baseline_paths.add(norm)
                            self._watch_last_error = f"{fp.name}: {exc}"
                    finally:
                        with self._watch_lock:
                            self._watch_parsing_file = ""
            except Exception as exc:
                with self._watch_lock:
                    self._watch_last_error = str(exc)
