import os
from dotenv import load_dotenv
from supabase import Client, create_client as _create_supabase_client

load_dotenv()


def _get_secret_or_env(key: str) -> str:
    try:
        import streamlit as st

        if key in st.secrets:
            return str(st.secrets[key]).strip()
    except Exception:
        pass
    return os.getenv(key, "").strip()


def _init_supabase() -> Client:
    url = _get_secret_or_env("SUPABASE_URL")
    key = _get_secret_or_env("SUPABASE_KEY")
    if not url or not key:
        raise RuntimeError("Missing SUPABASE_URL or SUPABASE_KEY in .env or Streamlit secrets.")
    return _create_supabase_client(url, key)


supabase: Client = _init_supabase()


def list_clients():
    res = supabase.table("clients").select("*").order("id", desc=False).execute()
    return res.data or []


def create_client(name: str, notes: str = "", retainer: str = ""):
    payload = {"name": name}
    detail = (notes or retainer or "").strip()
    if detail:
        payload["notes"] = detail
    try:
        res = supabase.table("clients").insert(payload).execute()
    except Exception:
        fallback = {"name": name}
        if retainer:
            fallback["retainer"] = retainer
        res = supabase.table("clients").insert(fallback).execute()
    return res.data[0] if res.data else payload


def create_meeting_record(
    client_id,
    title: str,
    raw_notes: str = "",
    notes: str = "",
    summary: str = "",
):
    text_notes = (raw_notes or notes or "").strip()
    payload = {
        "client_id": client_id,
        "title": title,
        "raw_notes": text_notes,
        "summary": summary,
    }
    try:
        res = supabase.table("meetings").insert(payload).execute()
    except Exception:
        fallback = {
            "client_id": client_id,
            "title": title,
            "notes": text_notes,
            "summary": summary,
        }
        res = supabase.table("meetings").insert(fallback).execute()
    return res.data[0] if res.data else payload


def create_tasks_bulk(rows=None, tasks=None, meeting_id=None, client_id=None):
    items = rows if rows is not None else (tasks or [])
    if not items:
        return []

    prepared = []
    for item in items:
        if not isinstance(item, dict):
            continue
        row = {
            "client_id": item.get("client_id", client_id),
            "meeting_id": item.get("meeting_id", meeting_id),
            "task": str(item.get("task", "")).strip(),
            "owner": str(item.get("owner", "TBD")).strip() or "TBD",
            "due_date": str(item.get("due_date", "TBD")).strip() or "TBD",
            "status": item.get("status") if item.get("status") in ("To Do", "In Progress", "Done") else "To Do",
        }
        if row["task"]:
            prepared.append(row)

    if not prepared:
        return []

    res = supabase.table("tasks").insert(prepared).execute()
    return res.data or prepared


def list_tasks(client_id=None):
    query = supabase.table("tasks").select("*").order("id", desc=False)
    if client_id is not None:
        query = query.eq("client_id", client_id)
    res = query.execute()
    return res.data or []


def update_task_status(task_id, status: str):
    res = supabase.table("tasks").update({"status": status}).eq("id", task_id).execute()
    return res.data


def delete_task(task_id):
    return supabase.table("tasks").delete().eq("id", task_id).execute()


def delete_tasks_bulk(ids=None, task_ids=None):
    target_ids = [i for i in (ids if ids is not None else (task_ids or [])) if i is not None]
    if not target_ids:
        return None
    return supabase.table("tasks").delete().in_("id", target_ids).execute()

def delete_client(client_id: int) -> None:
    sb = _get_client()
    sb.table("clients").delete().eq("id", client_id).execute() 