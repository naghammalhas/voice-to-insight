"""Voice-to-Insight: record a voice note (Arabic, English or both), transcribe it,
classify it as task / content / summary with strict JSON, then act on it.

Run:  uvicorn main:app --reload
"""

import json
import os
import uuid

import httpx
from datetime import datetime
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from openai import OpenAI, OpenAIError
from pydantic import BaseModel

from notion_store import NotionError, NotionStore

load_dotenv()

BASE_DIR = Path(__file__).parent

# Works with OpenAI, or for free with Groq (OpenAI-compatible API, keys start with "gsk_").
GROQ_URL = "https://api.groq.com/openai/v1"
IS_GROQ = os.getenv("OPENAI_API_KEY", "").startswith("gsk_")
BASE_URL = os.getenv("OPENAI_BASE_URL") or (GROQ_URL if IS_GROQ else None)
PROVIDER = "Groq" if IS_GROQ else "OpenAI"
TRANSCRIBE_MODEL = os.getenv("OPENAI_TRANSCRIBE_MODEL") or (
    "whisper-large-v3" if IS_GROQ else "gpt-4o-transcribe"
)
TEXT_MODEL = os.getenv("OPENAI_TEXT_MODEL") or ("openai/gpt-oss-120b" if IS_GROQ else "gpt-4.1-mini")

app = FastAPI(title="Voice-to-Insight")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

# Tasks are kept in memory (lost on restart) and, when configured, also written to Notion.
TASKS: list[dict] = []
NOTION = NotionStore()

_client: OpenAI | None = None


def client() -> OpenAI:
    global _client
    if not os.getenv("OPENAI_API_KEY"):
        raise HTTPException(500, "OPENAI_API_KEY is missing. Put it in the .env file and restart.")
    if _client is None:
        _client = OpenAI(base_url=BASE_URL)
    return _client


def ask_json(system: str, user: str, schema_name: str, schema: dict) -> dict:
    """Call the text model and force a reply that matches `schema` (strict JSON)."""
    try:
        resp = client().chat.completions.create(
            model=TEXT_MODEL,
            temperature=0.3,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": True, "schema": schema},
            },
        )
    except OpenAIError as e:
        raise HTTPException(502, f"{PROVIDER} error: {e}") from e
    return json.loads(resp.choices[0].message.content)


LANG_RULE = (
    "Reply in the speaker's language: if the note is Arabic, write in Arabic; "
    "if English, write in English; if it mixes both, use the language that dominates "
    "and keep English terms the speaker used as they are."
)

# ---------- Schemas ----------

CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": ["task", "content", "summary"]},
        "language": {"type": "string", "enum": ["ar", "en", "mixed"]},
        "reply_language": {"type": "string", "enum": ["ar", "en"]},
        "confidence": {"type": "number"},
        "reason": {"type": "string"},
    },
    "required": ["category", "language", "reply_language", "confidence", "reason"],
    "additionalProperties": False,
}

TASKS_SCHEMA = {
    "type": "object",
    "properties": {
        "tasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "due": {"type": ["string", "null"]},
                    "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                    "kind": {"type": "string", "enum": ["meeting", "call", "reminder", "todo"]},
                },
                "required": ["title", "due", "priority", "kind"],
                "additionalProperties": False,
            },
        },
        "message": {"type": "string"},
    },
    "required": ["tasks", "message"],
    "additionalProperties": False,
}

CONTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "instagram": {
            "type": "object",
            "properties": {
                "caption": {"type": "string"},
                "hashtags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["caption", "hashtags"],
            "additionalProperties": False,
        },
        "linkedin": {
            "type": "object",
            "properties": {
                "caption": {"type": "string"},
                "hashtags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["caption", "hashtags"],
            "additionalProperties": False,
        },
    },
    "required": ["instagram", "linkedin"],
    "additionalProperties": False,
}

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "key_points": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "summary", "key_points"],
    "additionalProperties": False,
}

# ---------- Routes ----------


class TextIn(BaseModel):
    text: str


class ActIn(BaseModel):
    text: str
    category: Literal["task", "content", "summary"]
    reply_language: Literal["ar", "en"]


