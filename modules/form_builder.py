# modules/form_builder.py
"""Platform Studio -> Form Builder: Screen 1 (Form Launcher) and Screen 2 (Visual Form Studio)."""
import hashlib
from datetime import datetime, timezone
import streamlit as st
from shared.db import get_supabase
from shared.custom_fields import render_custom_field_builder, log_audit_event
from shared.form_grid import form_row_2col, field_label
from shared.form_builder_runtime import (
    MIGRATION_FILE, DATA_TYPES, LOOKUPS, MODULES, BUILTIN_FORMS, CORE_TABLES,
    humanize, slugify, core_columns, custom_columns, render_layout_fields, published_layouts,
)

try:
    from streamlit_sortables import sort_items
except ImportError:  # headless / not installed -> button-based fallback
    sort_items = None

FB_FLAG = "allow_tenant_admin_form_builder"
FB_MIGRATION_SQL = f"ALTER TABLE ll_tenants ADD COLUMN IF NOT EXISTS {FB_FLAG} BOOLEAN NOT NULL DEFAULT FALSE;"
NEW_FORM = "NEW"
_FIELD_PROPS = ("field_key", "label", "data_type", "options", "source", "full_width", "required", "default")


def default_form_builder_access(plan_tier: str | None) -> bool:
    """Enterprise tenants get Form Builder for their admins by default; lower tiers do not."""
    return str(plan_tier or "").strip().lower() == "enterprise"


def can_access_form_builder(user: dict, tenant_rec: dict | None) -> bool:
    """super_admin: always. admin: only if the tenant has allow_tenant_admin_form_builder. Others: never."""
    role = user.get("role")
    if role == "super_admin":
        return True
    return role == "admin" and bool((tenant_rec or {}).get(FB_FLAG))


def set_form_builder_access(sb, tenant_id: str, enabled: bool, actor_login_id: str) -> bool:
    """Persists the tenant flag. Returns False (with guidance) if the column is missing."""
    try:
        sb.table("ll_tenants").update({FB_FLAG: bool(enabled)}).eq("tenant_id", tenant_id).execute()
    except Exception:
        st.error(f"Could not save. `ll_tenants.{FB_FLAG}` is missing — run:\n\n`{FB_MIGRATION_SQL}`")
        return False
    log_audit_event(tenant_id, actor_login_id, "Platform Studio", "UPDATE", tenant_id,
                    f"{'Enabled' if enabled else 'Disabled'} Form Builder for Tenant Admins")
    st.cache_data.clear()
    return True


def _on_quick_toggle(tenant_id: str, actor_login_id: str, key: str):
    sb = get_supabase()
    if not set_form_builder_access(sb, tenant_id, st.session_state[key], actor_login_id):
        st.session_state[key] = not st.session_state[key]


# ---------------------------------------------------------------- canvas state helpers
def _new_field(col: dict) -> dict:
    return {**{k: col.get(k) for k in ("field_key", "label", "data_type", "options", "source")},
            "label": col.get("label") or humanize(col["field_key"]), "full_width": False, "required": False, "default": ""}


def _clear_field_widgets():
    for k in [k for k in st.session_state if str(k).startswith("fbf_")]:
        del st.session_state[k]


def _add_to_canvas(col: dict):
    canvas = st.session_state.setdefault("fb_canvas", [])
    if col["field_key"] not in {f["field_key"] for f in canvas}:
        canvas.append(_new_field(col))


def _move(idx: int, delta: int):
    canvas = st.session_state["fb_canvas"]
    j = idx + delta
    if 0 <= j < len(canvas):
        canvas[idx], canvas[j] = canvas[j], canvas[idx]


def _remove(field_key: str):
    st.session_state["fb_canvas"] = [f for f in st.session_state["fb_canvas"] if f["field_key"] != field_key]


def _on_table_change():
    st.session_state["fb_canvas"] = []
    st.session_state["fb_preview"] = False
    _clear_field_widgets()


def _open_studio(ctx: dict, fields: list[dict]):
    _clear_field_widgets()
    st.session_state.pop("fb_table", None)
    st.session_state["fb_ctx"] = ctx
    st.session_state["fb_canvas"] = [dict(f) for f in fields]
    st.session_state["fb_table_pending"] = ctx.get("table")
    st.session_state["fb_preview"] = False
    st.session_state["fb_studio_open"] = True
    st.rerun()


