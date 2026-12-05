import streamlit as st
from supabase import create_client, Client
from datetime import datetime, timezone

@st.cache_resource
def get_supabase() -> Client:
    url = str(st.secrets["SUPABASE_URL"]).strip().rstrip("/")
    key = str(st.secrets["SUPABASE_KEY"]).strip()
    return create_client(url, key)


def ensure_global_allocation(employee_login_id: str):
    """Auto-assigns the GLOBAL-INT project (Leave, Holiday, Internal) to an employee."""
    sb = get_supabase()
    res = sb.table("ll_projects").select("project_id").eq("project_code", "GLOBAL-INT").execute()
    if res.data:
        global_pid = res.data[0]["project_id"]
        existing = sb.table("ll_allocations").select("alloc_id").eq("project_id", global_pid).eq("employee_login_id", employee_login_id).execute()
        if not existing.data:
            sb.table("ll_allocations").insert({
                "project_id": global_pid,
                "employee_login_id": employee_login_id,
                "bill_rate": 0,
                "cost_rate": 0,
                "weekly_cap_hrs": 40.0
            }).execute()


def create_user(login_id: str, password: str, full_name: str, role: str, client_name: str = None, looker_url: str = None):
    sb = get_supabase()
    clean_id = login_id.strip().lower()
    sb.table("ll_users").upsert({
        "login_id": clean_id,
        "password": password.strip(),
        "full_name": full_name.strip(),
        "role": role.lower(),
        "client_name": client_name.strip() if client_name else None,
        "looker_embed_url": looker_url.strip() if looker_url else None,
        "is_active": True
    }).execute()
    if role.lower() in ["employee", "pm"]:
        ensure_global_allocation(clean_id)


def get_all_users() -> list:
    sb = get_supabase()
    return sb.table("ll_users").select("*").order("created_at", desc=True).execute().data or []


def upload_contract_pdf(file_bytes: bytes, filename: str, project_code: str) -> str:
    """Uploads SOW PDF/DOCX to Supabase private 'contracts' bucket and returns storage path."""
    sb = get_supabase()
    safe_name = f"{project_code}_{int(datetime.now().timestamp())}_{filename.replace(' ', '_')}"
    sb.storage.from_("contracts").upload(
        path=safe_name,
        file=file_bytes,
        file_options={"content-type": "application/pdf", "upsert": "true"}
    )
    return safe_name


def get_contract_download_url(file_path: str) -> str:
    """Generates a 1-hour secure signed download link for Admin/PM to inspect the SOW."""
    if not file_path:
        return ""
    sb = get_supabase()
    res = sb.storage.from_("contracts").create_signed_url(file_path, 3600)
    return res.get("signedURL", "") if isinstance(res, dict) else ""
