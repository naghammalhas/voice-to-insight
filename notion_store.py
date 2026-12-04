"""Write tasks into a Notion database (found by its name) through the Notion API.

Needs in .env:
  NOTION_TOKEN=ntn_...                 (an internal integration's secret)
  NOTION_TARGET=<database or page name> (the template you duplicated in Notion)
Optional:
  NOTION_DATABASE_ID=<id>              (skip the search by name)

The database's columns are matched by type and name, so any task template works:
the title column gets the task, a date column gets the due date/time, and select
columns named like priority / type get the closest option.
"""

import os
from datetime import datetime

import httpx

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"

DATE_HINTS = ("due", "date", "deadline", "when", "time", "تاريخ", "موعد", "الوقت", "استحقاق")
PRIORITY_HINTS = ("priority", "importance", "أولوية", "الأولوية", "أهمية")
TYPE_HINTS = ("type", "category", "kind", "tag", "نوع", "تصنيف", "فئة")
NOTE_HINTS = ("note", "description", "details", "summary", "ملاحظ", "وصف", "تفاصيل")

PRIORITY_WORDS = {
    "high": ("high", "urgent", "p1", "عالي", "عالية", "مهم", "عاجل"),
    "medium": ("medium", "normal", "mid", "p2", "متوسط", "متوسطة", "عادي"),
    "low": ("low", "p3", "منخفض", "منخفضة", "قليل"),
}
KIND_WORDS = {
    "meeting": ("meeting", "اجتماع", "موعد", "appointment"),
    "call": ("call", "مكالمة", "اتصال", "phone"),
    "reminder": ("reminder", "تذكير", "remind"),
    "todo": ("task", "todo", "to-do", "to do", "مهمة", "مهام"),
}


class NotionError(Exception):
    pass


def _plain(rich: list) -> str:
    return "".join(r.get("plain_text", "") for r in rich or [])


def _pick(props: dict, ptypes: tuple, hints: tuple) -> str | None:
    """Name of the first property of one of `ptypes` whose name contains a hint."""
    for name, p in props.items():
        if p["type"] in ptypes and any(h in name.lower() for h in hints):
            return name
    return None


def _option(prop: dict, words: tuple) -> str | None:
    opts = prop.get(prop["type"], {}).get("options", [])
    for o in opts:
        if any(w in o["name"].lower() for w in words):
            return o["name"]
    return None


