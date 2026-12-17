import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional


class ReviewQueueManager:
    """
    Persistent Human Review Queue for third-person / dual-POV recorded utility clips.
    Workflow:
      1. Auto-recorder captures clip with occlusion-checked camera plan -> pushed into queue (`pending`).
      2. User previews video & 2D occlusion ray diagram in browser UI.
      3. User can:
         - Approve -> moves into persistent Utility Library (Dojo) with attached demo video.
         - Re-record with next backup camera angle (Rank #2, #3...) if wall clipping is spotted.
         - Reject -> removes clip from queue.
    """

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "review_queue.json"
        self._lock = threading.Lock()
        self._items: List[Dict[str, Any]] = self._load()

    def _load(self) -> List[Dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        try:
            data = json.loads(self.db_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_locked(self):
        tmp = self.db_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.db_path)

    def list_items(self, status_filter: str = "all") -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._items)
        if status_filter != "all":
            items = [x for x in items if x.get("status") == status_filter]
        # Newest first
        items.sort(key=lambda x: x.get("created_at", 0), reverse=True)
        return items

    def get_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for x in self._items:
                if x.get("id") == item_id:
                    return dict(x)
        return None

    def add_or_update_item(self, entry: Dict[str, Any], replace_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            now = time.time()
            if replace_id:
                for i, x in enumerate(self._items):
                    if x.get("id") == replace_id:
                        updated = {**x, **entry, "id": replace_id, "updated_at": now, "status": "pending"}
                        self._items[i] = updated
                        self._save_locked()
                        return dict(updated)

            item_id = entry.get("id") or uuid.uuid4().hex[:10]
            new_item = {
                "id": item_id,
                "status": "pending",
                "created_at": now,
                "created_at_str": time.strftime("%Y-%m-%d %H:%M:%S"),
                "updated_at": now,
                **entry,
            }
            self._items.append(new_item)
            self._save_locked()
            return dict(new_item)

    def set_status(self, item_id: str, status: str, note: str = "") -> Optional[Dict[str, Any]]:
        with self._lock:
            for x in self._items:
                if x.get("id") == item_id:
                    x["status"] = status
                    x["review_note"] = note
                    x["updated_at"] = time.time()
                    self._save_locked()
                    return dict(x)
        return None

    def delete_item(self, item_id: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [x for x in self._items if x.get("id") != item_id]
            if len(self._items) != before:
                self._save_locked()
                return True
        return False
