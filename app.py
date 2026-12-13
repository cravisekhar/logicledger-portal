import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import time
import hashlib
import hmac
import extra_streamlit_components as stx
import random

from shared.db import get_supabase, update_user_password, save_reset_otp
from shared.mailer import send_password_reset_otp
from core.module_registry import MODULE_REGISTRY, get_effective_access
from modules.admin_rbac import render_admin_rbac
from modules.project_intake import render_pm_project_request, render_admin_project_approvals
from modules.resource_tasks import render_tasks_and_allocations
from modules.timesheets import render_employee_timesheet, render_pm_approvals, render_timesheet_reports
from modules.dashboards import render_admin_dashboard, render_pm_dashboard, render_client_overview
from modules.billing_revrec import render_billing_revrec
from modules.billing_revrec import render_billing_revrec, render_client_portal_reports
from modules.sow_governance import render_sow_governance
from modules.timesheets import render_employee_timesheet, render_pm_approvals, render_timesheet_reports, render_external_timesheet_importer
from modules.governance_ops import render_governance_ops
from modules.resource_allocations import render_resource_allocations, render_allocation_and_bench_reports
from modules.form_builder import render_form_builder, can_access_form_builder
from shared.form_builder_runtime import CUSTOM_FORMS_SUB, modules_with_custom_forms, render_module_custom_forms
from modules.hr_leave import render_hr_module, render_hr_reports_only
from modules.enterprise_ops_p4 import render_capacity_heatmap, render_subcontractor_ledger, render_audit_log_viewer
from shared.drilldown_hub import render_active_drilldown, clear_drilldown
from modules.hr_people_ops import render_attendance_and_shifts, render_appreciation_wall, render_team_directory
from modules.crm_pipeline import render_crm_pipeline



st.set_page_config(
    page_title="LogicLedger Systems | Enterprise RevOps & PSA Portal",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded"
)

from shared.ui_theme import apply_worklenz_theme
apply_worklenz_theme()

raw_sheet = str(st.secrets["SHEET_ID"]).strip().replace('"', '').replace("'", "")
SHEET_ID = raw_sheet.split("/d/")[1].split("/")[0] if "/d/" in raw_sheet else raw_sheet

ADMIN_CFG = dict(st.secrets["admin"])
USERS_CFG = dict(st.secrets.get("users", {}))

domain = ".".join(["docs", "google", "com"])
path = "/".join(["spreadsheets", "d", SHEET_ID, "gviz", "tq"])
bill_url = f"https://{domain}/{path}?tqx=out:csv&sheet=Published_Billing"
ts_url = f"https://{domain}/{path}?tqx=out:csv&sheet=Published_Timesheets"

cookie_manager = stx.CookieManager(key="ll_cookie_mgr")
SECRET_KEY = str(ADMIN_CFG.get("password", "logicledger_secret")).encode()


def make_token(role: str, login_id: str) -> str:
    payload = f"{role}:{login_id}"
    sig = hmac.new(SECRET_KEY, payload.encode(), hashlib.sha256).hexdigest()[:24]
    return f"{payload}:{sig}"


def lookup_user(login_id: str, password: str = None):
    clean_id = login_id.strip().lower()
    if clean_id == str(ADMIN_CFG.get("login_id", "")).strip().lower():
        if password is None or password == ADMIN_CFG.get("password"):
            return {
                "role": "super_admin", "login_id": clean_id,
                "display_name": ADMIN_CFG.get("name", "Super Admin"),
                "tenant_id": None, "timesheet_enabled": False, "must_reset": False
            }
    try:
        sb = get_supabase()
        res = sb.table("ll_users").select("*").eq("login_id", clean_id).eq("is_active", True).execute().data
        if res:
            u = res[0]
            if password is None or password == u["password"]:
                return {
                    "role": u["role"],
                    "role_id": u.get("role_id"),
                    "tenant_id": u.get("tenant_id") or ("TENANT-DEFAULT" if u["role"] != "super_admin" else None),
                    "login_id": clean_id,
                    "display_name": u["full_name"],
                    "email": u.get("email") or "",
                    "client_name": u.get("client_name") or u["full_name"],
                    "looker_url": u.get("looker_embed_url") or "",
                    "logo_url": u.get("logo_url") or "",
                    "timesheet_enabled": bool(u.get("timesheet_enabled", True)),
                    "must_reset": bool(u.get("must_reset_password", False))
                }
    except Exception:
        pass

    for _, u_data in USERS_CFG.items():
        if clean_id == str(u_data.get("login_id", "")).strip().lower():
            if password is None or password == u_data.get("password"):
                return {
                    "role": "client", "tenant_id": "TENANT-DEFAULT", "login_id": clean_id,
                    "display_name": u_data["client_name"], "client_name": u_data["client_name"],
                    "looker_url": u_data.get("looker_embed_url", "")
                }
    return None


