import streamlit as st
import pandas as pd
from datetime import datetime, timezone, date
from shared.db import get_supabase, upload_contract_pdf, get_contract_download_url
from shared.excel_io import render_excel_io_bar


def render_pm_project_request(pm_login_id: str):
    sb = get_supabase()
    st.subheader("Raise New Project Request (Maker)")
    st.caption("Submit project details individually or bulk-import via Excel template.")

    my_projs = sb.table("ll_projects").select("*").eq("pm_login_id", pm_login_id).order("created_at", desc=True).execute().data or []
    df_my = pd.DataFrame(my_projs) if my_projs else pd.DataFrame()

    def import_pm_projects(df_in: pd.DataFrame) -> int:
        count = 0
        for _, r in df_in.iterrows():
            code = str(r["project_code"]).strip().upper()
            if not code or code == "NAN":
                continue
            sb.table("ll_projects").upsert({
                "project_code": code,
                "client_name": str(r["client_name"]).strip(),
                "project_name": str(r["project_name"]).strip(),
                "is_global": False,
                "pm_login_id": pm_login_id,
                "billing_model": str(r.get("billing_model", "T&M")).strip(),
                "start_date": str(r["start_date"])[:10],
                "end_date": str(r["end_date"])[:10],
                "contract_value": float(r.get("contract_value", 0)),
                "currency": str(r.get("currency", "INR")).strip(),
                "cap_hours": float(r.get("cap_hours", 0)),
                "pm_notes": str(r.get("pm_notes", "")),
                "status": "Pending Approval"
            }, on_conflict="project_code").execute()
            count += 1
        return count

    render_excel_io_bar(
        tab_key="pm_projects",
        template_columns=["project_code", "client_name", "project_name", "billing_model", "currency", "contract_value", "cap_hours", "start_date", "end_date", "pm_notes"],
        sample_row={
            "project_code": "SOW-2026-01",
            "client_name": "Apex Digital",
            "project_name": "Cloud ERP Migration",
            "billing_model": "T&M",
            "currency": "INR",
            "contract_value": 500000,
            "cap_hours": 200,
            "start_date": "2026-04-01",
            "end_date": "2026-06-30",
            "pm_notes": "Phase 1 delivery"
        },
        export_df=df_my,
        file_prefix="PM_Projects",
        on_import_callback=import_pm_projects
    )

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
                    st.rerun()
                except Exception as e:
                    st.error(f"Could not submit project request: {e}")

    st.markdown("---")
    st.markdown("### My Submitted Projects Status")
    if not df_my.empty:
        cols = [c for c in ["project_code", "client_name", "project_name", "billing_model", "contract_value", "cap_hours", "status", "admin_remarks"] if c in df_my.columns]
        st.dataframe(df_my[cols], use_container_width=True, hide_index=True)
    else:
        st.info("No project requests raised yet.")
