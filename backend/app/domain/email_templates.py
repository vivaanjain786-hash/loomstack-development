# ruff: noqa: E501
"""Responsive, branded LoomStack ERP HTML + plain-text email templates.

Every interpolated value is strictly HTML-escaped to prevent XSS / HTML injection.
All 11 business and security notification templates share one responsive layout.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RenderedEmail:
    template_key: str
    subject: str
    text_body: str
    html_body: str


SUPPORTED_EMAIL_TEMPLATES = (
    "email_verification_otp",
    "customer_welcome",
    "customer_invitation",
    "password_reset",
    "sales_invoice",
    "payment_receipt",
    "payment_reminder",
    "order_confirmation",
    "dispatch_notification",
    "credit_debit_note",
    "account_statement",
)


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _layout(
    *,
    company_name: str,
    headline: str,
    preheader: str,
    body_html: str,
    footer_note: str,
) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(headline)}</title>
</head>
<body style="margin:0;padding:0;background:#f4f6fa;font-family:Arial,Helvetica,sans-serif;color:#1e293b;">
  <span style="display:none;max-height:0;overflow:hidden;opacity:0;">{_esc(preheader)}</span>
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f4f6fa;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;background:#ffffff;border-radius:14px;overflow:hidden;border:1px solid #e2e8f0;">
          <tr>
            <td style="background:linear-gradient(135deg,#1b365d,#0e7c7b);padding:24px 28px;color:#ffffff;">
              <div style="font-size:12px;letter-spacing:1.2px;text-transform:uppercase;opacity:0.85;">{_esc(company_name)}</div>
              <h1 style="margin:6px 0 0;font-size:22px;line-height:1.3;font-weight:700;">{_esc(headline)}</h1>
            </td>
          </tr>
          <tr>
            <td style="padding:26px 28px;font-size:15px;line-height:1.6;color:#334155;">
              {body_html}
            </td>
          </tr>
          <tr>
            <td style="padding:18px 28px;background:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;line-height:1.5;color:#64748b;">
              {_esc(footer_note)}<br>
              Sent securely via LoomStack ERP on behalf of {_esc(company_name)}.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _detail_table(rows: list[tuple[str, Any]]) -> str:
    trs = "".join(
        f'<tr>'
        f'<td style="padding:8px 10px;border-bottom:1px solid #e2e8f0;color:#64748b;font-size:13px;">{_esc(k)}</td>'
        f'<td style="padding:8px 10px;border-bottom:1px solid #e2e8f0;color:#0f172a;font-size:13px;font-weight:600;text-align:right;">{_esc(v)}</td>'
        f'</tr>'
        for k, v in rows
        if v is not None and str(v).strip() != ""
    )
    return f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin:16px 0;border:1px solid #e2e8f0;border-radius:8px;border-collapse:collapse;">{trs}</table>'


def _otp_block(code: str, expiry_minutes: int) -> str:
    return (
        '<div style="margin:20px 0;padding:18px;background:#f1f5f9;border:1px dashed #0e7c7b;'
        'border-radius:10px;text-align:center;">'
        '<div style="font-size:12px;color:#475569;text-transform:uppercase;letter-spacing:1px;">'
        'One-Time Verification Code</div>'
        f'<div style="margin-top:8px;font-size:32px;font-weight:700;letter-spacing:8px;color:#1b365d;font-family:Consolas,monospace;">{_esc(code)}</div>'
        f'<div style="margin-top:8px;font-size:12px;color:#64748b;">Expires in {int(expiry_minutes)} minutes · Do not share this code</div>'
        '</div>'
    )


def render_email_template(
    template_key: str,
    context: dict[str, Any],
    *,
    company_name: str = "Meghaji & Co.",
) -> RenderedEmail:
    key = str(template_key).strip().lower()
    if key not in SUPPORTED_EMAIL_TEMPLATES:
        raise ValueError(f"Unsupported email template: {template_key!r}")

    name = str(context.get("recipient_name") or "Valued Customer").strip()

    if key == "email_verification_otp":
        otp = str(context["otp_code"])
        mins = int(context.get("expiry_minutes", 5))
        subject = f"{company_name} — Verify your email address"
        text = (
            f"Hello {name},\n\n"
            f"Your LoomStack email verification code is: {otp}\n\n"
            f"This code expires in {mins} minutes. Do not share it with anyone.\n"
            f"If you did not request this, you can safely ignore this email.\n\n"
            f"— {company_name}"
        )
        body = (
            f"<p>Hello {_esc(name)},</p>"
            f"<p>Enter the 6-digit code below to verify your email address for <strong>{_esc(company_name)}</strong>.</p>"
            + _otp_block(otp, mins)
            + "<p style='font-size:13px;color:#64748b;'>If you did not request this verification, please ignore this message.</p>"
        )
        return RenderedEmail(
            key,
            subject,
            text,
            _layout(
                company_name=company_name,
                headline="Verify your email",
                preheader=f"Your verification code expires in {mins} minutes.",
                body_html=body,
                footer_note="For your security, LoomStack staff will never ask for your verification code.",
            ),
        )

    if key == "password_reset":
        otp = str(context["otp_code"])
        mins = int(context.get("expiry_minutes", 5))
        subject = f"{company_name} — Password reset code"
        text = (
            f"Hello {name},\n\n"
            f"Your password reset verification code is: {otp}\n\n"
            f"This code expires in {mins} minutes. All active sessions will be signed out "
            f"after your password is updated.\n"
            f"If you did not request a reset, ignore this email — your password remains unchanged.\n\n"
            f"— {company_name}"
        )
        body = (
            f"<p>Hello {_esc(name)},</p>"
            "<p>Use the one-time code below to reset your LoomStack password.</p>"
            + _otp_block(otp, mins)
            + "<p style='font-size:13px;color:#64748b;'>After resetting, all previous sessions will be revoked automatically.</p>"
        )
        return RenderedEmail(
            key,
            subject,
            text,
            _layout(
                company_name=company_name,
                headline="Password reset request",
                preheader="Use this 6-digit code to reset your password.",
                body_html=body,
                footer_note="If you did not request a password reset, no action is required.",
            ),
        )

    if key == "customer_welcome":
        subject = f"Welcome to {company_name} on LoomStack"
        text = (
            f"Hello {name},\n\n"
            f"Welcome to {company_name}! Your customer portal profile is ready for onboarding.\n"
            "Please verify your email, mobile number, and authenticator MFA to unlock full portal access.\n\n"
            f"— {company_name}"
        )
        body = (
            f"<p>Hello {_esc(name)},</p>"
            f"<p>Welcome to <strong>{_esc(company_name)}</strong>. Your LoomStack account has been created.</p>"
            "<p>Complete email verification, mobile verification, and MFA setup to access your orders, invoices, and statements securely.</p>"
        )
        return RenderedEmail(
            key,
            subject,
            text,
            _layout(
                company_name=company_name,
                headline="Welcome to LoomStack",
                preheader=f"Your {company_name} portal account is ready.",
                body_html=body,
                footer_note="Reach out to our team if you need assistance activating your account.",
            ),
        )

    if key == "customer_invitation":
        code = str(context.get("claim_token", ""))
        expires = str(context.get("expires_at", ""))
        subject = f"Invitation to join {company_name} Customer Portal"
        text = (
            f"Hello {name},\n\n"
            f"You have been invited to activate your {company_name} customer portal account.\n"
            f"Invitation code: {code}\n"
            f"Expires: {expires}\n\n"
            "Sign in or register in the LoomStack app, verify your email and mobile number, "
            "then enter this single-use code.\n\n"
            f"— {company_name}"
        )
        body = (
            f"<p>Hello {_esc(name)},</p>"
            f"<p>You have been invited to link your existing customer account with <strong>{_esc(company_name)}</strong>.</p>"
            + _detail_table([("Single-use code", code), ("Expires", expires)])
            + "<p>Open the LoomStack app, verify your email and mobile number, then claim your account using the code above.</p>"
        )
        return RenderedEmail(
            key,
            subject,
            text,
            _layout(
                company_name=company_name,
                headline="Customer portal invitation",
                preheader=f"Activate your {company_name} portal access.",
                body_html=body,
                footer_note="This single-use invitation code is strictly confidential.",
            ),
        )

    if key == "sales_invoice":
        inv_no = context.get("invoice_number", "")
        rows = [
            ("Invoice number", inv_no),
            ("Issue date", context.get("issue_date")),
            ("Due date", context.get("due_date")),
            ("Taxable amount", f"₹{context.get('taxable_total', '0.00')}"),
            ("GST total", f"₹{context.get('tax_total', '0.00')}"),
            ("Grand total", f"₹{context.get('grand_total', '0.00')}"),
        ]
        subject = f"{company_name} — Sales Invoice {inv_no}"
        text = f"Hello {name},\n\nInvoice {inv_no} has been issued.\n" + "\n".join(
            f"{k}: {v}" for k, v in rows if v
        )
        body = f"<p>Hello {_esc(name)},</p><p>Please find the summary for your sales invoice below.</p>" + _detail_table(rows)
        return RenderedEmail(
            key,
            subject,
            text,
            _layout(
                company_name=company_name,
                headline=f"Sales Invoice {inv_no}",
                preheader=f"Invoice {inv_no} total ₹{context.get('grand_total', '0.00')}",
                body_html=body,
                footer_note="This is an automated notification generated from approved accounting records.",
            ),
        )

    if key == "payment_receipt":
        ref = context.get("receipt_reference", "")
        rows = [
            ("Receipt reference", ref),
            ("Payment date", context.get("receipt_date")),
            ("Amount received", f"₹{context.get('amount', '0.00')}"),
            ("Payment mode", context.get("payment_mode")),
            ("Applied invoices", context.get("allocated_invoices")),
        ]
        subject = f"{company_name} — Payment Receipt {ref}"
        text = f"Hello {name},\n\nThank you for your payment.\n" + "\n".join(
            f"{k}: {v}" for k, v in rows if v
        )
        body = f"<p>Hello {_esc(name)},</p><p>Thank you — we have recorded your payment with the details below.</p>" + _detail_table(rows)
        return RenderedEmail(
            key,
            subject,
            text,
            _layout(
                company_name=company_name,
                headline="Payment received",
                preheader=f"Receipt {ref} for ₹{context.get('amount', '0.00')}",
                body_html=body,
                footer_note="Please quote the receipt reference for any reconciliation queries.",
            ),
        )

    if key == "payment_reminder":
        inv_no = context.get("invoice_number", "")
        rows = [
            ("Invoice number", inv_no),
            ("Due date", context.get("due_date")),
            ("Outstanding balance", f"₹{context.get('outstanding_amount', '0.00')}"),
            ("Days overdue", context.get("days_overdue")),
        ]
        subject = f"{company_name} — Payment reminder for Invoice {inv_no}"
        text = f"Hello {name},\n\nFriendly payment reminder:\n" + "\n".join(
            f"{k}: {v}" for k, v in rows if v
        )
        body = f"<p>Hello {_esc(name)},</p><p>This is a friendly reminder regarding the outstanding invoice below. Please disregard if already settled.</p>" + _detail_table(rows)
        return RenderedEmail(
            key,
            subject,
            text,
            _layout(
                company_name=company_name,
                headline="Payment reminder",
                preheader=f"Outstanding balance ₹{context.get('outstanding_amount', '0.00')}",
                body_html=body,
                footer_note="Kindly share payment advice once remitted.",
            ),
        )

    if key == "order_confirmation":
        order_no = context.get("order_number", "")
        rows = [
            ("Order number", order_no),
            ("Order date", context.get("order_date")),
            ("Total items", context.get("item_count")),
            ("Estimated value", f"₹{context.get('total_value', '0.00')}"),
            ("Expected dispatch", context.get("expected_dispatch_date")),
        ]
        subject = f"{company_name} — Order Confirmation {order_no}"
        text = f"Hello {name},\n\nYour order {order_no} is confirmed.\n" + "\n".join(
            f"{k}: {v}" for k, v in rows if v
        )
        body = f"<p>Hello {_esc(name)},</p><p>Your sales order has been confirmed and scheduled for processing.</p>" + _detail_table(rows)
        return RenderedEmail(
            key,
            subject,
            text,
            _layout(
                company_name=company_name,
                headline=f"Order confirmed: {order_no}",
                preheader=f"Order {order_no} confirmed by {company_name}.",
                body_html=body,
                footer_note="We will notify you again once your consignment is dispatched.",
            ),
        )

    if key == "dispatch_notification":
        disp_no = context.get("dispatch_number", "")
        rows = [
            ("Dispatch reference", disp_no),
            ("Dispatch date", context.get("dispatch_date")),
            ("Transporter", context.get("transporter_name")),
            ("LR / Docket number", context.get("lr_number")),
            ("Packages / Bales", context.get("package_count")),
            ("Order reference", context.get("order_number")),
        ]
        subject = f"{company_name} — Dispatch Update {disp_no}"
        text = f"Hello {name},\n\nYour consignment has been dispatched.\n" + "\n".join(
            f"{k}: {v}" for k, v in rows if v
        )
        body = f"<p>Hello {_esc(name)},</p><p>Your order has been dispatched with the transport details below.</p>" + _detail_table(rows)
        return RenderedEmail(
            key,
            subject,
            text,
            _layout(
                company_name=company_name,
                headline="Order dispatched",
                preheader=f"LR / Docket: {context.get('lr_number', '')}",
                body_html=body,
                footer_note="Inspect packages upon receipt and report any transit discrepancy promptly.",
            ),
        )

    if key == "credit_debit_note":
        note_no = context.get("note_number", "")
        note_type = str(context.get("note_type", "CREDIT_NOTE")).replace("_", " ").title()
        rows = [
            ("Note type", note_type),
            ("Note number", note_no),
            ("Date", context.get("note_date")),
            ("Linked invoice", context.get("invoice_number")),
            ("Reason", context.get("reason")),
            ("Total amount", f"₹{context.get('grand_total', '0.00')}"),
        ]
        subject = f"{company_name} — {note_type} {note_no}"
        text = f"Hello {name},\n\n{note_type} {note_no} has been approved.\n" + "\n".join(
            f"{k}: {v}" for k, v in rows if v
        )
        body = f"<p>Hello {_esc(name)},</p><p>An approved { _esc(note_type.lower()) } has been posted to your account.</p>" + _detail_table(rows)
        return RenderedEmail(
            key,
            subject,
            text,
            _layout(
                company_name=company_name,
                headline=f"{note_type}: {note_no}",
                preheader=f"{note_type} {note_no} for ₹{context.get('grand_total', '0.00')}",
                body_html=body,
                footer_note="Generated from approved canonical accounting entries.",
            ),
        )

    # account_statement
    period = str(context.get("period_label") or "Current Period")
    rows = [
        ("Statement period", period),
        ("Opening balance", f"₹{context.get('opening_balance', '0.00')}"),
        ("Total debits (invoices)", f"₹{context.get('total_debits', '0.00')}"),
        ("Total credits (payments/notes)", f"₹{context.get('total_credits', '0.00')}"),
        ("Closing balance", f"₹{context.get('closing_balance', '0.00')}"),
    ]
    subject = f"{company_name} — Account Statement ({period})"
    text = f"Hello {name},\n\nAccount statement for {period}:\n" + "\n".join(
        f"{k}: {v}" for k, v in rows if v
    )
    body = f"<p>Hello {_esc(name)},</p><p>Here is the summary of your customer account statement for <strong>{_esc(period)}</strong>.</p>" + _detail_table(rows)
    return RenderedEmail(
        key,
        subject,
        text,
        _layout(
            company_name=company_name,
            headline="Customer account statement",
            preheader=f"Closing balance ₹{context.get('closing_balance', '0.00')}",
            body_html=body,
            footer_note="Please notify us within 7 days of any discrepancy in this statement.",
        ),
    )
