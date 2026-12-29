import json
import os
import re
import time
import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import types

from db import (
    create_client,
    load_clients,
    load_meetings,
    load_tasks,
    save_meeting_with_tasks,
    update_task_status,
)

load_dotenv()

st.set_page_config(
    page_title="AgencyFlow Lite",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

CUSTOM_CSS = """
<style>
    .stApp {
        background:
            radial-gradient(circle at 12% 8%, rgba(139, 92, 246, 0.18), transparent 36%),
            radial-gradient(circle at 88% 18%, rgba(45, 212, 191, 0.09), transparent 34%),
            #090711;
        color: #F4F2FF;
    }
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #100B20 0%, #0B0715 100%);
        border-right: 1px solid rgba(167, 139, 250, 0.16);
    }
    .af-hero {
        background: linear-gradient(135deg, rgba(139, 92, 246, 0.18), rgba(18, 12, 36, 0.92));
        border: 1px solid rgba(167, 139, 250, 0.28);
        border-radius: 18px;
        padding: 20px 24px;
        margin-bottom: 18px;
    }
    .af-hero h1 {
        margin: 0;
        font-size: 1.65rem;
        letter-spacing: -0.02em;
        color: #FFFFFF;
    }
    .af-hero p {
        margin: 6px 0 0;
        color: #C4B5FD;
        font-size: 0.94rem;
    }
    .af-card {
        background: rgba(20, 14, 38, 0.82);
        border: 1px solid rgba(167, 139, 250, 0.18);
        border-radius: 14px;
        padding: 16px 18px;
        margin-bottom: 12px;
    }
    .af-pill {
        display: inline-block;
        padding: 3px 10px;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 600;
        background: rgba(45, 212, 191, 0.14);
        color: #5EEAD4;
        border: 1px solid rgba(45, 212, 191, 0.35);
        margin-bottom: 8px;
    }
    .stButton > button, .stFormSubmitButton > button {
        background: linear-gradient(135deg, #7C3AED, #6D28D9);
        color: #FFFFFF;
        border: 1px solid rgba(196, 181, 253, 0.35);
        border-radius: 10px;
        font-weight: 600;
    }
    .stButton > button:hover, .stFormSubmitButton > button:hover {
        border-color: #2DD4BF;
        color: #FFFFFF;
    }
</style>
"""
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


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

    client = genai.Client(api_key=api_key)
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
        "gemini-2.5-flash-lite",
        "gemini-flash-latest",
    ]
    response = None
    last_exc = None

    for model_name in models_to_try:
        for attempt in range(2):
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
                    time.sleep(2 * (attempt + 1))
                    continue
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


with st.sidebar:
    st.markdown("### ⚡ AgencyFlow Lite")
    st.caption("Client ops, unified AI notes & task board")
    page = st.radio(
        "Navigation",
        ["Clients", "Meetings & AI Extractor", "Tasks"],
        label_visibility="collapsed",
    )

clients = load_clients() or []
client_map = {c["name"]: c["id"] for c in clients if "name" in c and "id" in c}

if page == "Clients":
    st.markdown(
        '<div class="af-hero"><div class="af-pill">ROSTER</div>'
        "<h1>Clients</h1><p>Manage active accounts and retainers.</p></div>",
        unsafe_allow_html=True,
    )
    with st.form("add_client_form", clear_on_submit=True):
        col1, col2 = st.columns(2)
        name = col1.text_input("Client Name")
        retainer = col2.text_input("Retainer / Notes (optional)")
        if st.form_submit_button("Add Client"):
            if name.strip():
                create_client(name.strip(), retainer.strip())
                st.success("Client added.")
                st.rerun()
            else:
                st.warning("Client name required.")

    for c in clients:
        st.markdown(
            f'<div class="af-card"><strong>{c.get("name", "")}</strong>'
            f'<br><span style="color:#A78BFA;font-size:0.88rem;">{c.get("notes", "") or "Active account"}</span></div>',
            unsafe_allow_html=True,
        )

elif page == "Meetings & AI Extractor":
    st.markdown(
        '<div class="af-hero"><div class="af-pill">UNIFIED AI</div>'
        "<h1>Meetings & AI Extractor</h1>"
        "<p>Merge text notes with multiple audio clips into one summary and task list.</p></div>",
        unsafe_allow_html=True,
    )

    if not client_map:
        st.info("Pehle Clients tab mein kam az kam ek client add kar lo.")
    else:
        selected_client_name = st.selectbox("Client", list(client_map.keys()))
        meeting_title = st.text_input("Meeting Title", placeholder="Weekly Sync & Ads Review")
        raw_notes = st.text_area("Meeting Notes (optional if audio uploaded)", height=150)
        uploaded_audios = st.file_uploader(
            "Upload Meeting Audio Clips (multiple allowed)",
            type=["mp3", "wav", "m4a", "ogg", "webm"],
            accept_multiple_files=True,
        )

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
            st.markdown(f'<div class="af-card">{res.get("summary", "")}</div>', unsafe_allow_html=True)

            st.markdown("### Extracted Tasks Preview")
            st.json(res.get("tasks", []))

            if st.button("Save Meeting & Tasks to Supabase"):
                try:
                    save_meeting_with_tasks(
                        client_id=st.session_state["extracted_client_id"],
                        title=st.session_state["extracted_title"],
                        raw_notes=st.session_state["extracted_notes"],
                        summary=res.get("summary", ""),
                        tasks=res.get("tasks", []),
                    )
                    st.success("Saved to Supabase.")
                except Exception as e:
                    st.error(f"Save error: {e}")

elif page == "Tasks":
    st.markdown(
        '<div class="af-hero"><div class="af-pill">EXECUTION</div>'
        "<h1>Tasks Board</h1><p>Track deliverables, owners, deadlines, and status.</p></div>",
        unsafe_allow_html=True,
    )
    filter_options = ["All"] + list(client_map.keys())
    selected_filter = st.selectbox("Filter by Client", filter_options)
    client_filter_id = None if selected_filter == "All" else client_map.get(selected_filter)

    tasks = load_tasks(client_filter_id) or []
    statuses = ["To Do", "In Progress", "Done"]

    for t in tasks:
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
        if new_status != current_status:
            update_task_status(t["id"], new_status)
            st.rerun()