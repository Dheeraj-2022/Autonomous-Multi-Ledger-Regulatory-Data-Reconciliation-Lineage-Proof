"""E-mail threads as .eml (RFC 5322, CRLF): text/plain and an HTML copy.

The MIME boundary comes from ``doc_seed`` and the ``Date`` from the break's date, so the
bytes are a pure function of the spec. The text/plain body is the canonical text: line
``n`` of the spec is line ``n`` of the decoded body.
"""

from __future__ import annotations

import html
from datetime import datetime, time, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from pathlib import Path
from typing import Final

from ledgerproof.testing.chaos_generator.evidence.spec import DocSpec
from ledgerproof.testing.chaos_generator.evidence.text import RECIPIENT

_IST: Final = timezone(timedelta(hours=5, minutes=30))
_SENT_AT: Final = time(10, 30)
_DOMAIN: Final = "sandbox.invalid"  # RFC 2606: can never be a real address


def _mailbox(name: str) -> str:
    local = "".join(char for char in name.lower() if char.isalnum())
    return f"{name} <{local}@{_DOMAIN}>"


def render_eml(spec: DocSpec, path: Path) -> None:
    (lines,) = spec.pages
    message = EmailMessage(policy=SMTP)
    message["From"] = _mailbox(spec.sender)
    message["To"] = _mailbox(RECIPIENT)
    message["Subject"] = spec.subject
    message["Date"] = format_datetime(datetime.combine(spec.issued_on, _SENT_AT, _IST))
    message["Message-ID"] = f"<{spec.doc_id}@{_DOMAIN}>"
    message.set_content("\n".join(lines) + "\n", cte="7bit")
    escaped = "\n".join(html.escape(line) for line in lines)
    message.add_alternative(
        f"<html><body><pre>{escaped}</pre></body></html>\n", subtype="html", cte="7bit"
    )
    message.set_boundary(f"==lp-{spec.doc_seed:019d}==")
    path.write_bytes(message.as_bytes())
