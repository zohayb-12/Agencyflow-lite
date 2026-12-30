import inspect
import json
import os
import re
import time
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from google import auth, genai
from google.genai import types

import db as db_module
from db import (
    create_client,
    create_tasks_bulk,
    delete_client,
    list_clients,
    list_tasks,
    update_task_status,
)

load_dotenv()
from auth import require_login
import html
st.set_page_config(
    page_title="AgencyFlow Lite",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

def safe_html(value) -> str:
    return html.escape(str(value or ""))

@st.cache_data(show_spinner=False)
def load_css(css_path: str) -> str:
    return Path(css_path).read_text(encoding="utf-8")


def _resolve_css_file() -> Path | None:
    base = Path(__file__).parent
    for rel in ("assets/style.css", "Assets/style.css"):
        candidate = base / rel
        if candidate.exists():
            return candidate
    return None


css_file = _resolve_css_file()
if css_file is not None:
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


def _guess_audio_mime(filename: str, declared_mime: str | None) -> str:
    if declared_mime and "/" in declared_mime:
        return declared_mime
    ext = Path(filename or "").suffix.lower()
    return {
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".ogg": "audio/ogg",
        ".webm": "audio/webm",
    }.get(ext, "audio/mpeg")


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
        raw_bytes = audio.getvalue()
        if not raw_bytes:
            continue
        contents.append(
            types.Part.from_bytes(
                data=raw_bytes,
                mime_type=_guess_audio_mime(getattr(audio, "name", ""), getattr(audio, "type", None)),
            )
        )

    if len(contents) == 1 and not (notes and notes.strip()):
        raise ValueError("Uploaded audio clips appear empty.")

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

    tasks = data.get("tasks")
    if not isinstance(tasks, list):
        tasks = []

    cleaned_tasks = []
    for item in tasks:
        if isinstance(item, dict):
            status = item.get("status", "To Do")
            if status not in ("To Do", "In Progress", "Done"):
                status = "To Do"
            task_text = str(item.get("task", "")).strip()
            if task_text:
                cleaned_tasks.append(
                    {
                        "task": task_text,
                        "owner": str(item.get("owner", "TBD")).strip() or "TBD",
                        "due_date": str(item.get("due_date", "TBD")).strip() or "TBD",
                        "status": status,
                    }
                )

    return {
        "summary": str(data.get("summary", "")).strip(),
        "tasks": cleaned_tasks,
    }


def _create_meeting_safe(client_id, title: str, raw_notes: str, summary: str):
    fn = getattr(db_module, "create_meeting_record", None)
    if callable(fn):
        try:
            return _call_with_supported_kwargs(
                fn,
                client_id=client_id,
                title=title,
                raw_notes=raw_notes,
                notes=raw_notes,
                summary=summary,
            )
        except Exception as exc:
            msg = str(exc)
            if "PGRST204" not in msg and "notes" not in msg.lower():
                raise

    sb = getattr(db_module, "supabase", None)
    if sb is None:
        raise RuntimeError("Supabase client not found in db.py.")

    payload = {
        "client_id": client_id,
        "title": title,
        "summary": summary,
    }
    try:
        res = sb.table("meetings").insert(payload).execute()
        return res.data[0] if getattr(res, "data", None) else payload
    except Exception:
        res = sb.table("meetings").insert({"client_id": client_id, "title": title}).execute()
        return res.data[0] if getattr(res, "data", None) else payload


def _save_meeting_and_tasks(client_id, title: str, raw_notes: str, summary: str, tasks: list):
    meeting_row = _create_meeting_safe(client_id, title, raw_notes, summary)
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
        rows=normalized_tasks,
        tasks=normalized_tasks,
        meeting_id=meeting_id,
        client_id=client_id,
    )
    clear_db_cache()


