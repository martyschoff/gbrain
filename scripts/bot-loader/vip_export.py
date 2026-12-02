VIP_EXPORT_PATH = "email/vip-senders.json"

import json
from typing import Dict, List


def vip_senders_json(senders: Dict[str, Dict]) -> bytes:
    """
    Convert a senders mapping into the VIP JSON export format.

    Only entries with a truthy ``vip`` flag are emitted.
    Email addresses are lower‑cased, stripped, deduplicated and sorted.
    """
    vip_entries: List[Dict] = []
    for key in sorted(senders):
        meta = senders[key]
        if not meta.get("vip"):
            continue

        raw_addresses = meta.get("addresses") or []
        cleaned = {
            addr.strip().lower()
            for addr in raw_addresses
            if isinstance(addr, str) and addr.strip()
        }
        addresses = sorted(cleaned)

        entry = {
            "key": key,
            "label": meta.get("label", key),
            "address_count": len(addresses),
            "addresses": addresses,
        }
        vip_entries.append(entry)

    payload = {
        "version": 2,
        "note": (
            "VIP senders. This is the only exported file allowed to hold email addresses "
            "(approved exception to the deny rules). Mail from these senders is flagged "
            "vip=true in email/email-index.csv."
        ),
        "vip_senders": vip_entries,
    }

    json_str = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    return json_str.encode("utf-8")