# ---------------------------------------------------------------- entry point
def _own_tenant_if_enabled(sb, tenant_id: str | None) -> dict | None:
    if not tenant_id:
        return None
    try:
        own = sb.table("ll_tenants").select(f"company_name, {FB_FLAG}").eq("tenant_id", tenant_id).execute().data or []
    except Exception:
        return None
    return own[0] if own and own[0].get(FB_FLAG) else None


def render_form_builder(user: dict, sidebar_tenant_id: str | None, tenants: list[dict]):
    """Platform Studio -> Form Builder."""
    sb = get_supabase()
    role = user.get("role")
    if role not in ("super_admin", "admin"):
        st.warning("🔒 Platform Studio is restricted to Super Admins and authorized Tenant Admins.")
        return
    own = _own_tenant_if_enabled(sb, user.get("tenant_id")) if role == "admin" else None
    if role == "admin" and not own:
        st.warning("🔒 Form Builder is not enabled for your organization. Contact your Super Admin.")
        return

    ctx = st.session_state.get("fb_ctx")
    if st.session_state.get("fb_studio_open") and ctx and (role == "super_admin" or ctx["tenant_id"] == user.get("tenant_id")):
        _render_studio(sb, user, ctx)
        return
    st.session_state["fb_studio_open"] = False
    _render_launcher(sb, user, sidebar_tenant_id, tenants, own)


# ---------------------------------------------------------------- Screen 1: Form Launcher
def _render_launcher(sb, user: dict, sidebar_tenant_id: str | None, tenants: list[dict], own: dict | None):
    st.subheader("🧱 Form Builder")
    st.caption("Pick a module and form, then **Create / Modify** to open the visual studio.")

    l1, i1, l2, i2 = form_row_2col()
    field_label(l1, "🎯 Target Tenant")
    if user.get("role") == "super_admin":
        if not tenants:
            st.info("Create a customer organization first (Admin & Roles → Orgs & Roles).")
            return
        t_ids = [t["tenant_id"] for t in tenants]
        t_names = {t["tenant_id"]: f"{t['company_name']} ({t['tenant_id']})" for t in tenants}
        tid = i1.selectbox("Target Tenant", t_ids, format_func=lambda k: t_names[k],
                           index=t_ids.index(sidebar_tenant_id) if sidebar_tenant_id in t_ids else 0,
                           key="fb_target_tenant", label_visibility="collapsed")
        # Re-read the flag so the mirror checkbox reflects the latest saved value, not the 60s cache.
        try:
            fresh = sb.table("ll_tenants").select(FB_FLAG).eq("tenant_id", tid).execute().data or []
            cur_flag = bool((fresh[0] if fresh else {}).get(FB_FLAG))
        except Exception:
            cur_flag = False
        tog_key = f"fb_allow_admin_{tid}"
        st.session_state[tog_key] = cur_flag
        field_label(l2, "Tenant Admin Access")
        i2.checkbox("Allow Tenant Admin to access Form Builder", key=tog_key,
                    on_change=_on_quick_toggle, args=(tid, user["login_id"], tog_key))
    else:
        tid = user["tenant_id"]
        i1.selectbox("Target Tenant", [tid], format_func=lambda k: f"{own.get('company_name') or k} ({k})",
                     disabled=True, label_visibility="collapsed")

    try:
        layouts = (sb.table("ll_form_layouts").select("form_name, form_mode, target_table, is_published, layout_json")
                   .eq("tenant_id", tid).execute().data or [])
    except Exception:
        st.error(f"Form Builder tables are missing. Run `{MIGRATION_FILE}` in Supabase.")
        layouts = None

    if layouts is not None:
        l3, i3, l4, i4 = form_row_2col()
        field_label(l3, "Select Module")
        module = i3.selectbox("Select Module", list(MODULES), key="fb_module", label_visibility="collapsed")
        mod_layouts = {l["form_name"]: l for l in layouts if l.get("target_page") == module}
        builtin = BUILTIN_FORMS.get(module, {})
        custom_names = [n for n, l in mod_layouts.items() if l.get("form_mode") == "new"]
        opts = [f"B::{n}" for n in builtin] + [f"C::{n}" for n in custom_names] + [NEW_FORM]

        def _fmt(o):
            if o == NEW_FORM:
                return "+ Create New Form"
            kind, name = o.split("::", 1)
            if kind == "B":
                return f"📦 {name} (built-in{' · customized' if name in mod_layouts else ''})"
            return f"🧾 {name}{'' if mod_layouts[name].get('is_published') else ' (draft)'}"

        field_label(l4, "Select Form")
        sel = i4.selectbox("Select Form", opts, format_func=_fmt, key=f"fb_form_{tid}_{module}", label_visibility="collapsed")
        new_name = ""
        if sel == NEW_FORM:
            l5, i5, _l6, _i6 = form_row_2col()
            field_label(l5, "New Form Name *")
            new_name = i5.text_input("New Form Name", key="fb_new_name", placeholder="e.g., Vendor Onboarding",
                                     label_visibility="collapsed").strip()

        if st.button("🛠️ Create / Modify", type="primary", key="fb_open_btn"):
            base = {"tenant_id": tid, "module": module}
            if sel == NEW_FORM:
                taken = {n.lower() for n in list(builtin) + list(mod_layouts)}
                if not new_name:
                    st.error("Enter a New Form Name.")
                elif new_name.lower() in taken:
                    st.error(f"A form named '{new_name}' already exists in {module} — select it from the list to modify it.")
                else:
                    _open_studio({**base, "form_name": new_name, "form_mode": "new", "table": None, "locked_table": False}, [])
            else:
                kind, name = sel.split("::", 1)
                lay = mod_layouts.get(name) or {}
                fields = (lay.get("layout_json") or {}).get("fields", [])
                if kind == "B":
                    _open_studio({**base, "form_name": name, "form_mode": "existing", "table": builtin[name][0],
                                  "locked_table": True}, fields)
                else:
                    _open_studio({**base, "form_name": name, "form_mode": "new", "table": lay.get("target_table"),
                                  "locked_table": False}, fields)

    with st.expander("🧩 Legacy Custom Fields (ll_custom_fields)", expanded=False):
        render_custom_field_builder(tid, user["login_id"], True)


