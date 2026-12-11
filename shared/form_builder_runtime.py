# shared/form_builder_runtime.py
"""Catalog + runtime renderer for forms built in Platform Studio -> Form Builder (ll_form_layouts)."""
import csv
import io
import re
from datetime import date
import streamlit as st
from shared.db import get_supabase
from shared.form_grid import form_row_2col, field_label

MIGRATION_FILE = "migrations/2026_12_11_visual_form_builder.sql"
CUSTOM_FORMS_SUB = "🧾 Custom Forms"
DATA_TYPES = ["text", "number", "currency", "date", "boolean", "dropdown", "user_lookup"]
LOOKUPS = {"@ALL_USERS": "All active users", "@ALL_PROJECTS": "All projects", "@ALL_CLIENTS": "All clients"}
ROLE_CHOICES = ["All Roles", "admin", "pm", "delivery_manager", "hr_manager", "employee"]

MODULES = {
    "Projects": "projects",
    "CRM & Pipeline": "pipeline",
    "Resource Allocations": "resources",
    "Timesheets": "timesheets",
    "Billing & Revenue": "billing",
    "HR & People": "hr",
    "Governance": "admin",
}

BUILTIN_FORMS = {
    "Projects": {"New Project Intake": ("ll_projects", "projects")},
    "CRM & Pipeline": {"New Lead / Deal": ("ll_opportunities", "opportunities")},
    "Resource Allocations": {"C2C Subcontractor": ("ll_subcontractors", "subcontractors")},
    "HR & People": {"Team Directory Profile": ("ll_employee_profiles", "employee_profiles")},
}
ENTITY_TABLE = {ent: tbl for forms in BUILTIN_FORMS.values() for tbl, ent in forms.values()}
ENTITY_FORM = {ent: (mod, name) for mod, forms in BUILTIN_FORMS.items() for name, (_t, ent) in forms.items()}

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
PRIMARY_KEYS = {
    "ll_projects": "project_id", "ll_opportunities": "opportunity_id", "ll_allocations": "allocation_id",
    "ll_users": "login_id", "ll_expenses": "expense_id", "ll_tasks": "task_id",
    "ll_invoices": "invoice_id", "ll_clients": "client_id", "ll_subcontractors": "subcontractor_id",
    "ll_employee_profiles": "profile_id",
}
_BLOCKED_COLS = {
    "tenant_id", "custom_data", "created_at", "updated_at", "password", "role", "role_id",
    "must_reset_password", "reset_otp", "reset_otp_expiry", "is_global", "status", "invoice_id", "id",
}


def humanize(col: str) -> str:
    return " ".join(w.capitalize() for w in str(col).split("_") if w)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(text).strip().lower()).strip("_")


def infer_type(col: str) -> tuple[str, str]:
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
        try:
            sample = sb.table(table).select("*").eq("tenant_id", tenant_id).limit(1).execute().data or []
            cols += [k for k in (sample[0] if sample else {}) if k not in cols]
        except Exception:
            pass
    out = []
    for c in cols:
        if c in _BLOCKED_COLS or c.endswith("_path") or (c == PRIMARY_KEYS.get(table) and table != "ll_users"):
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
        return sorted(r["login_id"] for r in rows if r.get("login_id"))
    if spec in ("@ALL_PROJECTS", "@ALL_CLIENTS"):
        rows = sb.table("ll_projects").select("project_id, project_code, client_name").eq("tenant_id", tenant_id).execute().data or []
        if spec == "@ALL_CLIENTS":
            return sorted({r["client_name"] for r in rows if r.get("client_name")})
        return [str(r["project_id"]) for r in rows if r.get("project_id") is not None]
    return [o.strip() for o in spec.split(",") if o.strip()]


def _render_input(sb, tenant_id: str, slot, f: dict, key: str):
    lbl, dtype, default = f.get("label") or f["field_key"], f.get("data_type", "text"), f.get("default")
    ph = str(f.get("placeholder") or "")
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
        opts = [""] + _lookup_options(sb, tenant_id, f.get("options") or ("@ALL_USERS" if dtype == "user_lookup" else ""))
        idx = opts.index(str(default)) if default not in (None, "") and str(default) in opts else 0
        return slot.selectbox(lbl, opts, index=idx, **kw)
    if f.get("full_width"):
        return slot.text_area(lbl, value=str(default or ""), placeholder=ph, height=90, **kw).strip()
    return slot.text_input(lbl, value=str(default or ""), placeholder=ph, **kw).strip()