def verify_token(token: str):
    if not token or token.count(":") != 2:
        return None
    role, login_id, _ = token.split(":")
    if make_token(role, login_id) != token:
        return None
    return lookup_user(login_id, password=None)


def is_same_as_old_password(login_id: str, new_pwd: str) -> bool:
    try:
        sb = get_supabase()
        res = sb.table("ll_users").select("password").eq("login_id", login_id.strip().lower()).execute().data
        if res and res[0].get("password") == new_pwd:
            return True
    except Exception:
        pass
    return False
@st.cache_data(ttl=60, show_spinner=False)
def _cached_tenants_and_roles():
    sb_c = get_supabase()
    tenants = sb_c.table("ll_tenants").select("*").order("company_name").execute().data or []
    roles = sb_c.table("ll_roles").select("*").execute().data or []
    return tenants, roles

st.markdown("""
    <style>
    [data-testid="stAppDeployButton"] { display: none !important; }
    [data-testid="stToolbarActions"] { display: none !important; }
    [data-testid="stMainMenu"] { display: none !important; }
    [data-testid="stDecoration"] { display: none !important; }
    .viewerBadge_container__r5tak, [class*="viewerBadge"] { display: none !important; }
    #MainMenu { visibility: hidden !important; }
    footer { visibility: hidden !important; }
    [data-testid="stHeader"] {
        background: transparent !important;
        pointer-events: none !important;
    }
    [data-testid="stSidebarCollapsedControl"],
    [data-testid="collapsedControl"],
    [data-testid="stExpandSidebarButton"] {
        display: flex !important;
        visibility: visible !important;
        pointer-events: auto !important;
        background-color: #0F172A !important;
        color: #FFFFFF !important;
        border-radius: 0 8px 8px 0 !important;
        padding: 4px !important;
        z-index: 999999 !important;
    }
    [data-testid="stSidebarCollapsedControl"] svg,
    [data-testid="stExpandSidebarButton"] svg {
        fill: #FFFFFF !important;
        color: #FFFFFF !important;
    }

    [data-testid="stExpandSidebarButton"] {
        background-color: #064E3B !important;
        color: #FFFFFF !important;
        border: 1px solid #10B981 !important;
        border-radius: 8px !important;
        padding: 4px 12px !important;
        margin: 8px 0 0 16px !important;
        box-shadow: 0 2px 6px rgba(0, 0, 0, 0.15) !important;
    }
    [data-testid="stExpandSidebarButton"]::after {
        content: " Menu";
        font-size: 0.82rem;
        font-weight: 600;
        margin-left: 6px;
        color: #FFFFFF !important;
    }
    [data-testid="stExpandSidebarButton"] svg {
        fill: #34D399 !important;
        color: #34D399 !important;
    }

    /* Global Readable Typography (16px base) */
    html, body, [class*="css"], .stMarkdown, .stText, p, label {
        font-size: 16px !important;
    }

    
    /* Light Slate Enterprise Sidebar (225px) */
    [data-testid="stSidebar"][aria-expanded="true"] {
        background-color: #F8FAFC !important;
        border-right: 1px solid #E2E8F0 !important;
        min-width: 225px !important;
        max-width: 225px !important;
    }
    [data-testid="stSidebarHeader"] {
        padding: 0.4rem 0.5rem 0 0.5rem !important;
        min-height: 1.6rem !important;
    }
    [data-testid="stSidebarUserContent"] {
        padding: 0.2rem 0.5rem 1rem 0.5rem !important;
    }
    [data-testid="stSidebar"] hr {
        margin: 0.35rem 0 !important;
        border-color: #E2E8F0 !important;
    }
    [data-testid="stSidebar"] * { color: #334155 !important; }
    [data-testid="stSidebar"] [data-baseweb="select"] > div {
        background-color: #FFFFFF !important;
        border-color: #CBD5E1 !important;
        color: #0F172A !important;
    }
    [data-testid="stSidebar"] .stButton > button {
        width: 100% !important;
        display: flex !important;
        justify-content: flex-start !important;
        align-items: center !important;
        text-align: left !important;
        background: transparent !important;
        border: none !important;
        border-radius: 6px !important;
        padding: 5px 8px !important;
        min-height: 32px !important;
    }
    [data-testid="stSidebar"] .stButton > button > div,
    [data-testid="stSidebar"] .stButton > button [data-testid="stMarkdownContainer"],
    [data-testid="stSidebar"] .stButton > button p {
        width: 100% !important;
        display: flex !important;
        justify-content: flex-start !important;
        text-align: left !important;
        font-size: 14px !important;
        font-weight: 500 !important;
        margin: 0 !important;
    }
    [data-testid="stSidebar"] .stButton > button:hover {
        background: #EEF2FF !important;
    }
    [data-testid="stSidebar"] .stButton > button[kind="primary"] {
        background: #FFFFFF !important;
        border: 1px solid #E2E8F0 !important;
        border-left: 3px solid #2563EB !important;
        border-radius: 0 6px 6px 0 !important;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05) !important;
    }
    [data-testid="stSidebar"] .stButton > button[kind="primary"] p {
        color: #1D4ED8 !important;
        font-weight: 700 !important;
    }



    iframe[title="extra_streamlit_components.CookieManager.cookie_manager"] {
        opacity: 0 !important; height: 0px !important; width: 0px !important;
        position: absolute !important; pointer-events: none !important;
    }
    [data-testid="stMainBlockContainer"], [data-testid="stAppViewBlockContainer"], .block-container {
        padding-top: 52px !important; padding-left: 24px !important;
        padding-right: 24px !important; padding-bottom: 24px !important; max-width: 100% !important;
    }
    .full-banner {
        width: 100%; background: #FFFFFF;
        padding: 12px 18px; border-radius: 10px; border: 1px solid #E2E8F0; border-left: 4px solid #2563EB;
        display: flex; align-items: center; justify-content: space-between;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04); margin-bottom: 10px;
    }
    .banner-left { display: flex; align-items: center; gap: 16px; }
    .client-logo-img {
        height: 44px; max-width: 150px; object-fit: contain;
        background: #FFFFFF; padding: 4px 8px; border-radius: 8px;
    }
    .banner-title { color: #0F172A; margin: 0; font-size: 1.3rem; font-weight: 700; }
    .banner-sub { color: #475569; margin: 3px 0 0 0; font-size: 0.85rem; }
    .role-pill {
        display: inline-block; background: #EFF6FF; color: #1D4ED8;
        border: 1px solid #BFDBFE; padding: 1px 10px;
        border-radius: 999px; font-size: 0.72rem; font-weight: 600; margin-right: 8px;
    }

    /* Distinct light-gray indented sub-menu items */
    [data-testid="stSidebar"] [data-testid="stVerticalBlock"] {
      gap: 0.15rem !important;
    }
    [data-testid="stSidebar"] [class*="st-key-sub_btn_"] button {
      background-color: #F4F6F9 !important;
      border-left: 2px solid #CBD5E1 !important;
      margin-left: 12px !important;
      width: calc(100% - 12px) !important;
      font-size: 13px !important;
      padding: 4px 10px !important;
      min-height: 30px !important;
      border-radius: 0 6px 6px 0 !important;
    }
    [data-testid="stSidebar"] [class*="st-key-sub_btn_"] button:hover {
      background-color: #EBEEF3 !important;
    }
    [data-testid="stSidebar"] [class*="st-key-sub_btn_"] button[kind="primary"] {
      background-color: #EFF6FF !important;
      border-left: 3px solid #2563EB !important;
      color: #1D4ED8 !important;
    }

    </style>
""", unsafe_allow_html=True)

