import hashlib
import random
from datetime import date, datetime, timedelta
from shared.db import get_supabase

FIRST_NAMES = [
    "Aarav", "Ananya", "Vikram", "Priya", "Rohan", "Neha", "Karthik", "Divya",
    "Siddharth", "Meera", "Arjun", "Kavya", "Aditya", "Sneha", "Rahul", "Pooja",
    "Nikhil", "Shruti", "Varun", "Swathi", "Manish", "Deepika", "Suresh", "Harini", "Pranav"
]
LAST_NAMES = [
    "Sharma", "Reddy", "Nair", "Patel", "Kulkarni", "Iyer", "Verma", "Rao",
    "Menon", "Gupta", "Joshi", "Pillai", "Desai", "Bhat", "Choudhury", "Murthy",
    "Agarwal", "Krishnan", "Shetty", "Malhotra", "Sinha", "Das", "Tiwari", "Prasad", "Banerjee"
]
ROLES_SPEC = [
    ("Principal Architect", "Cloud & Architecture", 3200000, 4200, 1850),
    ("Lead Data Engineer", "Data & AI", 2400000, 3400, 1400),
    ("Senior Java Developer", "Enterprise Apps", 1900000, 2800, 1100),
    ("SAP S/4HANA Consultant", "ERP Practice", 2600000, 3800, 1550),
    ("Full Stack React/Node Dev", "Digital Engineering", 1650000, 2500, 950),
    ("DevOps & SRE Specialist", "Cloud & Architecture", 2100000, 3100, 1250),
    ("QA Automation Lead", "Quality Engineering", 1500000, 2200, 880),
    ("Business Analyst", "Advisory & PMO", 1750000, 2600, 1020),
]

