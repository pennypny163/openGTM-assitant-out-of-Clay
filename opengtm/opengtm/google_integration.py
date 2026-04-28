"""
google_integration.py - Google Workspace integration (Calendar + Gmail + Sheets).

Provides:
  - Google Calendar: create outreach reminder events
  - Gmail: send/draft outreach emails
  - Google Sheets: read/write lead data (alternative to webhook sync)

Setup:
  1. Create a Google Cloud project at https://console.cloud.google.com
  2. Enable Calendar API, Gmail API, Sheets API
  3. Create OAuth 2.0 credentials (Desktop app)
  4. Download credentials.json to project root
  5. On first run, browser opens for OAuth consent -> token.json is saved

Environment variables:
  GOOGLE_CREDENTIALS_FILE - path to credentials.json (default: credentials.json)
  GOOGLE_TOKEN_FILE       - path to token.json (default: token.json)
"""

from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional

CREDENTIALS_FILE = os.environ.get("GOOGLE_CREDENTIALS_FILE", "credentials.json")
TOKEN_FILE = os.environ.get("GOOGLE_TOKEN_FILE", "token.json")

# Scopes required for full integration
SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/spreadsheets",
]


def _get_credentials():
    """
    Get or refresh Google OAuth2 credentials.
    Opens browser for consent on first run.
    """
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds = None

    if Path(TOKEN_FILE).exists():
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not Path(CREDENTIALS_FILE).exists():
                raise FileNotFoundError(
                    f"Google credentials file not found: {CREDENTIALS_FILE}\n"
                    "Download it from Google Cloud Console -> APIs & Services -> Credentials\n"
                    "Create an OAuth 2.0 Client ID (Desktop app) and download the JSON."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, "w") as f:
            f.write(creds.to_json())

    return creds


def _build_service(api: str, version: str):
    """Build a Google API service client."""
    from googleapiclient.discovery import build
    creds = _get_credentials()
    return build(api, version, credentials=creds)


# =========================================================================
# Google Calendar Integration
# =========================================================================

def create_outreach_event(
    lead: dict,
    touch_number: int = 1,
    event_date: Optional[str] = None,
    duration_minutes: int = 15,
    calendar_id: str = "primary",
) -> dict:
    """
    Create a Google Calendar event for an outreach touch.

    Args:
        lead: Lead dict with company, domain, contact_name, messages, etc.
        touch_number: Which touch (1-4) this event is for
        event_date: Date string YYYY-MM-DD (default: today)
        duration_minutes: Event duration in minutes (default: 15)
        calendar_id: Google Calendar ID (default: "primary")

    Returns:
        Created event dict from Google Calendar API
    """
    service = _build_service("calendar", "v3")

    company = lead.get("company", lead.get("domain", "Unknown"))
    contact = lead.get("contact_name", "")
    domain = lead.get("domain", "")
    tier = lead.get("qualification", {}).get("tier", "") if "qualification" in lead else lead.get("tier", "")
    score = lead.get("qualification", {}).get("score", "") if "qualification" in lead else lead.get("score", "")

    touch_labels = {
        1: "LinkedIn Connection Request",
        2: "Follow-up DM",
        3: "Peer Comparison Message",
        4: "Breakup Message",
    }
    touch_label = touch_labels.get(touch_number, f"Touch {touch_number}")

    # Get the message for this touch
    messages = lead.get("messages", {})
    msg_keys = {1: "connection_note", 2: "first_dm", 3: "followup", 4: "followup_2"}
    message_text = messages.get(msg_keys.get(touch_number, ""), "")

    # Build event
    if event_date:
        start_dt = datetime.strptime(event_date, "%Y-%m-%d").replace(hour=9, minute=0)
    else:
        start_dt = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)

    end_dt = start_dt + timedelta(minutes=duration_minutes)

    description = (
        f"🎯 Outreach Touch #{touch_number}: {touch_label}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Company: {company}\n"
        f"Domain: {domain}\n"
        f"Contact: {contact}\n"
        f"Tier: {tier.upper() if tier else 'N/A'} | Score: {score}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📝 Message to send:\n{message_text}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"LinkedIn: {lead.get('linkedin_url', 'N/A')}\n"
        f"Email: {lead.get('contact_email', 'N/A')}"
    )

    event = {
        "summary": f"[GTM] {touch_label} → {company}",
        "description": description,
        "start": {
            "dateTime": start_dt.isoformat(),
            "timeZone": "Asia/Shanghai",
        },
        "end": {
            "dateTime": end_dt.isoformat(),
            "timeZone": "Asia/Shanghai",
        },
        "reminders": {
            "useDefault": False,
            "overrides": [
                {"method": "popup", "minutes": 10},
            ],
        },
        "colorId": "11" if tier == "hot" else ("5" if tier == "warm" else "8"),
    }

    created = service.events().insert(calendarId=calendar_id, body=event).execute()
    return created