@app.get("/")
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.post("/api/transcribe")
async def transcribe(audio: UploadFile = File(...)):
    data = await audio.read()
    if not data:
        raise HTTPException(400, "Empty audio.")
    name = audio.filename or "note.webm"
    try:
        result = client().audio.transcriptions.create(
            model=TRANSCRIBE_MODEL,
            file=(name, data, audio.content_type or "audio/webm"),
            prompt="The speaker may talk in Arabic, English, or mix both in one sentence. "
            "Write Arabic in Arabic script and English in Latin script.",
        )
    except OpenAIError as e:
        raise HTTPException(502, f"{PROVIDER} error: {e}") from e
    text = (result.text or "").strip()
    if not text:
        raise HTTPException(422, "No speech was recognised. Try again closer to the mic.")
    return {"text": text, "model": f"{TRANSCRIBE_MODEL} ({PROVIDER})"}


@app.post("/api/classify")
def classify(body: TextIn):
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Text is empty.")
    system = (
        "You classify a short voice note into exactly one category:\n"
        "- task: the speaker wants to do / remember / schedule / be reminded of something "
        "(to-dos, errands, deadlines, meetings, appointments, calls), "
        "e.g. 'حدد لي اجتماع مع مديري بكرة الساعة 10'.\n"
        "- content: the speaker wants a social media post, caption, or shares an idea meant for publishing.\n"
        "- summary: anything else, e.g. thoughts, a lecture, a meeting or a long story to be summarised.\n"
        "Also detect the language (ar, en, or mixed) and pick reply_language (ar or en): "
        "the dominant language of the note. confidence is between 0 and 1. "
        "reason is one short sentence in the reply language."
    )
    return ask_json(system, text, "classification", CLASSIFY_SCHEMA)


@app.post("/api/act")
def act(body: ActIn):
    text = body.text.strip()
    lang = "Arabic" if body.reply_language == "ar" else "English"
    rule = f"{LANG_RULE} Write every text field in {lang}."

    if body.category == "task":
        now = datetime.now().strftime("%A %Y-%m-%d %H:%M")
        out = ask_json(
            "Extract every actionable task from the voice note. Keep titles short and clear. "
            f"Now is {now} (local time). Set due to YYYY-MM-DDTHH:MM when a time is said "
            "(e.g. 'الساعة العاشرة الصبح' = 10:00, 'بالليل/المسا' = PM), YYYY-MM-DD when only a day "
            "is said, or null when no date is given. kind: meeting, call, reminder, or todo. "
            f"message is one friendly line confirming what was saved. {rule}",
            text,
            "tasks",
            TASKS_SCHEMA,
        )
        saved = []
        for t in out["tasks"]:
            item = {
                "id": uuid.uuid4().hex[:8],
                **t,
                "done": False,
                "created": datetime.now().isoformat(timespec="seconds"),
            }
            if NOTION.enabled:
                try:
                    item["notion"] = NOTION.add_task(t, text)
                except (NotionError, httpx.HTTPError) as e:
                    item["notion"] = {"ok": False, "error": str(e)}
            TASKS.append(item)
            saved.append(item)
        return {
            "category": "task",
            "message": out["message"],
            "saved": saved,
            "all_tasks": TASKS,
            "notion_enabled": NOTION.enabled,
        }

    if body.category == "content":
        out = ask_json(
            "Turn the voice note into two ready-to-post captions. "
            "Instagram: warm, catchy first line, short lines, a few fitting emojis, 5-10 hashtags. "
            "LinkedIn: professional, a clear hook, 2-4 short paragraphs, a closing question, 3-5 hashtags. "
            f"Hashtags without the # sign. {rule}",
            text,
            "captions",
            CONTENT_SCHEMA,
        )
        return {"category": "content", **out}

    out = ask_json(
        "Summarise the voice note: a short title, a 2-4 sentence summary, and 3-7 key points. "
        f"Stay faithful to what was said. {rule}",
        text,
        "summary",
        SUMMARY_SCHEMA,
    )
    return {"category": "summary", **out}


@app.get("/api/config")
def config():
    return {
        "provider": PROVIDER,
        "transcribe_model": TRANSCRIBE_MODEL,
        "text_model": TEXT_MODEL,
        "notion": NOTION.info(),
    }


@app.get("/api/tasks")
def list_tasks():
    return TASKS


@app.patch("/api/tasks/{task_id}")
def toggle_task(task_id: str):
    for t in TASKS:
        if t["id"] == task_id:
            t["done"] = not t["done"]
            return t
    raise HTTPException(404, "Task not found.")


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: str):
    for i, t in enumerate(TASKS):
        if t["id"] == task_id:
            TASKS.pop(i)
            return {"ok": True}
    raise HTTPException(404, "Task not found.")
