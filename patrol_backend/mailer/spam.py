"""Refuse known spam-trap / junk recipients so Hostinger does not re-lock mailboxes."""

from __future__ import annotations

UNSAFE_EXACT = {
    "l3@support.com",
    "support@support.com",
}

UNSAFE_DOMAINS = {
    "support.com",
    "example.com",
    "example.org",
    "example.net",
    "mailinator.com",
    "guerrillamail.com",
    "tempmail.com",
}


def extract_email(raw: str) -> str:
    text = (raw or "").strip()
    if "<" in text and ">" in text:
        start = text.rfind("<") + 1
        end = text.rfind(">")
        if end > start:
            return text[start:end].strip().lower()
    return text.lower()


def is_unsafe_outbound_recipient(address: str) -> bool:
    addr = extract_email(address)
    if not addr or "@" not in addr:
        return True
    if addr in UNSAFE_EXACT:
        return True
    domain = addr.rsplit("@", 1)[-1]
    if domain in UNSAFE_DOMAINS:
        return True
    # Block obvious role traps that previously triggered MailChannels SDC.
    local = addr.split("@", 1)[0]
    if local in {"l3", "abuse", "postmaster"} and domain == "support.com":
        return True
    return False


def filter_recipients(addresses: list[str] | tuple[str, ...] | str | None) -> list[str]:
    if addresses is None:
        return []
    if isinstance(addresses, str):
        raw = [p.strip() for p in addresses.replace(";", ",").split(",")]
    else:
        raw = list(addresses)
    safe: list[str] = []
    seen: set[str] = set()
    for item in raw:
        addr = extract_email(item)
        if not addr or is_unsafe_outbound_recipient(addr):
            continue
        if addr in seen:
            continue
        seen.add(addr)
        safe.append(addr)
    return safe
