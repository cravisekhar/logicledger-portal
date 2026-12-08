import streamlit as st
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart


def send_email(to_email: str, subject: str, html_body: str) -> tuple[bool, str]:
    """Sends an HTML email using SMTP settings in st.secrets."""
    if not to_email or "@" not in to_email:
        return False, "No valid email address provided."

    host = st.secrets.get("SMTP_HOST", "")
    port = int(st.secrets.get("SMTP_PORT", 587))
    user = st.secrets.get("SMTP_USER", "")
    pwd = st.secrets.get("SMTP_PASSWORD", "")

    if not host or not user or not pwd:
        return False, "SMTP settings not configured in Secrets yet."

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = f"LogicLedger Systems <{user}>"
        msg["To"] = to_email
        msg.attach(MIMEText(html_body, "html"))

        with smtplib.SMTP(host, port, timeout=15) as server:
            server.starttls()
            server.login(user, pwd)
            server.sendmail(user, [to_email], msg.as_string())
        return True, "Email sent successfully."
    except Exception as e:
        return False, str(e)


def send_welcome_credentials(to_email: str, full_name: str, login_id: str, temp_password: str, role: str):
    portal_url = st.secrets.get("PORTAL_URL", "https://logicledgersystems.com")
    subject = "Welcome to LogicLedger Systems — Your Workspace Credentials"
    html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 560px; margin: auto; border: 1px solid #E2E8F0; border-radius: 10px; overflow: hidden;">
        <div style="background: #090D16; padding: 20px 24px; border-bottom: 4px solid #10B981;">
            <h2 style="color: #FFFFFF; margin: 0;">LogicLedger Systems</h2>
            <p style="color: #94A3B8; margin: 4px 0 0 0; font-size: 13px;">Revenue Operations &amp; Executive Intelligence Portal</p>
        </div>
        <div style="padding: 24px; color: #1E293B; line-height: 1.6;">
            <p>Hi <strong>{full_name}</strong>,</p>
            <p>Your <strong>{role.upper()}</strong> workspace on LogicLedger Systems has been created. Use the temporary credentials below to sign in:</p>
            <div style="background: #F8FAFC; border: 1px solid #CBD5E1; border-radius: 8px; padding: 14px 18px; margin: 16px 0;">
                <p style="margin: 4px 0;"><strong>Portal Link:</strong> <a href="{portal_url}">{portal_url}</a></p>
                <p style="margin: 4px 0;"><strong>Login ID:</strong> {login_id}</p>
                <p style="margin: 4px 0;"><strong>Temporary Password:</strong> {temp_password}</p>
            </div>
            <p>For your security, you will be prompted to <strong>reset your password immediately</strong> upon your first login.</p>
            <p style="margin-top: 20px;">Best regards,<br><strong>LogicLedger Systems Team</strong></p>
        </div>
    </div>
    """
    return send_email(to_email, subject, html)


def send_password_reset_otp(to_email: str, full_name: str, otp_code: str):
    subject = f"LogicLedger Systems — Password Reset Code ({otp_code})"
    html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 520px; margin: auto; border: 1px solid #E2E8F0; border-radius: 10px; padding: 24px;">
        <h3 style="color: #090D16; margin-top: 0;">Password Reset Verification</h3>
        <p>Hi <strong>{full_name}</strong>,</p>
        <p>Use the 6-digit verification code below to reset your LogicLedger workspace password:</p>
        <div style="background: #ECFDF5; border: 1px solid #10B981; border-radius: 8px; padding: 14px; text-align: center; font-size: 24px; font-weight: bold; letter-spacing: 4px; color: #065F46; margin: 16px 0;">
            {otp_code}
        </div>
        <p style="font-size: 13px; color: #64748B;">If you did not request a password reset, you can safely ignore this email.</p>
    </div>
    """
    return send_email(to_email, subject, html)

