# core/ai_ingestor.py
import json
import streamlit as st
from google import genai
from google.genai import types


def _get_gemini_client():
    api_key = st.secrets.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not configured in Streamlit Secrets.")
    return genai.Client(api_key=api_key)


def extract_sow_terms_from_pdf(file_bytes: bytes, filename: str) -> dict:
    """Uses Gemini 2.5 Flash to extract structured SOW / Change Request fields from a PDF."""
    client = _get_gemini_client()
    mime = "application/pdf" if filename.lower().endswith(".pdf") else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    prompt = """
    Extract commercial & delivery terms from this Statement of Work (SOW) or Change Request document.
    Return ONLY valid JSON with these exact keys:
    - client_name (string)
    - project_name (string)
    - project_code (string, generate a short code like SOW-2026-01 if not explicitly stated)
    - billing_model (one of: "T&M", "Monthly Retainer", "Fixed Milestone")
    - currency (one of: "INR", "USD", "GBP", "EUR", "AED")
    - contract_value (number, numeric value only without symbols)
    - cap_hours (number, total contracted or monthly cap hours, 0 if not mentioned)
    - start_date (string in YYYY-MM-DD format, or empty string)
    - end_date (string in YYYY-MM-DD format, or empty string)
    - client_po_number (string, PO number if present else empty string)
    - pm_notes (string, concise 2-3 sentence summary of scope, milestones, and payment/overage terms)
    """

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=[
            types.Part.from_bytes(data=file_bytes, mime_type=mime),
            prompt,
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.1,
        ),
    )
    return json.loads(response.text)
def map_excel_columns_with_ai(uploaded_columns: list[str], target_columns: list[str]) -> dict:
    """Maps arbitrary spreadsheet column headers to LogicLedger's required target columns."""
    client = _get_gemini_client()
    prompt = f"""
    Map the uploaded spreadsheet columns to the closest matching target schema columns.
    Uploaded columns: {uploaded_columns}
    Target schema columns: {target_columns}
    Return ONLY a JSON object where each key is a target_column and its value is the matching uploaded_column (or null if no reasonable match exists).
    """
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.0,
        ),
    )
    return json.loads(response.text)


def generate_invoice_narrative(client_name: str, project_name: str, work_notes: list[str]) -> str:
    """Summarizes raw consultant timesheet notes into a clean executive invoice description."""
    clean_notes = [n.strip() for n in work_notes if n and str(n).strip()]
    if not clean_notes:
        return f"Professional consulting & engineering services delivered for {project_name}."
    client = _get_gemini_client()
    prompt = f"""
    Summarize these engineering/consulting work logs into 2 concise, client-ready bullet points for an official tax invoice.
    Client: {client_name} | Project: {project_name}
    Logs: {clean_notes[:40]}
    Keep it professional, factual, and under 45 words total.
    """
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.2),
    )
    return response.text.strip()
