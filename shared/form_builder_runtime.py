# shared/form_builder_runtime.py
"""Catalog + runtime renderer for forms built in Platform Studio -> Form Builder (ll_form_layouts)."""
import re
from datetime import date
import streamlit as st
from shared.db import get_supabase
from shared.form_grid import form_row_2col, field_label

MIGRATION_FILE = "migrations/2026_12_11_visual_form_builder.sql"
CUSTOM_FORMS_SUB = "🧾 Custom Forms"
DATA_TYPES = ["text", "number", "currency", "date", "boolean", "dropdown", "user_lookup"]
LOOKUPS = {"@ALL_USERS": "All active users", "@ALL_PROJECTS": "All projects", "@ALL_CLIENTS": "All clients"}

# Form Builder module label -> app sidebar module key
MODULES = {
    "Projects": "projects",
    "CRM & Pipeline": "pipeline",
    "Resource Allocations": "resources",
    "Timesheets": "timesheets",
    "Billing & Revenue": "billing",
    "HR & People": "hr",
    "Governance": "admin",
}

# Built-in forms that load Form Builder extensions via shared.custom_fields.render_custom_field_inputs.
BUILTIN_FORMS = {
    "Projects": {"New Project Intake": ("ll_projects", "projects")},
    "CRM & Pipeline": {"New Lead / Deal": ("ll_opportunities", "opportunities")},
    "Resource Allocations": {"C2C Subcontractor": ("ll_subcontractors", "subcontractors")},
    "HR & People": {"Team Directory Profile": ("ll_employee_profiles", "employee_profiles")},
}
ENTITY_TABLE = {ent: tbl for forms in BUILTIN_FORMS.values() for tbl, ent in forms.values()}
ENTITY_FORM = {ent: (mod, name) for mod, forms in BUILTIN_FORMS.items() for name, (_t, ent) in forms.items()}

# Core business tables and the columns a form may write. System/security columns are deliberately absent.
CORE_TABLES = {
    "ll_projects": ["project_code", "project_name", "client_name", "billing_model", "start_date", "end_date",
                    "contract_value", "currency", "cap_hours", "pm_login_id", "delivery_manager_id", "pm_notes"],
    "ll_opportunities": ["deal_title", "prospect_name", "contact_name", "contact_email", "stage", "win_probability",
                         "estimated_value", "currency", "billing_model", "expected_start_date", "expected_end_date",
                         "assigned_pm_id", "owner_login_id", "notes"],
    "ll_allocations": ["project_id", "employee_login_id", "project_role", "allocation_pct", "weekly_cap_hrs",
                       "is_billable_resource", "booking_status", "bill_rate", "start_date", "end_date"],
    "ll_users": ["login_id", "full_name", "email", "timesheet_enabled"],
    "ll_expenses": ["project_id", "employee_login_id", "expense_date", "category", "description", "currency",
                    "amount", "is_billable"],
    "ll_tasks": ["project_id", "task_name", "is_billable", "is_active"],
    "ll_invoices": ["invoice_number", "project_id", "client_name", "client_gstin", "client_state", "invoice_date",
                    "due_date", "currency", "subtotal_amount", "total_amount", "notes"],
    "ll_clients": ["client_name", "contact_name", "contact_email", "billing_address"],
}
TABLES_WITHOUT_TENANT = {"ll_tasks"}
_PRIMARY_KEYS = {"ll_projects": "project_id", "ll_opportunities": "opportunity_id", "ll_allocations": "allocation_id",
                 "ll_expenses": "expense_id", "ll_tasks": "task_id", "ll_invoices": "invoice_id", "ll_clients": "client_id"}
_BLOCKED_COLS = {"tenant_id", "custom_data", "created_at", "updated_at", "password", "role", "role_id",
                 "must_reset_password", "reset_otp", "reset_otp_expiry", "is_global", "status", "invoice_id", "id"}


def humanize(col: str) -> str:
    return " ".join(w.capitalize() for w in str(col).split("_") if w)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(text).strip().lower()).strip("_")


def infer_type(col: str) -> tuple[str, str]:
    """(data_type, options) for a core column, from its name."""
    c = col.lower()
    if c.endswith("_date") or c in ("start_date", "end_date"):
        return "date", ""
    if c.startswith("is_") or c.endswith("_enabled"):
        return "boolean", ""
    if c == "project_id":
        return "dropdown", "@ALL_PROJECTS"
    if c.endswith("login_id") or c in ("assigned_pm_id", "delivery_manager_id"):
        return "user_lookup", "@ALL_USERS"
    if any(k in c for k in ("amount", "value", "rate")):
        return "currency", ""
    if any(k in c for k in ("pct", "hours", "hrs", "probability")):
        return "number", ""
    return "text", ""