def schedule_outreach_sequence(
    leads: list[dict],
    start_date: Optional[str] = None,
    daily_limit: int = 20,
    calendar_id: str = "primary",
) -> list[dict]:
    """
    Schedule full outreach sequences for multiple leads on Google Calendar.

    Creates Touch 1 events spread across days (respecting daily_limit),
    then Touch 2/3/4 events at appropriate intervals.

    Args:
        leads: List of lead dicts (with messages)
        start_date: Start date YYYY-MM-DD (default: tomorrow)
        daily_limit: Max events per day (default: 20)
        calendar_id: Google Calendar ID

    Returns:
        List of created event dicts
    """
    if start_date:
        current_date = datetime.strptime(start_date, "%Y-%m-%d")
    else:
        current_date = datetime.now() + timedelta(days=1)

    created_events = []
    daily_count = 0

    for lead in leads:
        if daily_count >= daily_limit:
            current_date += timedelta(days=1)
            daily_count = 0

        # Touch 1: connection request
        date_str = current_date.strftime("%Y-%m-%d")
        try:
            evt = create_outreach_event(lead, touch_number=1, event_date=date_str, calendar_id=calendar_id)
            created_events.append(evt)
        except Exception as e:
            print(f"  Error creating Touch 1 for {lead.get('company', '?')}: {e}")

        # Touch 2: Day +3
        t2_date = (current_date + timedelta(days=3)).strftime("%Y-%m-%d")
        try:
            evt = create_outreach_event(lead, touch_number=2, event_date=t2_date, calendar_id=calendar_id)
            created_events.append(evt)
        except Exception as e:
            print(f"  Error creating Touch 2 for {lead.get('company', '?')}: {e}")

        # Touch 3: Day +10
        t3_date = (current_date + timedelta(days=10)).strftime("%Y-%m-%d")
        try:
            evt = create_outreach_event(lead, touch_number=3, event_date=t3_date, calendar_id=calendar_id)
            created_events.append(evt)
        except Exception as e:
            print(f"  Error creating Touch 3 for {lead.get('company', '?')}: {e}")

        # Touch 4: Day +21
        t4_date = (current_date + timedelta(days=21)).strftime("%Y-%m-%d")
        try:
            evt = create_outreach_event(lead, touch_number=4, event_date=t4_date, calendar_id=calendar_id)
            created_events.append(evt)
        except Exception as e:
            print(f"  Error creating Touch 4 for {lead.get('company', '?')}: {e}")

        daily_count += 1

    return created_events


# =========================================================================
# Gmail Integration
# =========================================================================

def create_email_draft(
    to: str,
    subject: str,
    body_html: str,
    sender: str = "me",
) -> dict:
    """
    Create a Gmail draft (does NOT send).

    Args:
        to: Recipient email address
        subject: Email subject
        body_html: HTML body content
        sender: Sender (default "me" = authenticated user)

    Returns:
        Created draft dict from Gmail API
    """
    service = _build_service("gmail", "v1")

    msg = MIMEMultipart("alternative")
    msg["To"] = to
    msg["Subject"] = subject
    msg.attach(MIMEText(body_html, "html"))

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    draft = service.users().drafts().create(
        userId=sender,
        body={"message": {"raw": raw}},
    ).execute()

    return draft


