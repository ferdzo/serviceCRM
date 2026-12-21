from decimal import Decimal, InvalidOperation
import re

_NUMBER_RE = re.compile(r'\d+(?:[.,]\d+)?')


def normalize_phone(phone: str | None) -> str:
    """Strip all non-digit characters from a phone number for consistent matching."""
    if not phone:
        return ''
    return re.sub(r'\D', '', str(phone))


def parse_payment_amount(value) -> Decimal | None:
    """Extract the first numeric payment amount from free-form text (e.g. '1500 МКД', '1,500.50')."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    # First handle thousands separators like 1,500.50 or 1,500
    cleaned = text.replace(' ', '')
    match = re.search(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?', cleaned)
    if match:
        candidate = match.group(0).replace(',', '')
    else:
        match = _NUMBER_RE.search(cleaned)
        if not match:
            return None
        candidate = match.group(0).replace(',', '.')

    try:
        return Decimal(candidate)
    except InvalidOperation:
        return None
