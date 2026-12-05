import streamlit as st
import pandas as pd
import io


def render_excel_io_bar(
    tab_key: str,
    template_columns: list,
    sample_row: dict,
    export_df: pd.DataFrame,
    file_prefix: str,
    on_import_callback
):
    """
    Renders a clean, standardized 3-action Excel bar for any operational tab:
    1. Download Blank Excel Template (with sample row)
    2. Upload & Bulk Import Filled Excel (.xlsx)
    3. Export Current Live Table to Excel (.xlsx)
    """
    with st.expander(f"📥📤 Bulk Excel Import & Export ({file_prefix})", expanded=False):
        c1, c2, c3 = st.columns([1.2, 2.2, 1.2])

        # 1. DOWNLOAD EXCEL TEMPLATE
        with c1:
            st.caption("Step 1: Get Template")
            tmpl_df = pd.DataFrame([sample_row], columns=template_columns)
            buf_tmpl = io.BytesIO()
            with pd.ExcelWriter(buf_tmpl, engine="openpyxl") as writer:
                tmpl_df.to_excel(writer, sheet_name="Template", index=False)

            st.download_button(
                label="📄 Download Template",
                data=buf_tmpl.getvalue(),
                file_name=f"{file_prefix}_Template.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
                key=f"dl_tmpl_{tab_key}"
            )

        # 2. BULK IMPORT FILLED EXCEL
        with c2:
            st.caption("Step 2: Upload Filled Template (.xlsx)")
            up_file = st.file_uploader(
                "Upload Excel",
                type=["xlsx"],
                label_visibility="collapsed",
                key=f"up_xlsx_{tab_key}"
            )
            if up_file is not None:
                if st.button("⬆️ Import Rows Now", type="primary", use_container_width=True, key=f"btn_imp_{tab_key}"):
                    try:
                        df_in = pd.read_excel(up_file)
                        df_in.columns = [str(c).strip() for c in df_in.columns]
                        missing = [c for c in template_columns if c not in df_in.columns]
                        if missing:
                            st.error(f"Missing required columns in Excel: {', '.join(missing)}")
                        else:
                            df_in = df_in.dropna(how="all")
                            count = on_import_callback(df_in)
                            st.success(f"Successfully imported {count} rows!")
                            st.rerun()
                    except Exception as e:
                        st.error(f"Import failed: {e}")

        # 3. EXPORT FULL TABLE TO EXCEL
        with c3:
            st.caption("Step 3: Export Live Data")
            buf_exp = io.BytesIO()
            out_df = export_df if (export_df is not None and not export_df.empty) else pd.DataFrame(columns=template_columns)
            with pd.ExcelWriter(buf_exp, engine="openpyxl") as writer:
                out_df.to_excel(writer, sheet_name="Exported_Data", index=False)

            st.download_button(
                label="⬇️ Export Table (.xlsx)",
                data=buf_exp.getvalue(),
                file_name=f"{file_prefix}_Export.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
                key=f"dl_exp_{tab_key}"
            )
