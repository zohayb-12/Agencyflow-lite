import inspect
import json
import os
import re
import time
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import types

from db import (
    create_client,
    create_meeting_record,
    create_tasks_bulk,
    list_clients,
    list_tasks,
    update_task_status,
)

load_dotenv()

st.set_page_config(
    page_title="AgencyFlow Lite",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_data(show_spinner=False)
def load_css(css_path: str) -> str:
    return Path(css_path).read_text(encoding="utf-8")


css_file = Path(__file__).parent / "assets" / "style.css"
if css_file.exists():
    st.markdown(f"<style>\n{load_css(str(css_file))}\n</style>", unsafe_allow_html=True)


def _call_with_supported_kwargs(fn, *args, **kwargs):
    params = inspect.signature(fn).parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if accepts_var_kw:
        return fn(*args, **kwargs)
    filtered = {k: v for k, v in kwargs.items() if k in params}
    return fn(*args, **filtered)


@st.cache_data(ttl=30, show_spinner=False)
def cached_list_clients():
    return list_clients() or []


@st.cache_data(ttl=30, show_spinner=False)
def cached_list_tasks(client_id=None):
    try:
        return _call_with_supported_kwargs(list_tasks, client_id=client_id) or []
    except TypeError:
        return list_tasks() or []


def clear_db_cache():
    cached_list_clients.clear()
    cached_list_tasks.clear()


@st.cache_resource
def _get_genai_client(api_key: str):
    return genai.Client(api_key=api_key)


def _get_gemini_key() -> str:
    try:
        if "GEMINI_API_KEY" in st.secrets:
            return str(st.secrets["GEMINI_API_KEY"]).strip()
    except Exception:
        pass
    return os.getenv("GEMINI_API_KEY", "").strip()


def extract_meeting_unified(notes: str, audio_files: list | None = None) -> dict:
    api_key = _get_gemini_key()
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY in .env or Streamlit secrets.")

    client = _get_genai_client(api_key)
    prompt = f"""
You are a senior agency project manager.
Combine the text meeting notes AND all attached audio clips into ONE unified extraction.
Deduplicate overlapping action items across text and audio.
Return ONLY valid JSON (no markdown fences) with this exact schema:
{{
  "summary": "Concise 2-4 sentence unified summary covering text and audio",
  "tasks": [
    {{
      "task": "Clear actionable task",
      "owner": "Person/role or TBD",
      "due_date": "Date/day or TBD",
      "status": "To Do"
    }}
  ]
}}

Meeting notes:
{notes.strip() if notes and notes.strip() else "None provided; rely on attached audio clips."}
""".strip()

    contents: list = [prompt]
    for audio in audio_files or []:
        contents.append(
            types.Part.from_bytes(
                data=audio.getvalue(),
                mime_type=audio.type or "audio/mpeg",
            )
        )

    models_to_try = [
        "gemini-3.5-flash-lite",
        "gemini-flash-latest",
    ]
    response = None
    last_exc = None

    for model_name in models_to_try:
        for _ in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                )
                break
            except Exception as exc:
                last_exc = exc
                msg = str(exc)
                if "503" in msg or "UNAVAILABLE" in msg or "429" in msg:
                    time.sleep(1)
                    continue
                if "404" in msg or "NOT_FOUND" in msg:
                    break
                raise
        if response is not None:
            break

    if response is None:
        raise last_exc

    raw_text = (response.text or "").strip()
    raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.IGNORECASE).strip()
    data = json.loads(raw_text)
    if not isinstance(data, dict):
        raise ValueError("Model did not return a JSON object.")
    data.setdefault("summary", "")
    data.setdefault("tasks", [])
    return data