def send_timesheet_reminder(
    to_email: str,
    full_name: str,
    week_start_str: str,
    company_name: str = "LogicLedger Systems",
) -> tuple[bool, str]:
    """Sends an enterprise HTML reminder email for missing/unsubmitted weekly timesheets."""
    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    import streamlit as st

    try:
        host = st.secrets.get("SMTP_HOST", "")
        port = int(st.secrets.get("SMTP_PORT", 587))
        user = st.secrets.get("SMTP_USER", "")
        pwd = st.secrets.get("SMTP_PASSWORD", "")
        portal_url = st.secrets.get("PORTAL_URL", "https://logicledgersystems.com")

        if not all([host, user, pwd, to_email]):
            return False, "SMTP secrets or recipient email missing."

        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"[{company_name}] Action Required: Timesheet Due for Week of {week_start_str}"
        msg["From"] = f"{company_name} Ops <{user}>"
        msg["To"] = to_email

        html = f"""
        <div style="font-family:Segoe UI,Arial,sans-serif;max-width:560px;margin:auto;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;">
          <div style="background:#0f172a;color:#ffffff;padding:18px 24px;">
            <h2 style="margin:0;font-size:18px;">{company_name} — Timesheet Compliance</h2>
          </div>
          <div style="padding:24px;color:#1e293b;line-height:1.5;">
            <p>Hi <strong>{full_name}</strong>,</p>
            <p>Our records show your timesheet for the week starting <strong>{week_start_str}</strong> has not been submitted yet.</p>
            <p>Please log your project hours and submit for PM approval promptly so client billing and month-end close stay on schedule.</p>
            <div style="margin:24px 0;">
              <a href="{portal_url}" style="background:#059669;color:#ffffff;padding:12px 22px;text-decoration:none;border-radius:6px;font-weight:600;">
                Open Timesheet Portal
              </a>
            </div>
            <p style="font-size:12px;color:#64748b;">This is an automated compliance notice from {company_name}.</p>
          </div>
        </div>
        """
        msg.attach(MIMEText(html, "html"))

        with smtplib.SMTP(host, port, timeout=15) as server:
            server.starttls()
            server.login(user, pwd)
            server.sendmail(user, [to_email], msg.as_string())

        return True, "Reminder sent"
    except Exception as exc:
        return False, str(exc)

def send_invoice_email(
    to_email: str,
    client_name: str,
    invoice_number: str,
    total_str: str,
    due_date_str: str,
    pdf_bytes: bytes,
    company_name: str = "LogicLedger Systems",
) -> tuple[bool, str]:
    """Emails an official GST/LUT PDF Invoice attachment directly to a client."""
    from email.mime.application import MIMEApplication

    if not to_email or "@" not in to_email:
        return False, "Please enter a valid client email address."

    host = st.secrets.get("SMTP_HOST", "")
    port = int(st.secrets.get("SMTP_PORT", 587))
    user = st.secrets.get("SMTP_USER", "")
    pwd = st.secrets.get("SMTP_PASSWORD", "")
    portal_url = st.secrets.get("PORTAL_URL", "https://logicledgersystems.com")

    if not host or not user or not pwd:
        return False, "SMTP settings not configured in Secrets yet."

    try:
        msg = MIMEMultipart("mixed")
        msg["Subject"] = f"Invoice {invoice_number} from {company_name} ({total_str})"
        msg["From"] = f"{company_name} Billing <{user}>"
        msg["To"] = to_email

        html = f"""
        <div style="font-family: Segoe UI, Arial, sans-serif; max-width: 580px; margin: auto; border: 1px solid #E2E8F0; border-radius: 10px; overflow: hidden;">
            <div style="background: #0F172A; padding: 18px 24px; border-bottom: 4px solid #2563EB;">
                <h2 style="color: #FFFFFF; margin: 0;">{company_name}</h2>
                <p style="color: #94A3B8; margin: 4px 0 0 0; font-size: 13px;">Official Tax Invoice &amp; Statement</p>
            </div>
            <div style="padding: 24px; color: #1E293B; line-height: 1.6;">
                <p>Dear <strong>{client_name}</strong> Accounts Payable Team,</p>
                <p>Please find attached Tax Invoice <strong>{invoice_number}</strong> for <strong>{total_str}</strong>, due on <strong>{due_date_str}</strong>.</p>
                <div style="background: #F8FAFC; border: 1px solid #CBD5E1; border-radius: 8px; padding: 14px 18px; margin: 16px 0;">
                    <p style="margin: 4px 0;"><strong>Invoice Number:</strong> {invoice_number}</p>
                    <p style="margin: 4px 0;"><strong>Amount Due:</strong> {total_str}</p>
                    <p style="margin: 4px 0;"><strong>Due Date:</strong> {due_date_str}</p>
                </div>
                <p>You can also view verified timesheets and download invoices anytime in your <a href="{portal_url}">Client Portal</a>.</p>
                <p style="margin-top: 20px;">Best regards,<br><strong>{company_name} Finance Team</strong></p>
            </div>
        </div>
        """
        msg.attach(MIMEText(html, "html"))

        pdf_part = MIMEApplication(pdf_bytes, _subtype="pdf")
        pdf_part.add_header("Content-Disposition", "attachment", filename=f"{invoice_number}.pdf")
        msg.attach(pdf_part)

        with smtplib.SMTP(host, port, timeout=15) as server:
            server.starttls()
            server.login(user, pwd)
            server.sendmail(user, [to_email], msg.as_string())
        return True, f"Invoice {invoice_number} emailed to {to_email}!"
    except Exception as exc:
        return False, str(exc)