def render_layout_fields(sb, tenant_id: str, fields: list[dict], key_prefix: str) -> tuple[dict, list[str]]:
    """Renders sections and fields in the ERP 2-column grid ([Label][Input] | [Label][Input])."""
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
        if f.get("item_type") == "section" or f.get("data_type") == "section":
            if pending:
                _emit(pending)
                pending = []
            st.markdown(f"##### 📌 {f.get('label') or 'Section'}")
            if f.get("placeholder"):
                st.caption(f["placeholder"])
            continue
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


def _role_allowed(layout: dict, role: str | None) -> bool:
    if role == "super_admin":
        return True
    allowed = ((layout.get("layout_json") or {}).get("settings") or {}).get("allowed_roles") or ["All Roles"]
    return "All Roles" in allowed or role in allowed


def modules_with_custom_forms(tenant_id: str | None) -> set[str]:
    if not tenant_id:
        return set()
    return {MODULES.get(l["target_page"]) for l in published_layouts(tenant_id) if l.get("form_mode") == "new"}


def save_layout_record(sb, tenant_id: str, layout: dict, values: dict, actor_login_id: str,
                       edit_pk: str | None = None, as_draft: bool = False):
    table = layout["target_table"]
    fields = [f for f in (layout.get("layout_json") or {}).get("fields", [])
              if f.get("item_type") != "section" and f.get("data_type") != "section"]
    if table.startswith("custom_"):
        if edit_pk:
            sb.table("ll_tenant_custom_records").update({"record_data": values}).eq("record_id", edit_pk).execute()
        else:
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
    if as_draft and table in ("ll_projects", "ll_expenses", "ll_invoices"):
        payload["status"] = "Draft"
    pk_col = PRIMARY_KEYS.get(table, "id")
    if edit_pk:
        sb.table(table).update(payload).eq(pk_col, edit_pk).execute()
    else:
        if table not in TABLES_WITHOUT_TENANT:
            payload["tenant_id"] = tenant_id
        sb.table(table).insert(payload).execute()