if "auth_user" not in st.session_state:
    st.session_state.auth_user = None
if "logged_out" not in st.session_state:
    st.session_state.logged_out = False
if "cookie_checked" not in st.session_state:
    st.session_state.cookie_checked = False

if st.session_state.auth_user is None and not st.session_state.logged_out:
    qp_token = st.query_params.get("sid")
    restored = verify_token(qp_token) if qp_token else None
    if not restored:
        cookies = cookie_manager.get_all()
        saved_cookie = cookies.get("ll_session") if isinstance(cookies, dict) else None
        restored = verify_token(saved_cookie)
    if restored:
        st.session_state.auth_user = restored
        st.query_params["sid"] = make_token(restored["role"], restored["login_id"])
        st.rerun()


def render_looker_iframe(embed_url: str):
    if not embed_url or "YOUR-" in embed_url:
        st.info("Looker Studio dashboard URL is being configured for this workspace.")
        return
    components.html(
        f"""<div style="border: 1px solid #E2E8F0; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 12px rgba(0,0,0,0.06);">
            <iframe width="100%" height="820" src="{embed_url}" frameborder="0" style="border:0; display:block;" allowfullscreen
            sandbox="allow-storage-access-by-user-activation allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox"></iframe>
        </div>""",
        height=835
    )


