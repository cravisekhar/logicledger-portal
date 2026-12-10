import streamlit as st

def apply_worklenz_theme():
    """Applies a crisp Ant-Design / Worklenz-inspired Light Enterprise SaaS theme across all modules."""
    st.markdown(
        """
        <style>
        @import url('https://googleapis.com');

        /* 1. Global Typography & Canvas */
        html, body, [class*="css"] {
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif !important;
            color: #0F172A;
        }
        .stApp {
            background-color: #F4F6F9 !important;
        }
        .block-container {
            padding-top: 1.35rem !important;
            padding-bottom: 2rem !important;
            max-width: 1440px !important;
        }

        /* 2. Headings & Compact Vertical Rhythm */
        h1, h2, h3, h4 {
            color: #0F172A !important;
            font-weight: 600 !important;
            letter-spacing: -0.015em !important;
        }
        hr {
            margin: 0.85rem 0 !important;
            border-color: #E2E8F0 !important;
        }

        /* 3. Ant-Design KPI Metric Cards */
        [data-testid="stMetric"] {
            background: #FFFFFF !important;
            border: 1px solid #E2E8F0 !important;
            border-radius: 10px !important;
            padding: 14px 18px !important;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04) !important;
            transition: box-shadow 0.15s ease, border-color 0.15s ease;
        }
        [data-testid="stMetric"]:hover {
            border-color: #CBD5E1 !important;
            box-shadow: 0 4px 10px rgba(15, 23, 42, 0.06) !important;
        }
        [data-testid="stMetricLabel"] {
            font-size: 12px !important;
            font-weight: 600 !important;
            text-transform: uppercase !important;
            letter-spacing: 0.04em !important;
            color: #64748B !important;
        }
        [data-testid="stMetricValue"] {
            font-size: 22px !important;
            font-weight: 700 !important;
            color: #0F172A !important;
        }

        /* 4. Bordered Containers & Expanders (Worklenz Card Style) */
        [data-testid="stVerticalBlockBorderWrapper"] > div {
            background: #FFFFFF !important;
            border: 1px solid #E2E8F0 !important;
            border-radius: 10px !important;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03) !important;
        }
        [data-testid="stExpander"] {
            background: #FFFFFF !important;
            border: 1px solid #E2E8F0 !important;
            border-radius: 8px !important;
        }

        /* 5. Segmented Pill Tabs (Worklenz Style) */
        [data-baseweb="tab-list"] {
            background: #E2E8F0 !important;
            padding: 4px !important;
            border-radius: 8px !important;
            gap: 4px !important;
            width: fit-content !important;
            margin-bottom: 12px !important;
        }
        [data-baseweb="tab"] {
            border-radius: 6px !important;
            padding: 6px 14px !important;
            font-size: 13px !important;
            font-weight: 500 !important;
            color: #475569 !important;
            background: transparent !important;
            border: none !important;
        }
        [aria-selected="true"][data-baseweb="tab"] {
            background: #FFFFFF !important;
            color: #2563EB !important;
            font-weight: 600 !important;
            box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08) !important;
        }
        [data-baseweb="tab-highlight"] {
            display: none !important;
        }

        /* 6. Crisp Inputs, Buttons & Data Grids */
        .stButton > button[kind="primary"], [data-testid="stFormSubmitButton"] > button {
            background-color: #2563EB !important;
            border-color: #2563EB !important;
            color: #FFFFFF !important;
            border-radius: 7px !important;
            font-weight: 600 !important;
            font-size: 13px !important;
        }
        .stButton > button[kind="secondary"] {
            background-color: #FFFFFF !important;
            border: 1px solid #CBD5E1 !important;
            color: #0F172A !important;
            border-radius: 7px !important;
            font-weight: 500 !important;
            font-size: 13px !important;
        }
        [data-testid="stDataFrame"] {
            background: #FFFFFF !important;
            border: 1px solid #E2E8F0 !important;
            border-radius: 8px !important;
            overflow: hidden !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
