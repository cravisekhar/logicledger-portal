from datetime import date, datetime, timedelta
import pandas as pd
import streamlit as st
from shared.db import get_supabase as get_supabase_client
from shared.mailer import send_timesheet_reminder





def get_org_settings(sb, tenant_id: str) -> dict:
    """Fetches org-level governance & policy settings with safe enterprise defaults."""
    defaults = {
        "tenant_id": tenant_id,
        "auto_lock_cutoff_day": 5,
        "allow_org_admin_audit_unlock": False,
        "expense_receipt_threshold": 0.0,
        "default_payment_terms_days": 30,
        "po_burn_alert_pct": 80,
        "standard_weekly_hours": 40.0,
        "require_client_ts_ack": False,
        "forecast_min_probability": 75,
        "running_realization_pct": 95,
        "pipeline_realization_pct": 80,
        "enable_pipeline_kanban": True,
        "enable_bulk_role_grid": True,
        "enable_bulk_alloc_upload": True,
        "enforce_100pct_alloc_cap": True,
        "enable_visual_scheduler": True,
    }
    if not tenant_id:
        return defaults
    try:
        res = sb.table("ll_org_settings").select("*").eq("tenant_id", tenant_id).execute()
        if res.data:
            defaults.update({k: v for k, v in res.data[0].items() if v is not None})
    except Exception:
        pass
    return defaults


def is_date_in_locked_period(sb, tenant_id: str, check_date) -> tuple[bool, str]:
    """Checks manual lock table AND org auto_lock_cutoff_day rule."""
    if not check_date or not tenant_id:
        return False, ""
    if isinstance(check_date, str):
        dt = date.fromisoformat(check_date[:10])
    else:
        dt = check_date
    period_str = dt.strftime("%Y-%m")

    try:
        res = (
            sb.table("ll_locked_periods")
            .select("is_locked, unlocked_at")
            .eq("tenant_id", tenant_id)
            .eq("period_month", period_str)
            .execute()
        )
        if res.data:
            row = res.data[0]
            if row.get("is_locked"):
                return True, f"{period_str} (Manually Locked)"
            if row.get("unlocked_at"):
                return False, period_str
    except Exception:
        pass

    # Evaluate automated rolling cutoff rule (e.g., 5th or 7th of next month)
    settings = get_org_settings(sb, tenant_id)
    cutoff_day = int(settings.get("auto_lock_cutoff_day") or 0)
    if cutoff_day > 0:
        today = date.today()
        # First day of the month following check_date
        if dt.month == 12:
            lock_trigger_date = date(dt.year + 1, 1, min(cutoff_day, 28))
        else:
            lock_trigger_date = date(dt.year, dt.month + 1, min(cutoff_day, 28))
        if today > lock_trigger_date:
            return True, f"{period_str} (Auto-Locked after {cutoff_day}th)"

    return False, period_str