def render_admin_project_approvals(admin_login_id: str):
    sb = get_supabase()
    st.subheader("Commercial Verification & Project Approvals (Checker)")

    all_projs = sb.table("ll_projects").select("*").order("created_at", desc=True).execute().data or []
    df_all = pd.DataFrame(all_projs) if all_projs else pd.DataFrame()

    def import_admin_projects(df_in: pd.DataFrame) -> int:
        count = 0
        for _, r in df_in.iterrows():
            code = str(r["project_code"]).strip().upper()
            if not code or code == "NAN":
                continue
            sb.table("ll_projects").upsert({
                "project_code": code,
                "client_name": str(r["client_name"]).strip(),
                "project_name": str(r["project_name"]).strip(),
                "is_global": False,
                "pm_login_id": str(r.get("pm_login_id", admin_login_id)).strip().lower(),
                "billing_model": str(r.get("billing_model", "T&M")).strip(),
                "start_date": str(r["start_date"])[:10],
                "end_date": str(r["end_date"])[:10],
                "contract_value": float(r.get("contract_value", 0)),
                "currency": str(r.get("currency", "INR")).strip(),
                "cap_hours": float(r.get("cap_hours", 0)),
                "overage_rate": float(r.get("overage_rate", 0)),
                "tax_type": str(r.get("tax_type", "18% GST")).strip(),
                "status": str(r.get("status", "Active")).strip(),
                "approved_by": admin_login_id,
                "approved_at": datetime.now(timezone.utc).isoformat()
            }, on_conflict="project_code").execute()
            count += 1
        return count

    render_excel_io_bar(
        tab_key="admin_projects",
        template_columns=["project_code", "client_name", "project_name", "pm_login_id", "billing_model", "currency", "contract_value", "cap_hours", "overage_rate", "tax_type", "start_date", "end_date", "status"],
        sample_row={
            "project_code": "SOW-2026-01",
            "client_name": "Apex Digital",
            "project_name": "Cloud ERP Migration",
            "pm_login_id": "pm1",
            "billing_model": "T&M",
            "currency": "INR",
            "contract_value": 500000,
            "cap_hours": 200,
            "overage_rate": 2800,
            "tax_type": "18% GST",
            "start_date": "2026-04-01",
            "end_date": "2026-06-30",
            "status": "Active"
        },
        export_df=df_all,
        file_prefix="Projects_Master",
        on_import_callback=import_admin_projects
    )

    pending = [p for p in all_projs if p.get("status") == "Pending Approval"]
    if not pending:
        st.success("All caught up! No pending project requests waiting for approval.")
    else:
        for proj in pending:
            with st.expander(f"{proj['project_code']} — {proj['client_name']} | {proj['project_name']}", expanded=True):
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Contract Value", f"{proj['currency']} {proj['contract_value']:,.2f}")
                c2.metric("Cap Hours", f"{proj['cap_hours']:,.1f} hrs")
                c3.metric("Billing Model", proj["billing_model"])
                c4.metric("Timeline", f"{proj['start_date']} to {proj['end_date']}")

                if proj.get("pm_notes"):
                    st.info(f"PM Notes: {proj['pm_notes']}")

                signed_url = get_contract_download_url(proj.get("contract_file_path", ""))
                if signed_url:
                    st.markdown(f"[Open / Download Attached SOW Contract]({signed_url})")

                with st.form(f"approve_form_{proj['project_id']}"):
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
                        admin_remarks = st.text_input("Admin Verification Notes / Rejection Reason", placeholder="e.g., Verified against SOW Page 4.")

                    b1, b2 = st.columns(2)
                    with b1:
                        approve_btn = st.form_submit_button("Approve & Activate Project", type="primary", use_container_width=True)
                    with b2:
                        reject_btn = st.form_submit_button("Reject / Send Back to PM", use_container_width=True)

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
                        st.success(f"Project {proj['project_code']} is now ACTIVE!")
                        st.rerun()

                    if reject_btn:
                        if not admin_remarks.strip():
                            st.error("Please enter a reason in 'Admin Verification Notes'.")
                        else:
                            sb.table("ll_projects").update({
                                "admin_remarks": admin_remarks.strip(),
                                "status": "Rejected"
                            }).eq("project_id", proj["project_id"]).execute()
                            st.warning(f"Returned {proj['project_code']} to PM.")
                            st.rerun()

    st.markdown("---")
    st.markdown("### Active & All Projects Master Ledger")
        st.markdown("---")
    st.markdown("### Active & All Projects Master Ledger *(Click any row to edit)*")
    if not df_all.empty:
        p_cols = [c for c in ["project_id", "project_code", "client_name", "project_name", "billing_model", "contract_value", "cap_hours", "overage_rate", "tax_type", "status"] if c in df_all.columns]
        event_p = st.dataframe(
            df_all[p_cols].drop(columns=["project_id"]),
            use_container_width=True,
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="ro_projects_table"
        )
        sel_rows_p = event_p.selection.rows if event_p and event_p.selection else []
        if sel_rows_p:
            p_rec = df_all.iloc[sel_rows_p[0]]
            with st.container(border=True):
                st.markdown(f"#### ✏️ Edit Project: `{p_rec['project_code']}` — {p_rec['project_name']}")
                with st.form(f"edit_proj_form_{p_rec['project_id']}"):
                    pc1, pc2, pc3, pc4 = st.columns(4)
                    with pc1:
                        ep_client = st.text_input("Client Name", value=str(p_rec.get("client_name") or ""))
                    with pc2:
                        ep_name = st.text_input("Project Name", value=str(p_rec.get("project_name") or ""))
                    with pc3:
                        models = ["T&M", "Monthly Retainer", "Fixed Milestone", "Non-Billable"]
                        cur_m = str(p_rec.get("billing_model", "T&M"))
                        ep_model = st.selectbox("Billing Model", models, index=models.index(cur_m) if cur_m in models else 0)
                    with pc4:
                        statuses = ["Pending Approval", "Active", "Rejected", "Closed"]
                        cur_s = str(p_rec.get("status", "Active"))
                        ep_status = st.selectbox("Status", statuses, index=statuses.index(cur_s) if cur_s in statuses else 1)

                    pc5, pc6, pc7, pc8 = st.columns(4)
                    with pc5:
                        ep_val = st.number_input("Contract Value", value=float(p_rec.get("contract_value") or 0), step=1000.0)
                    with pc6:
                        ep_cap = st.number_input("Cap Hours", value=float(p_rec.get("cap_hours") or 0), step=10.0)
                    with pc7:
                        ep_ovg = st.number_input("Overage Rate/Hr", value=float(p_rec.get("overage_rate") or 0), step=100.0)
                    with pc8:
                        taxes = ["18% GST", "0% Export (LUT)", "0% SEZ", "Exempt"]
                        cur_t = str(p_rec.get("tax_type", "18% GST"))
                        ep_tax = st.selectbox("Tax Rule", taxes, index=taxes.index(cur_t) if cur_t in taxes else 0)

                    if st.form_submit_button("💾 Save Project Update", type="primary"):
                        sb.table("ll_projects").update({
                            "client_name": ep_client.strip(),
                            "project_name": ep_name.strip(),
                            "billing_model": ep_model,
                            "status": ep_status,
                            "contract_value": ep_val,
                            "cap_hours": ep_cap,
                            "overage_rate": ep_ovg,
                            "tax_type": ep_tax
                        }).eq("project_id", int(p_rec["project_id"])).execute()
                        st.success(f"Updated project '{p_rec['project_code']}'!")
                        st.rerun()

