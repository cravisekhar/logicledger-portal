import streamlit as st
import pandas as pd
from datetime import datetime, timezone, date
from shared.db import get_supabase, upload_contract_pdf, get_contract_download_url
from shared.excel_io import render_excel_io_bar
from shared.custom_fields import render_custom_field_inputs, flatten_custom_columns, log_audit_event
from shared.drilldown_hub import open_entity
from core.ai_ingestor import extract_sow_terms_from_pdf
from shared.form_grid import form_row_2col, field_label


def render_pm_project_request(pm_login_id: str):
    sb = get_supabase()
    tenant_id = st.session_state.get("active_tenant_id") or "TENANT-DEFAULT"
    st.subheader("Raise New Project Request (Maker)")
    st.caption("Submit project details individually or bulk-import via Excel template.")

    all_projs = sb.table("ll_projects").select("*").eq("tenant_id", tenant_id).order("created_at", desc=True).execute().data or []
    my_projs = [p for p in all_projs if pm_login_id in (p.get("pm_login_id"), p.get("delivery_manager_id"))]
    df_my = pd.DataFrame(my_projs) if my_projs else pd.DataFrame()

    def import_pm_projects(df_in: pd.DataFrame) -> int:
        count = 0
        for _, r in df_in.iterrows():
            code = str(r["project_code"]).strip().upper()
            if not code or code == "NAN":
                continue
            sb.table("ll_projects").upsert({
                "tenant_id": tenant_id,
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
                "status": "Pending Approval",
            }, on_conflict="project_code").execute()
            count += 1
        return count

    render_excel_io_bar(
        tab_key="pm_projects",
        template_columns=["project_code", "client_name", "project_name", "billing_model", "currency", "contract_value", "cap_hours", "start_date", "end_date", "pm_notes"],
        sample_row={
            "project_code": "SOW-2026-01", "client_name": "Apex Digital", "project_name": "Cloud ERP Migration",
            "billing_model": "T&M", "currency": "INR", "contract_value": 500000, "cap_hours": 200,
            "start_date": "2026-04-01", "end_date": "2026-06-30", "pm_notes": "Phase 1 delivery",
        },
        export_df=df_my, file_prefix="PM_Projects", on_import_callback=import_pm_projects,
    )

    ai_prefill = st.session_state.get("ai_sow_prefill") or {}
    with st.expander("✨ AI SOW Auto-Fill (Upload SOW PDF to Pre-Fill Form)", expanded=False):
        ai_pdf = st.file_uploader("Drop SOW PDF for Gemini AI Extraction", type=["pdf"], key="ai_sow_uploader")
        if ai_pdf is not None and st.button("✨ Extract Terms with Gemini AI", type="secondary"):
            with st.spinner("Reading SOW contract terms with Gemini AI..."):
                try:
                    st.session_state["ai_sow_prefill"] = extract_sow_terms_from_pdf(ai_pdf.getvalue(), ai_pdf.name)
                    st.success("Terms extracted! Review the pre-filled fields below and attach your signed file to submit.")
                    st.rerun()
                except Exception as e:
                    st.error(f"AI extraction failed: {e}")
    t_users = sb.table("ll_users").select("login_id, full_name, role").eq("tenant_id", tenant_id).eq("is_active", True).execute().data or []
    pm_map = {f"{u.get('full_name') or u['login_id']} ({u['login_id']})": u["login_id"] for u in t_users if str(u.get("role", "")).lower() in ("pm", "admin", "super_admin")} or {pm_login_id: pm_login_id}
    dm_map = {f"{u.get('full_name') or u['login_id']} ({u['login_id']})": u["login_id"] for u in t_users if str(u.get("role", "")).lower() in ("delivery_manager", "pm", "admin", "super_admin")} or {pm_login_id: pm_login_id}

    with st.form("pm_project_request_form", clear_on_submit=True):
        l1, i1, l2, i2 = form_row_2col()
        field_label(l1, "Client Name *")
        client_name = i1.text_input("Client Name", value=ai_prefill.get("client_name", ""), placeholder="e.g., Apex Digital", label_visibility="collapsed")
        field_label(l2, "Project Name *")
        project_name = i2.text_input("Project Name", value=ai_prefill.get("project_name", ""), placeholder="e.g., Cloud ERP Migration", label_visibility="collapsed")

        l3, i3, l4, i4 = form_row_2col()
        field_label(l3, "Project / SOW Code *")
        project_code = i3.text_input("Project Code", value=ai_prefill.get("project_code", ""), placeholder="e.g., SOW-2026-01", label_visibility="collapsed")
        field_label(l4, "Billing Model *")
        b_models = ["T&M", "Monthly Retainer", "Fixed Milestone"]
        ai_bm = ai_prefill.get("billing_model", "T&M")
        billing_model = i4.selectbox("Billing Model", b_models, index=b_models.index(ai_bm) if ai_bm in b_models else 0, label_visibility="collapsed")

        l5, i5, l6, i6 = form_row_2col()
        field_label(l5, "Currency *")
        currs = ["INR", "USD", "GBP", "EUR", "AED"]
        ai_cur = ai_prefill.get("currency", "INR")
        currency = i5.selectbox("Currency", currs, index=currs.index(ai_cur) if ai_cur in currs else 0, label_visibility="collapsed")
        field_label(l6, "Contract Value *")
        contract_value = i6.number_input("Contract Value", min_value=0.0, value=float(ai_prefill.get("contract_value") or 0.0), step=1000.0, label_visibility="collapsed")

        try:
            def_sd = date.fromisoformat(str(ai_prefill.get("start_date"))[:10]) if ai_prefill.get("start_date") else date.today()
        except Exception:
            def_sd = date.today()
        try:
            def_ed = date.fromisoformat(str(ai_prefill.get("end_date"))[:10]) if ai_prefill.get("end_date") else date.today()
        except Exception:
            def_ed = date.today()

        l7, i7, l8, i8 = form_row_2col()
        field_label(l7, "Start Date *")
        start_date = i7.date_input("Start Date", value=def_sd, label_visibility="collapsed")
        field_label(l8, "End Date *")
        end_date = i8.date_input("End Date", value=def_ed, label_visibility="collapsed")

        l9, i9, l10, i10 = form_row_2col()
        field_label(l9, "Cap Hours *")
        cap_hours = i9.number_input("Cap Hours", min_value=0.0, value=float(ai_prefill.get("cap_hours") or 0.0), step=10.0, label_visibility="collapsed")
        field_label(l10, "Signed SOW *")
        contract_file = i10.file_uploader("Signed SOW", type=["pdf", "docx"], label_visibility="collapsed")

        l11, i11, l12, i12 = form_row_2col()
        field_label(l11, "Project Manager *")
        pm_keys = list(pm_map.keys())
        pm_default = next((i for i, k in enumerate(pm_keys) if pm_map[k] == pm_login_id), 0)
        sel_pm = pm_map[i11.selectbox("Project Manager", pm_keys, index=pm_default, label_visibility="collapsed")]
        field_label(l12, "Delivery Manager *")
        sel_dm = dm_map[i12.selectbox("Delivery Manager", list(dm_map.keys()), label_visibility="collapsed")]

        l13, i13, _, _ = form_row_2col()
        field_label(l13, "Scope & Notes")
        pm_notes = i13.text_area("Scope & Notes", value=ai_prefill.get("pm_notes", ""), placeholder="Key milestones, exclusions, billing terms...", label_visibility="collapsed")


        cf_vals, missing_cf = render_custom_field_inputs(sb, tenant_id, "projects", {}, key_prefix="proj_cf")

        if st.form_submit_button("Submit Project for Admin Commercial Approval", type="primary"):
            if not client_name.strip() or not project_name.strip() or not project_code.strip() or not contract_file:
                st.error("Please fill all required fields (*) and attach the signed SOW document.")
            elif missing_cf:
                st.error(f"Missing required custom fields: {', '.join(missing_cf)}")
            elif end_date < start_date:
                st.error("End Date cannot be earlier than Start Date.")
            else:
                try:
                    clean_code = project_code.strip().upper()
                    stored_path = upload_contract_pdf(contract_file.getvalue(), contract_file.name, clean_code)
                    sb.table("ll_projects").insert({
                        "tenant_id": tenant_id, "project_code": clean_code, "client_name": client_name.strip(),
                        "project_name": project_name.strip(), "is_global": False,
                        "billing_model": billing_model, "start_date": str(start_date), "end_date": str(end_date),
                        "contract_value": contract_value, "currency": currency, "cap_hours": cap_hours,
                        "contract_file_path": stored_path, "pm_notes": pm_notes.strip(),
                        "status": "Pending Approval", "custom_data": cf_vals,
                        "pm_login_id": sel_pm, "delivery_manager_id": sel_dm
                    }).execute()
                    log_audit_event(tenant_id, pm_login_id, "Projects", "CREATE", clean_code, f"Submitted project '{project_name.strip()}'")
                    st.success(f"Project '{project_name}' ({clean_code}) submitted! Awaiting Admin verification.")
                    st.session_state.pop("ai_sow_prefill", None)
                    st.rerun()
                except Exception as e:
                    st.error(f"Could not submit project request: {e}")

    deliv_projs = [p for p in all_projs if p.get("status") == "Delivery Review" and (p.get("pm_login_id") == pm_login_id or p.get("delivery_manager_id") == pm_login_id)]
    if deliv_projs:
        st.markdown("---")
        st.markdown("### 📦 Won Pipeline Deals — Delivery Review & Date Confirmation")
        st.caption("Verify final project Start/End dates and scope before forwarding to Finance/Admin for Commercial Approval.")
        for dp in deliv_projs:
            with st.expander(f"🎯 {dp['project_code']} — {dp['client_name']} | {dp['project_name']} (Delivery Review)", expanded=True):
                if dp.get("admin_remarks"):
                    st.warning(f"**Returned by Finance/Admin:** {dp['admin_remarks']}")
                with st.form(f"deliv_rev_{dp['project_id']}"):
                    l1, i1, l2, i2 = form_row_2col()
                    field_label(l1, "Confirmed Start Date *")
                    d_sd = i1.date_input("Start Date", value=date.fromisoformat(str(dp.get("start_date") or date.today())[:10]), label_visibility="collapsed")
                    field_label(l2, "Confirmed End Date *")
                    d_ed = i2.date_input("End Date", value=date.fromisoformat(str(dp.get("end_date") or date.today())[:10]), label_visibility="collapsed")

                    l3, i3, l4, i4 = form_row_2col()
                    field_label(l3, "Delivery Manager")
                    dm_keys = list(dm_map.keys())
                    dm_default = next((i for i, k in enumerate(dm_keys) if dm_map[k] == dp.get("delivery_manager_id")), 0)
                    d_dm = dm_map[i3.selectbox("DM", dm_keys, index=dm_default, label_visibility="collapsed")]
                    field_label(l4, "Delivery Notes")
                    d_notes = i4.text_input("Notes", value=str(dp.get("pm_notes") or ""), label_visibility="collapsed")

                    b1, b2 = st.columns(2)
                    keep_draft = b1.form_submit_button("💾 Save as Delivery Draft", use_container_width=True)
                    send_fin = b2.form_submit_button("🚀 Forward to Finance/Admin Approval", type="primary", use_container_width=True)
                    if keep_draft or send_fin:
                        if d_ed < d_sd:
                            st.error("End Date cannot be earlier than Start Date.")
                        else:
                            new_st = "Pending Approval" if send_fin else "Delivery Review"
                            sb.table("ll_projects").update({
                                "start_date": str(d_sd), "end_date": str(d_ed),
                                "delivery_manager_id": d_dm, "pm_notes": d_notes.strip(), "status": new_st,
                            }).eq("project_id", dp["project_id"]).execute()
                            st.success("Forwarded to Finance/Admin!" if send_fin else "Saved in Delivery Review.")
                            st.rerun()

    rejected_projs = [p for p in my_projs if p.get("status") == "Rejected"]
    if rejected_projs:
        st.markdown("---")
        st.markdown("### 🔁 Edit & Resubmit Rejected Projects")
        for r_proj in rejected_projs:
            with st.expander(f"❌ {r_proj['project_code']} — {r_proj['project_name']} (Action Required)", expanded=True):
                st.error(f"**Admin Rejection Remarks:** {r_proj.get('admin_remarks') or 'Please review and update.'}")
                with st.form(f"resubmit_proj_{r_proj['project_id']}"):
                    l1, i1, l2, i2 = form_row_2col()
                    field_label(l1, "Client Name *")
                    r_client = i1.text_input("Client Name", value=str(r_proj.get("client_name") or ""), label_visibility="collapsed")
                    field_label(l2, "Project Name *")
                    r_name = i2.text_input("Project Name", value=str(r_proj.get("project_name") or ""), label_visibility="collapsed")

                    l3, i3, l4, i4 = form_row_2col()
                    field_label(l3, "Billing Model *")
                    models = ["T&M", "Monthly Retainer", "Fixed Milestone"]
                    cur_m = str(r_proj.get("billing_model", "T&M"))
                    r_model = i3.selectbox("Billing Model", models, index=models.index(cur_m) if cur_m in models else 0, label_visibility="collapsed")
                    field_label(l4, "Currency *")
                    currencies = ["INR", "USD", "GBP", "EUR", "AED"]
                    cur_c = str(r_proj.get("currency", "INR"))
                    r_curr = i4.selectbox("Currency", currencies, index=currencies.index(cur_c) if cur_c in currencies else 0, label_visibility="collapsed")

                    l5, i5, l6, i6 = form_row_2col()
                    field_label(l5, "Contract Value *")
                    r_val = i5.number_input("Contract Value", value=float(r_proj.get("contract_value") or 0), step=1000.0, label_visibility="collapsed")
                    field_label(l6, "Cap Hours *")
                    r_cap = i6.number_input("Cap Hours", value=float(r_proj.get("cap_hours") or 0), step=10.0, label_visibility="collapsed")

                    l7, i7, l8, i8 = form_row_2col()
                    field_label(l7, "Start Date *")
                    r_start = i7.date_input("Start Date", value=date.fromisoformat(str(r_proj["start_date"])[:10]), label_visibility="collapsed")
                    field_label(l8, "End Date *")
                    r_end = i8.date_input("End Date", value=date.fromisoformat(str(r_proj["end_date"])[:10]), label_visibility="collapsed")

                    l9, i9, l10, i10 = form_row_2col()
                    field_label(l9, "Replace SOW")
                    r_file = i9.file_uploader("Replace SOW", type=["pdf", "docx"], key=f"rfile_{r_proj['project_id']}", label_visibility="collapsed")
                    field_label(l10, "Response Notes")
                    r_notes = i10.text_area("Response Notes", value=str(r_proj.get("pm_notes") or ""), label_visibility="collapsed")

                    if st.form_submit_button("Resubmit Project for Approval", type="primary"):
                        if r_end < r_start:
                            st.error("End Date cannot be earlier than Start Date.")
                        else:
                            upd = {
                                "client_name": r_client.strip(), "project_name": r_name.strip(),
                                "billing_model": r_model, "currency": r_curr, "contract_value": r_val,
                                "cap_hours": r_cap, "start_date": str(r_start), "end_date": str(r_end),
                                "pm_notes": r_notes.strip(), "status": "Pending Approval",
                            }
                            if r_file is not None:
                                upd["contract_file_path"] = upload_contract_pdf(r_file.getvalue(), r_file.name, r_proj["project_code"])
                            sb.table("ll_projects").update(upd).eq("project_id", r_proj["project_id"]).execute()
                            st.success(f"Resubmitted '{r_proj['project_code']}' for Admin review!")
                            st.rerun()

    st.markdown("---")
    st.markdown("### My Submitted Projects Status")
    if not df_my.empty:
        cols = [c for c in ["project_code", "client_name", "project_name", "billing_model", "start_date", "end_date", "contract_value", "cap_hours", "status", "admin_remarks"] if c in df_my.columns]
        st.dataframe(df_my[cols], use_container_width=True, hide_index=True)
    else:
        st.info("No project requests raised yet.")