def _render_compliance_tab(sb, tenant_id: str, company_name: str):
    st.subheader("Missing Timesheet Compliance & SMTP Reminders")
    today = date.today()
    default_monday = today - timedelta(days=today.weekday())
    sel_date = st.date_input("Select Week (Any date in target week)", value=default_monday, key="comp_week_dt")
    week_monday = sel_date - timedelta(days=sel_date.weekday())
    week_str = week_monday.isoformat()
    st.caption(f"Auditing Week Starting: **{week_str}** (Mon–Sun)")

    users_res = (
        sb.table("ll_users")
        .select("login_id, full_name, email, role, timesheet_enabled, is_active")
        .eq("tenant_id", tenant_id)
        .eq("is_active", True)
        .eq("timesheet_enabled", True)
        .execute()
    )
    staff = users_res.data or []
    if not staff:
        st.info("No active timesheet-enabled users found for this organization.")
        return

    staff_ids = [u["login_id"] for u in staff]
    ts_res = (
        sb.table("ll_timesheets")
        .select("employee_login_id, status, submitted_at")
        .eq("week_start_date", week_str)
        .in_("employee_login_id", staff_ids)
        .execute()
    )
    ts_map = {r["employee_login_id"]: r for r in (ts_res.data or [])}

    rows = []
    defaulters = []
    for u in staff:
        lid = u["login_id"]
        rec = ts_map.get(lid)
        status = rec["status"] if rec else "Missing"
        is_compliant = status in ("Submitted", "Approved", "Partially Approved")
        row = {
            "Login ID": lid,
            "Employee": u.get("full_name") or lid,
            "Email": u.get("email") or "",
            "Role": u.get("role") or "",
            "Timesheet Status": status,
            "Submitted At": (rec.get("submitted_at") or "")[:16].replace("T", " ") if rec else "—",
        }
        rows.append(row)
        if not is_compliant:
            defaulters.append(row)

    c1, c2, c3 = st.columns(3)
    c1.metric("Active Staff Tracked", len(staff))
    c2.metric("Compliant (Submitted/Approved)", len(staff) - len(defaulters))
    c3.metric("Pending / Missing", len(defaulters))

    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    if defaulters:
        st.markdown("#### Send Compliance Reminders")
        if st.button(f"Send Bulk Reminder to All {len(defaulters)} Pending Staff", type="primary", key="bulk_rem_btn"):
            sent_cnt, err_list = 0, []
            for d in defaulters:
                if not d["Email"]:
                    err_list.append(f"{d['Employee']} (no email)")
                    continue
                ok, msg = send_timesheet_reminder(d["Email"], d["Employee"], week_str, company_name)
                if ok:
                    sent_cnt += 1
                else:
                    err_list.append(f"{d['Employee']}: {msg}")
            st.success(f"Sent {sent_cnt} reminder email(s) for week {week_str}.")
            if err_list:
                st.warning("Issues: " + "; ".join(err_list))

        for d in defaulters:
            col_a, col_b, col_c = st.columns([3, 2, 2])
            col_a.write(f"**{d['Employee']}** (`{d['Email'] or 'No Email'}`)")
            col_b.write(f"Status: `{d['Timesheet Status']}`")
            if col_c.button("Remind Now", key=f"rem_{week_str}_{d['Login ID']}", disabled=not bool(d["Email"])):
                ok, msg = send_timesheet_reminder(d["Email"], d["Employee"], week_str, company_name)
                if ok:
                    st.toast(f"Reminder emailed to {d['Employee']}")
                else:
                    st.error(f"Failed: {msg}")
def _render_period_lock_tab(sb, tenant_id: str, current_user: dict):
    st.subheader("Month-End Accounting Period Lock")
    st.caption("Locking a month prevents timesheet submissions/edits, expense entries, and backdated invoices in that period.")

    role = current_user.get("role", "")
    actor = current_user.get("login_id", "system")

    # Generate last 12 months + next 2 months options
    today = date.today()
    months = []
    y, m = today.year, today.month
    for offset in range(-12, 3):
        mm = m + offset
        yy = y + (mm - 1) // 12
        mm = ((mm - 1) % 12) + 1
        months.append(f"{yy:04d}-{mm:02d}")
    months = sorted(set(months), reverse=True)

    col1, col2 = st.columns([2, 1])
    target_month = col1.selectbox("Select Accounting Period (YYYY-MM)", months, index=2, key="lock_period_sel")
    if col2.button("Lock Accounting Period", type="primary", key="do_lock_period"):
        try:
            existing = (
                sb.table("ll_locked_periods")
                .select("lock_id")
                .eq("tenant_id", tenant_id)
                .eq("period_month", target_month)
                .execute()
            )
            payload = {
                "tenant_id": tenant_id,
                "period_month": target_month,
                "is_locked": True,
                "locked_by": actor,
                "locked_at": datetime.utcnow().isoformat(),
            }
            if existing.data:
                sb.table("ll_locked_periods").update(payload).eq("lock_id", existing.data[0]["lock_id"]).execute()
            else:
                sb.table("ll_locked_periods").insert(payload).execute()
            st.success(f"Accounting period **{target_month}** is now LOCKED.")
            st.rerun()
        except Exception as exc:
            st.error(f"Could not lock period: {exc}")

    res = (
    sb.table("ll_locked_periods")
    .select("*")
    .eq("tenant_id", tenant_id)
    .order("period_month", desc=True)
    .execute()
)
    records = res.data or []
    rec_map = {r["period_month"]: r for r in records}

    # Include any past months that are currently auto-locked by org cutoff rule
    combined_records = list(records)
    for m_str in months:
        if m_str not in rec_map:
            auto_lk, reason_lbl = is_date_in_locked_period(sb, tenant_id, f"{m_str}-01")
            if auto_lk:
                combined_records.append({
                    "period_month": m_str,
                    "is_locked": True,
                    "locked_by": f"System ({reason_lbl})",
                    "locked_at": "Auto-Cutoff",
                    "unlocked_by": None,
                    "unlock_reason": None,
                    "unlocked_at": None,
                })
    combined_records.sort(key=lambda x: x["period_month"], reverse=True)

    if not combined_records:
        st.info("No accounting periods are currently locked.")
        return

    df = pd.DataFrame(combined_records)[
        ["period_month", "is_locked", "locked_by", "locked_at", "unlocked_by", "unlock_reason", "unlocked_at"]
    ]
    st.dataframe(df, use_container_width=True, hide_index=True)

    past_months = [m_str for m_str in months if m_str < today.strftime("%Y-%m")]
    locked_only = sorted(set([r["period_month"] for r in combined_records if r.get("is_locked")] + past_months), reverse=True)

    if locked_only:
        st.markdown("#### Super Admin Audit Unlock")
        if role != "super_admin":
            st.warning("Only a **Super Admin** can unlock a closed accounting period for audit adjustments.")
        else:
            with st.form("audit_unlock_form"):
                u_month = st.selectbox("Locked Period to Reopen", locked_only)
                u_reason = st.text_input("Mandatory Audit Unlock Reason (e.g., Statutory audit adjustment #42)")
                if st.form_submit_button("Unlock Period with Audit Log"):
                    if len(u_reason.strip()) < 5:
                        st.error("Please enter a clear audit justification (minimum 5 characters).")
                    else:
                        sb.table("ll_locked_periods").upsert(
                            {
                                "tenant_id": tenant_id,
                                "period_month": u_month,
                                "is_locked": False,
                                "unlock_reason": u_reason.strip(),
                                "unlocked_by": actor,
                                "unlocked_at": datetime.utcnow().isoformat(),
                            },
                            on_conflict="tenant_id,period_month",
                        ).execute()

                        st.success(f"Period **{u_month}** unlocked and logged under `{actor}`.")
                        st.rerun()
