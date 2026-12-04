import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import io
import time
import hashlib
import hmac
import extra_streamlit_components as stx

st.set_page_config(
    page_title="LogicLedger Systems | Client Intelligence Portal",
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


def verify_token(token: str):
    if not token or token.count(":") != 2:
        return None
    role, login_id, sig = token.split(":")
    if make_token(role, login_id) != token:
        return None
    if role == "admin" and login_id == str(ADMIN_CFG.get("login_id", "")).strip().lower():
        return {"role": "admin", "display_name": ADMIN_CFG.get("name", "Admin")}
    for _, u_data in USERS_CFG.items():
        if role == "client" and login_id == str(u_data.get("login_id", "")).strip().lower():
            return {
                "role": "client",
                "display_name": u_data["client_name"],
                "client_name": u_data["client_name"],
                "looker_url": u_data.get("looker_embed_url", "")
            }
    return None


st.markdown("""
    
    <style>
    /* Hide Streamlit top toolbar (Share, GitHub, 3-dots) & footer */
    [data-testid="stToolbar"] { visibility: hidden !important; display: none !important; }
    [data-testid="stHeader"] { background: transparent !important; height: 0px !important; }
    [data-testid="stDecoration"] { display: none !important; }
    #MainMenu { visibility: hidden !important; }
    footer { visibility: hidden !important; }

    .block-container { padding-top: 1.5rem; }
    .brand-header {
        background: linear-gradient(90deg, #090D16 0%, #111827 100%);
        padding: 18px 24px;
        border-radius: 12px;
        border-left: 5px solid #10B981;
        margin-bottom: 16px;
    }
    .brand-header h2 { color: #FFFFFF; margin: 0; font-size: 1.45rem; }
    .brand-header p { color: #94A3B8; margin: 4px 0 0 0; font-size: 0.88rem; }
    </style>

""", unsafe_allow_html=True)

if "auth_user" not in st.session_state:
    st.session_state.auth_user = None
if "logged_out" not in st.session_state:
    st.session_state.logged_out = False

if st.session_state.auth_user is None and not st.session_state.logged_out:
    saved_cookie = cookie_manager.get(cookie="ll_session")
    restored_user = verify_token(saved_cookie)
    if restored_user:
        st.session_state.auth_user = restored_user
        st.rerun()



def render_looker_iframe(embed_url: str):
    if not embed_url or "YOUR-" in embed_url:
        st.info("Looker Studio dashboard URL is being configured for this workspace.")
        return
    components.html(
        f"""
        <div style="border: 1px solid #E2E8F0; border-radius: 10px; overflow: hidden; box-shadow: 0 2px 8px rgba(0,0,0,0.05);">
            <iframe width="100%" height="820" src="{embed_url}" frameborder="0" style="border:0; display:block;" allowfullscreen
            sandbox="allow-storage-access-by-user-activation allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox"></iframe>
        </div>
        """,
        height=835
    )


if st.session_state.auth_user is None:
    st.markdown("""
        <div class="brand-header">
            <h2>LogicLedger Systems — Revenue &amp; Billing Intelligence Portal</h2>
            <p>Verified Contract Audits • Transparent Invoicing • Live Executive Dashboards</p>
        </div>
    """, unsafe_allow_html=True)

    _, center_col, _ = st.columns([1.2, 1.4, 1.2])
    with center_col:
        st.markdown("### 🔐 Portal Sign In")
        st.caption("Enter your assigned Login ID and Password to access your workspace.")

        with st.form("login_form", clear_on_submit=False):
            login_id = st.text_input("Login ID", placeholder="e.g., apex")
            password = st.text_input("Password", type="password", placeholder="••••••••")
            submitted = st.form_submit_button("Sign In to Portal", type="primary", use_container_width=True)

            if submitted:
                clean_id = login_id.strip().lower()
                if clean_id == str(ADMIN_CFG.get("login_id", "")).strip().lower() and password == ADMIN_CFG.get("password"):
                    st.session_state.auth_user = {
                        "role": "admin",
                        "display_name": ADMIN_CFG.get("name", "Admin")
                    }
                    st.session_state.logged_out = False
                    cookie_manager.set("ll_session", make_token("admin", clean_id), max_age=7*24*3600)
                    time.sleep(0.3)
                    
                    st.rerun()

                matched_user = None
                for _, u_data in USERS_CFG.items():
                    if clean_id == str(u_data.get("login_id", "")).strip().lower() and password == u_data.get("password"):
                        matched_user = dict(u_data)
                        break

                if matched_user:
                    st.session_state.auth_user = {
                        "role": "client",
                        "display_name": matched_user["client_name"],
                        "client_name": matched_user["client_name"],
                        "looker_url": matched_user.get("looker_embed_url", "")
                    }
                    st.session_state.logged_out = False
                    cookie_manager.set("ll_session", make_token("client", clean_id), max_age=7*24*3600)
                    time.sleep(0.3)
                    st.rerun()
                else:
                    st.error("Invalid Login ID or Password. Please try again or contact ravi@logicledgersystems.com.")

    st.stop()

    
user = st.session_state.auth_user
top_left, top_right = st.columns([5, 1])

with top_left:
    role_badge = "ADMIN STUDIO" if user["role"] == "admin" else "CLIENT WORKSPACE"
    st.markdown(f"""
        <div class="brand-header" style="margin-bottom: 0;">
            <h2>LogicLedger Systems — {user['display_name']}</h2>
            <p>{role_badge} • Verified Contract-to-Cash Intelligence</p>
        </div>
    """, unsafe_allow_html=True)

with top_right:
    st.markdown("<div style='height: 18px;'></div>", unsafe_allow_html=True)
    if st.button("🚪 Logout", use_container_width=True, type="secondary"):
        st.session_state.logged_out = True
        st.session_state.auth_user = None
        cookie_manager.set("ll_session", "", max_age=0)
        time.sleep(0.4)
        st.rerun()



st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)