def _save_meeting_and_tasks(client_id, title: str, raw_notes: str, summary: str, tasks: list):
    meeting_row = _call_with_supported_kwargs(
        create_meeting_record,
        client_id=client_id,
        title=title,
        raw_notes=raw_notes,
        notes=raw_notes,
        summary=summary,
    )
    if isinstance(meeting_row, dict):
        meeting_id = meeting_row.get("id")
    elif isinstance(meeting_row, (list, tuple)) and meeting_row:
        first = meeting_row[0]
        meeting_id = first.get("id") if isinstance(first, dict) else first
    else:
        meeting_id = meeting_row

    normalized_tasks = []
    for t in tasks or []:
        if isinstance(t, dict):
            item = dict(t)
            item["client_id"] = client_id
            item["meeting_id"] = meeting_id
            normalized_tasks.append(item)

    _call_with_supported_kwargs(
        create_tasks_bulk,
        meeting_id=meeting_id,
        client_id=client_id,
        tasks=normalized_tasks,
        rows=normalized_tasks,
    )
    clear_db_cache()


if "active_page" not in st.session_state:
    st.session_state["active_page"] = "Meetings & AI Extractor"

if "save_toast_msg" in st.session_state:
    st.toast(st.session_state.pop("save_toast_msg"))

try:
    clients = cached_list_clients()
    all_tasks_preview = cached_list_tasks(None)
except Exception as db_err:
    st.error(f"Supabase load error: {db_err}")
    clients, all_tasks_preview = [], []

client_map = {c["name"]: c["id"] for c in clients if "name" in c and "id" in c}

nav_items = [
    ("Clients", "01  Clients"),
    ("Meetings & AI Extractor", "02  Meetings & AI"),
    ("Tasks", "03  Tasks Board"),
]

with st.sidebar:
    st.markdown(
        '<div class="af-brand">'
        '<div class="af-brand-top"><span>⚡ AgencyFlow</span><span class="af-live-dot"></span></div>'
        '<div class="af-brand-sub">Client Ops • Unified AI • Supabase</div>'
        "</div>",
        unsafe_allow_html=True,
    )
    st.markdown('<div class="af-nav-label">Workspace</div>', unsafe_allow_html=True)

    for page_key, label in nav_items:
        is_active = st.session_state["active_page"] == page_key
        if st.button(
            label,
            key=f"nav_{page_key}",
            type="primary" if is_active else "secondary",
            use_container_width=True,
        ):
            st.session_state["active_page"] = page_key
            st.rerun()

    c_stat1, c_stat2 = st.columns(2)
    c_stat1.metric("Clients", len(clients))
    c_stat2.metric("Tasks", len(all_tasks_preview))
    st.write("")
    if st.button("↻ Sync Data", key="sync_btn", use_container_width=True):
        clear_db_cache()
        st.rerun()

page = st.session_state["active_page"]