def _to_csv(rows: list[dict]) -> bytes:
    if not rows:
        return b""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def render_module_custom_forms(user: dict, tenant_id: str, module_key: str):
    """Sidebar <module> -> 🧾 Custom Forms: create or update records for published forms."""
    sb = get_supabase()
    forms = [l for l in published_layouts(tenant_id)
             if l.get("form_mode") == "new" and MODULES.get(l["target_page"]) == module_key
             and _role_allowed(l, user.get("role"))]
    if not forms:
        st.info("No custom forms are available for your role in this module.")
        return
    names = [l["form_name"] for l in forms]
    l1, i1, l2, i2 = form_row_2col()
    field_label(l1, "Select Form")
    sel = i1.selectbox("Form", names, key=f"cf_rt_sel_{module_key}", label_visibility="collapsed")
    layout = forms[names.index(sel)]
    settings = (layout.get("layout_json") or {}).get("settings") or {}
    field_label(l2, "Action Mode")
    action_mode = i2.radio("Action", ["➕ Create New", "✏️ Edit Existing"], horizontal=True,
                           key=f"cf_rt_mode_{layout['layout_id']}", label_visibility="collapsed")

    table = layout["target_table"]
    base_fields = (layout.get("layout_json") or {}).get("fields", [])
    edit_pk, prefill = None, {}

    if action_mode == "✏️ Edit Existing":
        if table.startswith("custom_"):
            ex_rows = (sb.table("ll_tenant_custom_records").select("record_id, record_data, created_at")
                       .eq("tenant_id", tenant_id).eq("table_name", table).order("created_at", desc=True).limit(100).execute().data or [])
            if not ex_rows:
                st.info("No existing records found to edit.")
                return
            rec_map = {f"{str(r['record_id'])[:8]} — {list((r.get('record_data') or {}).values())[:2]}": r for r in ex_rows}
            pick = st.selectbox("Choose Record to Update", list(rec_map), key=f"cf_pick_{layout['layout_id']}")
            edit_pk = rec_map[pick]["record_id"]
            prefill = rec_map[pick].get("record_data") or {}
        else:
            pk_col = PRIMARY_KEYS.get(table, "id")
            q = sb.table(table).select("*").limit(100)
            if table not in TABLES_WITHOUT_TENANT:
                q = q.eq("tenant_id", tenant_id)
            ex_rows = q.execute().data or []
            if not ex_rows:
                st.info("No existing records found to edit.")
                return
            rec_map = {f"{r.get(pk_col)} — {r.get('project_name') or r.get('deal_title') or r.get('full_name') or r.get('client_name') or ''}": r for r in ex_rows}
            pick = st.selectbox("Choose Record to Update", list(rec_map), key=f"cf_pick_{layout['layout_id']}")
            chosen = rec_map[pick]
            edit_pk = str(chosen.get(pk_col))
            prefill = {**chosen, **(chosen.get("custom_data") or {})}

    fields = [dict(f, default=prefill.get(f.get("field_key"), f.get("default"))) for f in base_fields]
    primary_lbl = "💾 Update Record" if edit_pk else (settings.get("submit_label") or "💾 Save & Submit")
    sec_opt = "None" if edit_pk else (settings.get("secondary_button") or "None")
    ok_msg = "Record updated successfully!" if edit_pk else (settings.get("success_message") or "Saved!")

    st.subheader(f"🧾 {layout['form_name']}")
    with st.form(f"cf_rt_form_{layout['layout_id']}_{edit_pk or 'new'}", clear_on_submit=(sec_opt == "Save & Add Another")):
        vals, missing = render_layout_fields(sb, tenant_id, fields, key_prefix=f"rt_{layout['layout_id']}_{edit_pk or 'new'}")
        b1, b2, _b3 = st.columns([1.4, 1.6, 3])
        clicked_primary = b1.form_submit_button(primary_lbl, type="primary")
        clicked_sec = b2.form_submit_button(f"➕ {sec_opt}") if sec_opt != "None" else False
        if clicked_primary or clicked_sec:
            if missing:
                st.error(f"Missing required fields: {', '.join(missing)}")
            else:
                try:
                    save_layout_record(sb, tenant_id, layout, vals, user["login_id"], edit_pk=edit_pk,
                                       as_draft=(clicked_sec and sec_opt == "Save as Draft"))
                    st.success(ok_msg)
                    if edit_pk:
                        st.rerun()
                except Exception as e:
                    st.error(f"Could not save: {e}")

    if table.startswith("custom_"):
        recs = (sb.table("ll_tenant_custom_records").select("record_data, created_by, created_at")
                .eq("tenant_id", tenant_id).eq("table_name", table)
                .order("created_at", desc=True).limit(200).execute().data or [])
        if recs:
            flat = [{**(r.get("record_data") or {}), "Created By": r.get("created_by"), "Created At": r.get("created_at")} for r in recs]
            c1, c2 = st.columns([4, 1])
            c1.markdown("##### Recent Records")
            c2.download_button("⬇️ Export CSV", _to_csv(flat), file_name=f"{table}.csv", mime="text/csv")
            st.dataframe(flat, use_container_width=True, hide_index=True)


def render_builtin_form_extensions(sb, tenant_id: str, entity: str, existing: dict, key_prefix: str) -> tuple[dict, list[str]]:
    mod_form = ENTITY_FORM.get(entity)
    if not mod_form:
        return {}, []
    layout = next((l for l in published_layouts(tenant_id) if l.get("form_mode") == "existing"
                   and l["target_page"] == mod_form[0] and l["form_name"] == mod_form[1]), None)
    fields = [dict(f, default=existing.get(f["field_key"], f.get("default")))
              for f in ((layout or {}).get("layout_json") or {}).get("fields", [])
              if f.get("source") == "custom" or f.get("item_type") == "section"]
    if not fields:
        return {}, []
    return render_layout_fields(sb, tenant_id, fields, key_prefix=f"{key_prefix}_fbx")
