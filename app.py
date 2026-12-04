import streamlit as st
import pandas as pd
import os, json, io

st.set_page_config(page_title="LogicLedger Client Portal", layout="wide")
DATA_DIR = "published_reports"
os.makedirs(DATA_DIR, exist_ok=True)

# Simple Role Credentials (Change these or move to st.secrets when deploying)

import streamlit as st
import pandas as pd
import io

st.set_page_config(page_title="LogicLedger Client Portal", layout="wide")

# Securely loaded from Streamlit Secrets (never exposed on GitHub)
ADMIN_PASS = st.secrets["ADMIN_PASS"]
SHEET_ID = st.secrets["SHEET_ID"]
CLIENT_CODES = dict(st.secrets["clients"])

st.markdown("""
    <style>
    .top-banner { background: #090D16; padding: 18px 26px; border-radius: 12px; border-left: 5px solid #10B981; margin-bottom: 22px; }
    .top-banner h1 { color: #FFFFFF; margin: 0; font-size: 1.6rem; }
    .top-banner p { color: #94A3B8; margin: 4px 0 0 0; font-size: 0.9rem; }
    </style>
    <div class="top-banner">
        <h1>LogicLedger Systems — Revenue &amp; Billing Intelligence Portal</h1>
        <p>Verified Contract Audits • Transparent Invoicing • Live Executive Dashboards</p>
    </div>
""", unsafe_allow_html=True)

role = st.sidebar.radio("Select Portal Access", ["Client Portal View", "Admin Studio (Upload & Publish)"])

# ================= ADMIN STUDIO =================
if role == "Admin Studio (Upload & Publish)":
    pwd = st.sidebar.text_input("Admin Password", type="password")
    if pwd != ADMIN_PASS:
        st.info("Enter your Admin Password in the sidebar to upload client data and publish reports.")
        st.stop()

    st.subheader("Step 1: Upload Client Audit Workbook (.xlsx)")
    up = st.file_uploader("Upload 5-Tab Master Workbook", type=["xlsx"])
    if up:
        xls = pd.ExcelFile(up)
        df_c = pd.read_excel(xls, "01_Contracts_Master")
        df_a = pd.read_excel(xls, "02_Employee_Allocation")
        df_t = pd.read_excel(xls, "03_Submitted_Timesheets")

        audit = pd.merge(df_t[["TS_ID", "Date", "Employee", "Project_Name", "Task", "Hours", "Status"]],
                         df_a[["Project_Name", "Employee", "Bill_Rate", "Cost_Rate"]], on=["Project_Name", "Employee"], how="left")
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
            billing.append({"Client_Name": c["Client_Name"], "Project_Name": c["Project_Name"], "Logged_Hrs": hrs,
                            "Cap_Hrs": c["Monthly_Cap_Hrs"], "Overage_Hrs": ov_hrs, "Recovered_Leakage": ov_fee,
                            "Subtotal": sub, "Tax": tax, "Invoice_Total": sub + tax})
        df_b = pd.DataFrame(billing)

        st.subheader("Step 2: Preview & Download Publish-Ready Tables")
        target_client = st.selectbox("Select Client Workspace", df_b["Client_Name"].unique())
        c_bill = df_b[df_b["Client_Name"] == target_client]
        c_ts = audit[audit["Project_Name"].isin(c_bill["Project_Name"])].copy()
        c_ts.insert(0, "Client_Name", target_client)

        st.dataframe(c_bill, use_container_width=True)

        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            c_bill.to_excel(writer, sheet_name="Published_Billing", index=False)
            c_ts.to_excel(writer, sheet_name="Published_Timesheets", index=False)

        st.download_button(
            label=f"⬇ Download {target_client} Tables (Paste into LogicLedger_Published_DB Sheet)",
            data=buf.getvalue(),
            file_name=f"{target_client.replace(' ', '_')}_Publish.xlsx"
        )
        st.info("Tip: Paste those two tabs into your LogicLedger_Published_DB Google Sheet—the Client Portal updates live immediately and never resets!")

# ================= CLIENT PORTAL VIEW =================
else:
    code = st.sidebar.text_input("Enter Client Access Code", type="password", placeholder="e.g., APEX2026")
    if code not in CLIENT_CODES:
        st.info("Welcome to the LogicLedger Client Portal. Enter your assigned Client Access Code in the left sidebar to view your live billing & utilization report.")
        st.stop()

    client_name = CLIENT_CODES[code]
    bill_url = f"https://google.com{SHEET_ID}/gviz/tq?tqx=out:csv&sheet=Published_Billing"
    ts_url = f"https://google.com{SHEET_ID}/gviz/tq?tqx=out:csv&sheet=Published_Timesheets"

    try:
        df_b = pd.read_csv(bill_url)
        df_t = pd.read_csv(ts_url)
        df_b = df_b[df_b["Client_Name"] == client_name]
        df_t = df_t[df_t["Client_Name"] == client_name]
    except Exception:
        st.warning("Connecting to published database—please ensure Published_Billing and Published_Timesheets tabs are populated.")
        st.stop()

    if df_b.empty:
        st.warning(f"No published report found yet for {client_name}.")
        st.stop()

    st.subheader(f"Executive Billing & Utilization Summary — {client_name}")
    k1, k2, k3 = st.columns(3)
    k1.metric("Verified Billable Total", f"₹{df_b['Subtotal'].sum():,.0f}")
    k2.metric("Total Invoice (Incl. Tax)", f"₹{df_b['Invoice_Total'].sum():,.0f}")
    k3.metric("Total Verified Hours", f"{df_b['Logged_Hrs'].sum():,.1f} hrs")

    st.markdown("### Project Billing Breakdown")
    st.dataframe(df_b.drop(columns=["Client_Name"]), use_container_width=True)
    st.bar_chart(df_b.set_index("Project_Name")[["Cap_Hrs", "Logged_Hrs"]])

    st.markdown("### Approved Timesheet Log")
    st.dataframe(df_t[["Date", "Employee", "Project_Name", "Task", "Hours", "Status", "Billable_Amt"]], use_container_width=True)