def _render_expenses_tab(sb, tenant_id: str, current_user: dict):
    st.subheader("Project Expense Reimbursements")
    login_id = current_user.get("login_id", "")
    role = current_user.get("role", "")
    is_approver = role in ("super_admin", "admin", "pm")

    proj_res = (
        sb.table("ll_projects")
        .select("project_id, project_code, project_name, client_name, currency, status")
        .eq("tenant_id", tenant_id)
        .in_("status", ["Active", "Approved"])
        .execute()
    )
    projects = proj_res.data or []
    proj_map = {p["project_id"]: p for p in projects}

    with st.expander("Submit New Expense Claim", expanded=not is_approver):
        if not projects:
            st.info("No active projects available to charge expenses against.")
        else:
            with st.form("submit_expense_form", clear_on_submit=True):
                p_opts = {f"{p['project_code']} — {p['project_name']} ({p['client_name']})": p["project_id"] for p in projects}
                sel_p_label = st.selectbox("Project", list(p_opts.keys()))
                c1, c2, c3 = st.columns(3)
                exp_date = c1.date_input("Expense Date", value=date.today())
                cat = c2.selectbox("Category", ["Travel", "Lodging", "Meals", "Software/Cloud", "Client Entertainment", "Other"])
                curr = c3.selectbox("Currency", ["INR", "USD", "EUR", "GBP", "AED"])
                c4, c5 = st.columns([2, 1])
                amt = c4.number_input("Amount", min_value=1.0, step=100.0, format="%.2f")
                billable = c5.checkbox("Billable to Client (Pass-Through)", value=True)
                desc = st.text_input("Business Purpose / Merchant Details")
                receipt = st.file_uploader("Upload Receipt (PDF/JPG/PNG)", type=["pdf", "png", "jpg", "jpeg"])

                if st.form_submit_button("Submit Expense Claim", type="primary"):
                    locked, p_m = is_date_in_locked_period(sb, tenant_id, exp_date)
                    if locked:
                        st.error(f"Cannot submit expense for locked accounting period **{p_m}**.")
                    elif not desc.strip():
                        st.error("Please provide a brief description of the expense.")
                    else:
                        receipt_path = None
                        if receipt is not None:
                            safe_name = f"{tenant_id}/expenses/{login_id}_{int(datetime.utcnow().timestamp())}_{receipt.name}"
                            sb.storage.from_("contracts").upload(safe_name, receipt.getvalue(), {"content-type": receipt.type})
                            receipt_path = safe_name
                        sb.table("ll_expenses").insert(
                            {
                                "tenant_id": tenant_id,
                                "project_id": p_opts[sel_p_label],
                                "employee_login_id": login_id,
                                "expense_date": exp_date.isoformat(),
                                "category": cat,
                                "description": desc.strip(),
                                "currency": curr,
                                "amount": float(amt),
                                "is_billable": billable,
                                "receipt_file_path": receipt_path,
                                "status": "Submitted",
                            }
                        ).execute()
                        st.success("Expense claim submitted for approval.")
                        st.rerun()

    q = sb.table("ll_expenses").select("*").eq("tenant_id", tenant_id).order("expense_date", desc=True)
    if not is_approver:
        q = q.eq("employee_login_id", login_id)
    expenses = q.execute().data or []

    if not expenses:
        st.info("No expense claims recorded yet.")
        return

    rows = []
    for e in expenses:
        p = proj_map.get(e["project_id"], {})
        rows.append(
            {
                "ID": e["expense_id"],
                "Date": e["expense_date"],
                "Employee": e["employee_login_id"],
                "Project": p.get("project_code", str(e["project_id"])),
                "Category": e["category"],
                "Description": e["description"],
                "Amount": f"{e['currency']} {float(e['amount']):,.2f}",
                "Billable": "Yes" if e["is_billable"] else "No",
                "Status": e["status"],
                "Invoice ID": e.get("invoice_id") or "—",
            }
        )
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    if is_approver:
        pending = [e for e in expenses if e["status"] == "Submitted"]
        if pending:
            st.markdown("#### Expense Approval Queue")
            for e in pending:
                p = proj_map.get(e["project_id"], {})
                with st.container(border=True):
                    st.write(
                        f"**#{e['expense_id']}** | `{e['employee_login_id']}` | **{p.get('project_code', '')}** | "
                        f"{e['expense_date']} | **{e['currency']} {float(e['amount']):,.2f}** "
                        f"({'Billable' if e['is_billable'] else 'Internal'}) — _{e['description']}_"
                    )
                    if e.get("receipt_file_path"):
                        signed = sb.storage.from_("contracts").create_signed_url(e["receipt_file_path"], 3600)
                        url = signed.get("signedURL") if isinstance(signed, dict) else None
                        if url:
                            st.markdown(f"[View Uploaded Receipt]({url})")
                    c_rem, c_app, c_rej = st.columns([3, 1, 1])
                    rem = c_rem.text_input("Remarks", key=f"exp_rem_{e['expense_id']}", label_visibility="collapsed", placeholder="Optional remarks")
                    if c_app.button("Approve", key=f"exp_app_{e['expense_id']}", type="primary"):
                        sb.table("ll_expenses").update(
                            {"status": "Approved", "admin_remarks": rem, "reviewed_by": login_id, "reviewed_at": datetime.utcnow().isoformat()}
                        ).eq("expense_id", e["expense_id"]).execute()
                        st.rerun()
                    if c_rej.button("Reject", key=f"exp_rej_{e['expense_id']}"):
                        sb.table("ll_expenses").update(
                            {"status": "Rejected", "admin_remarks": rem, "reviewed_by": login_id, "reviewed_at": datetime.utcnow().isoformat()}
                        ).eq("expense_id", e["expense_id"]).execute()
                        st.rerun()