def send_email(
    to: str,
    subject: str,
    body_html: str,
    sender: str = "me",
) -> dict:
    """
    Send an email via Gmail API.

    Args:
        to: Recipient email address
        subject: Email subject
        body_html: HTML body content
        sender: Sender (default "me" = authenticated user)

    Returns:
        Sent message dict from Gmail API
    """
    service = _build_service("gmail", "v1")

    msg = MIMEMultipart("alternative")
    msg["To"] = to
    msg["Subject"] = subject
    msg.attach(MIMEText(body_html, "html"))

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    result = service.users().messages().send(
        userId=sender,
        body={"raw": raw},
    ).execute()

    return result


def draft_outreach_emails(
    leads: list[dict],
    subject_template: str = "[{company}] Quick question about {domain}",
) -> list[dict]:
    """
    Create Gmail drafts for all leads that have email addresses.

    Args:
        leads: List of lead dicts with contact_email and messages
        subject_template: Subject line template (supports {company}, {domain})

    Returns:
        List of created draft dicts
    """
    drafts = []
    for lead in leads:
        email = lead.get("contact_email")
        if not email:
            continue

        company = lead.get("company", lead.get("domain", ""))
        domain = lead.get("domain", "")
        messages = lead.get("messages", {})
        first_dm = messages.get("first_dm", "")

        if not first_dm:
            continue

        subject = subject_template.format(company=company, domain=domain)
        body = f"<p>{first_dm}</p>"

        try:
            draft = create_email_draft(to=email, subject=subject, body_html=body)
            drafts.append({"lead": company, "email": email, "draft_id": draft.get("id")})
        except Exception as e:
            print(f"  Error creating draft for {company}: {e}")

    return drafts


# =========================================================================
# Google Sheets Integration
# =========================================================================

def write_leads_to_sheet(
    leads: list[dict],
    spreadsheet_id: str,
    sheet_name: str = "Leads",
    clear_first: bool = False,
) -> dict:
    """
    Write leads to a Google Sheet (append or overwrite).

    Args:
        leads: List of lead dicts
        spreadsheet_id: Google Sheets spreadsheet ID
        sheet_name: Sheet/tab name (default: "Leads")
        clear_first: If True, clear existing data before writing

    Returns:
        Update result from Sheets API
    """
    service = _build_service("sheets", "v4")

    # Define columns
    headers = [
        "Company", "Domain", "Industry", "Region",
        "Contact Name", "Contact Title", "Email", "LinkedIn URL",
        "ICP Score", "Tier", "Recommended Action",
        "Pattern", "Connection Note", "First DM",
        "Research Notes", "Status",
    ]

    rows = [headers]
    for lead in leads:
        qual = lead.get("qualification", {})
        msgs = lead.get("messages", {})
        audit = lead.get("audit", lead.get("research", {}))

        rows.append([
            lead.get("company", ""),
            lead.get("domain", ""),
            lead.get("industry", ""),
            lead.get("region", ""),
            lead.get("contact_name", ""),
            lead.get("contact_title", ""),
            lead.get("contact_email", ""),
            lead.get("linkedin_url", ""),
            qual.get("score", ""),
            qual.get("tier", ""),
            qual.get("recommended_action", ""),
            msgs.get("pattern", ""),
            msgs.get("connection_note", ""),
            msgs.get("first_dm", ""),
            audit.get("overall_assessment", "") if isinstance(audit, dict) else "",
            "New",
        ])

    range_name = f"{sheet_name}!A1"

    if clear_first:
        service.spreadsheets().values().clear(
            spreadsheetId=spreadsheet_id,
            range=f"{sheet_name}!A:Z",
        ).execute()

    result = service.spreadsheets().values().update(
        spreadsheetId=spreadsheet_id,
        range=range_name,
        valueInputOption="USER_ENTERED",
        body={"values": rows},
    ).execute()

    return result