st.markdown("""
    <style>
    .top-banner { background: #090D16; padding: 18px 26px; border-radius: 12px; border-left: 5px solid #10B981; margin-bottom: 22px; }
    .top-banner h1 { color: #FFFFFF; margin: 0; font-size: 1.6rem; }
    .top-banner p { color: #94A3B8; margin: 4px 0 0 0; font-size: 0.9rem; }
    </style>
    <div class="top-banner">
        <h1>LogicLedger Systems — Revenue &amp; Billing Intelligence Portal</h1>
        <p>Verified Contract Audits • Transparent Invoicing • Live Executive Dashboards</p>
    </div>
""", unsafe_allow_html=True)

role = st.sidebar.radio("Select Portal Access", ["Client Portal View", "Admin Studio (Upload & Publish)"])

# ================= ADMIN STUDIO =================
if role == "Admin Studio (Upload & Publish)":
    pwd = st.sidebar.text_input("Admin Password", type="password")
    if pwd != ADMIN_PASS:
        st.info("Enter your Admin Password in the sidebar to upload client data and publish reports.")
        st.stop()

    st.subheader("Step 1: Upload Client Audit Workbook (.xlsx)")
    up = st.file_uploader("Upload 5-Tab Master Workbook", type=["xlsx"])
    if up:
        xls = pd.ExcelFile(up)
        df_c = pd.read_excel(xls, "01_Contracts_Master")
        df_a = pd.read_excel(xls, "02_Employee_Allocation")
        df_t = pd.read_excel(xls, "03_Submitted_Timesheets")

        audit = pd.merge(df_t[["TS_ID", "Date", "Employee", "Project_Name", "Task", "Hours", "Status"]],
                         df_a[["Project_Name", "Employee", "Bill_Rate", "Cost_Rate"]], on=["Project_Name", "Employee"], how="left")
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
            billing.append({"Client_Name": c["Client_Name"], "Project_Name": c["Project_Name"], "Logged_Hrs": hrs,
                            "Cap_Hrs": c["Monthly_Cap_Hrs"], "Overage_Hrs": ov_hrs, "Recovered_Leakage": ov_fee,
                            "Subtotal": sub, "Tax": tax, "Invoice_Total": sub + tax})
        df_b = pd.DataFrame(billing)

        st.subheader("Step 2: Preview & Publish to Client")
        target_client = st.selectbox("Select Client Workspace to Publish", df_b["Client_Name"].unique())
        st.dataframe(df_b[df_b["Client_Name"] == target_client], use_container_width=True)

        if st.button(f"Publish Live Report for {target_client}"):
            slug = target_client.lower().replace(" ", "_")
            audit[audit["Project_Name"].isin(df_b[df_b["Client_Name"] == target_client]["Project_Name"])].to_csv(f"{DATA_DIR}/{slug}_ts.csv", index=False)
            df_b[df_b["Client_Name"] == target_client].to_csv(f"{DATA_DIR}/{slug}_bill.csv", index=False)
            st.success(f"Published! {target_client} can now log in using their Client Access Code to view this report.")

# ================= CLIENT PORTAL VIEW =================
else:
    code = st.sidebar.text_input("Enter Client Access Code", type="password", placeholder="e.g., APEX2026")
    if code not in CLIENT_CODES:
        st.info("Welcome to the LogicLedger Client Portal. Enter your assigned Client Access Code in the left sidebar to view your live billing & utilization report.")
        st.stop()

    client_name = CLIENT_CODES[code]
    slug = client_name.lower().replace(" ", "_")
    bill_path, ts_path = f"{DATA_DIR}/{slug}_bill.csv", f"{DATA_DIR}/{slug}_ts.csv"

    if not os.path.exists(bill_path):
        st.warning(f"No published report found yet for {client_name}. Please check back shortly.")
        st.stop()

    df_b = pd.read_csv(bill_path)
    df_t = pd.read_csv(ts_path)

    st.subheader(f"Executive Billing & Utilization Summary — {client_name}")
    k1, k2, k3 = st.columns(3)
    k1.metric("Verified Billable Total", f"₹{df_b['Subtotal'].sum():,.0f}")
    k2.metric("Total Invoice (Incl. Tax)", f"₹{df_b['Invoice_Total'].sum():,.0f}")
    k3.metric("Total Verified Hours", f"{df_b['Logged_Hrs'].sum():,.1f} hrs")

    st.markdown("### Project Billing Breakdown")
    st.dataframe(df_b, use_container_width=True)
    st.bar_chart(df_b.set_index("Project_Name")[["Cap_Hrs", "Logged_Hrs"]])

    st.markdown("### Approved Timesheet Log")
    st.dataframe(df_t[["Date", "Employee", "Project_Name", "Task", "Hours", "Status", "Billable_Amt"]], use_container_width=True)
