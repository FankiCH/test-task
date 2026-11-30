import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from urllib.request import Request, urlopen


API_URL = "https://test.ooobs.ru/api/v3"
SHARED_CONTACT_THRESHOLD = 3


@dataclass
class Record:
    name: str
    updated: datetime
    amount: Decimal
    source: str
    phones: set[str]
    emails: set[str]


def fetch_records(source, token):
    records = []
    page = 1
    while True:
        request = Request(
            f"{API_URL}/{source}?page={page}",
            headers={"X-Auth-Token": token},
        )
        with urlopen(request, timeout=8) as response:
            batch = json.loads(response.read(), parse_float=Decimal)
        records.extend(batch["items"])
        if page >= batch["total_pages"]:
            return records
        page += 1


def normalize_phone(value):
    if value is None:
        return None
    phone = re.sub(r"[\s().-]", "", str(value))
    if re.fullmatch(r"(?:\+7|[78])[0-9]{10}", phone):
        phone = phone[-10:]
    if re.fullmatch(r"[0-9]{10}", phone):
        return "+7" + phone
    return None


def normalize_email(value):
    if isinstance(value, str):
        email = value.strip().lower()
        if re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            return email
    return None


def normalize_record(item, source):
    if source == "crm":
        if item.get("status") == "spam":
            return None
        phones, emails = [item.get("phone")], [item.get("email")]
        name, updated, amount = item["name"], item["updated_at"], item["amount"]
    else:
        contacts = item.get("contacts") or {}
        phones, emails = contacts.get("phones") or [], contacts.get("emails") or []
        name, updated, amount = item["full_name"], item["changed"], item["balance"]

    phones = {phone for value in phones if (phone := normalize_phone(value))}
    emails = {email for value in emails if (email := normalize_email(value))}
    if not phones and not emails:
        return None

    timestamp = datetime.fromisoformat(updated.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return Record(name, timestamp, Decimal(str(amount)), source, phones, emails)


def group_records(records):
    by_contact = defaultdict(list)
    for index, record in enumerate(records):
        for contact in record.phones | record.emails:
            by_contact[contact].append(index)

    parents = list(range(len(records)))

    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def connect(indices):
        first = root(indices[0])
        for index in indices[1:]:
            parents[root(index)] = first

    shared = {}
    for contact, indices in by_contact.items():
        if len(indices) >= SHARED_CONTACT_THRESHOLD:
            shared[contact] = indices
        else:
            connect(indices)

    # A frequently used contact can still be personal if other links corroborate it.
    while shared:
        corroborated = [
            contact for contact, indices in shared.items()
            if len({root(index) for index in indices}) < SHARED_CONTACT_THRESHOLD
        ]
        if not corroborated:
            break
        for contact in corroborated:
            connect(shared.pop(contact))

    groups = defaultdict(list)
    for index, record in enumerate(records):
        groups[root(index)].append(record)
    return groups.values(), shared.keys()


def merge_clients(crm, erp):
    records = [
        record
        for source, items in (("crm", crm), ("erp", erp))
        for item in items
        if (record := normalize_record(item, source)) is not None
    ]
    groups, shared = group_records(records)
    clients = []
    for group in groups:
        amount = sum(record.amount for record in group)
        if amount < 200:
            continue
        latest = max(group, key=lambda record: record.updated)
        clients.append({
            "name": latest.name,
            "phones": sorted({phone for record in group for phone in record.phones} - shared),
            "emails": sorted({email for record in group for email in record.emails} - shared),
            "amount": int(amount) if amount == amount.to_integral_value() else float(amount),
            "sources": sorted({record.source for record in group}),
        })

    return {
        "clients": clients,
        "stats": {
            "crm_fetched": len(crm),
            "erp_fetched": len(erp),
            "records_dropped": len(crm) + len(erp) - len(records),
            "duplicates_merged": len(records) - len(groups),
            "unique_clients": len(clients),
        },
    }