try:
    if page == "Clients":
        st.markdown(
            '<div class="af-hero"><div class="af-badge">Roster</div>'
            "<h1>Clients</h1><p>Manage active accounts, retainers, and workspace context.</p></div>",
            unsafe_allow_html=True,
        )
        with st.form("add_client_form", clear_on_submit=True):
            col1, col2 = st.columns(2)
            name = col1.text_input("Client Name")
            retainer = col2.text_input("Retainer / Notes (optional)")
            if st.form_submit_button("Add Client"):
                if name.strip():
                    _call_with_supported_kwargs(
                        create_client,
                        name=name.strip(),
                        notes=retainer.strip(),
                        retainer=retainer.strip(),
                    )
                    clear_db_cache()
                    st.success("Client added.")
                    st.rerun()
                else:
                    st.warning("Client name required.")

        for c in clients:
            st.markdown(
                f'<div class="af-panel"><strong style="font-size:1.04rem;">{c.get("name", "")}</strong>'
                f'<br><span style="color:#B8A9F5;font-size:0.88rem;">{c.get("notes") or c.get("retainer") or "Active account"}</span></div>',
                unsafe_allow_html=True,
            )

    elif page == "Meetings & AI Extractor":
        st.markdown(
            '<div class="af-hero"><div class="af-badge">Unified Multi-Modal AI</div>'
            "<h1>Meetings & AI Extractor</h1>"
            "<p>Merge text notes with multiple audio clips into one deduplicated summary and task board.</p></div>",
            unsafe_allow_html=True,
        )

        if not client_map:
            st.info("Pehle Clients tab mein kam az kam ek client add kar lo.")
        else:
            st.markdown('<div class="af-panel">', unsafe_allow_html=True)
            col_a, col_b = st.columns([1, 1.4])
            selected_client_name = col_a.selectbox("Client", list(client_map.keys()))
            meeting_title = col_b.text_input("Meeting Title", placeholder="Weekly Sync & Ads Review")
            raw_notes = st.text_area("Meeting Notes (optional if audio uploaded)", height=150)
            uploaded_audios = st.file_uploader(
                "Upload Meeting Audio Clips (multiple allowed)",
                type=["mp3", "wav", "m4a", "ogg", "webm"],
                accept_multiple_files=True,
            )
            st.markdown("</div>", unsafe_allow_html=True)

            if uploaded_audios:
                st.caption("Attached clips: " + ", ".join(f.name for f in uploaded_audios))

            if st.button("Extract Unified Summary & Tasks"):
                if not raw_notes.strip() and not uploaded_audios:
                    st.warning("Text notes ya kam az kam ek audio file do.")
                else:
                    with st.spinner("Extracting unified summary and tasks..."):
                        try:
                            result = extract_meeting_unified(raw_notes, uploaded_audios)
                            st.session_state["extracted_result"] = result
                            st.session_state["extracted_client_id"] = client_map[selected_client_name]
                            st.session_state["extracted_title"] = meeting_title.strip() or f"{selected_client_name} Sync"
                            st.session_state["extracted_notes"] = raw_notes.strip()
                        except Exception as e:
                            st.error(f"Gemini error: {e}")

            if "extracted_result" in st.session_state:
                res = st.session_state["extracted_result"]
                st.markdown("### Unified Summary")
                st.markdown(f'<div class="af-panel">{res.get("summary", "")}</div>', unsafe_allow_html=True)

                st.markdown("### Extracted Tasks Preview")
                st.json(res.get("tasks", []))

                if st.button("Save Meeting & Tasks to Supabase"):
                    try:
                        _save_meeting_and_tasks(
                            client_id=st.session_state["extracted_client_id"],
                            title=st.session_state["extracted_title"],
                            raw_notes=st.session_state["extracted_notes"],
                            summary=res.get("summary", ""),
                            tasks=res.get("tasks", []),
                        )
                        for k in (
                            "extracted_result",
                            "extracted_client_id",
                            "extracted_title",
                            "extracted_notes",
                        ):
                            st.session_state.pop(k, None)
                        st.session_state["save_toast_msg"] = "Saved to Supabase."
                        st.rerun()
                    except Exception as e:
                        st.error(f"Save error: {e}")

    elif page == "Tasks":
        st.markdown(
            '<div class="af-hero"><div class="af-badge">Execution Board</div>'
            "<h1>Tasks Board</h1><p>Track deliverables, owners, deadlines, and live status.</p></div>",
            unsafe_allow_html=True,
        )
        filter_options = ["All"] + list(client_map.keys())
        selected_filter = st.selectbox("Filter by Client", filter_options)
        client_filter_id = None if selected_filter == "All" else client_map.get(selected_filter)

        tasks = cached_list_tasks(client_filter_id)
        if client_filter_id is not None and tasks and "client_id" in tasks[0]:
            tasks = [t for t in tasks if t.get("client_id") == client_filter_id]

        statuses = ["To Do", "In Progress", "Done"]

        for t in tasks:
            st.markdown('<div class="af-panel">', unsafe_allow_html=True)
            col1, col2, col3, col4 = st.columns([4, 2, 2, 2])
            col1.markdown(f"**{t.get('task', '')}**")
            col2.caption(f"Owner: {t.get('owner', 'TBD')}")
            col3.caption(f"Due: {t.get('due_date', 'TBD')}")
            current_status = t.get("status", "To Do")
            idx = statuses.index(current_status) if current_status in statuses else 0
            new_status = col4.selectbox(
                "Status",
                statuses,
                index=idx,
                key=f"status_{t.get('id')}",
                label_visibility="collapsed",
            )
            st.markdown("</div>", unsafe_allow_html=True)
            if new_status != current_status:
                update_task_status(t["id"], new_status)
                clear_db_cache()
                st.rerun()
except Exception as page_err:
    st.exception(page_err)