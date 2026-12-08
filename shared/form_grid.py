import streamlit as st


def form_row_2col():
    """Returns 4 aligned slots: (lbl1, inp1, lbl2, inp2) for ERP inline-label 2-column forms."""
    c_l1, c_i1, _sp, c_l2, c_i2 = st.columns([1.2, 2.0, 0.25, 1.2, 2.0], gap="small")
    return c_l1, c_i1, c_l2, c_i2


def field_label(col, text: str):
    """Renders a vertically centered inline label beside its input widget."""
    col.markdown(
        f"<div style='padding-top:7px; font-weight:600; font-size:0.9rem; color:#1E293B;'>{text}</div>",
        unsafe_allow_html=True,
    )