def core_columns(sb, tenant_id: str, table: str) -> list[dict]:
    cols = list(CORE_TABLES.get(table, []))
    if table not in TABLES_WITHOUT_TENANT:
        try:  # pick up columns that exist in this tenant's data but aren't catalogued yet
            sample = sb.table(table).select("*").eq("tenant_id", tenant_id).limit(1).execute().data or []
            cols += [k for k in (sample[0] if sample else {}) if k not in cols]
        except Exception:
            pass
    out = []
    for c in cols:
        if c in _BLOCKED_COLS or c.endswith("_path") or c == _PRIMARY_KEYS.get(table):
            continue
        dtype, opts = infer_type(c)
        out.append({"field_key": c, "label": humanize(c), "data_type": dtype, "options": opts, "source": "core"})
    return out


def custom_columns(sb, tenant_id: str, table: str) -> list[dict]:
    rows = (sb.table("ll_tenant_custom_columns").select("*").eq("tenant_id", tenant_id)
            .eq("table_name", table).order("id").execute().data or [])
    return [{"field_key": r["field_key"], "label": r.get("field_label") or humanize(r["field_key"]),
             "data_type": r.get("data_type") or "text", "options": r.get("options") or "", "source": "custom"}
            for r in rows]


def _lookup_options(sb, tenant_id: str, spec: str) -> list[str]:
    spec = str(spec or "").strip()
    if spec == "@ALL_USERS":
        rows = sb.table("ll_users").select("login_id").eq("tenant_id", tenant_id).eq("is_active", True).execute().data or []
        return sorted(r["login_id"] for r in rows)
    if spec in ("@ALL_PROJECTS", "@ALL_CLIENTS"):
        rows = sb.table("ll_projects").select("project_id, project_code, client_name").eq("tenant_id", tenant_id).execute().data or []
        if spec == "@ALL_CLIENTS":
            return sorted({r["client_name"] for r in rows if r.get("client_name")})
        return [str(r["project_id"]) for r in rows]
    return [o.strip() for o in spec.split(",") if o.strip()]


def _render_input(sb, tenant_id: str, slot, f: dict, key: str):
    lbl, dtype, default = f.get("label") or f["field_key"], f.get("data_type", "text"), f.get("default")
    kw = {"key": key, "label_visibility": "collapsed"}
    if dtype in ("number", "currency"):
        try:
            dv = float(default) if default not in (None, "") else 0.0
        except ValueError:
            dv = 0.0
        return slot.number_input(lbl, value=dv, step=1.0 if dtype == "number" else 100.0, **kw)
    if dtype == "date":
        try:
            dv = date.fromisoformat(str(default)[:10]) if default else date.today()
        except ValueError:
            dv = date.today()
        return str(slot.date_input(lbl, value=dv, **kw))
    if dtype == "boolean":
        return slot.checkbox(lbl, value=str(default).lower() in ("true", "1", "yes"), key=key)
    if dtype in ("dropdown", "user_lookup"):
        opts = _lookup_options(sb, tenant_id, f.get("options") or ("@ALL_USERS" if dtype == "user_lookup" else ""))
        opts = [""] + opts
        idx = opts.index(str(default)) if default not in (None, "") and str(default) in opts else 0
        return slot.selectbox(lbl, opts, index=idx, **kw)
    if f.get("full_width"):
        return slot.text_area(lbl, value=str(default or ""), height=90, **kw).strip()
    return slot.text_input(lbl, value=str(default or ""), **kw).strip()


def render_layout_fields(sb, tenant_id: str, fields: list[dict], key_prefix: str) -> tuple[dict, list[str]]:
    """Renders fields in the ERP 2-column grid ([Label][Input] | [Label][Input]); full_width fields span a row."""
    values, missing, pending = {}, [], []

    def _emit(row):
        if len(row) == 1 and row[0].get("full_width"):
            lc, ic = st.columns([1.2, 5.45], gap="small")
            slots = [(lc, ic, row[0])]
        else:
            l1, i1, l2, i2 = form_row_2col()
            slots = [(l1, i1, row[0])] + ([(l2, i2, row[1])] if len(row) > 1 else [])
        for lc, ic, f in slots:
            field_label(lc, (f.get("label") or f["field_key"]) + (" *" if f.get("required") else ""))
            v = _render_input(sb, tenant_id, ic, f, f"{key_prefix}_{f.get('source', 'x')}_{f['field_key']}")
            values[f["field_key"]] = v
            if f.get("required") and f.get("data_type") != "boolean" and v in ("", None):
                missing.append(f.get("label") or f["field_key"])

    for f in fields:
        if f.get("full_width"):
            if pending:
                _emit(pending)
                pending = []
            _emit([f])
        else:
            pending.append(f)
            if len(pending) == 2:
                _emit(pending)
                pending = []
    if pending:
        _emit(pending)
    return values, missing