if user["role"] == "admin":
    tab_upload, tab_preview = st.tabs(["📤 Upload & Audit Workbook", "👁️ Preview Client Dashboards"])

    with tab_upload:
        st.subheader("Step 1: Upload Client Audit Workbook (.xlsx)")
        up = st.file_uploader("Upload 5-Tab Master Workbook", type=["xlsx"])
        if up:
            xls = pd.ExcelFile(up)
            df_c = pd.read_excel(xls, "01_Contracts_Master")
            df_a = pd.read_excel(xls, "02_Employee_Allocation")
            df_t = pd.read_excel(xls, "03_Submitted_Timesheets")

            audit = pd.merge(
                df_t[["TS_ID", "Date", "Employee", "Project_Name", "Task", "Hours", "Status"]],
                df_a[["Project_Name", "Employee", "Bill_Rate", "Cost_Rate"]],
                on=["Project_Name", "Employee"],
                how="left"
            )
            audit["Allocation_Check"] = audit["Bill_Rate"].apply(lambda x: "ALERT: Unallocated" if pd.isna(x) else "Verified")
            audit["Bill_Rate"] = audit["Bill_Rate"].fillna(0)
            audit["Billable_Amt"] = audit.apply(lambda r: r["Hours"] * r["Bill_Rate"] if r["Status"] == "Approved" else 0, axis=1)

            billing = []
            for _, c in df_c.iterrows():
                p_ts = audit[audit["Project_Name"] == c["Project_Name"]]
                hrs = p_ts["Hours"].sum()
                ov_hrs = max(0, hrs - c["Monthly_Cap_Hrs"]) if c["Billing_Model"] == "Retainer" else 0
                ov_fee = ov_hrs * c["Overage_Rate"] if c["Billing_Model"] == "Retainer" else (
                    p_ts[p_ts["Allocation_Check"] != "Verified"]["Billable_Amt"].sum() if c["Billing_Model"] == "Fixed Milestone" else 0
                )
                base = c["Contract_Value"] if c["Billing_Model"] == "Retainer" else (
                    p_ts["Billable_Amt"].sum() if c["Billing_Model"] == "T&M" else c["Contract_Value"] * 0.5
                )
                sub = base + ov_fee
                tax = sub * 0.18 if "18%" in str(c["Tax_Type"]) else 0
                billing.append({
                    "Client_Name": c["Client_Name"], "Project_Name": c["Project_Name"], "Logged_Hrs": hrs,
                    "Cap_Hrs": c["Monthly_Cap_Hrs"], "Overage_Hrs": ov_hrs, "Recovered_Leakage": ov_fee,
                    "Subtotal": sub, "Tax": tax, "Invoice_Total": sub + tax
                })
            df_b = pd.DataFrame(billing)

            st.subheader("Step 2: Preview & Download Publish-Ready Tables")
            target_client = st.selectbox("Select Client Workspace to Export", df_b["Client_Name"].unique())
            c_bill = df_b[df_b["Client_Name"] == target_client]
            c_ts = audit[audit["Project_Name"].isin(c_bill["Project_Name"])].copy()
            c_ts.insert(0, "Client_Name", target_client)

            st.dataframe(c_bill, use_container_width=True)

            buf = io.BytesIO()
            with pd.ExcelWriter(buf, engine="openpyxl") as writer:
                c_bill.to_excel(writer, sheet_name="Published_Billing", index=False)
                c_ts.to_excel(writer, sheet_name="Published_Timesheets", index=False)

            st.download_button(
                label=f"⬇ Download {target_client} Tables (Paste into LogicLedger_Published_DB)",
                data=buf.getvalue(),
                file_name=f"{target_client.replace(' ', '_')}_Publish.xlsx",
                type="primary"
            )

    with tab_preview:
        st.subheader("Client Workspace Inspector")
        client_map = {u["client_name"]: u for _, u in USERS_CFG.items()}
        if not client_map:
            st.info("No clients configured under [users] in Streamlit Secrets yet.")
        else:
            selected_preview = st.selectbox("Select Client to Preview Their Exact Portal View:", list(client_map.keys()))
            st.markdown(f"#### Looker Studio Embed for **{selected_preview}**")
            render_looker_iframe(client_map[selected_preview].get("looker_embed_url", ""))