def _render_org_settings_tab(sb, tenant_id: str, current_user: dict):
    st.subheader("Organization Policy & Governance Settings")
    role = current_user.get("role", "")
    actor = current_user.get("login_id", "system")
    cfg = get_org_settings(sb, tenant_id)

    with st.form("org_settings_form"):
        st.markdown("#### 1. Accounting Period Auto-Lock Rule")
        c1, c2 = st.columns(2)
        cutoff = c1.number_input(
            "Auto-Lock Prior Month After Calendar Day (0 = Manual Lock Only)",
            min_value=0,
            max_value=28,
            value=int(cfg["auto_lock_cutoff_day"]),
            help="Example: Set to 5 to automatically lock November on December 6th. Set to 7 for 7th calendar day.",
        )
        pay_terms = c2.number_input(
            "Default Invoice Payment Terms (Days)",
            min_value=0,
            max_value=180,
            value=int(cfg["default_payment_terms_days"]),
        )

        st.markdown("#### 2. Expense, Timesheet & SOW Thresholds")
        c3, c4, c5 = st.columns(3)
        rec_thresh = c3.number_input(
            "Receipt Mandatory Above Amount (0 = Always Required)",
            min_value=0.0,
            step=100.0,
            value=float(cfg["expense_receipt_threshold"]),
        )
        po_pct = c4.number_input(
            "PO Burn Alert Threshold (%)",
            min_value=50,
            max_value=100,
            value=int(cfg["po_burn_alert_pct"]),
        )
        wk_hrs = c5.number_input(
            "Standard Weekly Capacity Hours",
            min_value=10.0,
            max_value=80.0,
            step=1.0,
            value=float(cfg["standard_weekly_hours"]),
        )
        req_ack = st.checkbox(
            "Require Client Portal Timesheet Sign-Off Before Billing T&M Hours",
            value=bool(cfg["require_client_ts_ack"]),
        )

        st.markdown("#### 3. Revenue Forecast Controls (Billing & Pipeline)")
        f1, f2, f3 = st.columns(3)
        f_cutoff = f1.number_input(
            "Pipeline Inclusion Cutoff (%)",
            min_value=0, max_value=100, step=5,
            value=int(cfg.get("forecast_min_probability", 75)),
            help="Only open pipeline deals with Win Probability >= this % enter the Revenue Forecast.",
        )
        f_run_real = f2.number_input(
            "Running Projects Realization (%)",
            min_value=10, max_value=100, step=5,
            value=int(cfg.get("running_realization_pct", 95)),
            help="Accounts for leaves/holidays on active billable project allocations.",
        )
        f_pipe_real = f3.number_input(
            "Pipeline Projects Realization (%)",
            min_value=10, max_value=100, step=5,
            value=int(cfg.get("pipeline_realization_pct", 80)),
            help="Accounts for ramp-up, leaves & holidays on included pipeline deals.",
        )
        chk_k1, chk_k2 = st.columns(2)
        en_kanban = chk_k1.checkbox("Enable Visual Kanban Board in Pipeline CRM", value=bool(cfg.get("enable_pipeline_kanban", True)))
        en_bulk_roles = chk_k2.checkbox("Enable Bulk Multi-Role Grid in Pipeline Deals", value=bool(cfg.get("enable_bulk_role_grid", True)))

        st.markdown("#### 4. Resource Allocation Controls")
        ra1, ra2, ra3 = st.columns(3)
        en_bulk_alloc = ra1.checkbox("Enable Excel/CSV Bulk Allocation Upload", value=bool(cfg.get("enable_bulk_alloc_upload", True)))
        en_alloc_cap = ra2.checkbox("Enforce 100% Allocation Cap per Employee", value=bool(cfg.get("enforce_100pct_alloc_cap", True)))
        en_vis_sched = ra3.checkbox("Enable Visual 8-Week Resource Scheduler", value=bool(cfg.get("enable_visual_scheduler", True)))

        allow_org_unlock = bool(cfg["allow_org_admin_audit_unlock"])
        if role == "super_admin":
            st.markdown("#### 5. Super Admin Platform Controls")
            allow_org_unlock = st.checkbox(
                "Allow Tenant Org Admin to Perform Audit Unlocks on Locked Periods",
                value=allow_org_unlock,
            )

        if st.form_submit_button("Save Organization Settings", type="primary"):
            payload = {
                "tenant_id": tenant_id,
                "auto_lock_cutoff_day": int(cutoff),
                "allow_org_admin_audit_unlock": allow_org_unlock,
                "expense_receipt_threshold": float(rec_thresh),
                "default_payment_terms_days": int(pay_terms),
                "po_burn_alert_pct": int(po_pct),
                "standard_weekly_hours": float(wk_hrs),
                "require_client_ts_ack": req_ack,
                "forecast_min_probability": int(f_cutoff),
                "running_realization_pct": int(f_run_real),
                "pipeline_realization_pct": int(f_pipe_real),
                "enable_pipeline_kanban": en_kanban,
                "enable_bulk_role_grid": en_bulk_roles,
                "enable_bulk_alloc_upload": en_bulk_alloc,
                "enforce_100pct_alloc_cap": en_alloc_cap,
                "enable_visual_scheduler": en_vis_sched,
                "updated_by": actor,
                "updated_at": datetime.utcnow().isoformat(),
            }
            try:
                sb.table("ll_org_settings").upsert(payload).execute()
            except Exception:
                for k in ("enable_bulk_alloc_upload", "enforce_100pct_alloc_cap", "enable_visual_scheduler"):
                    payload.pop(k, None)
                sb.table("ll_org_settings").upsert(payload).execute()
                st.warning("Saved, but Resource Allocation toggles need new boolean columns on ll_org_settings "
                           "(enable_bulk_alloc_upload, enforce_100pct_alloc_cap, enable_visual_scheduler). Defaults (ON) apply until added.")
            st.success("Organization settings updated.")
            st.rerun()

    if str(current_user.get("role", "")).lower().replace(" ", "_") == "super_admin":
        st.divider()
        st.markdown("#### 🧪 Enterprise UAT Data Generator (Super Admin Only)")
        st.caption(f"Target Org ID: `{tenant_id}` — Seeds 25 staff, 6 projects, 50 allocations, 8 weeks of timesheets, invoices, leaves & 6 pipeline deals.")
        if st.button("🚀 Seed Full UAT Dataset Now", key="btn_run_uat_seed", type="primary"):
            try:
                from shared.uat_seeder import run_enterprise_uat_seed
                stats = run_enterprise_uat_seed(tenant_id, actor)
                st.cache_data.clear()
                st.session_state["uat_seed_banner"] = (
                    "success",
                    f"Seeded {stats['employees']} staff, {stats['projects']} projects, "
                    f"{stats['allocations']} allocations, {stats['timesheet_weeks']} timesheet weeks, "
                    f"and {stats['pipeline_deals']} pipeline deals into {tenant_id}!"
                )
            except Exception as e:
                st.session_state["uat_seed_banner"] = ("error", f"UAT Seeder failed: {getattr(e, 'message', str(e))}")
            st.rerun()







