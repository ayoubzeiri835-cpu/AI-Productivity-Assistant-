# 🧠 AI Productivity Assistant

An **agentic AI personal productivity assistant** that understands your work, prioritizes your tasks, optimizes your schedule, and proactively helps you get things done — not just another to-do list app.

Unlike traditional task managers, this assistant combines a **multi-agent AI architecture** with a **deterministic scheduling/priority engine**, so recommendations are both intelligent *and* explainable.

> ⚠️ **Status:** Early development — this README doubles as the living technical spec and roadmap for the project.

---

## Table of Contents

- [Why This Project](#why-this-project)
- [Key Features](#key-features)
- [System Architecture](#system-architecture)
- [AI Agents](#ai-agents)
- [Core Modules](#core-modules)
- [Priority Engine](#priority-engine)
- [Database Schema](#database-schema)
- [Tech Stack](#tech-stack)
- [Getting Started](#getting-started)
- [Development Roadmap](#development-roadmap)
- [MVP Scope](#mvp-scope)
- [Technical Research Order](#technical-research-order)
- [Future Versions](#future-versions)
- [Competitive Landscape](#competitive-landscape)
- [Productivity Methods Referenced](#productivity-methods-referenced)
- [Contributing](#contributing)
- [License](#license)

---

## Why This Project

Most productivity tools ask *you* to do the planning — they store tasks and events but leave prioritization, scheduling, and conflict resolution to the user. This project flips that: the assistant **reads your calendar and task list, reasons about priority and effort, and proactively builds and adjusts your schedule**, while remaining conversational so you can steer it in natural language.

It's positioned against tools like **Motion, Reclaim AI, Sunsama, Todoist, TickTick, Notion Calendar, Google Calendar,** and **Akiflow** — aiming to combine the best of AI-driven auto-scheduling with a lightweight, self-hostable, transparent stack.

---

## Key Features

- ✅ Full task CRUD with categories, tags, deadlines, estimated duration, and recurrence
- 📅 Two-way Google Calendar sync (OAuth, read/write/delete events)
- ⚔️ Automatic conflict detection between tasks and events, with rescheduling suggestions
- 🧮 Transparent, tunable **priority scoring engine**
- 🗓️ Automated schedule generation using multiple scheduling strategies
- 💬 Conversational interface — manage your day by chatting with the assistant
- 📊 Recommendation engine that flags postponed tasks, suggests deep work blocks, and surfaces productivity trends
- 🔔 Smart reminders (time-based, location-based, context-aware)
- 🧩 Modular multi-agent AI design instead of one monolithic prompt

---

## System Architecture

```
┌─────────────────────────────────────────────────────────┐
│                     UI (Streamlit)                        │
└───────────────────────────┬─────────────────────────────┘
                             │
┌───────────────────────────▼─────────────────────────────┐
│                   Conversation Layer                      │
│              (routes intent → AI agents)                  │
└───────────────────────────┬─────────────────────────────┘
                             │
┌───────────────────────────▼─────────────────────────────┐
│                        Services                           │
│  ┌─────────────┐ ┌──────────────┐ ┌─────────────────┐    │
│  │ Task Service │ │Calendar Svc  │ │ Scheduling Svc   │    │
│  └─────────────┘ └──────────────┘ └─────────────────┘    │
│  ┌─────────────┐ ┌──────────────┐                        │
│  │Reminder Svc  │ │Recommend. Svc│                        │
│  └─────────────┘ └──────────────┘                        │
└───────────────────────────┬─────────────────────────────┘
                             │
┌───────────────────────────▼─────────────────────────────┐
│                     Infra Service                         │
│         PostgreSQL         │      Google Calendar API      │
└─────────────────────────────────────────────────────────┘
```

**Design principle:** the AI agents *reason and recommend*; the services layer *executes and persists*. This separation keeps the system debuggable — every scheduling decision can be traced back to a deterministic rule or a specific agent call, not an opaque prompt.

---

## AI Agents

The system is designed around **four cooperating agents** rather than a single do-everything LLM call. Each agent has a narrow responsibility and a well-defined interface to the services layer (function calling / tool use).

| Agent | Responsibility |
|---|---|
| **Planner Agent** | Breaks down user goals/requests into concrete tasks, sets initial metadata (deadlines, estimated effort, category) |
| **Scheduler Agent** | Calls the Scheduling Engine to place tasks into available calendar slots, resolves conflicts, proposes reschedules |
| **Recommendation Agent** | Analyzes task/calendar history to surface deep work suggestions, flag postponed tasks, and report productivity trends |
| **Conversation Agent** | Front-facing chat interface; interprets user intent, routes to the right agent(s)/service(s), and formats responses |

> Agents communicate with services through **function calling**, not direct DB access — this keeps the LLM layer swappable (local model, hosted API, etc.) without touching business logic.

---

## Core Modules

### Task Management
- CRUD operations on tasks
- Categories & tags
- Deadlines and estimated duration
- Recurring tasks

### Calendar Service
- Google OAuth authentication
- Read / write / delete calendar events
- Conflict detection against existing events

### Scheduling Engine
Multiple interchangeable strategies:
- Greedy scheduling
- Earliest Deadline First (EDF)
- Weighted priority scheduling
- Available time-slot search

### Priority Engine
Deterministic, explainable scoring — see [Priority Engine](#priority-engine) below.

### Conflict Detection
- Detects overlapping tasks/events
- Suggests alternative slots or reschedules

### Reminder Engine
- Time-based reminders
- Location-based reminders
- Smart/context-aware reminders

### Recommendation Engine
- Detects postponed/stale tasks
- Recommends deep work blocks based on calendar availability
- Analyzes productivity trends over time

---

## Priority Engine

Task priority is computed from a weighted combination of factors rather than a black-box model, so users can trust and tune it:

```
Priority = f(deadline, importance, effort, dependencies, preferences)
```

| Factor | Description |
|---|---|
| **Deadline** | Urgency based on time remaining |
| **Importance** | User- or category-assigned weight |
| **Effort** | Estimated duration / complexity |
| **Dependencies** | Whether other tasks block or are blocked by this one |
| **Preferences** | User-defined scheduling preferences (e.g., "mornings for deep work") |

The exact weighting function is a core research/tuning area of this project (see [Development Roadmap](#development-roadmap), Phase 3).

---

## Database Schema

Planned tables (PostgreSQL, via SQLAlchemy ORM):

- `Users`
- `Tasks`
- `Categories`
- `Schedules`
- `Calendar Events`
- `Reminder Rules`
- `Preferences`
- `Chat History`
- `Recommendations`
- `Productivity Metrics`
- `OAuth Tokens`

*(Detailed ER diagram and migrations to be added under `/db` as the schema is finalized.)*

---

## Tech Stack

| Layer | Choice |
|---|---|
| **Frontend** | [Streamlit](https://streamlit.io/) |
| **Backend** | [FastAPI](https://fastapi.tiangolo.com/) |
| **Database** | PostgreSQL |
| **ORM** | SQLAlchemy |
| **Auth** | Google OAuth (optional) |
| **Calendar** | Google Calendar API |
| **Background Jobs** | Celery |
| **LLM** | Lightweight models first — local via Ollama / Hugging Face Transformers, or a simple API key setup via OpenRouter or [Groq](https://groq.com) (check current free-tier availability) |
| **Agent Orchestration** | LangChain *(optional — evaluate before adopting)* |
| **Document Retrieval (RAG)** | LlamaIndex *(only if document upload/summarization becomes a core feature — see note below)* |

### Open Design Question: Document Understanding (RAG)
A potential core feature: users upload documents, the AI summarizes them, extracts relevant information, and creates/prioritizes tasks based on that analysis. If adopted, this would require:
- LlamaIndex (or equivalent) for retrieval
- Speech-to-text and text-to-speech capabilities

This is intentionally left as an open decision pending scope discussion — see [Future Versions](#future-versions).

---

## Getting Started

> Setup instructions will be finalized once Phase 1 (Database, Auth, Task CRUD) is implemented. Placeholder below for early contributors.

```bash
# Clone the repository
git clone https://github.com/<your-org>/ai-productivity-assistant.git
cd ai-productivity-assistant

# Create and activate a virtual environment
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Configure environment variables
cp .env.example .env
# Fill in: DATABASE_URL, GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, LLM_API_KEY, etc.

# Run database migrations
alembic upgrade head

# Start the backend
uvicorn app.main:app --reload

# Start the frontend (in a separate terminal)
streamlit run ui/app.py
```

---

## Development Roadmap

| Phase | Scope |
|---|---|
| **Phase 1** | Database, Authentication, Task CRUD, Categories, Preferences |
| **Phase 2** | Google OAuth, Calendar Integration |
| **Phase 3** | Scheduling Engine, Priority Engine, Conflict Detection |
| **Phase 4** | Conversational AI, Recommendations, Smart Prioritization |
| **Phase 5** | Automation, Analytics, Notifications |

---

## MVP Scope

The minimum viable product targets:

- [ ] Create tasks
- [ ] Connect Google Calendar
- [ ] Sync events
- [ ] Generate an optimized schedule
- [ ] AI chat interface
- [ ] AI-driven prioritization

---

## Technical Research Order

Recommended learning/build order for contributors ramping up on the stack:

1. Streamlit
2. FastAPI
3. PostgreSQL modeling
4. SQLAlchemy
5. Google OAuth
6. Google Calendar API
7. Celery
8. Prompt engineering (evaluate approaches, benchmark results)
9. Function calling
10. AI agent design
11. Scheduling algorithms
12. Recommendation systems

---

## Future Versions

Beyond the MVP, the following are on the long-term radar:

- 🧠 Learning user habits over time
- 👥 Team collaboration
- 📧 Email integration
- 🎙️ Voice interaction (speech-to-text / text-to-speech)
- 🔥 Burnout prediction
- 🎯 Focus mode
- 📈 Habit tracking

---

## Competitive Landscape

Researched during the Research Phase for feature and UX benchmarking:

Motion · Reclaim AI · Sunsama · Todoist · TickTick · Notion Calendar · Google Calendar · Akiflow

---

## Productivity Methods Referenced

The scheduling and priority logic draw on established productivity frameworks:

- **Eisenhower Matrix** (urgent/important quadrants)
- **GTD** (Getting Things Done)
- **Pomodoro Technique**
- **Time Blocking**
- **Pareto Principle** (80/20)
- **Deep Work**
- **Parkinson's Law**

---

## Contributing

This project is in active early-stage design. Contributions, architectural feedback, and issue reports are welcome — please open an issue to discuss significant changes (especially to the priority engine or agent design) before submitting a PR.

---

## License

*License to be determined — add a `LICENSE` file before public release.*
