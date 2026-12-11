# modules/form_builder.py
"""Platform Studio -> Form Builder: Screen 1 (Form Launcher) and Screen 2 (Full-Screen Visual Studio)."""
import hashlib
from datetime import datetime, timezone
import streamlit as st
from shared.db import get_supabase
from shared.custom_fields import render_custom_field_builder, log_audit_event
from shared.form_grid import form_row_2col, field_label
from shared.form_builder_runtime import (
    MIGRATION_FILE, DATA_TYPES, LOOKUPS, ROLE_CHOICES, MODULES, BUILTIN_FORMS, CORE_TABLES,
    humanize, slugify, core_columns, custom_columns, render_layout_fields, published_layouts,
)

FB_FLAG = "allow_tenant_admin_form_builder"
FB_MIGRATION_SQL = f"ALTER TABLE ll_tenants ADD COLUMN IF NOT EXISTS {FB_FLAG} BOOLEAN NOT NULL DEFAULT FALSE;"
NEW_FORM = "NEW"
_FIELD_PROPS = ("item_type", "field_key", "label", "data_type", "options", "source", "full_width", "required", "default", "placeholder")


def default_form_builder_access(plan_tier: str | None) -> bool:
    return str(plan_tier or "").strip().lower() == "enterprise"


def can_access_form_builder(user: dict, tenant_rec: dict | None) -> bool:
    role = user.get("role")
    if role == "super_admin":
        return True
    return role == "admin" and bool((tenant_rec or {}).get(FB_FLAG))


def set_form_builder_access(sb, tenant_id: str, enabled: bool, actor_login_id: str) -> bool:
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


def _new_field(col: dict) -> dict:
    return {
        "item_type": "field",
        "field_key": col["field_key"],
        "label": col.get("label") or humanize(col["field_key"]),
        "data_type": col.get("data_type") or "text",
        "options": col.get("options") or "",
        "source": col.get("source") or "core",
        "full_width": False,
        "required": False,
        "default": "",
        "placeholder": "",
    }


def _add_section(title: str, subtitle: str = ""):
    canvas = st.session_state.setdefault("fb_canvas", [])
    sec_id = f"sec_{len(canvas) + 1}_{slugify(title) or 'group'}"
    canvas.append({
        "item_type": "section", "field_key": sec_id, "label": title.strip() or "Section Header",
        "data_type": "section", "options": "", "source": "section",
        "full_width": True, "required": False, "default": "", "placeholder": subtitle.strip(),
    })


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


def _open_studio(ctx: dict, fields: list[dict], settings: dict | None = None):
    _clear_field_widgets()
    st.session_state.pop("fb_table", None)
    st.session_state["fb_ctx"] = ctx
    st.session_state["fb_canvas"] = [dict(f) for f in fields]
    st.session_state["fb_settings"] = {
        "submit_label": (settings or {}).get("submit_label") or "💾 Save & Submit",
        "secondary_button": (settings or {}).get("secondary_button") or "None",
        "success_message": (settings or {}).get("success_message") or "Saved successfully!",
        "allowed_roles": (settings or {}).get("allowed_roles") or ["All Roles"],
    }
    st.session_state["fb_table_pending"] = ctx.get("table")
    st.session_state["fb_preview"] = False
    st.session_state["fb_studio_open"] = True
    st.rerun()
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