def render_admin_project_approvals(admin_login_id: str):
    sb = get_supabase()
    tenant_id = st.session_state.get("active_tenant_id") or "TENANT-DEFAULT"
    st.subheader("Commercial Verification & Project Approvals (Checker)")

    all_projs = sb.table("ll_projects").select("*").eq("tenant_id", tenant_id).order("created_at", desc=True).execute().data or []
    df_all = pd.DataFrame(all_projs) if all_projs else pd.DataFrame()

    def import_admin_projects(df_in: pd.DataFrame) -> int:
        count = 0
        for _, r in df_in.iterrows():
            code = str(r["project_code"]).strip().upper()
            if not code or code == "NAN":
                continue
            sb.table("ll_projects").upsert({
                "tenant_id": tenant_id,
                "project_code": code, "client_name": str(r["client_name"]).strip(),
                "project_name": str(r["project_name"]).strip(), "is_global": False,
                "pm_login_id": str(r.get("pm_login_id", admin_login_id)).strip().lower(),
                "billing_model": str(r.get("billing_model", "T&M")).strip(),
                "start_date": str(r["start_date"])[:10], "end_date": str(r["end_date"])[:10],
                "contract_value": float(r.get("contract_value", 0)),
                "currency": str(r.get("currency", "INR")).strip(),
                "cap_hours": float(r.get("cap_hours", 0)),
                "overage_rate": float(r.get("overage_rate", 0)),
                "tax_type": str(r.get("tax_type", "18% GST")).strip(),
                "status": str(r.get("status", "Active")).strip(),
                "approved_by": admin_login_id, "approved_at": datetime.now(timezone.utc).isoformat(),
            }, on_conflict="project_code").execute()
            count += 1
        return count

    render_excel_io_bar(
        tab_key="admin_projects",
        template_columns=["project_code", "client_name", "project_name", "pm_login_id", "billing_model", "currency", "contract_value", "cap_hours", "overage_rate", "tax_type", "start_date", "end_date", "status"],
        sample_row={
            "project_code": "SOW-2026-01", "client_name": "Apex Digital", "project_name": "Cloud ERP Migration",
            "pm_login_id": "pm1", "billing_model": "T&M", "currency": "INR", "contract_value": 500000,
            "cap_hours": 200, "overage_rate": 2800, "tax_type": "18% GST",
            "start_date": "2026-04-01", "end_date": "2026-06-30", "status": "Active",
        },
        export_df=df_all, file_prefix="Projects_Master", on_import_callback=import_admin_projects,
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
                    l1, i1, l2, i2 = form_row_2col()
                    field_label(l1, "Verified Value")
                    ver_val = i1.number_input("Verified Value", value=float(proj["contract_value"]), step=1000.0, label_visibility="collapsed")
                    field_label(l2, "Verified Cap Hrs")
                    ver_hrs = i2.number_input("Verified Cap Hrs", value=float(proj["cap_hours"]), step=10.0, label_visibility="collapsed")

                    l3, i3, l4, i4 = form_row_2col()
                    field_label(l3, "Overage Rate/Hr")
                    overage_rate = i3.number_input("Overage Rate", value=0.0, step=100.0, label_visibility="collapsed")
                    field_label(l4, "Tax Rule")
                    tax_type = i4.selectbox("Tax Rule", ["18% GST", "0% Export (LUT)", "0% SEZ", "Exempt"], label_visibility="collapsed")

                    l5, i5, l6, i6 = form_row_2col()
                    field_label(l5, "Target Margin %")
                    target_margin = i5.number_input("Target Margin %", value=35.0, step=1.0, label_visibility="collapsed")
                    field_label(l6, "Admin Notes")
                    admin_remarks = i6.text_input("Admin Notes", placeholder="e.g., Verified against SOW Page 4.", label_visibility="collapsed")

                    b1, b2 = st.columns(2)
                    approve_btn = b1.form_submit_button("Approve & Activate Project", type="primary", use_container_width=True)
                    reject_btn = b2.form_submit_button("Reject / Send Back to PM", use_container_width=True)


                    if approve_btn:
                        sb.table("ll_projects").update({
                            "contract_value": ver_val, "cap_hours": ver_hrs, "overage_rate": overage_rate,
                            "tax_type": tax_type, "target_margin_pct": target_margin,
                            "admin_remarks": admin_remarks.strip() or "Verified & Approved",
                            "status": "Active", "approved_by": admin_login_id,
                            "approved_at": datetime.now(timezone.utc).isoformat(),
                        }).eq("project_id", proj["project_id"]).execute()
                        log_audit_event(tenant_id, admin_login_id, "Projects", "APPROVE", proj["project_code"], "Activated project SOW")
                        st.success(f"Project {proj['project_code']} is now ACTIVE!")
                        st.rerun()

                    if reject_btn:
                        if not admin_remarks.strip():
                            st.error("Please enter a reason in 'Admin Verification Notes'.")
                        else:
                            sb.table("ll_projects").update({
                                "admin_remarks": admin_remarks.strip(), "status": "Delivery Review",
                            }).eq("project_id", proj["project_id"]).execute()

                            st.warning(f"Returned {proj['project_code']} to PM.")
                            st.rerun()
    st.markdown("---")
    st.markdown("### Active & All Projects Master Ledger")
    perms = st.session_state.get("active_permissions") or {}
    user_role = (st.session_state.get("auth_user") or {}).get("role", "")
    can_edit_dates = bool(perms.get("can_edit_locked_project_fields")) or user_role == "super_admin"

    if not df_all.empty:
        p_cols = [c for c in ["project_code", "client_name", "project_name", "billing_model", "start_date", "end_date", "contract_value", "cap_hours", "overage_rate", "tax_type", "status"] if c in df_all.columns]
        disp_list = df_all[p_cols].to_dict(orient="records")
        disp_list = flatten_custom_columns(sb, tenant_id, "projects", all_projs, disp_list)
        st.dataframe(pd.DataFrame(disp_list), use_container_width=True, hide_index=True)

        d_col1, d_col2 = st.columns([3, 1.5])
        client_projs = df_all[df_all["is_global"] != True] if "is_global" in df_all.columns else df_all
        p360_opts = {f"{r['project_code']} — {r['project_name']} ({r['client_name']})": r for _, r in client_projs.iterrows()}
        if p360_opts:
            sel_360 = d_col1.selectbox("🔍 Open 360° Project Workspace (Members, Tasks, CRs, Invoices)", list(p360_opts.keys()), key="sel_proj_360_bar")
            d_col2.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
            if d_col2.button("Open Project 360° →", type="primary", use_container_width=True, key="btn_open_proj_360"):
                rec = p360_opts[sel_360]
                open_entity("project", int(rec["project_id"]), f"{rec['project_code']} — {rec['project_name']}")

        proj_choices = ["— Select a project to edit —"] + [f"{r['project_code']} — {r['project_name']}" for _, r in df_all.iterrows()]
        picked_p = st.selectbox("✏️ Edit Project Details", proj_choices, key="pick_proj_to_edit")
        if picked_p != "— Select a project to edit —":
            sel_code = picked_p.split(" — ")[0].strip()
            p_rec = df_all[df_all["project_code"] == sel_code].iloc[0]
            with st.container(border=True):
                st.markdown(f"#### Editing Project: `{sel_code}`")
                if not can_edit_dates:
                    st.caption("🔒 Start/End Dates are locked for your role. Contact Super Admin for date-override permission.")
                with st.form(f"edit_proj_form_{p_rec['project_id']}"):
                    l1, i1, l2, i2 = form_row_2col()
                    field_label(l1, "Client Name")
                    ep_client = i1.text_input("Client Name", value=str(p_rec.get("client_name") or ""), label_visibility="collapsed")
                    field_label(l2, "Project Name")
                    ep_name = i2.text_input("Project Name", value=str(p_rec.get("project_name") or ""), label_visibility="collapsed")

                    l3, i3, l4, i4 = form_row_2col()
                    field_label(l3, "Billing Model")
                    models = ["T&M", "Monthly Retainer", "Fixed Milestone", "Non-Billable"]
                    cur_m = str(p_rec.get("billing_model", "T&M"))
                    ep_model = i3.selectbox("Billing Model", models, index=models.index(cur_m) if cur_m in models else 0, label_visibility="collapsed")
                    field_label(l4, "Status")
                    statuses = ["Pending Approval", "Active", "Rejected", "Closed"]
                    cur_s = str(p_rec.get("status", "Active"))
                    ep_status = i4.selectbox("Status", statuses, index=statuses.index(cur_s) if cur_s in statuses else 1, label_visibility="collapsed")

                    l5, i5, l6, i6 = form_row_2col()
                    field_label(l5, "Contract Value")
                    ep_val = i5.number_input("Contract Value", value=float(p_rec.get("contract_value") or 0), step=1000.0, label_visibility="collapsed")
                    field_label(l6, "Cap Hours")
                    ep_cap = i6.number_input("Cap Hours", value=float(p_rec.get("cap_hours") or 0), step=10.0, label_visibility="collapsed")

                    l7, i7, l8, i8 = form_row_2col()
                    field_label(l7, "Overage Rate/Hr")
                    ep_ovg = i7.number_input("Overage Rate/Hr", value=float(p_rec.get("overage_rate") or 0), step=100.0, label_visibility="collapsed")
                    field_label(l8, "Tax Rule")
                    taxes = ["18% GST", "0% Export (LUT)", "0% SEZ", "Exempt"]
                    cur_t = str(p_rec.get("tax_type", "18% GST"))
                    ep_tax = i8.selectbox("Tax Rule", taxes, index=taxes.index(cur_t) if cur_t in taxes else 0, label_visibility="collapsed")

                    l9, i9, l10, i10 = form_row_2col()
                    cur_start = date.fromisoformat(str(p_rec.get("start_date") or date.today())[:10])
                    cur_end = date.fromisoformat(str(p_rec.get("end_date") or date.today())[:10])
                    field_label(l9, "Start Date")
                    ep_start = i9.date_input("Start Date", value=cur_start, disabled=not can_edit_dates, label_visibility="collapsed")
                    field_label(l10, "End Date")
                    ep_end = i10.date_input("End Date", value=cur_end, disabled=not can_edit_dates, label_visibility="collapsed")


                    if st.form_submit_button("💾 Save Project Update", type="primary"):
                        if can_edit_dates and ep_end < ep_start:
                            st.error("End Date cannot be earlier than Start Date.")
                        else:
                            upd_payload = {
                                "client_name": ep_client.strip(), "project_name": ep_name.strip(),
                                "billing_model": ep_model, "status": ep_status,
                                "contract_value": ep_val, "cap_hours": ep_cap,
                                "overage_rate": ep_ovg, "tax_type": ep_tax,
                            }
                            if can_edit_dates:
                                upd_payload["start_date"] = str(ep_start)
                                upd_payload["end_date"] = str(ep_end)
                            sb.table("ll_projects").update(upd_payload).eq("project_id", int(p_rec["project_id"])).execute()
                            log_audit_event(tenant_id, admin_login_id, "Projects", "UPDATE", sel_code, f"Updated project details (status={ep_status})")
                            st.success(f"Updated project '{sel_code}'!")
                            st.rerun()