else:
    client_name = user["client_name"]
    looker_url = user["looker_url"]

    df_b = pd.DataFrame()
    df_t = pd.DataFrame()

    try:
        all_b = pd.read_csv(bill_url)
        all_b.columns = [c.strip() for c in all_b.columns]
        col_b = next((c for c in all_b.columns if c.lower() == "client_name"), None)
        if col_b:
            df_b = all_b[all_b[col_b].astype(str).str.strip() == client_name.strip()].copy()
    except Exception as e:
        st.error(f"Billing Tab Error ({e}) — Check URL: {bill_url}")

    try:
        all_t = pd.read_csv(ts_url)
        all_t.columns = [c.strip() for c in all_t.columns]
        col_t = next((c for c in all_t.columns if c.lower() == "client_name"), None)
        if col_t:
            df_t = all_t[all_t[col_t].astype(str).str.strip() == client_name.strip()].copy()
    except Exception as e:
        st.error(f"Timesheets Tab Error ({e}) — Check URL: {ts_url}")

    tab_bi, tab_billing, tab_timesheets = st.tabs([
        "📊 Executive BI Dashboard",
        "💰 Billing & Scope Summary",
        "🕒 Verified Timesheet Log"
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

            st.markdown("### Project Billing & Retainer Cap Breakdown")
            drop_cols = [c for c in all_b.columns if c.lower() == "client_name"]
            st.dataframe(df_b.drop(columns=drop_cols), use_container_width=True, hide_index=True)

    with tab_timesheets:
        if df_t.empty:
            st.info("No timesheet entries published yet for this cycle.")
        else:
            f1, f2 = st.columns(2)
            with f1:
                proj_filter = st.multiselect("Filter by Project", sorted(df_t["Project_Name"].unique()))
            with f2:
                emp_filter = st.multiselect("Filter by Team Member", sorted(df_t["Employee"].unique()))

            view_t = df_t.copy()
            if proj_filter:
                view_t = view_t[view_t["Project_Name"].isin(proj_filter)]
            if emp_filter:
                view_t = view_t[view_t["Employee"].isin(emp_filter)]

            display_cols = [c for c in ["Date", "Employee", "Project_Name", "Task", "Hours", "Status", "Billable_Amt"] if c in view_t.columns]
            st.dataframe(view_t[display_cols], use_container_width=True, hide_index=True)

            st.download_button(
                label="⬇ Download Verified Timesheets (.csv)",
                data=view_t[display_cols].to_csv(index=False).encode("utf-8"),
                file_name=f"{client_name.replace(' ', '_')}_Verified_Timesheets.csv",
                mime="text/csv"
            )
