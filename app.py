import json
import os
import re
from dotenv import load_dotenv
from google import genai
import streamlit as st

from db import (
    create_client_record,
    create_meeting_record,
    create_tasks_bulk,
    list_clients,
    list_meetings,
    list_tasks,
    update_task_status,
)

load_dotenv()

st.set_page_config(
    page_title="AgencyFlow Lite (v2)",
    page_icon="⚡",
    layout="wide",
)


def _get_gemini_key() -> str:
    try:
        if "GEMINI_API_KEY" in st.secrets:
            return str(st.secrets["GEMINI_API_KEY"]).strip()
    except Exception:
        pass
    return os.getenv("GEMINI_API_KEY", "").strip()


def extract_meeting_with_gemini(notes: str) -> dict:
    api_key = _get_gemini_key()
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY in .env or Streamlit secrets.")

    client = genai.Client(api_key=api_key)
    prompt = f"""
You are an agency project manager assistant.
Analyze the following meeting notes and return ONLY valid JSON (no markdown fences) with this exact structure:
{{
  "summary": "2-3 sentence concise summary",
  "tasks": [
    {{
      "task": "actionable task",
      "owner": "person or role or TBD",
      "due_date": "date or TBD",
      "status": "To Do"
    }}
  ]
}}

Meeting notes:
{notes}
""".strip()

    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
    )
    text = (response.text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Gemini output was not a JSON object.")
    data.setdefault("summary", "")
    data.setdefault("tasks", [])
    return data


st.title("AgencyFlow Lite (v2)")
st.caption("Streamlit + Gemini API + Supabase PostgreSQL")

page = st.sidebar.radio(
    "Navigation",
    ["Clients", "Meetings & AI Extractor", "Tasks"],
)

try:
    clients = list_clients()
except Exception as exc:
    st.error(f"Supabase connection error: {exc}")
    st.stop()

client_map = {c["name"]: c["id"] for c in clients}
id_to_name = {c["id"]: c["name"] for c in clients}

if page == "Clients":
    st.subheader("Clients")
    with st.form("add_client_form", clear_on_submit=True):
        name = st.text_input("Client Name")
        status = st.selectbox("Status", ["Active", "Onboarding", "Paused"])
        submitted = st.form_submit_button("Add Client")
        if submitted:
            if not name.strip():
                st.warning("Client name required.")
            else:
                create_client_record(name, status)
                st.success(f"Added client: {name}")
                st.rerun()

    st.dataframe(
        [
            {
                "Name": c.get("name"),
                "Status": c.get("status"),
                "Created": c.get("created_at"),
            }
            for c in clients
        ],
        use_container_width=True,
    )

elif page == "Meetings & AI Extractor":
    st.subheader("Meetings & AI Extractor")
    client_names = ["None"] + list(client_map.keys())
    selected_client_name = st.selectbox("Client", client_names)
    selected_client_id = None if selected_client_name == "None" else client_map[selected_client_name]

    title = st.text_input("Meeting Title")
    raw_notes = st.text_area("Raw Meeting Notes", height=180)

    if "ai_draft" not in st.session_state:
        st.session_state.ai_draft = None

    if st.button("Extract Summary & Tasks with Gemini"):
        if not raw_notes.strip():
            st.warning("Paste meeting notes first.")
        else:
            with st.spinner("Extracting with Gemini..."):
                try:
                    st.session_state.ai_draft = extract_meeting_with_gemini(raw_notes)
                except Exception as exc:
                    st.error(f"Gemini error: {exc}")

    if st.session_state.ai_draft:
        draft = st.session_state.ai_draft
        summary_edit = st.text_area("AI Summary", value=draft.get("summary", ""), height=100)
        tasks_preview = draft.get("tasks", [])
        st.write("Extracted Tasks Preview:")
        st.json(tasks_preview)

        if st.button("Save Meeting & Tasks to Supabase"):
            if not title.strip():
                st.warning("Enter a meeting title before saving.")
            else:
                meeting = create_meeting_record(
                    title=title,
                    raw_notes=raw_notes,
                    ai_summary=summary_edit,
                    client_id=selected_client_id,
                )
                meeting_id = meeting.get("id")
                task_rows = [
                    {
                        "meeting_id": meeting_id,
                        "client_id": selected_client_id,
                        "task": str(t.get("task", "")).strip(),
                        "owner": str(t.get("owner", "TBD")).strip() or "TBD",
                        "due_date": str(t.get("due_date", "TBD")).strip() or "TBD",
                        "status": str(t.get("status", "To Do")).strip() or "To Do",
                    }
                    for t in tasks_preview
                    if str(t.get("task", "")).strip()
                ]
                create_tasks_bulk(task_rows)
                st.session_state.ai_draft = None
                st.success(f"Saved meeting and {len(task_rows)} tasks.")
                st.rerun()

    st.divider()
    st.markdown("### Saved Meetings")
    meetings = list_meetings()
    for m in meetings:
        cname = id_to_name.get(m.get("client_id"), "Unassigned")
        with st.expander(f"{m.get('title')} — {cname}"):
            st.write("**Summary:**", m.get("ai_summary") or "—")
            st.write("**Notes:**", m.get("raw_notes") or "—")

elif page == "Tasks":
    st.subheader("Tasks")
    filter_choice = st.selectbox("Filter by Client", ["All"] + list(client_map.keys()))
    filter_id = None if filter_choice == "All" else client_map[filter_choice]
    tasks = list_tasks(client_id=filter_id)

    if not tasks:
        st.info("No tasks yet.")
    else:
        for t in tasks:
            col1, col2, col3, col4 = st.columns([4, 2, 2, 2])
            col1.write(t.get("task"))
            col2.write(f"Owner: {t.get('owner', 'TBD')}")
            col3.write(f"Due: {t.get('due_date', 'TBD')}")
            current_status = t.get("status", "To Do")
            statuses = ["To Do", "In Progress", "Done"]
            idx = statuses.index(current_status) if current_status in statuses else 0
            new_status = col4.selectbox(
                "Status",
                statuses,
                index=idx,
                key=f"status_{t['id']}",
                label_visibility="collapsed",
            )
            if new_status != current_status:
                update_task_status(t["id"], new_status)
                st.rerun()