# ---------------------------------------------------------------- Screen 2: Visual Form Studio
def _render_studio(sb, user: dict, ctx: dict):
    h1, h2 = st.columns([1.3, 5])
    if h1.button("← Back to Form Selector", key="fb_back"):
        st.session_state["fb_studio_open"] = False
        st.rerun()
    mode = "Extends built-in form" if ctx["form_mode"] == "existing" else "New form"
    h2.markdown(f"**Tenant:** `{ctx['tenant_id']}` &nbsp;·&nbsp; **Module:** {ctx['module']} &nbsp;·&nbsp; "
                f"**Form:** {ctx['form_name']} &nbsp;·&nbsp; _{mode}_")
    st.divider()
    col_left, col_right = st.columns([1.1, 1.9], gap="large")
    try:
        with col_left:
            table, available = _render_left_panel(sb, user, ctx)
        with col_right:
            _render_canvas(sb, user, ctx, table, available)
    except Exception as e:
        st.error(f"Form Builder tables are missing or unreachable ({e}). Run `{MIGRATION_FILE}` in Supabase.")


def _render_left_panel(sb, user: dict, ctx: dict) -> tuple[str, list[dict]]:
    tid = ctx["tenant_id"]
    st.markdown("#### 🗂️ Tables & Columns")
    ct_rows = (sb.table("ll_tenant_custom_tables").select("table_name, display_name")
               .eq("tenant_id", tid).order("display_name").execute().data or [])
    ct_names = {r["table_name"]: r["display_name"] for r in ct_rows}
    tables = [ctx["table"]] if ctx["locked_table"] else list(CORE_TABLES) + list(ct_names)

    pending = st.session_state.pop("fb_table_pending", None)
    if pending in tables:
        st.session_state["fb_table"] = pending
    if st.session_state.get("fb_table") not in tables:
        st.session_state["fb_table"] = tables[0]
    table = st.selectbox("Select Table", tables, key="fb_table", disabled=ctx["locked_table"], on_change=_on_table_change,
                         format_func=lambda t: f"🧩 {ct_names[t]} ({t})" if t in ct_names else t,
                         help=None if ctx["locked_table"] else "Switching tables clears the canvas.")

    if not ctx["locked_table"]:
        with st.expander("➕ New Table", expanded=False):
            disp = st.text_input("Display Name", key="fb_nt_name", placeholder="e.g., Vendor Onboarding")
            slug = f"custom_{slugify(disp)}" if slugify(disp) else ""
            st.caption(f"Table name: `{slug or 'custom_…'}`")
            if st.button("Create Table", key="fb_nt_btn"):
                if not slug:
                    st.error("Enter a Display Name.")
                elif slug in ct_names:
                    st.error(f"`{slug}` already exists.")
                else:
                    sb.table("ll_tenant_custom_tables").insert({
                        "tenant_id": tid, "table_name": slug, "display_name": disp.strip(), "created_by": user["login_id"],
                    }).execute()
                    log_audit_event(tid, user["login_id"], "Platform Studio", "CREATE", slug, f"Created custom table '{disp.strip()}'")
                    _on_table_change()
                    st.session_state["fb_table_pending"] = slug
                    st.rerun()

    is_core = table in CORE_TABLES and ctx["form_mode"] != "existing"
    cols = (core_columns(sb, tid, table) if is_core else []) + custom_columns(sb, tid, table)
    on_canvas = {f["field_key"] for f in st.session_state.get("fb_canvas", [])}
    st.markdown("**Columns**")
    if ctx["form_mode"] == "existing":
        st.caption("The built-in form already renders its core fields; add custom columns to extend it.")
    if not cols:
        st.caption("No columns yet — add one below.")
    for c in cols:
        r1, r2 = st.columns([5, 1])
        r1.markdown(f"{'🔹' if c['source'] == 'core' else '🧩'} **{c['label']}** · `{c['field_key']}` · _{c['data_type']}_")
        r2.button("➕", key=f"fb_add_{c['field_key']}", disabled=c["field_key"] in on_canvas,
                  on_click=_add_to_canvas, args=(c,), help="Add to canvas")

    with st.expander("➕ Add Column", expanded=False):
        c_label = st.text_input("Column Label", key="fb_nc_label", placeholder="e.g., Client PO Number")
        c_key = slugify(c_label)
        st.caption(f"Field key: `{c_key or '…'}`")
        c_type = st.selectbox("Data Type", DATA_TYPES, key="fb_nc_type")
        c_opts = ""
        if c_type in ("dropdown", "user_lookup"):
            c_opts = st.text_input(
                "Options", key="fb_nc_opts", value="@ALL_USERS" if c_type == "user_lookup" else "",
                help="Comma-separated values, or a lookup: " + ", ".join(f"{k} ({v})" for k, v in LOOKUPS.items()),
            ).strip()
        if st.button("Create Column", key="fb_nc_btn"):
            if not c_key:
                st.error("Enter a Column Label.")
            elif c_key in {c["field_key"] for c in cols} or c_key in CORE_TABLES.get(table, []):
                st.error(f"`{c_key}` already exists on {table}.")
            elif c_type == "dropdown" and not c_opts:
                st.error("Dropdown columns need options.")
            else:
                sb.table("ll_tenant_custom_columns").insert({
                    "tenant_id": tid, "table_name": table, "field_key": c_key, "field_label": c_label.strip(),
                    "data_type": c_type, "options": c_opts, "created_by": user["login_id"],
                }).execute()
                log_audit_event(tid, user["login_id"], "Platform Studio", "CREATE", f"{table}.{c_key}",
                                f"Created custom column '{c_label.strip()}' ({c_type})")
                st.rerun()
    return table, cols


