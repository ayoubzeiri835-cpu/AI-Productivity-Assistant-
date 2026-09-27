import os
import urllib.parse
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
import streamlit as st
import pandas as pd


st.set_page_config(page_title="AI Productivity Assistant", page_icon="✅", layout="wide")


def _load_css() -> None:
    """Inject the app's centralized stylesheet. Purely presentational."""
    css_path = Path(__file__).parent / "style.css"
    if css_path.exists():
        st.markdown(f"<style>{css_path.read_text()}</style>", unsafe_allow_html=True)


_load_css()

DEFAULT_BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000/api/v1")

LOGIN_EMAIL_KEY = "login_email"
LOGIN_PASSWORD_KEY = "login_password"
REGISTER_EMAIL_KEY = "register_email"
REGISTER_PASSWORD_KEY = "register_password"
REGISTER_FULL_NAME_KEY = "register_full_name"
AUTH_MODE_KEY = "auth_mode"
AUTH_MODE_PREVIOUS_KEY = "auth_mode_previous"


def get_backend_url() -> str:
    return st.session_state.get("backend_url", DEFAULT_BACKEND_URL).rstrip("/")


def api_request(method: str, path: str, payload: dict | None = None, auth: bool = False):
    url = f"{get_backend_url()}{path}"
    headers = {"Content-Type": "application/json"}
    if auth:
        token = st.session_state.get("access_token")
        if token:
            headers["Authorization"] = f"Bearer {token}"

    try:
        response = requests.request(method, url, json=payload, headers=headers, timeout=10)
    except requests.RequestException as exc:
        raise RuntimeError(f"Unable to reach backend: {exc}") from exc

    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text or response.reason
        raise RuntimeError(f"API error: {detail}")

    if response.text.strip():
        try:
            return response.json()
        except ValueError:
            return {}
    return {}


def login_user(email: str, password: str):
    data = api_request("POST", "/auth/login", payload={"email": email, "password": password})
    st.session_state["access_token"] = data.get("access_token")
    st.session_state["token_type"] = data.get("token_type", "bearer")
    st.session_state["current_user"] = None
    return data


def register_user(email: str, password: str, full_name: str):
    payload = {"email": email, "password": password, "full_name": full_name}
    data = api_request("POST", "/auth/register", payload=payload)
    st.session_state["access_token"] = None
    st.session_state["current_user"] = data
    st.success("Account created. Please sign in with your new credentials.")
    return data


def load_current_user():
    if not st.session_state.get("access_token"):
        st.session_state["current_user"] = None
        return

    try:
        st.session_state["current_user"] = api_request("GET", "/auth/me", auth=True)
    except RuntimeError as exc:
        st.session_state["current_user"] = None
        st.session_state["access_token"] = None
        st.warning(str(exc))


def load_tasks():
    return api_request("GET", "/tasks/", auth=True)


def load_categories():
    return api_request("GET", "/categories/", auth=True)


def load_preferences():
    return api_request("GET", "/preferences/", auth=True)


def load_tags():
    return api_request("GET", "/tags/", auth=True)


def load_priorities():
    return api_request("GET", "/priorities/", auth=True)


def create_task(
    title: str,
    description: str,
    category_id: int | None,
    status: str,
    start_datetime: str | None = None,
    deadline: str | None = None,
    duration_minutes: int | None = None,
    importance: str | None = None,
    tags: list[str] | None = None,
    dependencies: list[int] | None = None,
):
    payload = {
        "title": title,
        "description": description or None,
        "status": status,
        "start_datetime": start_datetime,
        "deadline": deadline,
        "duration_minutes": duration_minutes,
        "importance": importance,
        "category_id": category_id,
        "tags": tags,
        "dependencies": dependencies,
    }
    return api_request("POST", "/tasks/", payload=payload, auth=True)


def update_task(task_id: int, **updates):
    return api_request("PUT", f"/tasks/{task_id}", payload=updates, auth=True)


def delete_task(task_id: int):
    return api_request("DELETE", f"/tasks/{task_id}", auth=True)


