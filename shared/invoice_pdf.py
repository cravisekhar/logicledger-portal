# shared/invoice_pdf.py
from fpdf import FPDF


def _safe_txt(val) -> str:
    """Sanitize text for Latin-1 FPDF rendering."""
    txt = str(val or "")
    replacements = {
        "₹": "INR ", "—": "-", "–": "-", "•": "*",
        "“": '"', "”": '"', "’": "'", "‘": "'"
    }
    for k, v in replacements.items():
        txt = txt.replace(k, v)
    return txt.encode("latin-1", "replace").decode("latin-1")


class LogicLedgerPDF(FPDF):
    def __init__(self, doc_title: str = "TAX INVOICE"):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.doc_title = _safe_txt(doc_title)
        self.set_auto_page_break(auto=True, margin=18)

    def header(self):
        self.set_fill_color(15, 23, 42)  # Dark slate header bar
        self.rect(0, 0, 210, 24, "F")
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 15)
        self.set_xy(14, 7)
        self.cell(110, 10, self.doc_title, ln=0)
        self.set_font("Helvetica", "", 9)
        self.set_text_color(52, 211, 153)
        self.cell(72, 10, "Powered by LogicLedger Systems", align="R", ln=1)
        self.ln(8)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(100, 116, 139)
        self.cell(0, 8, f"Computer-generated document | Page {self.page_no()}", align="C")