def read_leads_from_sheet(
    spreadsheet_id: str,
    sheet_name: str = "Leads",
) -> list[dict]:
    """
    Read leads from a Google Sheet.

    Args:
        spreadsheet_id: Google Sheets spreadsheet ID
        sheet_name: Sheet/tab name (default: "Leads")

    Returns:
        List of lead dicts
    """
    service = _build_service("sheets", "v4")

    result = service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range=f"{sheet_name}!A:Z",
    ).execute()

    values = result.get("values", [])
    if len(values) < 2:
        return []

    headers = values[0]
    leads = []
    for row in values[1:]:
        lead = {}
        for i, header in enumerate(headers):
            lead[header] = row[i] if i < len(row) else ""
        leads.append(lead)

    return leads


def write_analytics_to_sheet(
    analytics_data: dict,
    spreadsheet_id: str,
    sheet_name: str = "Analytics",
) -> dict:
    """
    Write AEO health check results to a Google Sheet.

    Args:
        analytics_data: Dict from analytics.run_health_check()
        spreadsheet_id: Google Sheets spreadsheet ID
        sheet_name: Sheet/tab name

    Returns:
        Update result from Sheets API
    """
    service = _build_service("sheets", "v4")

    headers = ["Check", "Status", "Severity", "Detail"]
    rows = [headers]

    findings = analytics_data.get("findings", analytics_data.get("health", {}).get("findings", []))
    for f in findings:
        rows.append([
            f.get("check", f.get("type", "")),
            f.get("status", ""),
            f.get("severity", ""),
            f.get("detail", ""),
        ])

    # Add summary row
    score = analytics_data.get("score", analytics_data.get("health", {}).get("score", ""))
    grade = analytics_data.get("grade", analytics_data.get("health", {}).get("grade", ""))
    rows.append([])
    rows.append(["Overall Score", str(score), grade, ""])

    range_name = f"{sheet_name}!A1"

    service.spreadsheets().values().clear(
        spreadsheetId=spreadsheet_id,
        range=f"{sheet_name}!A:Z",
    ).execute()

    result = service.spreadsheets().values().update(
        spreadsheetId=spreadsheet_id,
        range=range_name,
        valueInputOption="USER_ENTERED",
        body={"values": rows},
    ).execute()

    return result


def write_keywords_to_sheet(
    keywords: list[dict],
    spreadsheet_id: str,
    sheet_name: str = "Keywords",
) -> dict:
    """
    Write SEO keyword research results to a Google Sheet.

    Args:
        keywords: List of keyword dicts from keywords.research_keywords()
        spreadsheet_id: Google Sheets spreadsheet ID
        sheet_name: Sheet/tab name

    Returns:
        Update result from Sheets API
    """
    service = _build_service("sheets", "v4")

    headers = ["Keyword", "Score", "Cluster", "Search Intent", "Difficulty", "Content Brief"]
    rows = [headers]

    for kw in keywords:
        brief = kw.get("content_brief", {})
        brief_summary = brief.get("title", "") if isinstance(brief, dict) else str(brief)[:100]
        rows.append([
            kw.get("keyword", ""),
            kw.get("score", ""),
            kw.get("cluster", ""),
            kw.get("search_intent", ""),
            kw.get("difficulty", ""),
            brief_summary,
        ])

    range_name = f"{sheet_name}!A1"

    service.spreadsheets().values().clear(
        spreadsheetId=spreadsheet_id,
        range=f"{sheet_name}!A:Z",
    ).execute()

    result = service.spreadsheets().values().update(
        spreadsheetId=spreadsheet_id,
        range=range_name,
        valueInputOption="USER_ENTERED",
        body={"values": rows},
    ).execute()

    return result


# =========================================================================
# Convenience: check if Google integration is configured
# =========================================================================

def is_configured() -> bool:
    """Check if Google credentials file exists."""
    return Path(CREDENTIALS_FILE).exists()


def is_authenticated() -> bool:
    """Check if we have a valid token."""
    if not Path(TOKEN_FILE).exists():
        return False
    try:
        from google.oauth2.credentials import Credentials
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        return creds.valid or (creds.expired and creds.refresh_token)
    except Exception:
        return False