def _delete_tasks_from_db(task_ids: list) -> tuple[bool, str]:
    ids = [tid for tid in task_ids if tid is not None]
    if not ids:
        return True, "No tasks to delete."

    bulk_fn = getattr(db_module, "delete_tasks_bulk", None)
    if callable(bulk_fn):
        _call_with_supported_kwargs(bulk_fn, ids=ids, task_ids=ids)
        return True, f"Deleted {len(ids)} task(s)."

    single_fn = getattr(db_module, "delete_task", None)
    if callable(single_fn):
        for tid in ids:
            _call_with_supported_kwargs(single_fn, task_id=tid, id=tid)
        return True, f"Deleted {len(ids)} task(s)."

    sb = getattr(db_module, "supabase", None)
    if sb is not None:
        sb.table("tasks").delete().in_("id", ids).execute()
        return True, f"Deleted {len(ids)} task(s)."

    return False, "Supabase client missing in db.py."


def _clear_extraction_state(reset_audio: bool = False):
    for k in (
        "extracted_result",
        "extracted_client_id",
        "extracted_title",
        "extracted_notes",
    ):
        st.session_state.pop(k, None)
    if reset_audio:
        st.session_state["audio_reset"] = st.session_state.get("audio_reset", 0) + 1


if "active_page" not in st.session_state:
    st.session_state["active_page"] = "Meetings & AI Extractor"

if "audio_reset" not in st.session_state:
    st.session_state["audio_reset"] = 0

if "toast_msg" in st.session_state:
    st.toast(st.session_state.pop("toast_msg"))

try:
    require_login()
    clients = cached_list_clients()
    all_tasks_preview = cached_list_tasks(None)
except Exception as db_err:
    st.error(f"Supabase load error: {db_err}")
    clients, all_tasks_preview = [], []