@st.cache_data(ttl=60, show_spinner=False)
def published_layouts(tenant_id: str) -> list[dict]:
    try:
        return (get_supabase().table("ll_form_layouts").select("*").eq("tenant_id", tenant_id)
                .eq("is_published", True).order("form_name").execute().data or [])
    except Exception:
        return []


def modules_with_custom_forms(tenant_id: str | None) -> set[str]:
    if not tenant_id:
        return set()
    return {MODULES.get(l["target_page"]) for l in published_layouts(tenant_id) if l.get("form_mode") == "new"}


def submit_layout(sb, tenant_id: str, layout: dict, values: dict, actor_login_id: str):
    table = layout["target_table"]
    fields = (layout.get("layout_json") or {}).get("fields", [])
    if table.startswith("custom_"):
        sb.table("ll_tenant_custom_records").insert({
            "tenant_id": tenant_id, "table_name": table, "record_data": values, "created_by": actor_login_id,
        }).execute()
        return
    allowed_core = set(CORE_TABLES.get(table, [])) | {f["field_key"] for f in fields if f.get("source") == "core"}
    payload = {f["field_key"]: values.get(f["field_key"]) for f in fields
               if f.get("source") == "core" and f["field_key"] in allowed_core and f["field_key"] not in _BLOCKED_COLS}
    payload = {k: (None if v == "" else v) for k, v in payload.items()}
    custom = {f["field_key"]: values.get(f["field_key"]) for f in fields if f.get("source") == "custom"}
    if custom:
        payload["custom_data"] = custom
    if table not in TABLES_WITHOUT_TENANT:
        payload["tenant_id"] = tenant_id
    sb.table(table).insert(payload).execute()


def render_module_custom_forms(user: dict, tenant_id: str, module_key: str):
    """Sidebar <module> -> 🧾 Custom Forms: published 'new' forms for this tenant & module."""
    sb = get_supabase()
    forms = [l for l in published_layouts(tenant_id) if l.get("form_mode") == "new" and MODULES.get(l["target_page"]) == module_key]
    if not forms:
        st.info("No custom forms are published for this module yet.")
        return
    names = [l["form_name"] for l in forms]
    l1, i1, _l2, _i2 = form_row_2col()
    field_label(l1, "Form")
    sel = i1.selectbox("Form", names, key=f"cf_rt_sel_{module_key}", label_visibility="collapsed")
    layout = forms[names.index(sel)]
    st.subheader(f"🧾 {layout['form_name']}")
    with st.form(f"cf_rt_form_{layout['layout_id']}", clear_on_submit=True):
        vals, missing = render_layout_fields(sb, tenant_id, (layout.get("layout_json") or {}).get("fields", []),
                                             key_prefix=f"rt_{layout['layout_id']}")
        if st.form_submit_button("Submit", type="primary"):
            if missing:
                st.error(f"Missing required fields: {', '.join(missing)}")
            else:
                try:
                    submit_layout(sb, tenant_id, layout, vals, user["login_id"])
                    st.success("Saved!")
                except Exception as e:
                    st.error(f"Could not save: {e}")
    if layout["target_table"].startswith("custom_"):
        recs = (sb.table("ll_tenant_custom_records").select("record_data, created_by, created_at")
                .eq("tenant_id", tenant_id).eq("table_name", layout["target_table"])
                .order("created_at", desc=True).limit(200).execute().data or [])
        if recs:
            st.markdown("##### Recent Records")
            st.dataframe([{**(r.get("record_data") or {}), "Created By": r.get("created_by"), "Created At": r.get("created_at")}
                          for r in recs], use_container_width=True, hide_index=True)


def render_builtin_form_extensions(sb, tenant_id: str, entity: str, existing: dict, key_prefix: str) -> tuple[dict, list[str]]:
    """Custom columns that a published 'existing' layout adds to a built-in form (stored in custom_data)."""
    mod_form = ENTITY_FORM.get(entity)
    if not mod_form:
        return {}, []
    layout = next((l for l in published_layouts(tenant_id) if l.get("form_mode") == "existing"
                   and l["target_page"] == mod_form[0] and l["form_name"] == mod_form[1]), None)
    fields = [dict(f, default=existing.get(f["field_key"], f.get("default")))
              for f in ((layout or {}).get("layout_json") or {}).get("fields", []) if f.get("source") == "custom"]
    if not fields:
        return {}, []
    return render_layout_fields(sb, tenant_id, fields, key_prefix=f"{key_prefix}_fbx")
