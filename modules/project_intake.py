import streamlit as st
import pandas as pd
from datetime import datetime, timezone, date
from shared.db import get_supabase, upload_contract_pdf, get_contract_download_url


def render_pm_project_request(pm_login_id: str):
    """Maker Screen: PM raises a new Project Request with Contract Attachment."""
    sb = get_supabase()
    st.subheader("📋 Raise New Project Request (Maker)")
    st.caption("Submit project details and attach the signed SOW. Admin/Finance will verify numbers before activating.")

    with st.form("pm_project_request_form", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        with c1:
            client_name = st.text_input("Customer / Client Name *", placeholder="e.g., Apex Digital")
            project_name = st.text_input("Project Name *", placeholder="e.g., Cloud ERP Migration")
        with c2:
            project_code = st.text_input("Project / SOW Code *", placeholder="e.g., SOW-2026-01")
            billing_model = st.selectbox("Billing Model *", ["T&M", "Monthly Retainer", "Fixed Milestone"])
        with c3:
            currency = st.selectbox("Currency *", ["INR", "USD", "GBP", "EUR", "AED"])
            contract_value = st.number_input("Total Contract Value *", min_value=0.0, step=1000.0)

        d1, d2, d3 = st.columns(3)
        with d1:
            start_date = st.date_input("Start Date *", value=date.today())
        with d2:
            end_date = st.date_input("End Date *", value=date.today())
        with d3:
            cap_hours = st.number_input("Contracted / Monthly Cap Hours *", min_value=0.0, step=10.0)

        contract_file = st.file_uploader("Upload Signed Contract / SOW (PDF or DOCX) *", type=["pdf", "docx"])
        pm_notes = st.text_area("Scope Summary & Key Deliverables", placeholder="Briefly list milestones, exclusions, or special billing terms...")

        submitted = st.form_submit_button("Submit Project for Admin Commercial Approval", type="primary")
        if submitted:
            if not client_name.strip() or not project_name.strip() or not project_code.strip() or not contract_file:
                st.error("Please fill all required fields (*) and attach the signed SOW document.")
            elif end_date < start_date:
                st.error("End Date cannot be earlier than Start Date.")
            else:
                try:
                    clean_code = project_code.strip().upper()
                    stored_path = upload_contract_pdf(contract_file.getvalue(), contract_file.name, clean_code)
                    sb.table("ll_projects").insert({
                        "project_code": clean_code,
                        "client_name": client_name.strip(),
                        "project_name": project_name.strip(),
                        "is_global": False,
                        "pm_login_id": pm_login_id,
                        "billing_model": billing_model,
                        "start_date": str(start_date),
                        "end_date": str(end_date),
                        "contract_value": contract_value,
                        "currency": currency,
                        "cap_hours": cap_hours,
                        "contract_file_path": stored_path,
                        "pm_notes": pm_notes.strip(),
                        "status": "Pending Approval"
                    }).execute()
                    st.success(f"Project '{project_name}' ({clean_code}) submitted! Awaiting Admin verification.")
                except Exception as e:
                    st.error(f"Could not submit project request: {e}")

    # Show PM's Submitted Projects & Any Admin Remarks
    st.markdown("---")
    st.markdown("### My Submitted Projects Status")
    my_projs = sb.table("ll_projects").select("*").eq("pm_login_id", pm_login_id).order("created_at", desc=True).execute().data or []
    if my_projs:
        df_p = pd.DataFrame(my_projs)[["project_code", "client_name", "project_name", "billing_model", "contract_value", "cap_hours", "status", "admin_remarks"]]
        st.dataframe(df_p, use_container_width=True, hide_index=True)
    else:
        st.info("No project requests raised yet.")


def render_admin_project_approvals(admin_login_id: str):
    """Checker Screen: Admin verifies numbers against SOW PDF, sets Tax/Overage rules, and activates."""
    sb = get_supabase()
    st.subheader("✅ Commercial Verification & Project Approvals (Checker)")

    pending = sb.table("ll_projects").select("*").eq("status", "Pending Approval").order("created_at").execute().data or []
    if not pending:
        st.success("All caught up! No pending project requests waiting for approval.")
    else:
        for proj in pending:
            with st.expander(f"🔔 {proj['project_code']} — {proj['client_name']} | {proj['project_name']}", expanded=True):
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Contract Value", f"{proj['currency']} {proj['contract_value']:,.2f}")
                c2.metric("Cap Hours", f"{proj['cap_hours']:,.1f} hrs")
                c3.metric("Billing Model", proj["billing_model"])
                c4.metric("Timeline", f"{proj['start_date']} → {proj['end_date']}")

                if proj.get("pm_notes"):
                    st.info(f"**PM Notes:** {proj['pm_notes']}")

                signed_url = get_contract_download_url(proj.get("contract_file_path", ""))
                if signed_url:
                    st.markdown(f"📄 **[Open / Download Attached SOW Contract]({signed_url})** *(Verify numbers against contract before approving)*")

                with st.form(f"approve_form_{proj['project_id']}"):
                    st.markdown("**Admin Commercial Controls (Verify / Adjust Before Locking):**")
                    v1, v2, v3, v4 = st.columns(4)
                    with v1:
                        ver_val = st.number_input("Verified Contract Value", value=float(proj["contract_value"]), step=1000.0)
                    with v2:
                        ver_hrs = st.number_input("Verified Cap Hours", value=float(proj["cap_hours"]), step=10.0)
                    with v3:
                        overage_rate = st.number_input("Overage Rate / Hr", value=0.0, step=100.0)
                    with v4:
                        tax_type = st.selectbox("Tax Rule", ["18% GST", "0% Export (LUT)", "0% SEZ", "Exempt"])

                    m1, m2 = st.columns([1, 3])
                    with m1:
                        target_margin = st.number_input("Target Margin %", value=35.0, step=1.0)
                    with m2:
                        admin_remarks = st.text_input("Admin Verification Notes / Rejection Reason", placeholder="e.g., Verified against SOW Page 4. Approved.")

                    b1, b2 = st.columns([1, 1])
                    with b1:
                        approve_btn = st.form_submit_button("✅ Approve & Activate Project", type="primary", use_container_width=True)
                    with b2:
                        reject_btn = st.form_submit_button("↩️ Reject / Send Back to PM", use_container_width=True)

                    if approve_btn:
                        sb.table("ll_projects").update({
                            "contract_value": ver_val,
                            "cap_hours": ver_hrs,
                            "overage_rate": overage_rate,
                            "tax_type": tax_type,
                            "target_margin_pct": target_margin,
                            "admin_remarks": admin_remarks.strip() or "Verified & Approved",
                            "status": "Active",
                            "approved_by": admin_login_id,
                            "approved_at": datetime.now(timezone.utc).isoformat()
                        }).eq("project_id", proj["project_id"]).execute()
                        st.success(f"Project {proj['project_code']} is now ACTIVE and unlocked for Resource Allocation!")
                        st.rerun()

                    if reject_btn:
                        if not admin_remarks.strip():
                            st.error("Please enter a reason in 'Admin Verification Notes' so the PM knows what to fix.")
                        else:
                            sb.table("ll_projects").update({
                                "admin_remarks": admin_remarks.strip(),
                                "status": "Rejected"
                            }).eq("project_id", proj["project_id"]).execute()
                            st.warning(f"Returned {proj['project_code']} to PM with remarks.")
                            st.rerun()

    # Active Projects Master Table (Includes GLOBAL-INT)
    st.markdown("---")
    st.markdown("### Active & All Projects Master Ledger")
    all_projs = sb.table("ll_projects").select("*").order("created_at", desc=True).execute().data or []
    if all_projs:
        df_all = pd.DataFrame(all_projs)[["project_code", "client_name", "project_name", "billing_model", "contract_value", "cap_hours", "overage_rate", "tax_type", "status"]]
        st.dataframe(df_all, use_container_width=True, hide_index=True)