def _render_launcher(sb, user: dict, sidebar_tenant_id: str | None, tenants: list[dict], own: dict | None):
    st.subheader("🧱 Form Builder")
    st.caption("Select a module and form, then click **Create / Modify** to open the full-screen visual studio.")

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
        layouts = (sb.table("ll_form_layouts").select("layout_id, target_page, form_name, form_mode, target_table, is_published, layout_json")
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

        b1, b2, b3, _b4 = st.columns([1.5, 1.3, 1.3, 3])
        if b1.button("🛠️ Create / Modify", type="primary", key="fb_open_btn"):
            t_label = t_names[tid] if user.get("role") == "super_admin" else f"{own.get('company_name') or tid} ({tid})"
            base = {"tenant_id": tid, "tenant_label": t_label, "module": module}

            if sel == NEW_FORM:
                taken = {n.lower() for n in list(builtin) + list(mod_layouts)}
                if not new_name:
                    st.error("Enter a New Form Name.")
                elif new_name.lower() in taken:
                    st.error(f"A form named '{new_name}' already exists in {module}.")
                else:
                    _open_studio({**base, "form_name": new_name, "form_mode": "new", "table": None, "locked_table": False}, [])
            else:
                kind, name = sel.split("::", 1)
                lay = mod_layouts.get(name) or {}
                lj = lay.get("layout_json") or {}
                fields = lj.get("fields", [])
                if kind == "B":
                    tbl = builtin[name][0]
                    if not fields:
                        fields = [_new_field(c) for c in core_columns(sb, tid, tbl)]
                    _open_studio({**base, "form_name": name, "form_mode": "existing", "table": tbl,
                                  "locked_table": True}, fields, lj.get("settings"))
                else:
                    _open_studio({**base, "form_name": name, "form_mode": "new", "table": lay.get("target_table"),
                                  "locked_table": False}, fields, lj.get("settings"))

        if sel != NEW_FORM:
            _, sel_name = sel.split("::", 1)
            existing_lay = mod_layouts.get(sel_name)
            if existing_lay:
                if existing_lay.get("is_published") and b2.button("⏸️ Unpublish", key="fb_unpub_btn"):
                    sb.table("ll_form_layouts").update({"is_published": False}).eq("layout_id", existing_lay["layout_id"]).execute()
                    published_layouts.clear()
                    st.success(f"Unpublished '{sel_name}'.")
                    st.rerun()
                if b3.button("🗑️ Delete Layout", key="fb_del_btn"):
                    sb.table("ll_form_layouts").delete().eq("layout_id", existing_lay["layout_id"]).execute()
                    published_layouts.clear()
                    st.success(f"Removed '{sel_name}' layout.")
                    st.rerun()

    with st.expander("🧩 Legacy Custom Fields (ll_custom_fields)", expanded=False):
        render_custom_field_builder(tid, user["login_id"], True)
def _render_studio(sb, user: dict, ctx: dict):
    st.markdown(
        "<style>[data-testid='stSidebar']{display:none!important;}"
        ".block-container{max-width:98%!important;padding-top:1rem!important;}</style>",
        unsafe_allow_html=True,
    )
    h1, h2, h3, h4 = st.columns([1.4, 4.2, 1.0, 1.0])
    if h1.button("← Back to Form Selector", key="fb_back"):
        st.session_state["fb_studio_open"] = False
        st.rerun()
    mode = "Extends built-in form" if ctx["form_mode"] == "existing" else "New standalone form"
    t_disp = ctx.get("tenant_label") or ctx["tenant_id"]
    h2.markdown(f"**Tenant:** `{t_disp}` · **Module:** {ctx['module']} · "
                f"**Form:** {ctx['form_name']} · _{mode}_")

    if h3.button("👁️ Preview", key="fb_top_preview", use_container_width=True):
        st.session_state["fb_preview"] = not st.session_state.get("fb_preview", False)
    deploy_top = h4.button("🚀 Deploy", type="primary", key="fb_top_deploy", use_container_width=True)
    st.divider()

    col_left, col_right = st.columns([1.0, 2.8], gap="large")
    try:
        with col_left:
            table, available = _render_left_panel(sb, user, ctx)
        with col_right:
            _render_canvas(sb, user, ctx, table, available, deploy_top)
    except Exception as e:
        st.error(f"Form Builder tables are missing or unreachable ({e}). Run `{MIGRATION_FILE}` in Supabase.")


def _render_left_panel(sb, user: dict, ctx: dict) -> tuple[str, list[dict]]:
    tid = ctx["tenant_id"]
    st.markdown("#### 🗂️ Tables, Sections & Columns")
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
                         format_func=lambda t: f"🧩 {ct_names[t]} ({t})" if t in ct_names else t)

    if not ctx["locked_table"]:
        with st.expander("➕ New Table (No-SQL)", expanded=False):
            disp = st.text_input("Display Name", key="fb_nt_name", placeholder="e.g., Vendor Onboarding")
            slug = f"custom_{slugify(disp)}" if slugify(disp) else ""
            st.caption(f"Table key: `{slug or 'custom_…'}`")
            if st.button("Create Table", key="fb_nt_btn"):
                if not slug:
                    st.error("Enter a Display Name.")
                elif slug in ct_names:
                    st.error(f"`{slug}` already exists.")
                else:
                    sb.table("ll_tenant_custom_tables").insert({
                        "tenant_id": tid, "table_name": slug, "display_name": disp.strip(), "created_by": user["login_id"],
                    }).execute()
                    _on_table_change()
                    st.session_state["fb_table_pending"] = slug
                    st.rerun()

    with st.expander("📌 Add Section Header", expanded=False):
        sec_t = st.text_input("Section Title", key="fb_sec_t", placeholder="e.g., Commercial Terms")
        sec_s = st.text_input("Subtitle (Optional)", key="fb_sec_s", placeholder="Brief guidance for users")
        if st.button("Add Section to Canvas", key="fb_sec_btn"):
            if not sec_t.strip():
                st.error("Enter a Section Title.")
            else:
                _add_section(sec_t, sec_s)
                st.rerun()

    cols = (core_columns(sb, tid, table) if table in CORE_TABLES else []) + custom_columns(sb, tid, table)
    on_canvas = {f["field_key"] for f in st.session_state.get("fb_canvas", [])}
    st.markdown("**Available Columns**")
    if not cols:
        st.caption("No columns yet — add one below.")
    for c in cols:
        r1, r2 = st.columns([5, 1])
        r1.markdown(f"{'🔹' if c['source'] == 'core' else '🧩'} **{c['label']}** · `{c['field_key']}` · _{c['data_type']}_")
        r2.button("➕", key=f"fb_add_{c['field_key']}", disabled=c["field_key"] in on_canvas,
                  on_click=_add_to_canvas, args=(c,), help="Add to canvas")

    with st.expander("➕ Add Column to Table", expanded=False):
        c_label = st.text_input("Column Label", key="fb_nc_label", placeholder="e.g., Client PO Number")
        c_key = slugify(c_label)
        st.caption(f"Field key: `{c_key or '…'}`")
        c_type = st.selectbox("Data Type", DATA_TYPES, key="fb_nc_type")
        c_opts = ""
        if c_type in ("dropdown", "user_lookup"):
            c_opts = st.text_input(
                "Options", key="fb_nc_opts", value="@ALL_USERS" if c_type == "user_lookup" else "",
                help="Comma-separated values, or: " + ", ".join(f"{k} ({v})" for k, v in LOOKUPS.items()),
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
                st.rerun()
    return table, cols
def _render_canvas(sb, user: dict, ctx: dict, table: str, available: list[dict], deploy_top: bool):
    st.markdown("#### 🧾 Visual 2-Column Form Canvas")
    canvas = st.session_state.setdefault("fb_canvas", [])
    settings = st.session_state.setdefault("fb_settings", {
        "submit_label": "💾 Save & Submit", "secondary_button": "None",
        "success_message": "Saved successfully!", "allowed_roles": ["All Roles"],
    })
    avail_by_key = {c["field_key"]: c for c in available}
    canvas[:] = [f for f in canvas if f.get("item_type") == "section" or f["field_key"] in avail_by_key]

    with st.expander("🔘 Form Action Buttons & Access Settings", expanded=False):
        l1, i1, l2, i2 = form_row_2col()
        field_label(l1, "Primary Button Label")
        settings["submit_label"] = i1.text_input("Primary Button", value=settings["submit_label"], key="fbs_sub", label_visibility="collapsed") or "💾 Save & Submit"
        field_label(l2, "Secondary Button")
        sec_opts = ["None", "Save & Add Another", "Save as Draft"]
        settings["secondary_button"] = i2.selectbox("Secondary Button", sec_opts, index=sec_opts.index(settings.get("secondary_button", "None")), key="fbs_sec", label_visibility="collapsed")
        l3, i3, l4, i4 = form_row_2col()
        field_label(l3, "Success Message")
        settings["success_message"] = i3.text_input("Success Message", value=settings["success_message"], key="fbs_msg", label_visibility="collapsed")
        field_label(l4, "Allowed Roles")
        settings["allowed_roles"] = i4.multiselect("Allowed Roles", ROLE_CHOICES, default=settings.get("allowed_roles") or ["All Roles"], key="fbs_roles", label_visibility="collapsed")

    if not canvas:
        st.info("Canvas is empty. Click **➕** next to any column (or **📌 Add Section Header**) on the left to build your 2-column form.")

    idx = 0
    while idx < len(canvas):
        item = canvas[idx]
        if item.get("item_type") == "section":
            with st.container(border=True):
                s1, s2, s3, s4 = st.columns([5, 0.7, 0.7, 0.7])
                item["label"] = s1.text_input("Section Title", value=item["label"], key=f"fbf_{item['field_key']}_lbl", label_visibility="collapsed")
                s2.button("▲", key=f"fbf_{item['field_key']}_up", disabled=idx == 0, on_click=_move, args=(idx, -1))
                s3.button("▼", key=f"fbf_{item['field_key']}_dn", disabled=idx == len(canvas) - 1, on_click=_move, args=(idx, 1))
                s4.button("✕", key=f"fbf_{item['field_key']}_rm", on_click=_remove, args=(item["field_key"],))
            idx += 1
            continue

        pair = [(idx, item)]
        if not item.get("full_width") and idx + 1 < len(canvas) and canvas[idx + 1].get("item_type") != "section" and not canvas[idx + 1].get("full_width"):
            pair.append((idx + 1, canvas[idx + 1]))

        cols_ui = st.columns(1 if item.get("full_width") else 2, gap="medium")
        for col_slot, (pos, f) in enumerate(pair):
            k = f["field_key"]
            with cols_ui[col_slot].container(border=True):
                t1, t2, t3, t4 = st.columns([4.5, 0.7, 0.7, 0.7])
                t1.markdown(f"**{pos + 1}. `{k}`** · _{f['data_type']}_")
                t2.button("▲", key=f"fbf_{k}_up", disabled=pos == 0, on_click=_move, args=(pos, -1))
                t3.button("▼", key=f"fbf_{k}_dn", disabled=pos == len(canvas) - 1, on_click=_move, args=(pos, 1))
                t4.button("✕", key=f"fbf_{k}_rm", on_click=_remove, args=(k,))
                c1, c2 = st.columns(2)
                f["label"] = c1.text_input("Label", value=f["label"], key=f"fbf_{k}_label") or humanize(k)
                f["placeholder"] = c2.text_input("Placeholder / Help", value=str(f.get("placeholder") or ""), key=f"fbf_{k}_ph")
                o1, o2, o3 = st.columns([1.4, 1, 1])
                f["default"] = o1.text_input("Default", value=str(f.get("default") or ""), key=f"fbf_{k}_default")
                f["full_width"] = o2.checkbox("Full Width", value=bool(f.get("full_width")), key=f"fbf_{k}_fw")
                f["required"] = o3.checkbox("Required", value=bool(f.get("required")), key=f"fbf_{k}_req")
        idx += len(pair)

    st.divider()
    p1, p2, _p3 = st.columns([1.2, 1.4, 3])
    if p1.button("👁️ Preview Form", key="fb_preview_btn"):
        st.session_state["fb_preview"] = not st.session_state.get("fb_preview", False)
    deploy_bot = p2.button("🚀 Deploy to Module", type="primary", key="fb_deploy_btn")
    if deploy_top or deploy_bot:
        _deploy(sb, user, ctx, table, canvas, settings)

    if st.session_state.get("fb_preview") and canvas:
        st.markdown("##### 👁️ Live 2-Column ERP Form Preview")
        sig = hashlib.md5(repr([[f.get(p) for p in _FIELD_PROPS] for f in canvas]).encode()).hexdigest()[:10]
        with st.container(border=True):
            render_layout_fields(sb, ctx["tenant_id"], [dict(f) for f in canvas], key_prefix=f"fbp_{sig}")
            b1, b2, _b3 = st.columns([1.4, 1.6, 3])
            b1.button(settings["submit_label"], type="primary", disabled=True, key="fbp_btn_pri")
            if settings.get("secondary_button") != "None":
                b2.button(f"➕ {settings['secondary_button']}", disabled=True, key="fbp_btn_sec")


def _deploy(sb, user: dict, ctx: dict, table: str, canvas: list[dict], settings: dict):
    real_fields = [f for f in canvas if f.get("item_type") != "section"]
    if not real_fields:
        st.error("Add at least one data column to the canvas before deploying.")
        return
    fields = [{p: f.get(p) for p in _FIELD_PROPS} for f in canvas]
    sb.table("ll_form_layouts").upsert({
        "tenant_id": ctx["tenant_id"], "form_name": ctx["form_name"], "target_page": ctx["module"],
        "target_table": table, "form_mode": ctx["form_mode"],
        "layout_json": {"fields": fields, "settings": settings},
        "is_published": True, "created_by": user["login_id"], "updated_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="tenant_id,target_page,form_name").execute()
    published_layouts.clear()
    log_audit_event(ctx["tenant_id"], user["login_id"], "Platform Studio", "DEPLOY", f"{ctx['module']}/{ctx['form_name']}",
                    f"Deployed {len(real_fields)}-field form on {table}")
    where = (f"the built-in **{ctx['form_name']}** form" if ctx["form_mode"] == "existing"
             else f"**{ctx['module']} → 🧾 Custom Forms**")
    st.success(f"Deployed! Live in {where}.")