class NotionStore:
    def __init__(self):
        self.token = os.getenv("NOTION_TOKEN", "").strip()
        self.target = os.getenv("NOTION_TARGET", "").strip()
        self.db_id = os.getenv("NOTION_DATABASE_ID", "").strip() or None
        self.db_title = None
        self.props: dict | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.token and (self.target or self.db_id))

    def _req(self, method: str, path: str, json: dict | None = None) -> dict:
        r = httpx.request(
            method,
            API + path,
            json=json,
            timeout=30,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Notion-Version": VERSION,
                "Content-Type": "application/json",
            },
        )
        if r.status_code >= 400:
            try:
                msg = r.json().get("message", r.text)
            except ValueError:
                msg = r.text
            raise NotionError(f"Notion {r.status_code}: {msg}")
        return r.json()

    # ---------- find the database ----------

    def _find_database(self) -> str:
        want = self.target.casefold()
        found = self._req("POST", "/search", {"query": self.target, "page_size": 20})["results"]

        def title(o):
            if o["object"] == "database":
                return _plain(o.get("title"))
            for p in o.get("properties", {}).values():
                if p.get("type") == "title":
                    return _plain(p["title"])
            return ""

        found.sort(key=lambda o: (title(o).strip().casefold() != want, o["object"] != "database"))
        for o in found:
            if o["object"] == "database":
                return o["id"]
            # A page (e.g. a duplicated template): look for a database inside it.
            for b in self._req("GET", f"/blocks/{o['id']}/children?page_size=100")["results"]:
                if b["type"] == "child_database":
                    return b["id"]
        raise NotionError(
            f'Could not find "{self.target}" in Notion. Open it in Notion, click ••• → '
            "Connections, and add your integration."
        )

    def _load(self):
        if self.props is not None:
            return
        if not self.db_id:
            self.db_id = self._find_database()
        db = self._req("GET", f"/databases/{self.db_id}")
        self.db_title = _plain(db.get("title")) or self.target
        self.props = db["properties"]
        self._add_missing_columns()

    def _add_missing_columns(self):
        """A fresh, empty database only has a title column: add Date / Type / Priority / Notes."""
        p = self.props
        add = {}
        if not any(v["type"] == "date" for v in p.values()):
            add["Date"] = {"date": {}}
        if not _pick(p, ("select", "multi_select"), TYPE_HINTS):
            add["Type"] = {"select": {"options": [
                {"name": "Meeting", "color": "blue"}, {"name": "Task", "color": "green"},
                {"name": "Call", "color": "orange"}, {"name": "Reminder", "color": "purple"},
            ]}}
        if not _pick(p, ("select", "status"), PRIORITY_HINTS):
            add["Priority"] = {"select": {"options": [
                {"name": "High", "color": "red"}, {"name": "Medium", "color": "yellow"},
                {"name": "Low", "color": "gray"},
            ]}}
        if not _pick(p, ("rich_text",), NOTE_HINTS):
            add["Notes"] = {"rich_text": {}}
        if add:
            db = self._req("PATCH", f"/databases/{self.db_id}", {"properties": add})
            self.props = db["properties"]

    def info(self) -> dict:
        if not self.enabled:
            return {"enabled": False}
        try:
            self._load()
            return {"enabled": True, "ok": True, "database": self.db_title, "columns": list(self.props)}
        except (NotionError, httpx.HTTPError) as e:
            return {"enabled": True, "ok": False, "error": str(e)}

    # ---------- write a task ----------

    def add_task(self, task: dict, source_text: str) -> dict:
        self._load()
        props = self.props
        out: dict = {}

        title_name = next(n for n, p in props.items() if p["type"] == "title")
        out[title_name] = {"title": [{"text": {"content": task["title"][:2000]}}]}

        date_name = _pick(props, ("date",), DATE_HINTS) or next(
            (n for n, p in props.items() if p["type"] == "date"), None
        )
        if date_name and task.get("due"):
            due = task["due"]
            if "T" in due:  # has a time: attach the computer's local UTC offset
                due = datetime.fromisoformat(due).astimezone().isoformat(timespec="seconds")
            out[date_name] = {"date": {"start": due}}

        prio_name = _pick(props, ("select", "status"), PRIORITY_HINTS)
        if prio_name:
            opt = _option(props[prio_name], PRIORITY_WORDS[task["priority"]])
            if opt:
                out[prio_name] = {props[prio_name]["type"]: {"name": opt}}

        type_name = _pick(props, ("select", "multi_select"), TYPE_HINTS)
        if type_name:
            opt = _option(props[type_name], KIND_WORDS.get(task.get("kind", ""), ()))
            if opt:
                val = [{"name": opt}] if props[type_name]["type"] == "multi_select" else {"name": opt}
                out[type_name] = {props[type_name]["type"]: val}

        note_name = _pick(props, ("rich_text",), NOTE_HINTS)
        if note_name:
            out[note_name] = {"rich_text": [{"text": {"content": source_text[:2000]}}]}

        page = self._req(
            "POST",
            "/pages",
            {
                "parent": {"database_id": self.db_id},
                "properties": out,
                "children": [
                    {
                        "object": "block",
                        "type": "quote",
                        "quote": {"rich_text": [{"text": {"content": source_text[:2000]}}]},
                    }
                ],
            },
        )
        return {"ok": True, "url": page.get("url"), "database": self.db_title}
