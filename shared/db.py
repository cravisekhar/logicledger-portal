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


def create_user(
    login_id: str,
    password: str,
    full_name: str,
    role: str,
    client_name: str = None,
    looker_url: str = None,
    timesheet_enabled: bool = True,
    email: str = None,
    must_reset: bool = True
):
    sb = get_supabase()
    clean_id = login_id.strip().lower()
    clean_email = email.strip().lower() if email and "@" in email else (clean_id if "@" in clean_id else None)
    sb.table("ll_users").upsert({
        "login_id": clean_id,
        "email": clean_email,
        "password": password.strip(),
        "full_name": full_name.strip(),
        "role": role.lower(),
        "client_name": client_name.strip() if client_name else None,
        "looker_embed_url": looker_url.strip() if looker_url else None,
        "timesheet_enabled": timesheet_enabled,
        "must_reset_password": must_reset,
        "is_active": True
    }).execute()
    if timesheet_enabled and role.lower() != "client":
        ensure_global_allocation(clean_id)


def update_user_password(login_id: str, new_password: str):
    sb = get_supabase()
    sb.table("ll_users").update({
        "password": new_password.strip(),
        "must_reset_password": False,
        "reset_otp": None
    }).eq("login_id", login_id.strip().lower()).execute()


def save_reset_otp(login_id: str, otp_code: str):
    sb = get_supabase()
    sb.table("ll_users").update({"reset_otp": otp_code}).eq("login_id", login_id.strip().lower()).execute()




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


def upload_company_logo(file_bytes: bytes, filename: str, login_id: str) -> str:
    """Uploads client/company logo to Supabase public 'logos' bucket and saves URL on user profile."""
    sb = get_supabase()
    ext = filename.split(".")[-1].lower() if "." in filename else "png"
    safe_name = f"logo_{login_id}_{int(datetime.now().timestamp())}.{ext}"
    content_type = "image/png" if ext == "png" else "image/jpeg"

    sb.storage.from_("logos").upload(
        path=safe_name,
        file=file_bytes,
        file_options={"content-type": content_type, "upsert": "true"}
    )
    public_url = sb.storage.from_("logos").get_public_url(safe_name)
    sb.table("ll_users").update({"logo_url": public_url}).eq("login_id", login_id).execute()
    return public_url