def _item_tag(label: str, key: str) -> str:
    return f"{label} ⟨{key}⟩"


def _render_canvas(sb, user: dict, ctx: dict, table: str, available: list[dict]):
    st.markdown("#### 🧾 Form Canvas")
    canvas = st.session_state.setdefault("fb_canvas", [])
    avail_by_key = {c["field_key"]: c for c in available}
    # Fields whose column no longer exists on this table (e.g. layout saved against another table) are dropped.
    canvas[:] = [f for f in canvas if f["field_key"] in avail_by_key]
    on_keys = [f["field_key"] for f in canvas]

    if sort_items is not None:
        a_items = [_item_tag(c["label"], c["field_key"]) for c in available if c["field_key"] not in on_keys]
        c_items = [_item_tag(f["label"], f["field_key"]) for f in canvas]
        sig = hashlib.md5("|".join(a_items + ["#"] + c_items).encode()).hexdigest()[:10]
        res = sort_items(
            [{"header": "📚 Available Columns", "items": a_items}, {"header": "🧾 Form Canvas", "items": c_items}],
            multi_containers=True, direction="vertical", key=f"fb_sort_{sig}",
        )
        new_keys = [s.rsplit("⟨", 1)[-1].rstrip("⟩") for s in (res[1]["items"] if res and len(res) > 1 else c_items)]
        if new_keys != on_keys:
            by_key = {f["field_key"]: f for f in canvas}
            st.session_state["fb_canvas"] = [by_key.get(k) or _new_field(avail_by_key[k])
                                             for k in new_keys if k in by_key or k in avail_by_key]
            st.rerun()
        st.caption("Drag columns into **Form Canvas** and reorder them; labels come over automatically.")
    else:
        st.caption("Drag-and-drop unavailable (`streamlit-sortables` not installed) — use ➕ in the column list and ▲ ▼ to reorder.")

    if not canvas:
        st.info("Canvas is empty. Drag or ➕ add columns from the left panel.")
    for i, f in enumerate(canvas):
        k = f["field_key"]
        with st.expander(f"⚙️ {i + 1}. {k} ({f['data_type']})", expanded=False):
            l1, i1, l2, i2 = form_row_2col()
            field_label(l1, "Display Label")
            f["label"] = i1.text_input("Display Label", value=f["label"], key=f"fbf_{k}_label",
                                       label_visibility="collapsed").strip() or humanize(k)
            field_label(l2, "Default Value")
            f["default"] = i2.text_input("Default Value", value=str(f.get("default") or ""), key=f"fbf_{k}_default",
                                         label_visibility="collapsed")
            l3, i3, l4, i4 = form_row_2col()
            field_label(l3, "Full Width")
            f["full_width"] = i3.checkbox("Span full row", value=bool(f.get("full_width")), key=f"fbf_{k}_fw")
            field_label(l4, "Required")
            f["required"] = i4.checkbox("Required", value=bool(f.get("required")), key=f"fbf_{k}_req")
            b1, b2, b3, _b4 = st.columns([1, 1, 1.6, 3])
            b1.button("▲", key=f"fbf_{k}_up", disabled=i == 0, on_click=_move, args=(i, -1))
            b2.button("▼", key=f"fbf_{k}_dn", disabled=i == len(canvas) - 1, on_click=_move, args=(i, 1))
            b3.button("🗑️ Remove", key=f"fbf_{k}_rm", on_click=_remove, args=(k,))

    st.divider()
    p1, p2, _p3 = st.columns([1, 1, 3])
    if p1.button("👁️ Preview", key="fb_preview_btn"):
        st.session_state["fb_preview"] = not st.session_state.get("fb_preview", False)
    if p2.button("🚀 Deploy", type="primary", key="fb_deploy_btn"):
        _deploy(sb, user, ctx, table, canvas)
    if st.session_state.get("fb_preview") and canvas:
        st.markdown("##### 👁️ Live Preview")
        sig = hashlib.md5(repr([[f.get(p) for p in _FIELD_PROPS] for f in canvas]).encode()).hexdigest()[:10]
        with st.container(border=True):
            render_layout_fields(sb, ctx["tenant_id"], [dict(f) for f in canvas], key_prefix=f"fbp_{sig}")


def _deploy(sb, user: dict, ctx: dict, table: str, canvas: list[dict]):
    if not canvas:
        st.error("Add at least one field to the canvas before deploying.")
        return
    fields = [{p: f.get(p) for p in _FIELD_PROPS} for f in canvas]
    sb.table("ll_form_layouts").upsert({
        "tenant_id": ctx["tenant_id"], "form_name": ctx["form_name"], "target_page": ctx["module"],
        "target_table": table, "form_mode": ctx["form_mode"], "layout_json": {"fields": fields},
        "is_published": True, "created_by": user["login_id"], "updated_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="tenant_id,target_page,form_name").execute()
    published_layouts.clear()
    log_audit_event(ctx["tenant_id"], user["login_id"], "Platform Studio", "DEPLOY", f"{ctx['module']}/{ctx['form_name']}",
                    f"Deployed {len(fields)}-field form on {table}")
    where = (f"the built-in **{ctx['form_name']}** form" if ctx["form_mode"] == "existing"
             else f"**{ctx['module']} → 🧾 Custom Forms**")
    st.success(f"Deployed! Live in {where}.")
