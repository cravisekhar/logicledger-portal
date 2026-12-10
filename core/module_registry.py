# core/module_registry.py

MODULE_REGISTRY = {
    "home": {
        "label": "🏠 Executive Home",
        "description": "Role-based KPI dashboards and Looker Studio BI embeds",
    },
    "pipeline": {
        "label": "🎯 Pipeline & CRM",
        "description": "Lead capture, opportunity probability stages, and 1-click SOW conversion",
    },
    "projects": {
        "label": "📁 Projects & SOWs",
        "description": "Project intake, Maker-Checker approvals, and Master SOW Ledger",
    },
    "resources": {
        "label": "👥 Resource & Task Allocation",
        "description": "Staffing allocations, C2C subcontractors, and project task master",
    },

    "timesheets": {
        "label": "🕒 Timesheets",
        "description": "Weekly timesheet entry, PM approval queue, and utilization logs",
    },
    "billing": {
        "label": "💰 Billing & RevRec",
        "description": "Unbilled WIP, GST/Export invoicing, and AR collections (Upcoming)",
    },
    "hr": {
        "label": "🧑‍💼 HR & Leave",
        "description": "Leave management, holiday calendar, and onboarding (Upcoming)",
    },
    "reports": {
        "label": "📊 Reports & BI",
        "description": "Margin, burn-rate, and compliance exports",
    },
    "admin": {
        "label": "⚙️ Admin & Roles",
        "description": "Tenant management, custom role builder, and security settings",
    },
}

PERMISSION_REGISTRY = {
    "can_approve_projects": "Approve/Reject Project Intakes (Maker-Checker)",
    "can_edit_locked_project_fields": "Edit Locked Project Dates, Caps & Contract Values",
    "can_approve_timesheets": "Approve/Reject Team Timesheet Rows",
    "can_manage_users_roles": "Create/Edit Users & Custom Roles",
    "view_financial_rates": "View Bill Rates, Cost Rates & Project Margins",
    "can_allocate_resources": "Allocate Resources to Projects & Manage Staffing",
    "can_manage_master_data": "Manage Custom Roles, Billing Types & Master Lookups",
    "can_view_reports": "Access Analytics, Utilization & Bench Reports",
    "can_manage_hr": "Manage Employee HR Profiles, Leave Policies & Holidays",
    "can_view_hr_reports": "View HR Leave Balances, OOO & Payroll LOP Reports",
    "can_view_compensation": "View & Edit Confidential Employee CTC & Loaded Cost Rates",
    "can_manage_pipeline": "Create & Manage Sales Leads, Opportunities & Deal Conversions",

}


DEFAULT_EMPLOYEE_MODULES = ["home", "timesheets"]


def get_effective_access(user: dict, tenant: dict | None, role_record: dict | None) -> tuple[list[str], dict]:
    """Returns (allowed_module_keys, permissions_dict) for the logged-in user."""
    if user.get("role") == "super_admin":
        return list(MODULE_REGISTRY.keys()), {k: True for k in PERMISSION_REGISTRY}

    subscribed = set((tenant or {}).get("subscribed_modules") or DEFAULT_EMPLOYEE_MODULES)
    # Users without an explicit group grant only see Home + Timesheets (HR etc. must be granted by an Admin)
    role_modules = (role_record or {}).get("allowed_modules") or DEFAULT_EMPLOYEE_MODULES
    perms = dict((role_record or {}).get("permissions") or {})

    # Enforce Super Admin toggle on whether Tenant Admin can access Role Builder
    if user.get("role") == "admin" and not (tenant or {}).get("allow_admin_role_builder", False):
        perms["can_manage_users_roles"] = False

    # Preserve registry order while intersecting tenant subscription & role access
    allowed = [m for m in MODULE_REGISTRY if m in subscribed and m in role_modules]
    if "home" not in allowed:
        allowed.insert(0, "home")
    return allowed, perms