if st.session_state.auth_user is None:
    st.markdown("""
        <div class="brand-header">
            <h2>LogicLedger Systems — Revenue Operations &amp; PSA Intelligence Portal</h2>
            <p>Contract Governance • Resource &amp; Timesheet Automation • Live Executive BI</p>
        </div>
    """, unsafe_allow_html=True)

    _, center_col, _ = st.columns([1.1, 1.5, 1.1])
    with center_col:
        tab_login, tab_forgot = st.tabs(["🔐 Sign In", "🔑 Forgot Password"])
        with tab_login:
            with st.form("login_form", clear_on_submit=False):
                login_id = st.text_input("Login ID", placeholder="e.g., priya.k or ravi@logicledgersystems.com")
                password = st.text_input("Password", type="password", placeholder="••••••••")
                if st.form_submit_button("Sign In to Workspace", type="primary", use_container_width=True):
                    matched = lookup_user(login_id, password)
                    if matched:
                        st.session_state.logged_out = False
                        st.session_state.auth_user = matched
                        tok = make_token(matched["role"], matched["login_id"])
                        st.query_params["sid"] = tok
                        cookie_manager.set("ll_session", tok, max_age=7*24*3600, key="set_ll_login")
                        time.sleep(0.35)
                        st.rerun()
                    else:
                        st.error("Invalid Login ID or Password. Please try again.")
                        st.divider()
                        st.caption("Evaluating LogicLedger? Launch an instant sandbox session:")
            if st.button("🚀 Launch 1-Click Enterprise Demo (Admin Sandbox)", use_container_width=True, key="demo_login_btn"):
                from shared.demo_seeder import ensure_demo_sandbox_seeded, DEMO_TENANT_ID
                with st.spinner("Preparing live enterprise sandbox..."):
                    ensure_demo_sandbox_seeded(force_reset=False)
                st.session_state.logged_out = False
                st.session_state.active_tenant_id = DEMO_TENANT_ID
                st.session_state.auth_user = {
                    "role": "admin", "login_id": "demo.admin@logicledgersystems.com",
                    "display_name": "Demo Controller (Sandbox)", "tenant_id": DEMO_TENANT_ID,
                    "timesheet_enabled": True, "must_reset": False,
                }
                tok = make_token("admin", "demo.admin@logicledgersystems.com")
                st.query_params["sid"] = tok
                cookie_manager.set("ll_session", tok, max_age=7*24*3600, key="set_ll_demo")
                st.rerun()


        with tab_forgot:
            st.caption("Enter your Login ID to receive a 6-digit password reset code on your registered email.")
            with st.form("otp_send_form"):
                fp_id = st.text_input("Your Login ID", placeholder="e.g., priya.k")
                if st.form_submit_button("Send Reset OTP", use_container_width=True):
                    sb = get_supabase()
                    res = sb.table("ll_users").select("*").eq("login_id", fp_id.strip().lower()).execute().data
                    if res and res[0].get("email"):
                        otp = f"{random.randint(100000, 999999)}"
                        save_reset_otp(fp_id, otp)
                        ok, msg = send_password_reset_otp(res[0]["email"], res[0]["full_name"], otp)
                        st.success(f"OTP sent to {res[0]['email']}!") if ok else st.error(f"Could not send email: {msg}")
                    else:
                        st.error("Login ID not found or no email registered. Contact your Admin.")

            with st.form("otp_verify_form"):
                v_id = st.text_input("Confirm Login ID")
                v_otp = st.text_input("6-Digit OTP from Email")
                v_new = st.text_input("New Password", type="password")
                v_conf = st.text_input("Confirm New Password", type="password")
                if st.form_submit_button("Reset Password Now", type="primary", use_container_width=True):
                    if len(v_new) < 6 or v_new != v_conf:
                        st.error("Passwords must match and be at least 6 characters.")
                    elif is_same_as_old_password(v_id, v_new):
                        st.error("New password cannot be the same as your previous password.")
                    else:
                        sb = get_supabase()
                        res = sb.table("ll_users").select("reset_otp").eq("login_id", v_id.strip().lower()).execute().data
                        if res and res[0].get("reset_otp") == v_otp.strip():
                            update_user_password(v_id, v_new)
                            st.success("Password updated! Switch to the Sign In tab to log in.")
                        else:
                            st.error("Invalid OTP or Login ID.")
    st.stop()