def run_enterprise_uat_seed(tenant_id: str = "TENANT-DEMO", actor_id: str = "admin") -> dict:
    """Seeds realistic 2-month enterprise UAT dataset across all LogicLedger modules."""
    sb = get_supabase()
    rng = random.Random(20261209)
    today = date.today()
    cur_monday = today - timedelta(days=today.weekday())

    sample_rows = sb.table("ll_users").select("*").limit(1).execute().data or []
    sample_cols = set(sample_rows[0].keys()) if sample_rows else set()
    pwd_col = next((c for c in sample_cols if "pass" in c or "pwd" in c), None)
    pwd_val = sample_rows[0][pwd_col] if (sample_rows and pwd_col) else hashlib.sha256("Demo@1234".encode()).hexdigest()

    emp_ids = []
    for idx in range(25):
        fn, ln = FIRST_NAMES[idx], LAST_NAMES[idx]
        lid = f"uat_{fn.lower()}_{idx+1:02d}"
        emp_ids.append(lid)
        role_code = "pm" if idx < 3 else ("hr_manager" if idx == 3 else "employee")
        spec = ROLES_SPEC[idx % len(ROLES_SPEC)]

        user_payload = {
            "login_id": lid,
            "tenant_id": tenant_id,
            "full_name": f"{fn} {ln}",
            "display_name": f"{fn} {ln}",
            "email": f"{lid}@logicledgersystems.com",
            "role": role_code,
            "is_active": True,
            "timesheet_enabled": True,
            "must_change_password": False,
        }
        if pwd_col:
            user_payload[pwd_col] = pwd_val
        if sample_cols:
            user_payload = {k: v for k, v in user_payload.items() if k in sample_cols}

        sb.table("ll_users").upsert(user_payload, on_conflict="login_id").execute()
        
        loaded_hr = round((spec[2] * 1.25) / 1920.0, 2)
        sb.table("ll_employee_profiles").upsert({
            "login_id": lid,
            "tenant_id": tenant_id,
            "emp_code": f"EMP-{1001 + idx}",
            "designation": spec[0],
            "department": spec[1],
            "employment_type": "Full-Time",
            "work_location": "Hyderabad" if idx % 2 == 0 else "Bengaluru",
            "manager_login_id": emp_ids[idx % 3] if idx >= 3 else actor_id,
            "date_of_joining": str(today - timedelta(days=180 + idx * 15)),
            "probation_status": "Confirmed",
            "cost_currency": "INR",
            "annual_ctc": spec[2],
            "overhead_multiplier": 1.25,
            "standard_annual_hrs": 1920,
            "loaded_hourly_cost": loaded_hr,
        }, on_conflict="login_id").execute()

    # 2. Seed 6 Enterprise Projects / SOWs
    projects_spec = [
        ("UAT-PRJ-01", "FinEdge Global Bank", "Core Banking Cloud Migration", False, emp_ids[0], "T&M", 9500000, 3200, 3400, "18% GST", 38.0, "PO-FE-901", 9500000),
        ("UAT-PRJ-02", "MediCare Health Systems", "Patient Portal & FHIR API", False, emp_ids[1], "T&M", 6800000, 2400, 3000, "18% GST", 35.0, "PO-MC-442", 6800000),
        ("UAT-PRJ-03", "Veloce Retail Corp", "SAP S/4HANA Managed Support", False, emp_ids[2], "Monthly Retainer", 1450000, 650, 3600, "18% GST", 42.0, "PO-VR-778", 8700000),
        ("UAT-PRJ-04", "Aether Aerospace Ltd", "Predictive Maintenance Data Lake", False, emp_ids[0], "Fixed Milestone", 7200000, 2200, 3500, "Export LUT (0%)", 40.0, "PO-AA-310", 7200000),
        ("UAT-PRJ-05", "Nexus Logistics India", "Fleet Telematics & Route AI", False, emp_ids[1], "T&M", 5400000, 1800, 2900, "18% GST", 34.0, "PO-NL-519", 5400000),
        ("UAT-PRJ-06", "Internal Operations", "Bench, Pre-Sales & L&D", True, emp_ids[2], "Non-Billable", 0, 0, 0, "Exempt", 0.0, "INT-001", 0),
    ]
    created_projects = []
    for pcode, client, pname, is_glob, pm_id, bmod, cval, cap_h, ovg, tax_t, margin, po_no, po_val in projects_spec:
        ex = sb.table("ll_projects").select("project_id").eq("tenant_id", tenant_id).eq("project_code", pcode).execute().data
        payload = {
            "tenant_id": tenant_id, "project_code": pcode, "client_name": client,
            "project_name": pname, "is_global": is_glob, "pm_login_id": pm_id,
            "billing_model": bmod, "start_date": str(cur_monday - timedelta(days=75)),
            "end_date": str(cur_monday + timedelta(days=150)), "contract_value": cval,
            "currency": "INR", "cap_hours": cap_h, "overage_rate": ovg,
            "tax_type": tax_t, "target_margin_pct": margin, "status": "Active",
            "approved_by": actor_id, "approved_at": datetime.utcnow().isoformat(),
            "client_po_number": po_no, "po_expiry_date": str(cur_monday + timedelta(days=165)),
            "client_po_value": po_val,
        }
        if ex:
            pid = ex[0]["project_id"]
            sb.table("ll_projects").update(payload).eq("project_id", pid).execute()
        else:
            pid = sb.table("ll_projects").insert(payload).execute().data[0]["project_id"]
        created_projects.append((pid, pcode, client, pname, is_glob, bmod, cval))
    # 3. Seed Tasks & ~10 Resource Allocations per Billable Project (50 Allocations Total)
    proj_tasks = {}
    alloc_pairs = []  # (pid, emp_id, bill_rate, is_billable_proj)
    for p_idx, (pid, pcode, client, pname, is_glob, bmod, cval) in enumerate(created_projects):
        t_names = ["Internal Training & Bench", "Pre-Sales & Proposals"] if is_glob else [
            "Architecture & Design", "Core Development & APIs", "QA, UAT & Deployment"
        ]
        t_ids = []
        for tn in t_names:
            tex = sb.table("ll_tasks").select("task_id").eq("project_id", pid).eq("task_name", tn).execute().data
            if tex:
                t_ids.append(tex[0]["task_id"])
            else:
                tid = sb.table("ll_tasks").insert({
                    "tenant_id": tenant_id, "project_id": pid, "task_name": tn,
                    "is_billable": not is_glob, "is_active": True,
                }).execute().data[0]["task_id"]
                t_ids.append(tid)
        proj_tasks[pid] = t_ids

        # Assign 10 resources per billable project (overlapping slices across the 25 staff)
        if not is_glob:
            staff_slice = [emp_ids[(p_idx * 4 + j) % 25] for j in range(10)]
            for s_i, eid in enumerate(staff_slice):
                spec = ROLES_SPEC[(p_idx + s_i) % len(ROLES_SPEC)]
                wk_cap = 40.0 if s_i < 7 else (45.0 if s_i == 7 else 20.0)
                aex = sb.table("ll_allocations").select("alloc_id").eq("project_id", pid).eq("employee_login_id", eid).execute().data
                apay = {
                    "tenant_id": tenant_id, "project_id": pid, "employee_login_id": eid,
                    "bill_rate": spec[3], "cost_rate": spec[4], "weekly_cap_hrs": wk_cap,
                    "start_date": str(cur_monday - timedelta(days=75)),
                    "end_date": str(cur_monday + timedelta(days=150)),
                }
                if aex:
                    sb.table("ll_allocations").update(apay).eq("alloc_id", aex[0]["alloc_id"]).execute()
                else:
                    sb.table("ll_allocations").insert(apay).execute()
                alloc_pairs.append((pid, eid, spec[3], True))

    # 4. Seed 3 C2C Subcontractors
    for s_idx in range(3):
        pid = created_projects[s_idx][0]
        eid = emp_ids[22 + s_idx]
        sex = sb.table("ll_subcontractors").select("sub_id").eq("tenant_id", tenant_id).eq("employee_login_id", eid).execute().data
        if not sex:
            sb.table("ll_subcontractors").insert({
                "tenant_id": tenant_id, "project_id": pid,
                "vendor_name": f"Apex Tech Staffing Pvt Ltd #{s_idx+1}",
                "contractor_name": f"{FIRST_NAMES[22+s_idx]} {LAST_NAMES[22+s_idx]}",
                "employee_login_id": eid, "role_title": "C2C Specialist Consultant",
                "currency": "INR", "vendor_cost_rate": 1600, "client_bill_rate": 2900,
                "contract_start": str(cur_monday - timedelta(days=60)),
                "contract_end": str(cur_monday + timedelta(days=120)),
                "po_reference": f"C2C-PO-2026-{s_idx+1}", "status": "Active", "created_by": actor_id,
            }).execute()

    # 5. Seed 8 Weeks (2 Months) of Timesheets (6 Approved, 1 Submitted, 1 Draft)
    emp_to_projs = {}
    for pid, eid, br, is_b in alloc_pairs:
        emp_to_projs.setdefault(eid, []).append(pid)

    ts_weeks_created = 0
    for w_off in range(-7, 1):
        wk_start = cur_monday + timedelta(days=w_off * 7)
        wk_str = str(wk_start)
        wk_status = "Approved" if w_off <= -2 else ("Submitted" if w_off == -1 else "Draft")

        for eid in emp_ids:
            assigned = emp_to_projs.get(eid) or [created_projects[-1][0]]
            wex = sb.table("ll_timesheets").select("week_id").eq("employee_login_id", eid).eq("week_start_date", wk_str).execute().data
            if wex:
                continue
            ts_ins = sb.table("ll_timesheets").insert({
                "employee_login_id": eid, "week_start_date": wk_str, "status": wk_status,
                "submitted_at": datetime.utcnow().isoformat() if wk_status != "Draft" else None,
                "reviewed_by": actor_id if wk_status == "Approved" else None,
                "reviewed_at": datetime.utcnow().isoformat() if wk_status == "Approved" else None,
            }).execute().data[0]
            wid = ts_ins["week_id"]
            ts_weeks_created += 1

            # Split 40-44 hrs across assigned projects (first 6 weeks leave w_off in (-3, -2) unbilled for WIP testing!)
            hrs_per_proj = round(40.0 / len(assigned), 1)
            daily = round(hrs_per_proj / 5.0, 1)
            for pid in assigned:
                tid = rng.choice(proj_tasks[pid])
                sb.table("ll_timesheet_entries").insert({
                    "week_id": wid, "project_id": pid, "task_id": tid,
                    "mon_hrs": daily, "tue_hrs": daily, "wed_hrs": daily,
                    "thu_hrs": daily, "fri_hrs": daily,
                    "sat_hrs": 2.0 if (w_off == -2 and pid == assigned[0]) else 0.0,
                    "sun_hrs": 0.0,
                    "work_notes": f"Sprint deliverables & client milestones ({wk_str})",
                    "line_status": wk_status,
                }).execute()
    # 6. Seed Historical & Overdue Invoices (AR Aging) + Expenses + Change Request
    inv_specs = [
        ("INV-UAT-1001", created_projects[0][0], "FinEdge Global Bank", -45, -15, 1850000, 1850000, "Paid"),
        ("INV-UAT-1002", created_projects[1][0], "MediCare Health Systems", -40, -10, 1240000, 0, "Issued"),
        ("INV-UAT-1003", created_projects[2][0], "Veloce Retail Corp", -65, -35, 1450000, 0, "Issued"),
        ("INV-UAT-1004", created_projects[3][0], "Aether Aerospace Ltd", -10, 20, 2400000, 0, "Sent"),
    ]
    for inum, pid, cname, inv_off, due_off, sub_amt, paid_amt, st_val in inv_specs:
        iex = sb.table("ll_invoices").select("invoice_id").eq("tenant_id", tenant_id).eq("invoice_number", inum).execute().data
        if not iex:
            cgst = round(sub_amt * 0.09, 2) if "Aether" not in cname else 0.0
            sgst = cgst
            tot = round(sub_amt + cgst + sgst, 2)
            inv_id = sb.table("ll_invoices").insert({
                "tenant_id": tenant_id, "invoice_number": inum, "doc_type": "Invoice",
                "project_id": pid, "client_name": cname, "client_state": "Telangana",
                "billing_period_start": str(cur_monday + timedelta(days=inv_off - 30)),
                "billing_period_end": str(cur_monday + timedelta(days=inv_off)),
                "invoice_date": str(today + timedelta(days=inv_off)),
                "due_date": str(today + timedelta(days=due_off)),
                "currency": "INR", "fx_rate_to_inr": 1.0,
                "subtotal_amount": sub_amt, "overage_amount": 0,
                "tax_rule": "Export LUT (0%)" if "Aether" in cname else "18% GST",
                "cgst_amount": cgst, "sgst_amount": sgst, "igst_amount": 0,
                "total_amount": tot, "inr_equivalent_total": tot,
                "status": st_val, "amount_paid": paid_amt, "created_by": actor_id,
            }).execute().data[0]["invoice_id"]
            sb.table("ll_invoice_lines").insert({
                "invoice_id": inv_id, "description": f"Consulting Services — {cname}",
                "hsn_sac": "998314", "quantity_hrs": 500, "unit_rate": round(sub_amt / 500, 2),
                "line_amount": sub_amt, "line_type": "Billable Hours",
            }).execute()

    # Seed 4 Project Expenses (2 Approved unbilled, 2 Submitted awaiting approval)
    for e_i in range(4):
        sb.table("ll_expenses").insert({
            "tenant_id": tenant_id, "project_id": created_projects[e_i % 4][0],
            "employee_login_id": emp_ids[e_i + 4], "expense_date": str(today - timedelta(days=5 + e_i)),
            "category": ["Travel", "Software/Cloud", "Lodging", "Client Entertainment"][e_i],
            "description": f"Client site workshop & cloud sandbox #{e_i+1}",
            "currency": "INR", "amount": 12500.0 + e_i * 3500.0,
            "is_billable": True, "status": "Approved" if e_i < 2 else "Submitted",
        }).execute()

    # 7. Seed HR Leaves & Appreciations
    for l_i in range(4):
        sb.table("ll_leave_requests").insert({
            "tenant_id": tenant_id, "employee_login_id": emp_ids[l_i + 5],
            "leave_type": "Earned Leave" if l_i % 2 == 0 else "Sick Leave",
            "start_date": str(cur_monday + timedelta(days=7 + l_i * 2)),
            "end_date": str(cur_monday + timedelta(days=8 + l_i * 2)),
            "day_portion": "Full Day", "total_days": 2.0,
            "reason": "Personal / family travel",
            "status": "Approved" if l_i < 2 else "Pending",
        }).execute()

    # 8. Seed 8 Sales Pipeline Deals + Proposed Resource Breakups (for Revenue Forecast)
    opp_specs = [
        ("OPP-UAT-01", "Zenith FinTech", "AI Fraud Detection Engine", "Negotiation", 90, 4800000, "T&M", [
            ("Principal AI Architect", 1.0, 40.0, 4200), ("Senior Data Engineer", 2.0, 40.0, 3400)
        ]),
        ("OPP-UAT-02", "Kaveri Life Insurance", "Policy Core Modernization", "Negotiation", 90, 6200000, "T&M", [
            ("Lead Java Architect", 1.0, 40.0, 3800), ("Senior Java Developer", 3.0, 45.0, 2800)
        ]),
        ("OPP-UAT-03", "Indus Telecom", "5G Billing Analytics Rollout", "Proposal Sent", 75, 3900000, "T&M", [
            ("Data Platform Lead", 1.0, 40.0, 3500), ("DevOps Engineer", 1.0, 40.0, 3000)
        ]),
        ("OPP-UAT-04", "Stratos Pharma", "SAP GxP Validation Suite", "Proposal Sent", 50, 3100000, "Fixed Milestone", [
            ("SAP Validation Consultant", 2.0, 40.0, 3600)
        ]),
        ("OPP-UAT-05", "BlueWave Maritime", "Port Logistics Control Tower", "Qualified", 25, 4500000, "T&M", []),
        ("OPP-UAT-06", "Solaris Energy Grid", "Smart Meter IoT Ingestion", "Lead", 10, 2800000, "T&M", []),
    ]
    for dcode, prosp, title, stg, prob, est_v, bmod, roles in opp_specs:
        oex = sb.table("ll_opportunities").select("id").eq("tenant_id", tenant_id).eq("deal_code", dcode).execute().data
        if oex:
            oid = oex[0]["id"]
        else:
            oid = sb.table("ll_opportunities").insert({
                "tenant_id": tenant_id, "deal_code": dcode, "prospect_name": prosp,
                "contact_name": "VP Engineering", "contact_email": f"vp@{prosp.lower().replace(' ', '')}.com",
                "deal_title": title, "stage": stg, "win_probability": prob,
                "estimated_value": est_v, "currency": "INR", "billing_model": bmod,
                "expected_start_date": str(cur_monday + timedelta(days=14)),
                "expected_close_date": str(cur_monday + timedelta(days=7)),
                "owner_login_id": actor_id, "notes": "UAT seeded pipeline deal",
            }).execute().data[0]["id"]
            for r_title, hc, wh, rate in roles:
                sb.table("ll_opportunity_resources").insert({
                    "tenant_id": tenant_id, "opportunity_id": oid,
                    "role_title": r_title, "headcount": hc, "weekly_hrs": wh,
                    "allocation_pct": int(round((wh / 40.0) * 100)), "bill_rate": rate,
                    "start_date": str(cur_monday + timedelta(days=14)),
                    "end_date": str(cur_monday + timedelta(days=104)),
                }).execute()

    return {
        "employees": len(emp_ids),
        "projects": len(created_projects),
        "allocations": len(alloc_pairs),
        "timesheet_weeks": ts_weeks_created,
        "pipeline_deals": len(opp_specs),
    }