def render_governance_ops(current_user: dict, tenant_id: str, company_name: str = "LogicLedger Systems", view: str = "all"):
    """Main entry point for Phase 3 Governance & Ops module.

    view="timesheets": Timesheet Compliance + Project Expenses (Timesheets -> Compliance & Expenses).
    view="admin": Period Lock & Audit + Organization Settings (Admin -> Period Lock & Settings).
    view="all": every tab (legacy callers).
    """
    sb = get_supabase_client()
    role = current_user.get("role", "")
    is_org_admin = role in ("super_admin", "admin")
    if "uat_seed_banner" in st.session_state:
        kind, msg = st.session_state.pop("uat_seed_banner")
        if kind == "success":
            st.success(msg)
        else:
            st.error(msg)

    if view == "admin":
        if not is_org_admin:
            st.info("Period Lock & Organization Settings are restricted to Organization Admins and Super Admins.")
            return
        t_lock, t_org = st.tabs(["Period Lock & Audit", "Organization Settings"])
        with t_lock:
            _render_period_lock_tab(sb, tenant_id, current_user)
        with t_org:
            _render_org_settings_tab(sb, tenant_id, current_user)
        return

    if role not in ("super_admin", "admin", "pm"):
        _render_expenses_tab(sb, tenant_id, current_user)
        return

    if view == "timesheets":
        t_comp, t_exp = st.tabs(["Timesheet Compliance", "Project Expenses"])
        with t_comp:
            _render_compliance_tab(sb, tenant_id, company_name)
        with t_exp:
            _render_expenses_tab(sb, tenant_id, current_user)
        return

    t1, t2, t3, t4 = st.tabs(
        ["Timesheet Compliance", "Period Lock & Audit", "Project Expenses", "Organization Settings"]
    )
    with t1:
        _render_compliance_tab(sb, tenant_id, company_name)
    with t2:
        if is_org_admin:
            _render_period_lock_tab(sb, tenant_id, current_user)
        else:
            st.info("Period Lock controls are restricted to Organization Admins and Super Admins.")
    with t3:
        _render_expenses_tab(sb, tenant_id, current_user)
    with t4:
        if is_org_admin:
            _render_org_settings_tab(sb, tenant_id, current_user)
        else:
            st.info("Organization Settings are restricted to Admins.")
