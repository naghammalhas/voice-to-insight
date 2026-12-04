# 🎙️ Voice-to-Insight

**Speak in Arabic, English, or both — get a task in your Notion calendar, a ready-to-post caption, or a clean summary.**

A small AI app built with **FastAPI** and a one-page **HTML/JS** interface. You record a voice note (or type it), the app transcribes it, an LLM classifies it with **strict JSON Schema output**, and then the app acts on it. Every step is shown live on screen.

![Voice-to-Insight home](docs/screenshots/01-home.png)

## ✨ What it does

| You say… | The app classifies it as | And then… |
|---|---|---|
| «حدد لي اجتماع مع مديري بكرة الساعة 10 الصبح» | `task` | extracts the task, its **date & time**, priority and type, saves it, and **adds it to a Notion calendar** |
| «بدي أكتب بوست عن أول مشروع ذكاء اصطناعي بنيته…» | `content` | writes an **Instagram** caption and a **LinkedIn** post, each with hashtags and a copy button |
| "Today's lecture was about the AI engineering roadmap…" | `summary` | gives a title, a short summary, and key points |

- 🗣️ **Arabic, English, or code-switching** in the same sentence (e.g. «حدد لي اجتماع… and remind me to submit the report on Monday»).
- 🌐 **Replies in the speaker's language.**
- 🧩 **Strict JSON** for every model call, so the output always matches the schema.
- 📅 **Notion integration**: tasks become rows in a `My Calendar` database (title, date + time, type, priority, original note).
- 👀 **Transparent pipeline**: Capture → Transcribe → Classify → Act, each with its own status.

## 🖼️ Screenshots

**Recording**

![Recording](docs/screenshots/02-recording.png)

**A mixed Arabic/English note becomes two tasks, both written to Notion**

![Task to Notion](docs/screenshots/03-task-to-notion.png)

**…and they show up in the Notion calendar**

![Notion calendar](docs/screenshots/07-notion-calendar.png)

![Notion table](docs/screenshots/06-notion-table.png)

![Notion task page](docs/screenshots/08-notion-task-page.png)

**Content: Instagram + LinkedIn captions**

![Captions](docs/screenshots/04-linkedin-instagram-captions.png)

**Summary with key points**

![Summary](docs/screenshots/05-summary.png)

## 🏗️ How it works

```
 🎙️ voice / ⌨️ text
        │
        ▼
 POST /api/transcribe ── Whisper (whisper-large-v3 on Groq, or gpt-4o-transcribe on OpenAI)
        │
        ▼
 POST /api/classify ──── LLM + strict JSON Schema
        │                 → { category: task | content | summary, language, reply_language, confidence, reason }
        ▼
 POST /api/act
   ├─ task    → LLM extracts tasks (title, due date/time, priority, kind)
   │            → saved in memory → written to Notion (Notion API)
   ├─ content → Instagram caption + LinkedIn post
   └─ summary → title + summary + key points
```

- **Backend:** Python, FastAPI, the official `openai` SDK (pointed at Groq's OpenAI-compatible API when the key starts with `gsk_`).
- **Models (free tier on Groq):** `whisper-large-v3` for speech-to-text, `openai/gpt-oss-120b` for classification and generation.
- **Notion:** the Notion REST API through an internal integration. The app finds the database by its name, and on first run adds any missing columns (`Date`, `Type`, `Priority`, `Notes`).
- **Frontend:** plain HTML, CSS and JavaScript (`MediaRecorder` for recording, Web Audio for the live level bars). Right-to-left Arabic UI.

## 🚀 Run it locally

```bash
git clone https://github.com/<your-username>/voice-to-insight.git
cd voice-to-insight
pip install -r requirements.txt
cp .env.example .env        # then add your keys to .env
uvicorn main:app --reload
```

Open http://127.0.0.1:8000

**Keys (in `.env`):**
- `OPENAI_API_KEY`: a free **Groq** key (`gsk_…`) from https://console.groq.com/keys, or an OpenAI key (`sk-…`).
- `NOTION_TOKEN` + `NOTION_TARGET` (optional): create an internal integration at https://www.notion.so/profile/integrations, copy its secret, create a database (e.g. `My Calendar`), and connect it to the integration from the page's **••• → Connections** menu.

## 📡 API

| Method | Path | Description |
|---|---|---|
| POST | `/api/transcribe` | audio file → `{ text, model }` |
| POST | `/api/classify` | `{ text }` → `{ category, language, reply_language, confidence, reason }` |
| POST | `/api/act` | `{ text, category, reply_language }` → result |
| GET | `/api/config` | provider, models, Notion connection status |
| GET / PATCH / DELETE | `/api/tasks[/{id}]` | list, toggle done, delete (in-memory) |

## 🧭 Next steps

- Arabic text normalization before classification (diacritics, alef/yaa forms).
- A database instead of in-memory storage.
- Evaluation set for the classifier (Arabic, English, mixed, dialects).
- Deployment.

## 🙏 Credits

Built after the **Shift to AI Engineering 2027** webinar by **Lara Wehbe**, where we built a first version live with Claude Code. This version runs on free models (Groq) and writes to Notion through its API.
