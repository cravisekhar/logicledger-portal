import streamlit as st
import plotly.express as px
import pandas as pd
import json

import streamlit.components.v1 as components
try:
    import pygwalker as pyg
    PYGWALKER_AVAILABLE = True
except Exception as e:
    PYGWALKER_AVAILABLE = False
    PYGWALKER_ERR = str(e)



def render_custom_bi(df_billing: pd.DataFrame, df_timesheets: pd.DataFrame, is_admin: bool = False, locked_client: str = None):
    st.markdown("---")
    st.header("📈 Interactive BI & Custom Visualizations")

    dataset_choice = st.radio(
        "Select Data Source to Visualize:",
        ["Project Billing Summary", "Detailed Timesheet Log"],
        horizontal=True,
        key=f"ds_choice_{is_admin}"
    )
    active_df = df_billing.copy() if dataset_choice == "Project Billing Summary" else df_timesheets.copy()

    if is_admin:
        client_list = ["All Clients"] + sorted(active_df["Client_Name"].dropna().unique().tolist())
        selected_client = st.selectbox(
            "🔍 Admin Filter — Select Client to Inspect:",
            client_list,
            key="admin_bi_client_dropdown"
        )
        if selected_client != "All Clients":
            filtered_df = active_df[active_df["Client_Name"] == selected_client].copy()
        else:
            filtered_df = active_df.copy()
    else:
        selected_client = locked_client
        filtered_df = active_df[active_df["Client_Name"] == locked_client].copy()

    if filtered_df.empty:
        st.warning("No data records found for this selection.")
        return

    tab_builder, tab_explorer = st.tabs([
        "📊 My Custom Chart List",
        "🎨 Drag-and-Drop BI Canvas"
    ])

    with tab_builder:
        state_key = f"charts_{dataset_choice}_{selected_client}"
        if state_key not in st.session_state:
            st.session_state[state_key] = []

        numeric_cols = filtered_df.select_dtypes(include=["number"]).columns.tolist()
        all_cols = filtered_df.columns.tolist()

        with st.expander("➕ Add a New Chart to Your List", expanded=True):
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                chart_type = st.selectbox("Chart Type", ["Bar", "Line", "Pie", "Scatter"], key=f"ct_{state_key}")
            with c2:
                x_axis = st.selectbox("X-Axis (Category)", all_cols, key=f"x_{state_key}")
            with c3:
                y_axis = st.selectbox("Y-Axis (Number)", numeric_cols if numeric_cols else all_cols, key=f"y_{state_key}")
            with c4:
                color_by = st.selectbox("Color / Group By", ["None"] + all_cols, key=f"col_{state_key}")

            chart_title = st.text_input("Chart Title", value=f"{y_axis} by {x_axis}", key=f"title_{state_key}")

            if st.button("Add Chart to View", type="primary", key=f"add_{state_key}"):
                st.session_state[state_key].append({
                    "title": chart_title,
                    "type": chart_type,
                    "x": x_axis,
                    "y": y_axis,
                    "color": None if color_by == "None" else color_by
                })
                st.rerun()

        if st.session_state[state_key]:
            btn_col1, btn_col2 = st.columns([1, 4])
            with btn_col1:
                if st.button("🗑️ Clear Charts", key=f"clr_{state_key}"):
                    st.session_state[state_key] = []
                    st.rerun()
            with btn_col2:
                st.download_button(
                    label="💾 Save Chart Layout (.json)",
                    data=json.dumps(st.session_state[state_key], indent=2),
                    file_name=f"{selected_client}_charts.json",
                    mime="application/json",
                    key=f"dl_{state_key}"
                )

            cols = st.columns(2)
            for idx, cfg in enumerate(st.session_state[state_key]):
                with cols[idx % 2]:
                    st.markdown(f"**{cfg['title']}**")
                    if cfg["type"] == "Bar":
                        fig = px.bar(filtered_df, x=cfg["x"], y=cfg["y"], color=cfg["color"], barmode="group")
                    elif cfg["type"] == "Line":
                        fig = px.line(filtered_df, x=cfg["x"], y=cfg["y"], color=cfg["color"], markers=True)
                    elif cfg["type"] == "Pie":
                        fig = px.pie(filtered_df, names=cfg["x"], values=cfg["y"])
                    elif cfg["type"] == "Scatter":
                        fig = px.scatter(filtered_df, x=cfg["x"], y=cfg["y"], color=cfg["color"])

                    fig.update_layout(margin=dict(l=10, r=10, t=30, b=10), height=350)
                    st.plotly_chart(fig, use_container_width=True)
        else:
            st.caption("No custom charts added yet. Pick your columns above and click 'Add Chart to View'.")

       with tab_explorer:
        st.caption("Drag and drop columns onto X and Y axes to explore data like Tableau / Looker.")
        if PYGWALKER_AVAILABLE:
            pyg_html = pyg.to_html(filtered_df)
            components.html(pyg_html, height=850, scrolling=True)
        else:
            st.warning(f"Drag-and-drop canvas is unavailable ({PYGWALKER_ERR}). Use My Custom Chart List instead.")