client_map = {c["name"]: c["id"] for c in clients if "name" in c and "id" in c}
client_name_by_id = {v: k for k, v in client_map.items()}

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
            st.session_state.pop("confirm_clear_tasks", None)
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
                    st.session_state["toast_msg"] = "Client added."
                    st.rerun()
                else:
                    st.warning("Client name required.")

        
            for c in clients:
                cid = c.get("id")
                col_info, col_act = st.columns([5, 1])
                with col_info:
                    st.markdown(
                    f'<div class="af-panel"><strong style="font-size:1.04rem;">{safe_html(c.get("name", ""))}</strong>'
                    f'<br><span style="color:#B8A9F5;font-size:0.88rem;">{safe_html(c.get("notes") or c.get("retainer") or "Active")}</span></div>',
                    unsafe_allow_html=True,
                )
            with col_act:
                if cid is not None and st.button("Remove", key=f"del_client_{cid}"):
                    delete_client(cid)
                    clear_db_cache()
                    st.session_state["toast_msg"] = "Client removed."
                    st.rerun()
    with col_act:
        if cid is not None and st.button("Remove", key=f"del_client_{cid}"):
            delete_client(cid)
            clear_db_cache()
            st.session_state["toast_msg"] = "Client removed."
            st.rerun()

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
                key=f"audio_uploader_{st.session_state['audio_reset']}",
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
                st.markdown(f'<div class="af-panel">{safe_html(res.get("summary", ""))}</div>', unsafe_allow_html=True)

                st.markdown("### Extracted Tasks Preview")
                st.json(res.get("tasks", []))

                col_save, col_clear = st.columns([2, 1])
                save_clicked = col_save.button("Save Meeting & Tasks to Supabase", use_container_width=True)
                clear_clicked = col_clear.button("Clear Preview & Audio", use_container_width=True)

                if clear_clicked:
                    _clear_extraction_state(reset_audio=True)
                    st.session_state["toast_msg"] = "Preview cleared."
                    st.rerun()

                if save_clicked:
                    try:
                        _save_meeting_and_tasks(
                            client_id=st.session_state["extracted_client_id"],
                            title=st.session_state["extracted_title"],
                            raw_notes=st.session_state["extracted_notes"],
                            summary=res.get("summary", ""),
                            tasks=res.get("tasks", []),
                        )
                        _clear_extraction_state(reset_audio=True)
                        st.session_state["toast_msg"] = "Saved to Supabase."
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
        col_filter, col_done, col_clear = st.columns([2.2, 1, 1.2])
        selected_filter = col_filter.selectbox("Filter by Client", filter_options)
        client_filter_id = None if selected_filter == "All" else client_map.get(selected_filter)

        tasks = cached_list_tasks(client_filter_id)
        if client_filter_id is not None and tasks and "client_id" in tasks[0]:
            tasks = [t for t in tasks if t.get("client_id") == client_filter_id]

        done_ids = [t.get("id") for t in tasks if t.get("status") == "Done" and t.get("id") is not None]
        scope_ids = [t.get("id") for t in tasks if t.get("id") is not None]

        with col_done:
            st.write("")
            if st.button(f"Clear Done ({len(done_ids)})", disabled=not done_ids, use_container_width=True):
                ok, msg = _delete_tasks_from_db(done_ids)
                if ok:
                    clear_db_cache()
                    st.session_state["toast_msg"] = msg
                    st.rerun()
                else:
                    st.error(msg)

        with col_clear:
            st.write("")
            clear_label = "Clear Filtered" if client_filter_id is not None else "Clear All Tasks"
            if st.button(clear_label, disabled=not scope_ids, use_container_width=True):
                st.session_state["confirm_clear_tasks"] = selected_filter
                st.rerun()

        if st.session_state.get("confirm_clear_tasks") == selected_filter and scope_ids:
            st.warning(f"Confirm: '{selected_filter}' ke {len(scope_ids)} task(s) permanently delete karne hain?")
            c_yes, c_no = st.columns([1, 1])
            if c_yes.button("Yes, Delete", type="primary", use_container_width=True):
                ok, msg = _delete_tasks_from_db(scope_ids)
                st.session_state.pop("confirm_clear_tasks", None)
                if ok:
                    clear_db_cache()
                    st.session_state["toast_msg"] = msg
                    st.rerun()
                else:
                    st.error(msg)
            if c_no.button("Cancel", use_container_width=True):
                st.session_state.pop("confirm_clear_tasks", None)
                st.rerun()

        statuses = ["To Do", "In Progress", "Done"]

        if not tasks:
            st.info("No tasks in this view.")

        for idx_row, t in enumerate(tasks):
            tid = t.get("id")
            key_base = tid if tid is not None else f"row_{idx_row}"
            client_label = client_name_by_id.get(t.get("client_id"), "")
            st.markdown('<div class="af-panel">', unsafe_allow_html=True)
            col1, col2, col3, col4, col5 = st.columns([3.8, 1.8, 1.8, 1.8, 0.9])
            title_txt = f"**{t.get('task', '')}**"
            if client_label:
                title_txt += f"  ·  `{client_label}`"
            col1.markdown(title_txt)
            col2.caption(f"Owner: {t.get('owner', 'TBD')}")
            col3.caption(f"Due: {t.get('due_date', 'TBD')}")
            current_status = t.get("status", "To Do")
            s_idx = statuses.index(current_status) if current_status in statuses else 0
            new_status = col4.selectbox(
                "Status",
                statuses,
                index=s_idx,
                key=f"status_{key_base}",
                label_visibility="collapsed",
            )
            delete_clicked = col5.button("✕", key=f"del_{key_base}", help="Delete task")
            st.markdown("</div>", unsafe_allow_html=True)

            if delete_clicked:
                if tid is None:
                    st.error("Task ID missing; sync data first.")
                else:
                    ok, msg = _delete_tasks_from_db([tid])
                    if ok:
                        clear_db_cache()
                        st.session_state["toast_msg"] = msg
                        st.rerun()
                    else:
                        st.error(msg)
            elif new_status != current_status and tid is not None:
                update_task_status(tid, new_status)
                clear_db_cache()
                st.rerun()
except Exception as page_err:
    st.exception(page_err)