def format_timedelta(delta_seconds: float) -> str:
    total_seconds = int(abs(delta_seconds))
    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60
    
    parts = []
    if days > 0:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    if hours > 0:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes > 0 or not parts:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    
    return " ".join(parts)


def compute_task_remaining(task: dict) -> str:
    status = str(task.get("status") or "TODO")
    if status == "COMPLETED":
        return "Completed"
    
    start_value = task.get("start_datetime")
    duration = task.get("duration_minutes") or 0
    if not start_value:
        return "No start time"

    try:
        start_dt = datetime.fromisoformat(str(start_value).replace("Z", "+00:00"))
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
            
        end_dt = start_dt + timedelta(minutes=duration)
        remaining = (end_dt - datetime.now(timezone.utc)).total_seconds()
        
        if remaining < 0:
            return f"Overdue by {format_timedelta(remaining)}"
        return f"{format_timedelta(remaining)} remaining"
    except ValueError:
        return "Invalid date"


def create_category(name: str):
    return api_request("POST", "/categories/", payload={"name": name}, auth=True)


def create_preference(key: str, value: str):
    return api_request("POST", "/preferences/", payload={"key": key, "value": value}, auth=True)


def send_conversation_message(message: str):
    return api_request("POST", "/conversation/", payload={"message": message}, auth=True)


def get_google_status():
    return api_request("GET", "/auth/google/status", auth=True)


def connect_google_calendar():
    return api_request("GET", "/auth/google/login", auth=True)


def create_google_calendar_event(task_id: int):
    return api_request("POST", f"/tasks/{task_id}/calendar", auth=True)


def _iso_to_google_dates(iso_start: str, iso_end: str) -> tuple[str, str]:
    """Convert ISO datetimes to Google Calendar `dates` param format (UTC Z)."""
    def to_utc_z(s: str) -> str:
        if not s:
            return ""
        # Handle trailing Z or offset-aware strings
        if s.endswith("Z"):
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        else:
            dt = datetime.fromisoformat(s)
        dt_utc = dt.astimezone(timezone.utc)
        return dt_utc.strftime("%Y%m%dT%H%M%SZ")

    return to_utc_z(iso_start), to_utc_z(iso_end)


def build_google_event_edit_url(summary: str, description: str | None, start_iso: str | None, end_iso: str | None) -> str:
    base = "https://calendar.google.com/calendar/r/eventedit"
    params = {}
    if summary:
        params["text"] = summary
    if description:
        params["details"] = description
    if start_iso and end_iso:
        start, end = _iso_to_google_dates(start_iso, end_iso)
        if start and end:
            params["dates"] = f"{start}/{end}"

    return base + "?" + urllib.parse.urlencode(params)


def _status_badge_html(status: str) -> str:
    """Purely presentational: renders the existing status value as a styled badge."""
    css_class = str(status or "TODO").lower()
    label = str(status or "TODO").replace("_", " ").title()
    return f'<span class="badge badge-{css_class}">{label}</span>'


def _importance_badge_html(importance: str | None) -> str:
    """Purely presentational: renders the existing importance value as a styled badge."""
    if not importance:
        return '<span class="text-muted">No importance set</span>'
    css_class = str(importance).lower()
    return f'<span class="badge badge-{css_class}">{importance}</span>'


def _tag_pills_html(names: list[str]) -> str:
    """Purely presentational: renders the existing tag names as styled pills."""
    if not names:
        return '<span class="text-muted">No tags</span>'
    return "".join(f'<span class="pill">{name}</span>' for name in names)


if "backend_url" not in st.session_state:
    st.session_state["backend_url"] = DEFAULT_BACKEND_URL
if "access_token" not in st.session_state:
    st.session_state["access_token"] = None
if "current_user" not in st.session_state:
    st.session_state["current_user"] = None

for key in (LOGIN_EMAIL_KEY, LOGIN_PASSWORD_KEY, REGISTER_EMAIL_KEY, REGISTER_PASSWORD_KEY, REGISTER_FULL_NAME_KEY):
    st.session_state.setdefault(key, "")

st.session_state.setdefault(AUTH_MODE_KEY, "Login")
st.session_state.setdefault(AUTH_MODE_PREVIOUS_KEY, "Login")


