import os
from dotenv import load_dotenv
import streamlit as st
from supabase import create_client, Client

load_dotenv()


def _get_secret(name: str) -> str:
    try:
        if name in st.secrets:
            return str(st.secrets[name])
    except Exception:
        pass
    return os.getenv(name, "")


def get_supabase() -> Client:
    url = _get_secret("SUPABASE_URL").strip()
    key = _get_secret("SUPABASE_KEY").strip()
    if not url or not key:
        raise RuntimeError(
            "Missing SUPABASE_URL or SUPABASE_KEY. Add them to .env or .streamlit/secrets.toml."
        )
    return create_client(url, key)


def list_clients() -> list[dict]:
    sb = get_supabase()
    res = sb.table("clients").select("*").order("created_at", desc=True).execute()
    return res.data or []


def create_client_record(name: str, status: str = "Active") -> dict:
    sb = get_supabase()
    res = sb.table("clients").insert({"name": name.strip(), "status": status}).execute()
    return (res.data or [{}])[0]


def list_meetings(client_id: str | None = None) -> list[dict]:
    sb = get_supabase()
    query = sb.table("meetings").select("*").order("created_at", desc=True)
    if client_id:
        query = query.eq("client_id", client_id)
    res = query.execute()
    return res.data or []


def create_meeting_record(
    title: str,
    raw_notes: str,
    ai_summary: str = "",
    client_id: str | None = None,
) -> dict:
    sb = get_supabase()
    payload = {
        "title": title.strip(),
        "raw_notes": raw_notes.strip(),
        "ai_summary": ai_summary.strip(),
        "client_id": client_id,
    }
    res = sb.table("meetings").insert(payload).execute()
    return (res.data or [{}])[0]


def list_tasks(client_id: str | None = None) -> list[dict]:
    sb = get_supabase()
    query = sb.table("tasks").select("*").order("created_at", desc=True)
    if client_id:
        query = query.eq("client_id", client_id)
    res = query.execute()
    return res.data or []


def create_tasks_bulk(rows: list[dict]) -> list[dict]:
    if not rows:
        return []
    sb = get_supabase()
    res = sb.table("tasks").insert(rows).execute()
    return res.data or []


def update_task_status(task_id: str, status: str) -> None:
    sb = get_supabase()
    sb.table("tasks").update({"status": status}).eq("id", task_id).execute()

    
    def delete_task(task_id):
    return supabase.table("tasks").delete().eq("id", task_id).execute()


def delete_tasks_bulk(ids):
    if not ids:
        return None
    return supabase.table("tasks").delete().in_("id", ids).execute()