if st.session_state.auth_user.get("must_reset"):
    _, reset_col, _ = st.columns([1.1, 1.5, 1.1])
    with reset_col:
        st.warning("🔒 **Security Requirement:** Please set a new personal password before accessing your workspace.")
        with st.form("force_reset_form"):
            new_p1 = st.text_input("New Password (min 6 characters)", type="password")
            new_p2 = st.text_input("Confirm New Password", type="password")
            if st.form_submit_button("Save New Password & Continue", type="primary", use_container_width=True):
                if len(new_p1) < 6 or new_p1 != new_p2:
                    st.error("Passwords must match and be at least 6 characters long.")
                elif is_same_as_old_password(st.session_state.auth_user["login_id"], new_p1):
                    st.error("New password cannot be the same as your temporary/old password.")
                else:
                    update_user_password(st.session_state.auth_user["login_id"], new_p1)
                    st.session_state.auth_user["must_reset"] = False
                    st.success("Password updated! Entering workspace...")
                    time.sleep(0.4)
                    st.rerun()
    st.stop()
sb = get_supabase()
user = st.session_state.auth_user
role_label = user["role"].replace("_", " ").upper()
logo_html = f'<img src="{user["logo_url"]}" class="client-logo-img" alt="Logo" />' if user.get("logo_url") else ""

effective_tenant_id = user.get("tenant_id")
tenant_rec, role_rec = None, None
all_tenants, all_roles = _cached_tenants_and_roles()
NAV_LABELS = {**{k: v["label"] for k, v in MODULE_REGISTRY.items()}, "platform_studio": "🛠️ Platform Studio"}

