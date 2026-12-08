from datetime import date, timedelta
from shared.db import get_supabase

DEMO_TENANT_ID = "TENANT-DEMO"


def ensure_demo_sandbox_seeded(force_reset: bool = False):
    """Seeds an isolated TENANT-DEMO organization with rich end-to-end sample data."""
    sb = get_supabase()

    # 1. Ensure Demo Tenant exists
    sb.table("ll_tenants").upsert({
        "tenant_id": DEMO_TENANT_ID,
        "company_name": "ApexCloud Consulting (Live Demo)",
        "plan_tier": "Enterprise",
        "subscribed_modules": ["home", "projects", "resources", "timesheets", "billing", "hr", "reports", "admin"],
        "is_active": True,
    }, on_conflict="tenant_id").execute()

    existing = sb.table("ll_projects").select("project_id").eq("tenant_id", DEMO_TENANT_ID).eq("is_global", False).execute().data or []
    if existing and not force_reset:
        return

    if force_reset:
        for tbl in ["ll_appreciations", "ll_shift_roster", "ll_attendance", "ll_leave_requests", "ll_expenses", "ll_invoices", "ll_allocations", "ll_projects"]:
            try:
                sb.table(tbl).delete().eq("tenant_id", DEMO_TENANT_ID).execute()
            except Exception:
                pass

    today = date.today()
    mon_this_wk = today - timedelta(days=today.weekday())

    # 2. Seed Demo Consultants & HR Profiles
    demo_staff = [
        ("demo.lead@logicledgersystems.com", "Ananya Sharma", "admin", "EMP-D01", "Principal Cloud Architect", "Cloud Practice", 2800000.0, 1822.92),
        ("demo.dev@logicledgersystems.com", "Rohan Verma", "employee", "EMP-D02", "Senior Data Engineer", "Data & AI", 1800000.0, 1171.88),
        ("demo.qa@logicledgersystems.com", "Meera Nair", "employee", "EMP-D03", "Lead FinOps Analyst", "Enterprise ERP", 1500000.0, 976.56),
    ]
    for lid, fname, role, ecode, desig, dept, ctc, lhr in demo_staff:
        sb.table("ll_users").upsert({
            "login_id": lid, "full_name": fname, "email": lid, "role": role,
            "tenant_id": DEMO_TENANT_ID, "is_active": True, "timesheet_enabled": True, "must_reset": False,
        }, on_conflict="login_id").execute()
        sb.table("ll_employee_profiles").upsert({
            "login_id": lid, "tenant_id": DEMO_TENANT_ID, "emp_code": ecode,
            "designation": desig, "department": dept, "employment_type": "Full-Time FTE",
            "work_location": "Hyderabad - India", "date_of_joining": str(today - timedelta(days=420)),
            "probation_status": "Confirmed", "cost_currency": "INR",
            "annual_ctc": ctc, "overhead_multiplier": 1.25, "standard_annual_hrs": 1920.0, "loaded_hourly_cost": lhr,
        }, on_conflict="login_id").execute()

    # 3. Seed 3 Client SOW Projects
    p_specs = [
        ("DEMO-SOW-01", "ICICI Bank Ltd.", "Core Banking Cloud Migration", "T&M", "INR", 2400000.0, 600.0, "18% GST", "PO-ICICI-2026-88", 3500.0, 1822.92, "demo.lead@logicledgersystems.com"),
        ("DEMO-SOW-02", "GlobalRetail Corp", "SAP S/4HANA Managed Retainer", "Monthly Retainer", "USD", 45000.0, 160.0, "0% Export (LUT)", "PO-GRC-9912", 140.0, 42.0, "demo.dev@logicledgersystems.com"),
        ("DEMO-SOW-03", "FinServe India", "AI Fraud Analytics Portal", "Fixed Milestone", "INR", 1250000.0, 320.0, "18% GST", "PO-FSI-401", 3200.0, 976.56, "demo.qa@logicledgersystems.com"),
    ]
    for code, cname, pname, bmod, curr, val, cap, tax, po, brate, crate, owner in p_specs:
        p_rec = sb.table("ll_projects").upsert({
            "tenant_id": DEMO_TENANT_ID, "project_code": code, "client_name": cname,
            "project_name": pname, "is_global": False, "pm_login_id": "demo.admin@logicledgersystems.com",
            "billing_model": bmod, "start_date": str(today - timedelta(days=45)),
            "end_date": str(today + timedelta(days=120)), "contract_value": val,
            "currency": curr, "cap_hours": cap, "overage_rate": round(brate * 1.15, 2),
            "tax_type": tax, "client_po_number": po, "status": "Active",
        }, on_conflict="project_code").execute().data[0]
        pid = p_rec["project_id"]

        # Task & Allocation
        t_rec = sb.table("ll_tasks").insert({
            "project_id": pid, "task_name": "Architecture, Build & Delivery", "is_billable": True
        }).execute().data[0]
        sb.table("ll_allocations").insert({
            "tenant_id": DEMO_TENANT_ID, "project_id": pid, "employee_login_id": owner,
            "project_role": "Lead Consultant", "allocation_pct": 80.0, "is_billable_resource": True,
            "booking_status": "Confirmed (Billable)", "bill_rate": brate, "cost_rate": crate,
            "start_date": str(today - timedelta(days=45)), "end_date": str(today + timedelta(days=120)),
        }).execute()

        # Approved Timesheet Entry (Last Week)
        wk_rec = sb.table("ll_timesheets").insert({
            "tenant_id": DEMO_TENANT_ID, "employee_login_id": owner,
            "week_start_date": str(mon_this_wk - timedelta(days=7)), "status": "Approved",
        }).execute().data[0]
        sb.table("ll_timesheet_entries").insert({
            "week_id": wk_rec["week_id"], "project_id": pid, "task_id": t_rec["task_id"],
            "mon_hrs": 8.0, "tue_hrs": 8.0, "wed_hrs": 8.0, "thu_hrs": 8.0, "fri_hrs": 8.0,
            "line_status": "Approved", "notes": "Sprint delivery & UAT sign-off",
        }).execute()

        # Sample Invoice (1 Paid, 1 Overdue for AR Aging)
        is_overdue = (code == "DEMO-SOW-01")
        inv_dt = today - timedelta(days=45 if is_overdue else 10)
        due_dt = today - timedelta(days=15) if is_overdue else today + timedelta(days=20)
        sub_amt = round(brate * 40.0, 2)
        cgst = round(sub_amt * 0.09, 2) if "18% GST" in tax else 0.0
        tot_amt = round(sub_amt + cgst * 2, 2)
        sb.table("ll_invoices").upsert({
            "tenant_id": DEMO_TENANT_ID, "invoice_number": f"DEMO-INV-{pid}",
            "doc_type": "Invoice", "project_id": pid, "client_name": cname,
            "client_state": "Telangana", "billing_period_start": str(inv_dt - timedelta(days=15)),
            "billing_period_end": str(inv_dt), "invoice_date": str(inv_dt), "due_date": str(due_dt),
            "currency": curr, "fx_rate_to_inr": 84.5 if curr == "USD" else 1.0,
            "subtotal_amount": sub_amt, "tax_rule": tax, "cgst_amount": cgst, "sgst_amount": cgst,
            "total_amount": tot_amt, "amount_paid": 0.0 if is_overdue else tot_amt,
            "status": "Issued" if is_overdue else "Paid",
        }, on_conflict="invoice_number").execute()

    # 4. Seed Sample Appreciation Kudos
    sb.table("ll_appreciations").insert({
        "tenant_id": DEMO_TENANT_ID, "recipient_login_id": "demo.lead@logicledgersystems.com",
        "given_by_login_id": "demo.admin@logicledgersystems.com", "badge_title": "🚀 Client Go-Live Hero",
        "award_date": str(today), "message": "Led zero-downtime cloud migration cutover for ICICI Bank ahead of schedule!",
    }).execute()
