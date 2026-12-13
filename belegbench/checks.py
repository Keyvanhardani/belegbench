"""Deterministische Prüfungen für CH / DE / AT (reines stdlib-Python) + QR-Oracle-Parser.

Prüfsummen: IBAN (mod-97), QR-Referenz (Modulo-10 rekursiv), Creditor Reference ISO 11649,
CHE-UID (mod-11), DE USt-IdNr (ISO 7064 MOD 11,10), AT UID (ATU, Luhn-Variante).
Oracle: Swiss-QR (SPC) und EPC-QR (BCD) werden konventionell dekodiert; die Zahlfelder daraus
sind autoritativ und können die Modell-Extraktion überschreiben (LLM proposes, verifier disposes).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_ALPHA = {chr(65 + i): str(10 + i) for i in range(26)}


def _digits(s: str) -> str:
    return "".join(_ALPHA.get(c, c) for c in s.upper())


def _mod97(s: str) -> int:
    rem = 0
    for ch in s:
        rem = (rem * 10 + int(ch)) % 97
    return rem


# --------------------------------------------------------------------------- IBAN / Referenzen
def iban_ok(iban: str | None) -> bool:
    s = re.sub(r"\s+", "", iban or "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", s):
        return False
    return _mod97(_digits(s[4:] + s[:4])) == 1


def is_qr_iban(iban: str | None) -> bool:
    s = re.sub(r"\s+", "", iban or "").upper()
    return s[:2] in ("CH", "LI") and len(s) >= 9 and s[4:9].isdigit() and 30000 <= int(s[4:9]) <= 31999


_ESR = (0, 9, 4, 6, 8, 2, 7, 1, 3, 5)


def qrr_ok(ref: str | None) -> bool:
    r = re.sub(r"\s+", "", ref or "")
    if not re.fullmatch(r"\d{27}", r):
        return False
    carry = 0
    for ch in r[:26]:
        carry = _ESR[(carry + int(ch)) % 10]
    return (10 - carry) % 10 == int(r[26])


def scor_ok(ref: str | None) -> bool:
    r = re.sub(r"\s+", "", ref or "").upper()
    if not re.fullmatch(r"RF\d{2}[A-Z0-9]{1,21}", r):
        return False
    return _mod97(_digits(r[4:] + r[:4])) == 1


# --------------------------------------------------------------------------- Steuer-IDs
def che_uid_ok(uid: str | None) -> bool:
    m = re.search(r"CHE[- ]?(\d{3})[.\s]?(\d{3})[.\s]?(\d{3})", uid or "")
    if not m:
        return False
    d = m.group(1) + m.group(2) + m.group(3)
    check = 11 - (sum(int(x) * w for x, w in zip(d[:8], (5, 4, 3, 2, 7, 6, 5, 4))) % 11)
    if check == 11:
        check = 0
    return check != 10 and check == int(d[8])


def de_vat_ok(vat: str | None) -> bool:
    s = re.sub(r"\s+", "", vat or "").upper()
    if not re.fullmatch(r"DE\d{9}", s):
        return False
    product = 10
    for ch in s[2:10]:
        x = (int(ch) + product) % 10
        if x == 0:
            x = 10
        product = (2 * x) % 11
    check = 11 - product
    if check == 10:
        check = 0
    return check == int(s[10])


def at_vat_ok(vat: str | None) -> bool:
    s = re.sub(r"\s+", "", vat or "").upper()
    if not re.fullmatch(r"ATU\d{8}", s):
        return False
    d = s[3:]
    total = 0
    for i, ch in enumerate(d[:7]):
        x = int(ch) * (2 if i % 2 == 1 else 1)
        total += x // 10 + x % 10
    return (96 - total) % 10 == int(d[7])


def vat_id_ok(vat: str | None) -> bool | None:
    """Dispatch nach Präfix. None = nicht prüfbar (anderes Land)."""
    s = re.sub(r"\s+", "", vat or "").upper()
    if s.startswith("CHE"):
        return che_uid_ok(vat)
    if s.startswith("ATU"):
        return at_vat_ok(vat)
    if s.startswith("DE"):
        return de_vat_ok(vat)
    return None


VAT_RATES = {"CH": (0.0, 2.6, 3.8, 8.1), "DE": (0.0, 7.0, 19.0), "AT": (0.0, 10.0, 13.0, 20.0)}


def vat_rate_ok(rate: float | None, country: str | None) -> bool:
    if rate is None or country not in VAT_RATES:
        return True
    return any(abs(rate - r) <= 0.05 for r in VAT_RATES[country])


# --------------------------------------------------------------------------- QR-Oracle
def parse_spc(text: str) -> dict:
    """Swiss QR Code (SPC 0200)."""
    p = [x.strip() for x in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    p += [""] * (34 - len(p))
    amt = p[18]
    return {"creditor_iban": p[3] or None, "creditor_name": p[5] or None,
            "creditor": {"name": p[5] or None, "address": (p[6] + " " + p[7]).strip() or None, "zip": p[8] or None, "city": p[9] or None, "country": p[10] or None},
            "amount": float(amt) if amt else None, "currency": p[19] or None,
            "ultimate_debtor": ({"name": p[21], "address": (p[22] + " " + p[23]).strip() or None, "zip": p[24] or None, "city": p[25] or None, "country": p[26] or None} if p[21] else None),
            "reference_type": p[27] or None, "reference": p[28] or None, "additional_info": p[29] or None,
            "billing_info": p[31] or None, "payment_reference": None}


def parse_epc(text: str) -> dict:
    """EPC QR Code (EPC069-12): BCD/Version/Charset/SCT/BIC/Name/IBAN/EURx.xx/Purpose/Ref/Remittance/Info."""
    p = [x.strip() for x in text.replace("\r\n", "\n").split("\n")]
    p += [""] * (12 - len(p))
    amt = p[7][3:] if p[7].upper().startswith("EUR") else ""
    ref = p[9] or None
    return {"creditor_iban": p[6] or None, "creditor_bic": p[4] or None, "creditor_name": p[5] or None,
            "amount": float(amt) if amt else None, "currency": "EUR" if amt else None,
            "reference_type": "SCOR" if ref else "NON", "reference": ref, "payment_reference": p[10] or None}


DE_TSE_RATES = [19.0, 7.0, 10.7, 5.5, 0.0]


def parse_de_tse(text: str) -> dict | None:
    """DE KassenSichV / DSFinV-K QR (V0;…;Kassenbeleg-V1;Beleg^B19_B7_B10,7_B5,5_B0^Betrag:Bar|Unbar…;TA;Zähler;Start;Log;Alg;Fmt;Sig;PK)."""
    if not text or not text.startswith("V0;"):
        return None
    parts = text.split(";")
    if len(parts) != 12 or parts[2] != "Kassenbeleg-V1":
        return None
    try:
        _b, amounts, pays = parts[3].split("^")
        vals = [float(x.replace(",", ".")) for x in amounts.split("_")]
        return {"kind": "de_tse", "gross_by_rate": dict(zip(DE_TSE_RATES, vals)), "total": round(sum(vals), 2),
                "tse_transaction_number": parts[4], "payments": [p.split(":")[1] for p in pays.split("_") if ":" in p]}
    except (ValueError, IndexError):
        return None


def parse_at_rksv(text: str) -> dict | None:
    """AT RKSV-Code (_R1-ATn_Kassen-ID_Belegnr_Zeit_Normal_Erm1_Erm2_Null_Besonders_Zähler_Zert_SigVor_Sig).
    Seit 07/2026 wird der 4,9-%-Satz als Betrag-Satz-Besonders erfasst."""
    if not text or not text.startswith("_R1-AT"):
        return None
    parts = text[1:].split("_")
    if len(parts) != 13:
        return None
    try:
        vals = [float(x.replace(",", ".")) for x in parts[4:9]]
    except ValueError:
        return None
    return {"kind": "at_rksv", "cash_box_id": parts[1], "invoice_number": parts[2], "time": parts[3], "total": round(sum(vals), 2),
            "gross": {"normal": vals[0], "erm1": vals[1], "erm2": vals[2], "null": vals[3], "besonders": vals[4]}}


def qr_oracle(payload: str | None) -> dict | None:
    if not payload:
        return None
    if payload.startswith("SPC"):
        return parse_spc(payload)
    if payload.startswith("BCD"):
        return parse_epc(payload)
    if payload.startswith("V0;"):
        return parse_de_tse(payload)
    if payload.startswith("_R1-AT"):
        return parse_at_rksv(payload)
    return None


ORACLE_OVERRIDE = ("creditor_iban", "creditor_bic", "amount", "currency", "reference_type", "reference",
                   "additional_info", "billing_info")


def merge_oracle(pred: dict, payload: str | None) -> dict:
    """Überschreibt die Zahlfelder der Prediction mit den dekodierten QR-Werten (nur wo der QR sie enthält)."""
    o = qr_oracle(payload)
    if not o:
        return pred
    out = dict(pred)
    if o.get("kind") in ("de_tse", "at_rksv"):
        # Kassen-Code: Bruttosumme ist autoritativ; AT zusätzlich die Belegnummer, DE die TSE-Transaktion
        out["total"] = o["total"]
        if out.get("cash_rounding") in (None, 0, 0.0):
            out["amount"] = o["total"]
        if o["kind"] == "at_rksv":
            out["invoice_number"] = o["invoice_number"]
        else:
            out["tse_transaction_number"] = o["tse_transaction_number"]
        return out
    for k in ORACLE_OVERRIDE:
        if o.get(k) is not None:
            out[k] = o[k]
    if o.get("creditor") and o["creditor"].get("name"):
        out["creditor"] = {**(out.get("creditor") or {}), **{k: v for k, v in o["creditor"].items() if v}}
    if o.get("ultimate_debtor"):
        out["ultimate_debtor"] = {**(out.get("ultimate_debtor") or {}), **{k: v for k, v in o["ultimate_debtor"].items() if v}}
    if payload.startswith("BCD") and o.get("payment_reference") and not out.get("payment_reference"):
        out["payment_reference"] = o["payment_reference"]
    return out


# --------------------------------------------------------------------------- Verifier
@dataclass
class Flag:
    field: str
    code: str
    message: str
    severity: str = "error"


@dataclass
class VerifyReport:
    flags: list[Flag] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(f.severity == "error" for f in self.flags)

    @property
    def error_fields(self) -> set[str]:
        return {f.field.split("[")[0].split(".")[0] for f in self.flags if f.severity == "error"}


def _num(x):
    from .schema import parse_amount
    return parse_amount(x)


def verify(pred: dict, oracle: dict | None = None) -> VerifyReport:
    """Länderbewusste deterministische Prüfung einer Extraktion (dict nach Beleg-Schema)."""
    r = VerifyReport()
    cc = pred.get("country") or (("CH" if str(pred.get("creditor_iban") or "").startswith("CH") else
                                  "DE" if str(pred.get("creditor_iban") or "").startswith("DE") else
                                  "AT" if str(pred.get("creditor_iban") or "").startswith("AT") else None))
    iban = pred.get("creditor_iban")
    if iban:
        if iban_ok(iban):
            if is_qr_iban(iban):
                if pred.get("reference_type") != "QRR":
                    r.flags.append(Flag("reference_type", "REF_TYPE_MISMATCH", "QR-IBAN verlangt QRR"))
                elif not qrr_ok(pred.get("reference")):
                    r.flags.append(Flag("reference", "QRR_CHECKSUM", "QR-Referenz Modulo-10 rekursiv falsch"))
            else:
                if pred.get("reference_type") == "QRR":
                    r.flags.append(Flag("reference_type", "REF_TYPE_MISMATCH", "Nicht-QR-IBAN darf keine QRR tragen"))
                elif pred.get("reference_type") == "SCOR" and not scor_ok(pred.get("reference")):
                    r.flags.append(Flag("reference", "SCOR_CHECKSUM", "Creditor Reference (ISO 11649) falsch"))
        else:
            r.flags.append(Flag("creditor_iban", "IBAN_CHECKSUM", "IBAN-Prüfsumme (mod-97) falsch"))
    for key in ("supplier_vat_uid", "debtor_vat_id"):
        v = pred.get(key)
        if v:
            ok = vat_id_ok(v)
            if ok is False:
                r.flags.append(Flag(key, "VAT_ID_CHECKSUM", f"{key}: Prüfziffer falsch"))
    for i, v in enumerate(pred.get("vat_breakdown") or []):
        rate, net, tax = _num(v.get("rate")), _num(v.get("net")), _num(v.get("tax"))
        if not vat_rate_ok(rate, cc):
            r.flags.append(Flag(f"vat_breakdown[{i}].rate", "VAT_RATE_INVALID", f"Ungültiger Satz {rate} für {cc}"))
        if rate is not None and net is not None and tax is not None and abs(net * rate / 100 - tax) > max(0.05, abs(net) * 0.001):
            r.flags.append(Flag(f"vat_breakdown[{i}]", "VAT_ARITHMETIC", f"{net} × {rate}% ≠ {tax}"))
    st, vt, tot = _num(pred.get("subtotal")), _num(pred.get("vat_total")), _num(pred.get("total"))
    if st is not None and vt is not None and tot is not None and abs(st + vt - tot) > 0.05:
        r.flags.append(Flag("total", "TOTAL_MISMATCH", f"{st} + {vt} ≠ {tot}"))
    if pred.get("amount") is not None and tot is not None and abs(_num(pred["amount"]) - tot) > 0.05:
        r.flags.append(Flag("amount", "AMOUNT_MISMATCH", "amount ≠ total"))
    for p in (pred.get("creditor"), pred.get("ultimate_debtor")):
        if p and p.get("zip") and cc:
            z = str(p["zip"]).strip()
            want = 5 if cc == "DE" else 4
            if (p.get("country") in (None, cc)) and not re.fullmatch(r"\d{%d}" % want, z):
                r.flags.append(Flag("zip", "PLZ_FORMAT", f"PLZ '{z}' passt nicht zu {cc}", "warn"))
    if cc == "CH":
        for p in (pred.get("creditor"), pred.get("ultimate_debtor")):
            if p and any("ß" in str(p.get(k) or "") for k in ("name", "address", "city")):
                r.flags.append(Flag("format", "ESZETT_FOUND", "'ß' in CH-Adresse", "warn"))
    if oracle:
        if oracle.get("creditor_iban") and iban and re.sub(r"\s", "", iban).upper() != re.sub(r"\s", "", oracle["creditor_iban"]).upper():
            r.flags.append(Flag("creditor_iban", "ORACLE_MISMATCH", "IBAN weicht vom QR ab"))
        if oracle.get("amount") is not None and pred.get("amount") is not None and abs(_num(pred["amount"]) - oracle["amount"]) > 0.005:
            r.flags.append(Flag("amount", "ORACLE_MISMATCH", "Betrag weicht vom QR ab"))
        if oracle.get("reference") and pred.get("reference") and re.sub(r"\s", "", pred["reference"]).upper() != re.sub(r"\s", "", oracle["reference"]).upper():
            r.flags.append(Flag("reference", "ORACLE_MISMATCH", "Referenz weicht vom QR ab"))
    return r
