"""BelegBench – Extraktionsschema (v3, 45 Felder) für Belege aus CH / DE / AT.

Alle Felder sind optional (Null-Disziplin): Was nicht lesbar auf dem Beleg steht → null.
Die Ground Truth des Datensatzes enthält ausschliesslich gedruckte Werte; erfundene Werte für
nicht gedruckte Felder zählen als Halluzination.
"""
from __future__ import annotations

import copy
import re
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator


def parse_amount(s) -> float | None:
    """Robuste Betragsnormalisierung: '1'234.50' · '1.234,56 €' · 'CHF 1 234.50' · '8,1 %' → float."""
    if s is None or s == "":
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = re.sub(r"[A-Za-z€$£%]|\s|'|’", "", str(s)).strip()
    if not t:
        return None
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):   # 1.234,56
            t = t.replace(".", "").replace(",", ".")
        else:                             # 1,234.56
            t = t.replace(",", "")
    elif "," in t:
        if re.fullmatch(r"-?\d{1,3}(,\d{3})+", t):  # 1,234
            t = t.replace(",", "")
        else:                                        # 1234,56
            t = t.replace(",", ".")
    elif t.count(".") > 1:                           # 1.234.567
        t = t.replace(".", "")
    elif re.fullmatch(r"-?\d{1,3}\.\d{3}", t):       # 1.234 (DE-Tausender, keine Dezimalen)
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def _num(v):
    return parse_amount(v) if isinstance(v, str) else v


class Country(str, Enum):
    CH = "CH"
    DE = "DE"
    AT = "AT"


class Language(str, Enum):
    de = "de"
    fr = "fr"
    it = "it"


class DocumentType(str, Enum):
    invoice = "invoice"
    credit_note = "credit_note"
    small_amount = "small_amount"
    # v3
    receipt = "receipt"                  # Kassenbon (Thermodruck)
    advance_invoice = "advance_invoice"  # Abschlags-/Teilrechnung
    final_invoice = "final_invoice"      # Schlussrechnung (Abschläge abgezogen)
    reminder = "reminder"                # Zahlungserinnerung / Mahnung
    delivery_note = "delivery_note"      # Lieferschein (ohne Preise)


class PaymentMethod(str, Enum):
    cash = "cash"
    card = "card"
    mobile = "mobile"
    voucher = "voucher"
    mixed = "mixed"


class ReferenceType(str, Enum):
    QRR = "QRR"    # Swiss QR-Referenz (27 Ziffern, Modulo-10 rekursiv) – nur mit QR-IBAN
    SCOR = "SCOR"  # Creditor Reference ISO 11649 (RF…) – CH und SEPA
    NON = "NON"    # keine strukturierte Referenz


class VatNote(str, Enum):
    small_business = "small_business"   # Kleinunternehmer (§ 19 UStG DE / § 6 Abs 1 Z 27 UStG AT / Art. 10 MWSTG CH)
    reverse_charge = "reverse_charge"   # Steuerschuldnerschaft des Leistungsempfängers (§ 13b UStG / § 19 UStG AT / Bezugsteuer)
    exempt = "exempt"                   # steuerfreie / ausgenommene Leistung