def clear_auth_fields(active_mode: str):
    """Clear the inactive auth form values so switching modes does not leak sensitive input."""
    if active_mode == "Login":
        st.session_state[REGISTER_EMAIL_KEY] = ""
        st.session_state[REGISTER_PASSWORD_KEY] = ""
        st.session_state[REGISTER_FULL_NAME_KEY] = ""
    else:
        st.session_state[LOGIN_EMAIL_KEY] = ""
        st.session_state[LOGIN_PASSWORD_KEY] = ""


def handle_auth_mode_change(active_mode: str):
    """Clear the previous form's values whenever the user changes auth mode."""
    previous_mode = st.session_state.get(AUTH_MODE_PREVIOUS_KEY, active_mode)
    if previous_mode != active_mode:
        clear_auth_fields(previous_mode)
        st.session_state[AUTH_MODE_PREVIOUS_KEY] = active_mode

st.markdown(
    """
    <div class="app-header">
      <span class="app-eyebrow">✅ Productivity workspace</span>
      <h1>AI Productivity Assistant</h1>
      <p style="color:var(--color-text-secondary); font-size:0.95rem; margin-top:0.1rem;">
       
      </p>
    </div>
    """,
    unsafe_allow_html=True,
)

with st.sidebar:
    st.markdown(
        """
        <div style="display:flex; align-items:center; gap:0.5rem; margin-bottom:0.25rem;">
          <span style="font-size:1.3rem;">✅</span>
          <span style="font-weight:700; font-size:1.05rem; color:var(--color-text);">Productivity</span>
        </div>
        <p class="text-muted" style="margin-top:0;">Your workspace</p>
        """,
        unsafe_allow_html=True,
    )

    if st.session_state.get("access_token"):
        st.header("Account", divider="gray")
        if st.button("Sign out"):
            st.session_state["access_token"] = None
            st.session_state["current_user"] = None
            st.session_state["token_type"] = None
            # Safely clear login fields since they are not rendered on this screen
            st.session_state[LOGIN_EMAIL_KEY] = ""
            st.session_state[LOGIN_PASSWORD_KEY] = ""
            st.rerun()

        st.markdown('<p class="text-muted" style="margin-bottom:0.3rem;">Integrations</p>', unsafe_allow_html=True)
        try:
            google_status = get_google_status()
            if google_status.get("connected"):
                st.success(f"Google Calendar connected to {google_status.get('email') or 'your account'}")
            else:
                st.info("Google Calendar not connected yet")
        except RuntimeError as exc:
            st.warning(str(exc))
    else:
        st.header("Sign in", divider="gray")
        auth_mode = st.radio(
            "Mode",
            ["Login", "Register"],
            horizontal=True,
            key=AUTH_MODE_KEY,
            on_change=handle_auth_mode_change,
            args=(st.session_state.get(AUTH_MODE_KEY, "Login"),),
        )

        if auth_mode == "Register":
            email = st.text_input("Email", key=REGISTER_EMAIL_KEY)
            password = st.text_input("Password", type="password", key=REGISTER_PASSWORD_KEY)
            full_name = st.text_input("Full name", key=REGISTER_FULL_NAME_KEY)
            if st.button("Create account", type="primary"):
                if not email or not password:
                    st.error("Email and password are required")
                else:
                    try:
                        register_user(email, password, full_name)
                    except RuntimeError as exc:
                        st.error(str(exc))
        else:
            email = st.text_input("Email", key=LOGIN_EMAIL_KEY)
            password = st.text_input("Password", type="password", key=LOGIN_PASSWORD_KEY)
            if st.button("Log in", type="primary"):
                if not email or not password:
                    st.error("Email and password are required")
                else:
                    try:
                        login_user(email, password)
                        load_current_user()
                        st.success("Logged in successfully")
                        st.rerun()
                    except RuntimeError as exc:
                        st.error(str(exc))

