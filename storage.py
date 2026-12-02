import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

DATA_FILE = Path(__file__).resolve().parent / "bot_admin_data.json"


def _load_data() -> dict[str, Any]:
    if not DATA_FILE.is_file():
        return {"users": {}, "messages": []}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if not isinstance(data, dict):
                return {"users": {}, "messages": []}
            data.setdefault("users", {})
            data.setdefault("messages", [])
            return data
    except Exception:
        return {"users": {}, "messages": []}


def _save_data(data: dict[str, Any]) -> None:
    tmp_path = DATA_FILE.with_suffix(".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, DATA_FILE)


def upsert_user(
    user_id: int | str | None,
    username: str | None = None,
    full_name: str | None = None,
    lang: str | None = None,
    role: str | None = None,
) -> None:
    if not user_id:
        return
    uid = str(user_id).strip()
    if not uid.isdigit():
        return

    data = _load_data()
    users = data["users"]
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    existing = users.get(uid, {})
    users[uid] = {
        "id": int(uid),
        "telegram_id": int(uid),
        "username": (username or existing.get("username") or "").lstrip("@"),
        "first_name": full_name or existing.get("first_name") or f"User {uid}",
        "lang": lang or existing.get("lang") or "uz",
        "role": role or existing.get("role") or "seeker",
        "created_at": existing.get("created_at") or now,
        "last_seen": now,
    }
    _save_data(data)


def get_all_users() -> list[dict[str, Any]]:
    data = _load_data()
    users = list(data["users"].values())
    users.sort(key=lambda u: u.get("last_seen", ""), reverse=True)
    return users


def add_chat_message(
    user_id: int | str | None,
    text: str,
    sender: str = "user",
    user_name: str | None = None,
) -> dict[str, Any]:
    uid_str = str(user_id).strip() if user_id is not None else ""
    data = _load_data()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    if uid_str.isdigit() and not user_name:
        u = data["users"].get(uid_str, {})
        user_name = u.get("first_name") or u.get("username") or f"User {uid_str}"

    msg_obj = {
        "id": len(data["messages"]) + 1,
        "user_id": int(uid_str) if uid_str.isdigit() else None,
        "user_name": user_name or "Пользователь",
        "sender": sender,  # "user" yoki "admin"
        "from_admin": sender == "admin",
        "text": text,
        "read": sender == "admin",
        "created_at": now,
    }
    data["messages"].append(msg_obj)
    if len(data["messages"]) > 1000:
        data["messages"] = data["messages"][-1000:]
    _save_data(data)
    return msg_obj


def get_chat_messages(user_id: int | str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    data = _load_data()
    msgs = data["messages"]
    if user_id is not None and str(user_id).strip().isdigit():
        uid = int(str(user_id).strip())
        msgs = [m for m in msgs if m.get("user_id") == uid]
    return msgs[-limit:]


def get_unread_messages_count() -> int:
    data = _load_data()
    return sum(1 for m in data["messages"] if not m.get("from_admin") and not m.get("read"))


def mark_user_messages_read(user_id: int | str) -> None:
    if not str(user_id).strip().isdigit():
        return
    uid = int(str(user_id).strip())
    data = _load_data()
    changed = False
    for m in data["messages"]:
        if m.get("user_id") == uid and not m.get("read"):
            m["read"] = True
            changed = True
    if changed:
        _save_data(data)