def generate_invoice_pdf_bytes(invoice: dict, lines: list[dict], seller: dict, project: dict) -> bytes:
    """Generates a downloadable PDF Invoice or Credit Note and returns raw bytes."""
    doc_type = invoice.get("doc_type", "Invoice")
    title = "CREDIT NOTE" if doc_type == "Credit Note" else "TAX INVOICE"
    pdf = LogicLedgerPDF(doc_title=title)
    pdf.add_page()

    # Seller & Invoice Metadata Block
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(105, 6, _safe_txt(seller.get("legal_name", "LogicLedger Systems")), ln=0)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(77, 6, _safe_txt(f"{doc_type} #: {invoice['invoice_number']}"), align="R", ln=1)

    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(71, 85, 105)
    pdf.cell(105, 5, _safe_txt(seller.get("address", "")), ln=0)
    pdf.cell(77, 5, _safe_txt(f"Date: {str(invoice['invoice_date'])[:10]}"), align="R", ln=1)

    gst_pan = f"GSTIN: {seller.get('gstin') or 'N/A'} | PAN: {seller.get('pan') or 'N/A'}"
    pdf.cell(105, 5, _safe_txt(gst_pan), ln=0)
    pdf.cell(77, 5, _safe_txt(f"Due Date: {str(invoice['due_date'])[:10]}"), align="R", ln=1)

    pdf.cell(105, 5, _safe_txt(f"Place of Supply: {invoice.get('client_state', 'Telangana')}"), ln=0)
    pdf.cell(77, 5, _safe_txt(f"Period: {str(invoice['billing_period_start'])[:10]} to {str(invoice['billing_period_end'])[:10]}"), align="R", ln=1)

    if invoice.get("ref_invoice_number"):
        pdf.set_text_color(185, 28, 28)
        pdf.cell(182, 5, _safe_txt(f"Against Original Invoice #: {invoice['ref_invoice_number']}"), align="R", ln=1)

    pdf.ln(4)
    pdf.set_draw_color(203, 213, 225)
    pdf.line(14, pdf.get_y(), 196, pdf.get_y())
    pdf.ln(4)

    # Bill To & Project Summary
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(95, 6, "BILL TO:", ln=0)
    pdf.cell(87, 6, "ENGAGEMENT / SOW DETAILS:", ln=1)

    pdf.set_font("Helvetica", "", 9)
    pdf.cell(95, 5, _safe_txt(invoice.get("client_name", "")), ln=0)
    pdf.cell(87, 5, _safe_txt(f"Project: {project.get('project_code', '')} - {project.get('project_name', '')}"), ln=1)

    pdf.cell(95, 5, _safe_txt(f"Client GSTIN: {invoice.get('client_gstin') or 'Unregistered / Export'}"), ln=0)
    pdf.cell(87, 5, _safe_txt(f"Billing Model: {project.get('billing_model', 'T&M')} | Tax: {invoice.get('tax_rule', '')}"), ln=1)
    pdf.ln(6)
    # Line Items Table Header
    curr = _safe_txt(invoice.get("currency", "INR"))
    pdf.set_fill_color(241, 245, 249)
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(86, 8, " Description", border=1, fill=True)
    pdf.cell(20, 8, "SAC", border=1, align="C", fill=True)
    pdf.cell(22, 8, "Qty / Hrs", border=1, align="R", fill=True)
    pdf.cell(26, 8, f"Rate ({curr})", border=1, align="R", fill=True)
    pdf.cell(28, 8, f"Amount ({curr})", border=1, align="R", fill=True, ln=1)

    # Line Items Rows
    pdf.set_font("Helvetica", "", 9)
    for ln_item in lines:
        desc = _safe_txt(ln_item.get("description", ""))[:48]
        sac = _safe_txt(ln_item.get("hsn_sac", "998314"))
        qty = float(ln_item.get("quantity_hrs") or 0)
        rate = float(ln_item.get("unit_rate") or 0)
        amt = float(ln_item.get("line_amount") or 0)

        pdf.cell(86, 7, f" {desc}", border=1)
        pdf.cell(20, 7, sac, border=1, align="C")
        pdf.cell(22, 7, f"{qty:,.2f}", border=1, align="R")
        pdf.cell(26, 7, f"{rate:,.2f}", border=1, align="R")
        pdf.cell(28, 7, f"{amt:,.2f}", border=1, align="R", ln=1)

    pdf.ln(4)

    # Totals Block (Right-Aligned)
    def _total_row(label: str, val: float, bold: bool = False):
        pdf.set_font("Helvetica", "B" if bold else "", 9.5 if bold else 9)
        pdf.cell(128, 6, "", ln=0)
        pdf.cell(26, 6, _safe_txt(label), align="R", ln=0)
        pdf.cell(28, 6, f"{curr} {val:,.2f}", align="R", ln=1)

    sub_plus_ovg = float(invoice.get("subtotal_amount") or 0) + float(invoice.get("overage_amount") or 0)
    _total_row("Taxable Subtotal:", sub_plus_ovg)

    cgst = float(invoice.get("cgst_amount") or 0)
    sgst = float(invoice.get("sgst_amount") or 0)
    igst = float(invoice.get("igst_amount") or 0)
    if cgst > 0:
        _total_row("CGST (9%):", cgst)
        _total_row("SGST (9%):", sgst)
    if igst > 0:
        _total_row("IGST (18%):", igst)

    pdf.set_draw_color(15, 23, 42)
    pdf.line(140, pdf.get_y(), 196, pdf.get_y())
    _total_row(f"Grand Total ({curr}):", float(invoice.get("total_amount") or 0), bold=True)

    if curr != "INR":
        fx = float(invoice.get("fx_rate_to_inr") or 1.0)
        inr_tot = float(invoice.get("inr_equivalent_total") or 0)
        pdf.set_font("Helvetica", "I", 8.5)
        pdf.cell(182, 5, _safe_txt(f"INR Equivalent (@ FX {fx:.4f}): INR {inr_tot:,.2f}"), align="R", ln=1)

    # Export LUT Declaration & Bank Details
    pdf.ln(6)
    if "LUT" in str(invoice.get("tax_rule", "")):
        lut_no = seller.get("lut_number") or "Applied / On File"
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(182, 5, _safe_txt(f"SUPPLY MEANT FOR EXPORT UNDER BOND / LETTER OF UNDERTAKING (LUT #: {lut_no}) WITHOUT PAYMENT OF IGST."), ln=1)
        pdf.ln(2)

    if invoice.get("notes"):
        pdf.set_font("Helvetica", "", 8.5)
        pdf.multi_cell(182, 5, _safe_txt(f"Notes: {invoice['notes']}"))
        pdf.ln(2)

    pdf.set_fill_color(248, 250, 252)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(182, 6, " Remittance & Bank Details:", border=1, fill=True, ln=1)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.multi_cell(182, 5, _safe_txt(seller.get("bank_details", "")), border=1)

    raw_out = pdf.output()
    return bytes(raw_out) if isinstance(raw_out, (bytes, bytearray)) else raw_out.encode("latin-1")
