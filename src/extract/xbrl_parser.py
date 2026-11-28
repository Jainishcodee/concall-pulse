"""XBRL XML metadata parser for NSE/BSE corporate announcements."""

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from lxml import etree

logger = logging.getLogger(__name__)


@dataclass
class XBRLMetadata:
    company_name: Optional[str] = None
    scrip_code: Optional[str] = None
    nse_symbol: Optional[str] = None
    event_date: Optional[str] = None
    quarter: Optional[str] = None
    subject: Optional[str] = None


def parse_xbrl_file(xbrl_path: Path) -> XBRLMetadata:
    """Extract structured metadata from an NSE/BSE XBRL filing XML."""
    meta = XBRLMetadata()
    if not xbrl_path.exists():
        return meta

    try:
        raw = xbrl_path.read_bytes()
        parser = etree.XMLParser(recover=True, resolve_entities=False)
        root = etree.fromstring(raw, parser=parser)
        if root is None:
            return meta

        for elem in root.iter():
            tag = etree.QName(elem.tag).localname.lower() if isinstance(elem.tag, str) else ""
            text = (elem.text or "").strip()
            if not text:
                continue

            if "companyname" in tag or "nameofcompany" in tag or tag == "entityname":
                meta.company_name = meta.company_name or text
            elif "scripcode" in tag or "bsescripcode" in tag:
                meta.scrip_code = meta.scrip_code or text
            elif "symbol" in tag or "nsesymbol" in tag:
                meta.nse_symbol = meta.nse_symbol or text
            elif "dateofmeeting" in tag or "eventdate" in tag or "dateofannouncement" in tag:
                meta.event_date = meta.event_date or text[:10]
            elif "subject" in tag or "description" in tag:
                meta.subject = meta.subject or text

        if meta.subject and not meta.quarter:
            m = re.search(r"(Q[1-4]\s*FY\s*\d{2,4})", meta.subject, re.IGNORECASE)
            if m:
                meta.quarter = re.sub(r"\s+", " ", m.group(1).upper())
    except Exception as exc:
        logger.warning("Failed to parse XBRL %s: %s", xbrl_path, exc)

    return meta