with st.sidebar:
    st.markdown("<h3 style='margin:-32px 0 8px 4px; padding:0; font-size:1.15rem;'>📊 LogicLedger</h3>", unsafe_allow_html=True)
    if user["role"] == "super_admin":
        if all_tenants:
            t_map = {t["tenant_id"]: f"🏢 {t['company_name']}" for t in all_tenants}
            effective_tenant_id = st.selectbox("Organization", list(t_map.keys()), format_func=lambda k: t_map[k], label_visibility="collapsed")
            tenant_rec = next((t for t in all_tenants if t["tenant_id"] == effective_tenant_id), None)
    elif effective_tenant_id:
        tenant_rec = next((t for t in all_tenants if t["tenant_id"] == effective_tenant_id), None)
        if tenant_rec:
            st.caption(f"🏢 **{tenant_rec['company_name']}**")
        if user.get("role_id"):
            role_rec = next((r for r in all_roles if r.get("tenant_id") == effective_tenant_id and r.get("role_id") == user["role_id"]), None)
        else:
            role_rec = next((r for r in all_roles if r.get("tenant_id") == effective_tenant_id and r.get("role_name") == user["role"]), None)

    allowed_modules, perms = get_effective_access(user, tenant_rec, role_rec)
    if can_access_form_builder(user, tenant_rec):
        allowed_modules = allowed_modules + ["platform_studio"]
    st.session_state["active_tenant_id"] = effective_tenant_id
    st.session_state["active_permissions"] = perms

    qp_mod = st.query_params.get("mod")
    if qp_mod in allowed_modules:
        st.session_state.active_module = qp_mod
        st.session_state.expanded_menu = qp_mod
        st.session_state.active_sub = "👥 Resource Allocations"
    elif "active_module" not in st.session_state or st.session_state.active_module not in allowed_modules:
        st.session_state.active_module = allowed_modules[0]

        st.session_state.active_module = allowed_modules[0]

    # Build dynamic sub-menu items per sidebar module
    can_app_proj = bool(perms.get("can_approve_projects")) or user["role"] in ("super_admin", "admin")
    can_comp = bool(perms.get("can_approve_timesheets") or perms.get("can_approve_projects") or user["role"] in ("super_admin", "admin"))
    can_hr_rep = bool(perms.get("can_view_hr_reports")) or user["role"] == "super_admin"
    sub_menus = {
        "pipeline": ["📊 Pipeline Board", "➕ New Lead / Deal"],
        "projects": (
            ["✅ SOW Ledger & 360°", "📝 New Project Intake", "📝 Change Requests", "🚨 PO & Burn Alerts", "📈 Rate Card History"]
            if can_app_proj else ["📝 New Project Intake", "📝 Change Requests", "🚨 PO & Burn Alerts"]
        ),
        "resources": ["👥 Resource Allocations", "🤝 C2C Subcontractors", "🧑‍💻 Task Master"],

        "timesheets": (
            (["🗓️ My Timesheet"] if (user.get("timesheet_enabled", True) or user["role"] in ("super_admin", "admin", "pm", "delivery_manager") or perms.get("can_approve_timesheets")) else [])
            + (["✅ Approval Queue"] if perms.get("can_approve_timesheets") else [])
            + (["📥 Import Timesheets", "📧 Compliance & Expenses"] if can_comp else ["💳 Project Expenses"])
        ),
        "reports": (
            ["📄 Client Reports"] if user["role"] == "client"
            else (
                ["📊 Utilization Reports", "👥 Allocations & Bench", "🔥 Capacity Heatmap", "📈 Client BI"]
                + (["🏖️ HR & Leave Reports"] if can_hr_rep else [])
            )
        ),
        "billing": ["⚡ Unbilled WIP", "📄 Invoices & Credit Notes", "📊 RevRec & Deferred", "💳 Expense Claims & Approvals", "🏛️ Tax & Bank Profile", "📈 Revenue Forecast"], 
        "admin": ["🔐 Orgs & Roles", "🛡️ Period Lock & Settings", "📜 Audit Trail"],
        "platform_studio": ["🧱 Form Builder"],
        "hr": (
            (["👥 Team Directory"] if (perms.get("can_manage_users_roles") or perms.get("can_manage_hr") or user["role"] in ("super_admin", "admin", "hr_manager")) else [])
            + ["🏖️ Leave & Balances", "🕒 Attendance & Shifts", "🪪 HR Directory & Holidays", "🏆 Appreciations"]
        ),


    }

    for mk in modules_with_custom_forms(effective_tenant_id):
        if mk in sub_menus:
            sub_menus[mk] = sub_menus[mk] + [CUSTOM_FORMS_SUB]

    st.divider()
    if "expanded_menu" not in st.session_state:
        st.session_state.expanded_menu = None

    for mod_key in allowed_modules:
        subs = sub_menus.get(mod_key, [])
        has_subs = len(subs) > 1 or mod_key == "platform_studio"
        is_active = (st.session_state.active_module == mod_key)
        is_expanded = bool(has_subs and st.session_state.expanded_menu == mod_key)
        caret = ("▾ " if is_expanded else "▸ ") if has_subs else ""

        if st.button(
            f"{caret}{NAV_LABELS[mod_key]}",
            key=f"nav_btn_{mod_key}",
            type="primary" if (is_active and not has_subs) else "secondary",
            use_container_width=True,
        ):
            clear_drilldown()
            if has_subs:
                st.session_state.expanded_menu = None if is_expanded else mod_key
                st.session_state.active_module = mod_key
                if st.session_state.get("active_sub") not in subs:
                    st.session_state.active_sub = subs[0]
            else:
                st.session_state.expanded_menu = None
                st.session_state.active_module = mod_key
                st.session_state.active_sub = subs[0] if subs else None
            st.rerun()

        if is_expanded:
            if st.session_state.get("active_sub") not in subs:
                st.session_state.active_sub = subs[0]
            for s_item in subs:
                is_sub_act = (st.session_state.active_sub == s_item)
                prefix = "• " if is_sub_act else "› "
                if st.button(
                    f"{prefix}{s_item}",
                    key=f"sub_btn_{mod_key}_{s_item}",
                    type="primary" if is_sub_act else "secondary",
                    use_container_width=True,
                ):
                    clear_drilldown()
                    st.session_state.active_module = mod_key
                    st.session_state.expanded_menu = mod_key
                    st.session_state.active_sub = s_item
                    st.rerun()
selected_module = st.session_state.active_module
active_sub = st.session_state.get("active_sub", "")


