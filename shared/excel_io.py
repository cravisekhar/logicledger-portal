import streamlit as st
import pandas as pd
import io
from core.ai_ingestor import map_excel_columns_with_ai


def _read_uploaded_table(up_file) -> pd.DataFrame:
    if up_file.name.lower().endswith(".csv"):
        df = pd.read_csv(up_file)
    else:
        df = pd.read_excel(up_file)
    df.columns = [str(c).strip() for c in df.columns]
    return df.dropna(how="all")


def render_excel_io_bar(
    tab_key: str,
    template_columns: list,
    sample_row: dict,
    export_df: pd.DataFrame,
    file_prefix: str,
    on_import_callback
):
    """Renders 3-action Excel/CSV bar with automatic Gemini AI Column Auto-Mapping."""
    with st.expander(f"📥📤 Bulk Excel / CSV Import & Export ({file_prefix})", expanded=False):
        c1, c2, c3 = st.columns([1.2, 2.2, 1.2])

        with c1:
            st.caption("Step 1: Get Template")
            tmpl_df = pd.DataFrame([sample_row], columns=template_columns)
            buf_tmpl = io.BytesIO()
            with pd.ExcelWriter(buf_tmpl, engine="openpyxl") as writer:
                tmpl_df.to_excel(writer, sheet_name="Template", index=False)
            st.download_button(
                label="📄 Download Template", data=buf_tmpl.getvalue(),
                file_name=f"{file_prefix}_Template.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True, key=f"dl_tmpl_{tab_key}"
            )

        with c2:
            st.caption("Step 2: Upload Spreadsheet (.xlsx or .csv)")
            up_file = st.file_uploader("Upload Excel/CSV", type=["xlsx", "csv"], label_visibility="collapsed", key=f"up_xlsx_{tab_key}")
            map_state_key = f"ai_col_map_{tab_key}"

            if up_file is not None:
                df_in = _read_uploaded_table(up_file)
                missing = [c for c in template_columns if c not in df_in.columns]

                if not missing:
                    if st.button("⬆️ Import Rows Now", type="primary", use_container_width=True, key=f"btn_imp_{tab_key}"):
                        try:
                            count = on_import_callback(df_in)
                            st.success(f"Successfully imported {count} rows!")
                            st.rerun()
                        except Exception as e:
                            st.error(f"Import failed: {e}")
                else:
                    st.warning(f"Custom headers detected. Missing: {', '.join(missing)}")
                    if st.button("✨ Auto-Map Columns with Gemini AI", type="secondary", use_container_width=True, key=f"btn_aimap_{tab_key}"):
                        with st.spinner("Mapping columns with Gemini AI..."):
                            try:
                                st.session_state[map_state_key] = map_excel_columns_with_ai(list(df_in.columns), template_columns)
                            except Exception as e:
                                st.error(f"AI Mapping failed: {e}")

                    if map_state_key in st.session_state:
                        ai_map = st.session_state[map_state_key]
                        st.caption("Review & confirm AI column mapping:")
                        user_map = {}
                        src_opts = ["(Skip / Default)"] + list(df_in.columns)
                        for tgt in template_columns:
                            suggested = ai_map.get(tgt)
                            def_idx = src_opts.index(suggested) if suggested in src_opts else 0
                            picked = st.selectbox(f"`{tgt}` ←", src_opts, index=def_idx, key=f"map_{tab_key}_{tgt}")
                            if picked != "(Skip / Default)":
                                user_map[picked] = tgt

                        if st.button("✅ Confirm Mapping & Import", type="primary", use_container_width=True, key=f"btn_conf_imp_{tab_key}"):
                            try:
                                mapped_df = df_in.rename(columns=user_map)
                                for tgt in template_columns:
                                    if tgt not in mapped_df.columns:
                                        mapped_df[tgt] = sample_row.get(tgt, "")
                                count = on_import_callback(mapped_df)
                                st.session_state.pop(map_state_key, None)
                                st.success(f"Imported {count} rows using AI column mapping!")
                                st.rerun()
                            except Exception as e:
                                st.error(f"Import failed: {e}")

        with c3:
            st.caption("Step 3: Export Live Data")
            buf_exp = io.BytesIO()
            out_df = export_df if (export_df is not None and not export_df.empty) else pd.DataFrame(columns=template_columns)
            with pd.ExcelWriter(buf_exp, engine="openpyxl") as writer:
                out_df.to_excel(writer, sheet_name="Exported_Data", index=False)
            st.download_button(
                label="⬇️ Export Table (.xlsx)", data=buf_exp.getvalue(),
                file_name=f"{file_prefix}_Export.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True, key=f"dl_exp_{tab_key}"
            )