if st.session_state.get("access_token"):
    load_current_user()

    user = st.session_state.get("current_user") or {}
    if user:
        initial = (user.get("full_name") or user.get("email") or "?")[:1].upper()
        st.markdown(
            f"""
            <div style="display:flex; align-items:center; gap:0.7rem; margin-bottom:1.4rem;">
              <div style="width:2.4rem; height:2.4rem; border-radius:50%; background:var(--color-primary-soft);
                          color:var(--color-primary); display:flex; align-items:center; justify-content:center;
                          font-weight:700; font-size:1rem;">{initial}</div>
              <div>
                <div style="font-weight:650; color:var(--color-text); font-size:1.05rem;">Welcome, {user.get('full_name')}</div>
                <div class="text-muted">{user.get('email', '')}</div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        st.warning("Could not load your user profile from the backend.")

    tab_assistant, tab_tasks, tab_priorities, tab_categories, tab_preferences = st.tabs(
        ["💬 Assistant", "📋 Tasks", "🎯 Priorities", "🏷️ Categories", "⚙️ Preferences"]
    )

    with tab_assistant:
        st.markdown(
            """
            <div class="section-title"><h2>Ask the assistant</h2></div>
            <p class="section-subtitle">Describe what you want in plain language - create a task, plan a
            goal, ask what to focus on, get recommendations, or ask about scheduling.</p>
            """,
            unsafe_allow_html=True,
        )
        st.session_state.setdefault("conversation_history", [])

        with st.form("conversation_form", clear_on_submit=True):
            message = st.text_area(
                "Message",
                placeholder='e.g. "Add a task to prepare the Q4 report tomorrow at 10am" '
                'or "What should I focus on today?"',
            )
            if st.form_submit_button("Send", type="primary"):
                if not message or not message.strip():
                    st.error("Please enter a message")
                else:
                    try:
                        result = send_conversation_message(message)
                        st.session_state["conversation_history"].append({"message": message, "result": result})
                    except RuntimeError as exc:
                        st.session_state["conversation_history"].append({"message": message, "error": str(exc)})

        for entry in reversed(st.session_state["conversation_history"]):
            with st.container(border=True):
                st.markdown(
                    f'<p class="text-muted" style="margin-bottom:0.3rem;">You asked</p>{entry["message"]}',
                    unsafe_allow_html=True,
                )
                if "error" in entry:
                    st.error(entry["error"])
                else:
                    result = entry["result"]
                    st.markdown(result.get("response") or "")
                    tags_html = ""
                    if result.get("intent"):
                        tags_html += f'<span class="badge">{result["intent"]}</span>'
                    if result.get("action"):
                        tags_html += f' <span class="text-muted">{result["action"]}</span>'
                    if tags_html:
                        st.markdown(
                            f'<div style="margin-top:0.4rem;">{tags_html}</div>', unsafe_allow_html=True
                        )

    with tab_tasks:
        st.markdown(
            """
            <div class="section-title"><h2>Manage tasks</h2></div>
            <p class="section-subtitle">Create, schedule, and organize your work.</p>
            """,
            unsafe_allow_html=True,
        )
        tasks = load_tasks()
        categories = load_categories()
        existing_tags = load_tags()
        existing_tag_names = sorted({t["name"] for t in existing_tags})
        importance_options = [None, "LOW", "MEDIUM", "HIGH", "CRITICAL"]
        importance_format = lambda value: "Unset" if value is None else value

        if st.button("🔗 Connect Google Calendar"):
            try:
                data = connect_google_calendar()
                url = data.get("authorization_url", "")
                st.info("Please click the link below to authorize:")
                st.markdown(f"### [👉 Authorize Google Calendar]({url})")
            except RuntimeError as exc:
                st.error(str(exc))
        category_options = {category["id"]: category["name"] for category in categories}

        with st.form("create_task_form"):
            st.markdown("##### New task")
            title = st.text_input("Title")
            description = st.text_area("Description")

            col_cat, col_status, col_importance = st.columns(3)
            with col_cat:
                selected_category = st.selectbox("Category", options=[None] + list(category_options.keys()), format_func=lambda value: "Uncategorized" if value is None else category_options[value])
            with col_status:
                task_status = st.selectbox(
                    "Task Status",
                    options=["TODO", "IN_PROGRESS", "PAUSED", "COMPLETED", "CANCELLED"],
                    index=0,
                )
            with col_importance:
                selected_importance = st.selectbox("Importance", options=importance_options, format_func=importance_format)

            st.markdown(
                "##### Scheduling  \n"
                "<span class='text-muted'>Start is when you'll work on it. Deadline is when it must be done.</span>",
                unsafe_allow_html=True,
            )
            col_start_date, col_start_time = st.columns(2)
            with col_start_date:
                start_date = st.date_input("Start date", value=None, min_value=None)
            with col_start_time:
                start_time = st.time_input("Start time", value=None)

            col_deadline_date, col_deadline_time = st.columns(2)
            with col_deadline_date:
                deadline_date = st.date_input("Deadline date", value=None, min_value=None, key="create_deadline_date")
            with col_deadline_time:
                deadline_time = st.time_input("Deadline time", value=None, key="create_deadline_time")

            duration_minutes = st.number_input("Duration (minutes)", min_value=0, step=15, value=60)

            st.markdown("##### Organize")
            selected_tags = st.multiselect(
                "Tags",
                options=existing_tag_names,
                accept_new_options=True,
                help="Pick existing tags or type a new name and press Enter",
            )
            dependency_options = {t["id"]: t["title"] for t in tasks}
            selected_dependencies = st.multiselect(
                "Depends on",
                options=list(dependency_options.keys()),
                format_func=lambda tid: dependency_options[tid],
            )
            submitted = st.form_submit_button("Create task", type="primary")
            if submitted:
                if not title:
                    st.error("Task title is required")
                else:
                    try:
                        start_datetime_iso = None
                        if start_date and start_time:
                            dt = datetime.combine(start_date, start_time).astimezone()
                            start_datetime_iso = dt.isoformat()

                        deadline_iso = None
                        if deadline_date and deadline_time:
                            dl = datetime.combine(deadline_date, deadline_time).astimezone()
                            deadline_iso = dl.isoformat()

                        create_task(
                            title,
                            description,
                            selected_category if selected_category is not None else None,
                            task_status,
                            start_datetime_iso,
                            deadline_iso,
                            duration_minutes if duration_minutes > 0 else None,
                            selected_importance,
                            selected_tags or None,
                            selected_dependencies or None,
                        )
                        st.success("Task created")
                        st.rerun()
                    except RuntimeError as exc:
                        st.error(str(exc))

        if tasks:
            task_df = pd.DataFrame(tasks)
            if not task_df.empty:
                task_df["category_name"] = task_df["category_id"].map(category_options).fillna("Uncategorized")
                task_df["remaining"] = task_df.apply(lambda row: compute_task_remaining(row.to_dict()), axis=1)
                task_df = task_df[["id", "title", "status", "remaining", "category_name", "owner_id"]]
            st.markdown("##### Overview")
            st.dataframe(
                task_df,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "id": st.column_config.NumberColumn("ID", width="small"),
                    "title": st.column_config.TextColumn("Title", width="medium"),
                    "status": st.column_config.TextColumn("Status", width="small"),
                    "remaining": st.column_config.TextColumn("Remaining"),
                    "category_name": st.column_config.TextColumn("Category", width="small"),
                    "owner_id": st.column_config.NumberColumn("Owner", width="small"),
                },
            )
            st.markdown("##### Task list")

            for task in tasks:
                status = task.get("status", "TODO")
                remaining_text = compute_task_remaining(task)
                duration = task.get("duration_minutes") or 0
                start_val = task.get("start_datetime")
                start_str = "N/A"
                end_str = "N/A"
                if start_val:
                    try:
                        s_dt = datetime.fromisoformat(start_val.replace("Z", "+00:00"))
                        if s_dt.tzinfo is None:
                            s_dt = s_dt.replace(tzinfo=timezone.utc)
                        e_dt = s_dt + timedelta(minutes=duration)
                        start_str = s_dt.strftime("%Y-%m-%d %H:%M")
                        end_str = e_dt.strftime("%Y-%m-%d %H:%M")
                    except:
                        pass

                deadline_val = task.get("deadline")
                deadline_str = "N/A"
                if deadline_val:
                    try:
                        dl_dt = datetime.fromisoformat(deadline_val.replace("Z", "+00:00"))
                        if dl_dt.tzinfo is None:
                            dl_dt = dl_dt.replace(tzinfo=timezone.utc)
                        deadline_str = dl_dt.strftime("%Y-%m-%d %H:%M")
                    except:
                        pass

                task_tag_names = [t["name"] for t in task.get("tags") or []]
                dependency_titles = [
                    next((t["title"] for t in tasks if t["id"] == dep_id), f"#{dep_id}")
                    for dep_id in (task.get("dependencies") or [])
                ]

                with st.container(border=True):
                    st.markdown(f'<div class="task-card-title">{task["title"]}</div>', unsafe_allow_html=True)
                    st.markdown(
                        f'<div class="task-card-meta">'
                        f'{_status_badge_html(status)}'
                        f'<span><span class="meta-label">Start</span>{start_str}</span>'
                        f'<span><span class="meta-label">Duration</span>{duration}m</span>'
                        f'<span><span class="meta-label">End</span>{end_str}</span>'
                        f'<span>{remaining_text}</span>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                    st.markdown(
                        f'<div class="task-card-meta">'
                        f'<span><span class="meta-label">Deadline</span>{deadline_str}</span>'
                        f'{_importance_badge_html(task.get("importance"))}'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                    st.markdown(_tag_pills_html(task_tag_names), unsafe_allow_html=True)
                    if dependency_titles:
                        st.markdown(
                            f'<p class="text-muted" style="margin-top:0.5rem;">Depends on: {", ".join(dependency_titles)}</p>',
                            unsafe_allow_html=True,
                        )
                    st.markdown("<div style='margin-top:0.6rem;'></div>", unsafe_allow_html=True)
                    col1, col2, col3, col4 = st.columns([1, 1, 1, 5])
                    with col1:
                        if st.button("✏️ Edit", key=f"update_btn_{task['id']}"):
                            st.session_state[f"edit_task_{task['id']}"] = not st.session_state.get(f"edit_task_{task['id']}", False)
                    with col2:
                        if st.button("🗑️ Delete", key=f"delete_btn_{task['id']}"):
                            st.session_state[f"confirm_delete_{task['id']}"] = True
                    with col3:
                        if st.button("🗓️ Calendar", key=f"calendar_{task['id']}"):
                            try:
                                result = create_google_calendar_event(task["id"])
                                summary = result.get("summary", task["title"]) if isinstance(result, dict) else task["title"]
                                description = result.get("description") if isinstance(result, dict) else None
                                start_iso = result.get("start") if isinstance(result, dict) else None
                                end_iso = result.get("end") if isinstance(result, dict) else None

                                calendar_url = build_google_event_edit_url(summary, description, start_iso, end_iso)
                                st.success(f"Prepared calendar event: {summary}")
                                st.markdown(f"[Open in Google Calendar]({calendar_url})")
                            except RuntimeError as exc:
                                st.error(str(exc))
                            except Exception as exc:
                                st.error(f"Unexpected error: {exc}")
                                
                    if st.session_state.get(f"confirm_delete_{task['id']}"):
                        st.warning("Are you sure you want to delete this task?")
                        c1, c2 = st.columns(2)
                        with c1:
                            if st.button("Confirm Delete", key=f"confirm_{task['id']}"):
                                try:
                                    delete_task(task['id'])
                                    st.success("Task deleted")
                                    st.session_state[f"confirm_delete_{task['id']}"] = False
                                    st.rerun()
                                except RuntimeError as exc:
                                    st.error(str(exc))
                        with c2:
                            if st.button("Cancel", key=f"cancel_del_{task['id']}"):
                                st.session_state[f"confirm_delete_{task['id']}"] = False
                                st.rerun()
                                
                    if st.session_state.get(f"edit_task_{task['id']}"):
                        with st.form(f"edit_form_{task['id']}"):
                            st.markdown("##### Edit task")
                            upd_title = st.text_input("Title", value=task["title"])
                            upd_description = st.text_area("Description", value=task.get("description") or "")
                            upd_status = st.selectbox(
                                "Status",
                                options=["TODO", "IN_PROGRESS", "PAUSED", "COMPLETED", "CANCELLED"],
                                index=["TODO", "IN_PROGRESS", "PAUSED", "COMPLETED", "CANCELLED"].index(status) if status in ["TODO", "IN_PROGRESS", "PAUSED", "COMPLETED", "CANCELLED"] else 0
                            )
                            def_date, def_time = None, None
                            if start_val:
                                try:
                                    s_dt_p = datetime.fromisoformat(start_val.replace("Z", "+00:00"))
                                    def_date = s_dt_p.date()
                                    def_time = s_dt_p.time()
                                except:
                                    pass
                            upd_date = st.date_input("Start date", value=def_date)
                            upd_time = st.time_input("Start time", value=def_time)

                            def_deadline_date, def_deadline_time = None, None
                            if deadline_val:
                                try:
                                    dl_dt_p = datetime.fromisoformat(deadline_val.replace("Z", "+00:00"))
                                    def_deadline_date = dl_dt_p.date()
                                    def_deadline_time = dl_dt_p.time()
                                except:
                                    pass
                            st.markdown("**Deadline** _(optional — when the task must be done by)_")
                            upd_deadline_date = st.date_input("Deadline date", value=def_deadline_date, key=f"deadline_date_{task['id']}")
                            upd_deadline_time = st.time_input("Deadline time", value=def_deadline_time, key=f"deadline_time_{task['id']}")

                            upd_duration = st.number_input("Duration (minutes)", min_value=0, step=15, value=duration)
                            upd_cat = st.selectbox(
                                "Category",
                                options=[None] + list(category_options.keys()),
                                format_func=lambda value: "Uncategorized" if value is None else category_options[value],
                                index=0 if not task.get("category_id") else (list(category_options.keys()).index(task["category_id"]) + 1 if task["category_id"] in category_options else 0)
                            )
                            current_importance = task.get("importance")
                            upd_importance = st.selectbox(
                                "Importance",
                                options=importance_options,
                                index=importance_options.index(current_importance) if current_importance in importance_options else 0,
                                format_func=importance_format,
                                key=f"importance_{task['id']}",
                            )
                            upd_tags = st.multiselect(
                                "Tags",
                                options=sorted(set(existing_tag_names) | set(task_tag_names)),
                                default=task_tag_names,
                                accept_new_options=True,
                                key=f"tags_{task['id']}",
                            )
                            edit_dependency_options = {t["id"]: t["title"] for t in tasks if t["id"] != task["id"]}
                            current_dependency_ids = [d for d in (task.get("dependencies") or []) if d in edit_dependency_options]
                            upd_dependencies = st.multiselect(
                                "Depends on",
                                options=list(edit_dependency_options.keys()),
                                default=current_dependency_ids,
                                format_func=lambda tid: edit_dependency_options[tid],
                                key=f"deps_{task['id']}",
                            )
                            if st.form_submit_button("Save Changes", type="primary"):
                                if not upd_title:
                                    st.error("Title is required")
                                else:
                                    try:
                                        start_iso = None
                                        if upd_date and upd_time:
                                            dt = datetime.combine(upd_date, upd_time).astimezone()
                                            start_iso = dt.isoformat()

                                        deadline_iso = None
                                        if upd_deadline_date and upd_deadline_time:
                                            dl = datetime.combine(upd_deadline_date, upd_deadline_time).astimezone()
                                            deadline_iso = dl.isoformat()

                                        update_task(
                                            task["id"],
                                            title=upd_title,
                                            description=upd_description,
                                            status=upd_status,
                                            start_datetime=start_iso,
                                            deadline=deadline_iso,
                                            duration_minutes=upd_duration,
                                            category_id=upd_cat,
                                            importance=upd_importance,
                                            tags=upd_tags,
                                            dependencies=upd_dependencies,
                                        )
                                        st.success("Task updated")
                                        st.session_state[f"edit_task_{task['id']}"] = False
                                        st.rerun()
                                    except RuntimeError as exc:
                                        st.error(str(exc))
        else:
            st.info("No tasks yet. Create one to get started.")

    with tab_priorities:
        st.markdown(
            """
            <div class="section-title"><h2>Today's priorities</h2></div>
            <p class="section-subtitle">Your active tasks, ranked by deadline, importance, effort, dependencies, and preferences.</p>
            """,
            unsafe_allow_html=True,
        )
        try:
            priorities = load_priorities()
        except RuntimeError as exc:
            priorities = []
            st.error(str(exc))

        if priorities:
            priority_tasks = {t["id"]: t for t in load_tasks()}

            for entry in priorities:
                priority_task = priority_tasks.get(entry["task_id"])
                if not priority_task:
                    continue

                score = entry["score"]
                tier_emoji = "🔥" if score >= 80 else ("🟠" if score >= 55 else "🟡")

                with st.container(border=True):
                    st.markdown(
                        f'<div class="task-card-title">{tier_emoji} {priority_task["title"]}</div>',
                        unsafe_allow_html=True,
                    )
                    st.markdown(
                        f'<div class="task-card-meta">'
                        f'{_importance_badge_html(priority_task.get("importance"))}'
                        f'<span><span class="meta-label">Priority</span>{score:.0f} / 100</span>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                    if entry.get("reasons"):
                        st.markdown(
                            f'<p class="text-muted">{" · ".join(entry["reasons"])}</p>',
                            unsafe_allow_html=True,
                        )
                    with st.expander("Why?"):
                        breakdown = entry["breakdown"]
                        for label, key in [
                            ("Deadline", "deadline"),
                            ("Importance", "importance"),
                            ("Dependencies", "dependencies"),
                            ("Effort", "effort"),
                            ("Preferences", "preferences"),
                        ]:
                            st.progress(breakdown[key] / 100.0, text=f"{label} — {breakdown[key]:.0f}")
        else:
            st.info("No active tasks to prioritize yet. Create a task to see it ranked here.")

    with tab_categories:
        st.markdown(
            """
            <div class="section-title"><h2>Categories</h2></div>
            <p class="section-subtitle">Group your tasks into meaningful buckets.</p>
            """,
            unsafe_allow_html=True,
        )
        categories = load_categories()
        with st.form("create_category_form"):
            st.markdown("##### New category")
            name = st.text_input("Category name")
            submitted = st.form_submit_button("Create category", type="primary")
            if submitted:
                if not name:
                    st.error("Category name is required")
                else:
                    try:
                        create_category(name)
                        st.success("Category created")
                        st.rerun()
                    except RuntimeError as exc:
                        st.error(str(exc))

        if categories:
            st.markdown("##### Your categories")
            st.dataframe(pd.DataFrame(categories), use_container_width=True, hide_index=True)
        else:
            st.info("No categories yet. Create your first one above.")

    with tab_preferences:
        st.markdown(
            """
            <div class="section-title"><h2>Preferences</h2></div>
            <p class="section-subtitle">Fine-tune how the assistant should work for you.</p>
            """,
            unsafe_allow_html=True,
        )
        preferences = load_preferences()
        st.caption(
            "Tip: set key **preferred_tags** or **preferred_categories** (comma-separated values) "
            "to influence the Priorities ranking."
        )
        with st.form("create_preference_form"):
            st.markdown("##### New preference")
            key = st.text_input("Preference key")
            value = st.text_input("Preference value")
            submitted = st.form_submit_button("Save preference", type="primary")
            if submitted:
                if not key or not value:
                    st.error("Both fields are required")
                else:
                    try:
                        create_preference(key, value)
                        st.success("Preference saved")
                        st.rerun()
                    except RuntimeError as exc:
                        st.error(str(exc))

        if preferences:
            st.markdown("##### Your preferences")
            st.dataframe(pd.DataFrame(preferences), use_container_width=True, hide_index=True)
        else:
            st.info("No preferences yet. Save your first one above.")
else:
    st.info("Log in or create an account to start managing your productivity data.")