banner_col, prof_col = st.columns([6.8, 1.2])
with banner_col:
    sub_badge = f"  ›  {active_sub}" if active_sub and selected_module in sub_menus and (len(sub_menus[selected_module]) > 1 or selected_module == "platform_studio") else ""
    st.markdown(
        f'<div class="full-banner"><div class="banner-left">{logo_html}<div>'
        f'<div class="banner-title">LogicLedger Systems — {user["display_name"]}</div>'
        f'<div class="banner-sub"><span class="role-pill">{role_label}</span> {NAV_LABELS[selected_module]}{sub_badge}</div>'
        f'</div></div></div>',
        unsafe_allow_html=True
    )

company_nm = tenant_rec["company_name"] if tenant_rec else "LogicLedger Systems"
initials = "".join([p[0].upper() for p in user["display_name"].split()[:2]]) or "U"

with prof_col:
    with st.popover(f"👤 {user['display_name'].split()[0]}", use_container_width=True):
        st.markdown(
            f"""
            <div style="display:flex;align-items:center;gap:10px;padding:8px 10px;
                        background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;margin-bottom:8px;">
                <div style="width:36px;height:36px;border-radius:50%;background:#2563EB;color:#FFFFFF;
                            display:flex;align-items:center;justify-content:center;font-weight:700;font-size:13px;flex-shrink:0;">
                    {initials}
                </div>
                <div style="min-width:0;line-height:1.3;">
                    <div style="font-weight:600;color:#0F172A;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                        {user['display_name']}
                    </div>
                    <div style="font-size:11.5px;color:#475569;">
                        <span style="background:#EFF6FF;color:#2563EB;padding:1px 6px;border-radius:4px;font-weight:600;">{role_label}</span>
                        &nbsp;·&nbsp;<code>{user['login_id']}</code>
                    </div>
                    <div style="font-size:11px;color:#64748B;margin-top:2px;">🏢 {company_nm}</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        with st.expander("🖼️ Workspace Logo", expanded=False):
            logo_file = st.file_uploader(
                "Upload Logo (PNG/JPG)", type=["png", "jpg", "jpeg"],
                label_visibility="collapsed", key="prof_logo_up"
            )
            if logo_file is not None and st.button("Save Logo", type="primary", use_container_width=True, key="save_logo_btn"):
                from shared.db import upload_company_logo
                st.session_state.auth_user["logo_url"] = upload_company_logo(logo_file.getvalue(), logo_file.name, user["login_id"])
                st.success("Logo updated!")
                st.rerun()

        with st.expander("🔑 Change Password", expanded=False):
            new_pwd_a = st.text_input("New Password", type="password", key="prof_np1")
            new_pwd_b = st.text_input("Confirm Password", type="password", key="prof_np2")
            if st.button("Update Password", use_container_width=True, key="prof_pwd_btn"):
                if len(new_pwd_a) < 6 or new_pwd_a != new_pwd_b:
                    st.error("Must match & be 6+ chars.")
                elif is_same_as_old_password(user["login_id"], new_pwd_a):
                    st.error("New password cannot be the same as your current password.")
                else:
                    update_user_password(user["login_id"], new_pwd_a)
                    st.success("Password changed!")

        st.markdown(
            "<div style='font-size:11.5px;color:#64748B;margin:6px 0 8px 0;'>"
            "Support: <a href='mailto:ravi@logicledgersystems.com' style='color:#2563EB;text-decoration:none;'>ravi@logicledgersystems.com</a>"
            "</div>",
            unsafe_allow_html=True,
        )

        if st.button("🚪 Sign Out", type="secondary", use_container_width=True, key="nav_logout_btn"):
            st.session_state.logged_out = True
            st.session_state.auth_user = None
            st.query_params.clear()
            cookie_manager.set("ll_session", "", max_age=0, key="set_ll_logout")
            time.sleep(0.35)
            st.rerun()

if render_active_drilldown(effective_tenant_id, user["login_id"]):
    st.stop()

if active_sub == CUSTOM_FORMS_SUB and CUSTOM_FORMS_SUB in sub_menus.get(selected_module, []):
    render_module_custom_forms(user, effective_tenant_id, selected_module)

elif selected_module == "home":
    if user["role"] == "client":
        t_ov, t_bi = st.tabs(["🏠 Account Overview", "📊 Executive BI Dashboard"])
        with t_ov:
            render_client_overview(user["client_name"])
        with t_bi:
            render_looker_iframe(user.get("looker_url", ""))
    elif perms.get("can_approve_projects") or user["role"] in ("super_admin", "admin"):
        render_admin_dashboard()
    elif perms.get("can_approve_timesheets") or user["role"] == "pm":
        render_pm_dashboard(user["login_id"])
    else:
        st.info(f"Welcome back, **{user['display_name']}**! Select **🕒 Timesheets** in the sidebar to log your weekly hours.")
elif selected_module == "pipeline":
    can_pipe = bool(perms.get("can_manage_pipeline")) or user["role"] in ("super_admin", "admin", "pm")
    render_crm_pipeline(user["login_id"], effective_tenant_id, can_pipe, active_sub)

elif selected_module == "projects":
    if active_sub == "✅ SOW Ledger & 360°":
        render_admin_project_approvals(user["login_id"])
    elif active_sub == "📝 New Project Intake":
        render_pm_project_request(user["login_id"])
    else:
        render_sow_governance(user["login_id"], can_app_proj, active_sub)

elif selected_module == "resources":
    can_alloc = bool(perms.get("can_allocate_resources")) or user["role"] in ("super_admin", "admin")
    can_master = bool(perms.get("can_manage_master_data")) or user["role"] in ("super_admin", "admin")
    actor_role = "admin" if can_app_proj else "pm"
    if active_sub == "👥 Resource Allocations":
        render_resource_allocations(user["login_id"], effective_tenant_id, can_alloc, can_master)
    elif active_sub == "🤝 C2C Subcontractors":
        render_subcontractor_ledger(user["login_id"], effective_tenant_id, can_app_proj)
    else:
        render_tasks_and_allocations(actor_role, user["login_id"])


elif selected_module == "timesheets":
    if active_sub == "🗓️ My Timesheet":
        render_employee_timesheet(user["login_id"], user["display_name"])
    elif active_sub == "✅ Approval Queue":
        approver_mode = "admin" if can_app_proj else "pm"
        render_pm_approvals(user["login_id"], approver_mode)
    elif active_sub == "📥 Import Timesheets":
        render_external_timesheet_importer()
    else:
        render_governance_ops(user, effective_tenant_id, company_nm, view="timesheets")

elif selected_module == "reports":
    if user["role"] == "client":
        render_client_portal_reports(user["client_name"])
    elif not (perms.get("can_view_reports") or user["role"] in ("super_admin", "admin") or can_hr_rep):
        st.warning("🔒 You do not have permission (`can_view_reports`) to view Reports. Ask your Admin to enable it in **Admin -> Roles & Permissions**.")
    elif active_sub == "📊 Utilization Reports":
        render_timesheet_reports()
    elif active_sub == "👥 Allocations & Bench":
        render_allocation_and_bench_reports(effective_tenant_id)
    elif active_sub == "🔥 Capacity Heatmap":
        render_capacity_heatmap(effective_tenant_id)
    elif active_sub == "🏖️ HR & Leave Reports":
        render_hr_reports_only(effective_tenant_id)
    else:
        client_map = {u["client_name"]: u for _, u in USERS_CFG.items()}
        if client_map:
            sel_c = st.selectbox("Select Client Workspace:", list(client_map.keys()))
            render_looker_iframe(client_map[sel_c].get("looker_embed_url", ""))
        else:
            st.info("Configure client Looker URLs in Secrets or Team Directory.")

elif selected_module == "admin":
    if active_sub == "🔐 Orgs & Roles":
        render_admin_rbac(sb, user, effective_tenant_id, perms)
    elif active_sub == "📜 Audit Trail":
        render_audit_log_viewer(effective_tenant_id)
    else:
        render_governance_ops(user, effective_tenant_id, company_nm, view="admin")

elif selected_module == "platform_studio":
    render_form_builder(user, effective_tenant_id, all_tenants)

elif selected_module == "billing":
    if active_sub == "💳 Expense Claims & Approvals":
        render_governance_ops(user, effective_tenant_id, company_nm)
    else:
        render_billing_revrec(user["login_id"], active_sub)

elif selected_module == "hr":
    can_manage_hr = bool(perms.get("can_manage_hr")) or user["role"] in ("super_admin", "hr_manager")
    if active_sub == "👥 Team Directory":
        render_team_directory(user, effective_tenant_id, perms)
    elif active_sub == "🕒 Attendance & Shifts":
        render_attendance_and_shifts(user, effective_tenant_id, can_manage_hr)
    elif active_sub == "🏆 Appreciations":
        render_appreciation_wall(user, effective_tenant_id)
    else:
        render_hr_module(user, effective_tenant_id, perms)