class Party(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str | None = None
    address: str | None = None    # Strasse + Hausnummer
    building: str | None = None   # zweite Adresszeile (z. Hd., Abteilung, Gebäude)
    zip: str | None = None        # DE 5-stellig, AT/CH 4-stellig
    city: str | None = None
    country: str | None = None    # ISO-2


class LineItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    description: str | None = None
    quantity: float | None = None
    unit: str | None = None
    unit_price: float | None = None
    vat_rate: float | None = None
    total: float | None = None

    _coerce = field_validator("quantity", "unit_price", "vat_rate", "total", mode="before")(_num)


class VatEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    rate: float | None = None
    net: float | None = None
    tax: float | None = None

    _coerce = field_validator("rate", "net", "tax", mode="before")(_num)


class Beleg(BaseModel):
    """Vollständige Extraktion eines Belegs (CH / DE / AT). Superset des v1-Schemas."""

    model_config = ConfigDict(extra="ignore")

    country: Country | None = None
    language: Language | None = None
    document_type: DocumentType | None = None

    # --- Zahlteil (CH: aus Swiss-QR; DE/AT: aus EPC-QR/GiroCode, falls vorhanden) ---
    creditor: Party | None = None
    creditor_iban: str | None = None
    creditor_bic: str | None = None
    amount: float | None = None
    currency: str | None = None  # CHF / EUR
    reference_type: ReferenceType | None = None
    reference: str | None = None            # QRR / RF-Referenz
    payment_reference: str | None = None    # unstrukturierter Verwendungszweck (DE/AT)
    ultimate_debtor: Party | None = None
    debtor_vat_id: str | None = None        # UID/USt-IdNr des Leistungsempfängers (Reverse Charge, AT > 10 000 €)
    additional_info: str | None = None      # CH: Mitteilung im QR
    billing_info: str | None = None         # CH: Swico S1

    # --- Rechnungskörper ---
    invoice_number: str | None = None
    invoice_date: str | None = None         # ISO YYYY-MM-DD
    due_date: str | None = None
    service_date: str | None = None         # Leistungsdatum
    service_period_start: str | None = None
    service_period_end: str | None = None
    supplier_vat_uid: str | None = None     # CHE-xxx.xxx.xxx MWST / DE123456789 / ATU12345678
    supplier_tax_number: str | None = None  # Steuernummer (DE Landesformat / AT FA-Nummer)
    customer_number: str | None = None
    order_number: str | None = None
    line_items: list[LineItem] = Field(default_factory=list)
    line_items_gross: bool | None = None    # Positionen brutto ausgewiesen (Kleinbetragsrechnung)
    vat_breakdown: list[VatEntry] = Field(default_factory=list)
    subtotal: float | None = None
    vat_total: float | None = None
    total: float | None = None
    discount_percent: float | None = None   # Skonto
    discount_days: int | None = None
    vat_note: VatNote | None = None
    labor_share: float | None = None        # DE § 35a EStG Lohnanteil

    # --- v3: Kassenbons und neue Belegarten ---
    transaction_time: str | None = None     # Uhrzeit wie gedruckt, HH:MM oder HH:MM:SS
    payment_method: PaymentMethod | None = None
    amount_tendered: float | None = None    # gegeben (bar)
    change: float | None = None             # Rückgeld / Retour
    cash_rounding: float | None = None      # CH-Rappenrundung bei Barzahlung
    register_id: str | None = None          # Kassen-Nr. / Kasse / Kassa
    tse_transaction_number: str | None = None   # DE: TSE-Transaktionsnummer
    original_invoice_number: str | None = None  # Bezug (Mahnung, Gutschrift, Schlussrechnung)
    advance_payments_total: float | None = None # abgezogene Abschläge/Anzahlungen (brutto)
    reminder_fee: float | None = None       # Mahngebühr

    _coerce = field_validator("amount", "subtotal", "vat_total", "total", "discount_percent", "labor_share", "amount_tendered",
                              "change", "cash_rounding", "advance_payments_total", "reminder_fee", mode="before")(_num)


_DROP = ("default", "title", "description", "examples")


def _strict(node):
    if isinstance(node, dict):
        node = {k: v for k, v in node.items() if k not in _DROP}
        for k, v in list(node.items()):
            node[k] = _strict(v)
        if node.get("type") == "object" or "properties" in node:
            node["additionalProperties"] = False
            node["required"] = list(node.get("properties", {}).keys())
        return node
    if isinstance(node, list):
        return [_strict(x) for x in node]
    return node


def strict_json_schema() -> dict:
    """Striktes JSON-Schema (alle Felder required-but-nullable) für Constrained Decoding."""
    return _strict(copy.deepcopy(Beleg.model_json_schema()))


def response_format(name: str = "Beleg") -> dict:
    return {"type": "json_schema", "json_schema": {"name": name, "schema": strict_json_schema(), "strict": True}}


KEY_TEMPLATE = {
    "country": None, "language": None, "document_type": None,
    "creditor": {"name": None, "address": None, "building": None, "zip": None, "city": None, "country": None},
    "creditor_iban": None, "creditor_bic": None, "amount": None, "currency": None,
    "reference_type": None, "reference": None, "payment_reference": None,
    "ultimate_debtor": {"name": None, "address": None, "building": None, "zip": None, "city": None, "country": None},
    "debtor_vat_id": None, "additional_info": None, "billing_info": None,
    "invoice_number": None, "invoice_date": None, "due_date": None, "service_date": None,
    "service_period_start": None, "service_period_end": None,
    "supplier_vat_uid": None, "supplier_tax_number": None, "customer_number": None, "order_number": None,
    "line_items": [{"description": None, "quantity": None, "unit": None, "unit_price": None, "vat_rate": None, "total": None}],
    "line_items_gross": None,
    "vat_breakdown": [{"rate": None, "net": None, "tax": None}],
    "subtotal": None, "vat_total": None, "total": None,
    "discount_percent": None, "discount_days": None, "vat_note": None, "labor_share": None,
    "transaction_time": None, "payment_method": None, "amount_tendered": None, "change": None, "cash_rounding": None,
    "register_id": None, "tse_transaction_number": None, "original_invoice_number": None, "advance_payments_total": None,
    "reminder_fee": None,
}

V3_KEYS = ("transaction_time", "payment_method", "amount_tendered", "change", "cash_rounding", "register_id",
           "tse_transaction_number", "original_invoice_number", "advance_payments_total", "reminder_fee")
