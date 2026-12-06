import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import time
import hashlib
import hmac
import extra_streamlit_components as stx
import random

from shared.db import get_supabase
from modules.project_intake import render_pm_project_request, render_admin_project_approvals
from modules.resource_tasks import render_team_management, render_tasks_and_allocations
from modules.timesheets import render_employee_timesheet, render_pm_approvals, render_timesheet_reports
from modules.dashboards import render_admin_dashboard, render_pm_dashboard, render_client_overview
from shared.db import get_supabase, update_user_password, save_reset_otp
from shared.mailer import send_password_reset_otp


st.set_page_config(
    page_title="LogicLedger Systems | Enterprise RevOps & PSA Portal",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="collapsed"
)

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
            return {"role": "admin", "login_id": clean_id, "display_name": ADMIN_CFG.get("name", "Admin")}

    try:
        sb = get_supabase()
        res = sb.table("ll_users").select("*").eq("login_id", clean_id).eq("is_active", True).execute().data
        if res:
            u = res[0]
            if password is None or password == u["password"]:
                return {
                    "role": u["role"],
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
                    "role": "client",
                    "login_id": clean_id,
                    "display_name": u_data["client_name"],
                    "client_name": u_data["client_name"],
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


st.markdown("""
    <style>
    [data-testid="stToolbar"] { visibility: hidden !important; display: none !important; }
    [data-testid="stHeader"] { display: none !important; }
    [data-testid="stDecoration"] { display: none !important; }
    #MainMenu { visibility: hidden !important; }
    footer { visibility: hidden !important; }

    /* Full-bleed edge-to-edge layout with zero top whitespace */
    iframe[title="extra_streamlit_components.CookieManager.cookie_manager"] {
    opacity: 0 !important;
    height: 0px !important;
    width: 0px !important;
    position: absolute !important;
    pointer-events: none !important;
}
     [data-testid="stMainBlockContainer"],
     [data-testid="stAppViewBlockContainer"],
    .block-container {
        padding-top: 12px !important;
        padding-left: 24px !important;
        padding-right: 24px !important;
        padding-bottom: 24px !important;
        max-width: 100% !important;
    }
    .full-banner {
        width: 100%;
        background: linear-gradient(135deg, #090D16 0%, #111827 65%, #064E3B 100%);
        padding: 16px 26px;
        border-radius: 12px;
        border-left: 5px solid #10B981;
        display: flex;
        align-items: center;
        justify-content: space-between;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.12);
    }
    .banner-left { display: flex; align-items: center; gap: 16px; }
    .client-logo-img {
        height: 44px;
        max-width: 150px;
        object-fit: contain;
        background: #FFFFFF;
        padding: 4px 8px;
        border-radius: 8px;
    }
    .banner-title { color: #FFFFFF; margin: 0; font-size: 1.35rem; font-weight: 700; }
    .banner-sub { color: #CBD5E1; margin: 3px 0 0 0; font-size: 0.85rem; }
    .role-pill {
        display: inline-block;
        background: rgba(16, 185, 129, 0.18);
        color: #34D399;
        border: 1px solid rgba(16, 185, 129, 0.4);
        padding: 1px 10px;
        border-radius: 999px;
        font-size: 0.72rem;
        font-weight: 600;
        margin-right: 8px;
    }
    /* Add comfortable side padding back to main content below banner */
    .main-workspace { padding: 0 28px; }
    </style>
""", unsafe_allow_html=True)


if "auth_user" not in st.session_state:
    st.session_state.auth_user = None
if "logged_out" not in st.session_state:
    st.session_state.logged_out = False

if st.session_state.auth_user is None and not st.session_state.logged_out:
    cookies = cookie_manager.get_all()
    saved_cookie = cookies.get("ll_session") if isinstance(cookies, dict) else None
    restored = verify_token(saved_cookie)
    if restored:
        st.session_state.auth_user = restored
        st.rerun()


def render_looker_iframe(embed_url: str):
    if not embed_url or "YOUR-" in embed_url:
        st.info("Looker Studio dashboard URL is being configured for this workspace.")
        return
    components.html(
        f"""
        <div style="border: 1px solid #E2E8F0; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 12px rgba(0,0,0,0.06);">
            <iframe width="100%" height="820" src="{embed_url}" frameborder="0" style="border:0; display:block;" allowfullscreen
            sandbox="allow-storage-access-by-user-activation allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox"></iframe>
        </div>
        """,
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
                submitted = st.form_submit_button("Sign In to Workspace", type="primary", use_container_width=True)

                if submitted:
                    matched = lookup_user(login_id, password)
                    if matched:
                        st.session_state.logged_out = False
                        st.session_state.auth_user = matched
                        cookie_manager.set("ll_session", make_token(matched["role"], matched["login_id"]), max_age=7*24*3600)
                        time.sleep(0.35)
                        st.rerun()
                    else:
                        st.error("Invalid Login ID or Password. Please try again.")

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
                        if ok:
                            st.success(f"OTP sent to {res[0]['email']}!")
                        else:
                            st.error(f"Could not send email: {msg}")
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
                    else:
                        sb = get_supabase()
                        res = sb.table("ll_users").select("reset_otp").eq("login_id", v_id.strip().lower()).execute().data
                        if res and res[0].get("reset_otp") == v_otp.strip():
                            update_user_password(v_id, v_new)
                            st.success("Password updated! Switch to the Sign In tab to log in.")
                        else:
                            st.error("Invalid OTP or Login ID.")

    st.stop()

# FORCED FIRST-LOGIN PASSWORD RESET SCREEN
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
                else:
                    update_user_password(st.session_state.auth_user["login_id"], new_p1)
                    st.session_state.auth_user["must_reset"] = False
                    st.success("Password updated! Entering workspace...")
                    time.sleep(0.4)
                    st.rerun()
    st.stop()


user = st.session_state.auth_user
role_label = user["role"].upper()
logo_html = f'<img src="{user["logo_url"]}" class="client-logo-img" alt="Logo" />' if user.get("logo_url") else ""

st.markdown(
    f'<div class="full-banner"><div class="banner-left">{logo_html}<div>'
    f'<div class="banner-title">LogicLedger Systems — {user["display_name"]}</div>'
    f'<div class="banner-sub"><span class="role-pill">{role_label}</span> Contract-to-Cash &amp; Service Operations Intelligence</div>'
    f'</div></div></div>',
    unsafe_allow_html=True
)

_, prof_col = st.columns([6.5, 1.3])
with prof_col:
    with st.popover(f"👤 {user['display_name'].split()[0]}", use_container_width=True):
        st.markdown(f"**{user['display_name']}**")
        st.caption(f"Role: `{role_label}` | ID: `{user['login_id']}`")
        st.divider()

        st.markdown("**🖼️ Company / Client Logo**")
        logo_file = st.file_uploader("Upload Logo (PNG/JPG)", type=["png", "jpg", "jpeg"], label_visibility="collapsed", key="prof_logo_up")
        if logo_file is not None:
            if st.button("Save Logo", type="primary", use_container_width=True, key="save_logo_btn"):
                from shared.db import upload_company_logo
                new_url = upload_company_logo(logo_file.getvalue(), logo_file.name, user["login_id"])
                st.session_state.auth_user["logo_url"] = new_url
                st.success("Logo updated!")
                st.rerun()

        st.divider()
        with st.expander("🔑 Change Password"):
            new_pwd_a = st.text_input("New Password", type="password", key="prof_np1")
            new_pwd_b = st.text_input("Confirm Password", type="password", key="prof_np2")
            if st.button("Update Password", use_container_width=True, key="prof_pwd_btn"):
                if len(new_pwd_a) < 6 or new_pwd_a != new_pwd_b:
                    st.error("Must match & be 6+ chars.")
                else:
                    update_user_password(user["login_id"], new_pwd_a)
                    st.success("Password changed!")

        st.caption("Need help? Email: ravi@logicledgersystems.com")

        
        if st.button("🚪 Logout", type="secondary", use_container_width=True, key="nav_logout_btn"):
            st.session_state.logged_out = True
            st.session_state.auth_user = None
            cookie_manager.set("ll_session", "", max_age=0)
            time.sleep(0.35)
            st.rerun()



if user["role"] == "admin":
    if user.get("timesheet_enabled", True):
        t_dash, t_my_ts, t_approvals, t_alloc, t_ts_app, t_reports, t_team, t_billing_bi = st.tabs([
            "🏠 Executive Dashboard",
            "🗓️ My Weekly Timesheet",
            "✅ Project Approvals",
            "🧑‍💻 Tasks & Allocations",
            "🕒 Timesheet Approvals",
            "📊 Timesheet Reports",
            "👥 Team & Logins",
            "💰 Client BI & Billing"
        ])
        with t_my_ts:
            render_employee_timesheet(user["login_id"], user["display_name"])
    else:
        t_dash, t_approvals, t_alloc, t_ts_app, t_reports, t_team, t_billing_bi = st.tabs([
            "🏠 Executive Dashboard",
            "✅ Project Approvals",
            "🧑‍💻 Tasks & Allocations",
            "🕒 Timesheet Approvals",
            "📊 Timesheet Reports",
            "👥 Team & Logins",
            "💰 Client BI & Billing"
        ])

    with t_dash:
        render_admin_dashboard()
    with t_approvals:
        render_admin_project_approvals(user["login_id"])
    with t_alloc:
        render_tasks_and_allocations("admin", user["login_id"])
    with t_ts_app:
        render_pm_approvals(user["login_id"], "admin")
    with t_reports:
        render_timesheet_reports()
    with t_team:
        render_team_management()
    with t_billing_bi:
        st.subheader("Client Looker Studio Previewer")
        client_map = {u["client_name"]: u for _, u in USERS_CFG.items()}
        if client_map:
            sel_c = st.selectbox("Select Client Workspace:", list(client_map.keys()))
            render_looker_iframe(client_map[sel_c].get("looker_embed_url", ""))
        else:
            st.info("Configure client Looker URLs in Secrets or Team Directory.")

elif user["role"] == "pm":
    if user.get("timesheet_enabled", True):
        t_dash, t_my_ts, t_req, t_alloc, t_app, t_rep = st.tabs([
            "🏠 PM Dashboard",
            "🗓️ My Weekly Timesheet",
            "📋 Raise Project Request",
            "🧑‍💻 Tasks & Allocations",
            "✅ Approve Timesheets",
            "📊 Utilization Reports"
        ])
        with t_my_ts:
            render_employee_timesheet(user["login_id"], user["display_name"])
    else:
        t_dash, t_req, t_alloc, t_app, t_rep = st.tabs([
            "🏠 PM Dashboard",
            "📋 Raise Project Request",
            "🧑‍💻 Tasks & Allocations",
            "✅ Approve Timesheets",
            "📊 Utilization Reports"
        ])

    with t_dash:
        render_pm_dashboard(user["login_id"])
    with t_req:
        render_pm_project_request(user["login_id"])
    with t_alloc:
        render_tasks_and_allocations("pm", user["login_id"])
    with t_app:
        render_pm_approvals(user["login_id"], "pm")
    with t_rep:
        render_timesheet_reports()

elif user["role"] == "employee":
    if user.get("timesheet_enabled", True):
        render_employee_timesheet(user["login_id"], user["display_name"])
    else:
        st.info("Timesheet entry is not enabled for your profile. Please contact your Admin if you need timesheet access.")


else:
    client_name = user["client_name"]
    looker_url = user["looker_url"]

    df_b, df_t = pd.DataFrame(), pd.DataFrame()
    try:
        all_b = pd.read_csv(bill_url)
        all_b.columns = [c.strip() for c in all_b.columns]
        col_b = next((c for c in all_b.columns if c.lower() == "client_name"), None)
        if col_b:
            df_b = all_b[all_b[col_b].astype(str).str.strip() == client_name.strip()].copy()
    except Exception:
        pass

    try:
        all_t = pd.read_csv(ts_url)
        all_t.columns = [c.strip() for c in all_t.columns]
        col_t = next((c for c in all_t.columns if c.lower() == "client_name"), None)
        if col_t:
            df_t = all_t[all_t[col_t].astype(str).str.strip() == client_name.strip()].copy()
    except Exception:
        pass

    tab_overview, tab_bi, tab_billing, tab_timesheets = st.tabs([
        "🏠 Account Overview",
        "📊 Executive BI Dashboard",
        "💰 Billing & Scope Summary",
        "🕒 Verified Timesheet Log",
    ])

    with tab_bi:
        render_looker_iframe(looker_url)

    with tab_billing:
        if df_b.empty:
            st.info("Your billing summary table is being updated for the current cycle.")
        else:
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Verified Billable", f"₹{df_b['Subtotal'].sum():,.0f}")
            k2.metric("Recovered Scope Leakage", f"₹{df_b['Recovered_Leakage'].sum():,.0f}")
            k3.metric("Total Invoice (Incl. Tax)", f"₹{df_b['Invoice_Total'].sum():,.0f}")
            k4.metric("Verified Hours", f"{df_b['Logged_Hrs'].sum():,.1f} hrs")
            drop_cols = [c for c in all_b.columns if c.lower() == "client_name"]
            st.dataframe(df_b.drop(columns=drop_cols), use_container_width=True, hide_index=True)

    with tab_timesheets:
        if df_t.empty:
            st.info("No timesheet entries published yet for this cycle.")
        else:
            display_cols = [c for c in ["Date", "Employee", "Project_Name", "Task", "Hours", "Status", "Billable_Amt"] if c in df_t.columns]
            st.dataframe(df_t[display_cols], use_container_width=True, hide_index=True)
            st.download_button(
                label="⬇ Download Verified Timesheets (.csv)",
                data=df_t[display_cols].to_csv(index=False).encode("utf-8"),
                file_name=f"{client_name.replace(' ', '_')}_Verified_Timesheets.csv",
                mime="text/csv"
            )
