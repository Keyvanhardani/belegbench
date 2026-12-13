"""BelegBench-Metriken: Field-EM, Halluzinationsrate, Verify-Catch-Rate — für CH / DE / AT.

Statuslogik je Feld:
  correct      GT vorhanden, Prediction stimmt
  wrong        GT vorhanden, Prediction vorhanden aber falsch
  missed       GT vorhanden, Prediction null (ausgelassen, keine Halluzination)
  hallucinated GT null, Prediction erfunden  ← DIE Metrik für Treuhänder / Steuerberater
  true_null    GT null, Prediction null (korrekt geschwiegen)

Die Ground Truth enthält nur gedruckte Werte. Nicht gedruckte Felder (z. B. fehlende Fälligkeit,
fehlender Verwendungszweck, keine Kundennummer) sind Halluzinations-Probes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .schema import parse_amount

# (dotted path, Vergleichsart)
FIELD_SPEC = [
    ("country", "enum"), ("language", "enum"), ("document_type", "enum"),
    ("creditor.name", "str"), ("creditor.address", "str"), ("creditor.zip", "str"), ("creditor.city", "str"),
    ("creditor_iban", "iban"), ("creditor_bic", "code"), ("amount", "amount"), ("currency", "str"),
    ("reference_type", "enum"), ("reference", "ref"), ("payment_reference", "str"),
    ("ultimate_debtor.name", "str"), ("ultimate_debtor.zip", "str"), ("ultimate_debtor.city", "str"),
    ("debtor_vat_id", "uid"),
    ("invoice_number", "str"), ("invoice_date", "date"), ("due_date", "date"),
    ("service_date", "date"), ("service_period_start", "date"), ("service_period_end", "date"),
    ("supplier_vat_uid", "uid"), ("supplier_tax_number", "taxno"), ("customer_number", "str"), ("order_number", "str"),
    ("subtotal", "amount"), ("vat_total", "amount"), ("total", "amount"),
    ("discount_percent", "amount"), ("discount_days", "count"), ("vat_note", "enum"), ("labor_share", "amount"),
    ("line_item_count", "count"), ("vat_rates", "set"),
]
# v3-Felder: werden nur gewertet, wenn die Ground Truth im v3-Schema vorliegt (v2-Ergebnisse bleiben vergleichbar)
FIELD_SPEC_V3 = [
    ("transaction_time", "time"), ("payment_method", "enum"), ("amount_tendered", "amount"), ("change", "amount"),
    ("cash_rounding", "amount"), ("register_id", "str"), ("tse_transaction_number", "str"), ("original_invoice_number", "str"),
    ("advance_payments_total", "amount"), ("reminder_fee", "amount"), ("line_totals", "amounts"),
]

# Felder, die der Verifier deterministisch prüft (für die Verify-Catch-Rate)
VERIFIABLE = {"creditor_iban", "reference", "reference_type", "total", "amount", "supplier_vat_uid", "debtor_vat_id"}

# Felder, die (bei vorhandenem QR) aus dem Oracle kommen – separat ausgewiesen
ORACLE_FIELDS = {"creditor_iban", "amount", "currency", "reference_type", "reference", "creditor_bic", "additional_info", "billing_info"}


def _get(obj, path):
    if path == "line_item_count":
        li = obj.get("line_items") if isinstance(obj, dict) else None
        return len(li) if li else 0
    if path == "line_totals":
        li = obj.get("line_items") if isinstance(obj, dict) else None
        vals = []
        for x in li or []:
            v = parse_amount(x.get("total")) if isinstance(x, dict) else None
            if v is not None:
                vals.append(round(v, 2))
        return tuple(sorted(vals))
    if path == "vat_rates":
        vb = obj.get("vat_breakdown") if isinstance(obj, dict) else None
        rates = []
        for v in vb or []:
            r = parse_amount(v.get("rate")) if isinstance(v, dict) else None
            if r is not None:
                rates.append(round(r, 1))
        return tuple(sorted(set(rates)))
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _norm_str(x):
    if x in (None, ""):
        return None
    s = str(x).strip().lower()
    s = s.replace("ß", "ss").replace("strasse", "str.").replace("straße", "str.").replace("str.", "str")
    s = re.sub(r"[.,;:]+$", "", s)
    return re.sub(r"\s+", " ", s)


def _norm_digits(x):
    return re.sub(r"\D", "", str(x)) if x not in (None, "") else None


def _empty(x):
    return x is None or x == "" or x == () or x == [] or (x == 0 and not isinstance(x, bool))


def _date(x):
    """Akzeptiert ISO oder DD.MM.YYYY / D.M.YY / 18. März 2026 (de/fr/it) → ISO."""
    if x in (None, ""):
        return None
    s = str(x).strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return s
    m = re.fullmatch(r"(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{2,4})", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = y + 2000 if y < 100 else y
        return f"{y:04d}-{mo:02d}-{d:02d}"
    months = {"januar": 1, "jänner": 1, "februar": 2, "märz": 3, "april": 4, "mai": 5, "juni": 6, "juli": 7, "august": 8, "september": 9,
              "oktober": 10, "november": 11, "dezember": 12, "janvier": 1, "février": 2, "mars": 3, "avril": 4, "juin": 6, "juillet": 7,
              "août": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12, "gennaio": 1, "febbraio": 2, "marzo": 3,
              "aprile": 4, "maggio": 5, "giugno": 6, "luglio": 7, "agosto": 8, "settembre": 9, "ottobre": 10, "dicembre": 12}
    m = re.fullmatch(r"(\d{1,2})\.?(?:er)?\s+([A-Za-zäöüéû]+)\s+(\d{4})", s)
    if m and m.group(2).lower() in months:
        return f"{int(m.group(3)):04d}-{months[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
    return s


def _match(kind, gt, pred) -> bool:
    if kind == "amount":
        a, b = parse_amount(gt), parse_amount(pred)
        return a is not None and b is not None and abs(a - b) <= 0.05
    if kind == "iban":
        return re.sub(r"\s", "", str(gt)).upper() == re.sub(r"\s", "", str(pred)).upper()
    if kind == "ref":
        return re.sub(r"\s", "", str(gt)).upper() == re.sub(r"\s", "", str(pred)).upper()
    if kind == "code":
        return re.sub(r"\s", "", str(gt)).upper() == re.sub(r"\s", "", str(pred)).upper()
    if kind in ("uid", "taxno"):
        return _norm_digits(gt) == _norm_digits(pred)
    if kind == "date":
        return _date(gt) == _date(pred)
    if kind == "enum":
        return _norm_str(gt) == _norm_str(pred)
    if kind == "str":
        return _norm_str(gt) == _norm_str(pred)
    if kind == "count":
        try:
            return int(round(float(gt))) == int(round(float(pred)))
        except (TypeError, ValueError):
            return False
    if kind == "set":
        return gt == pred
    if kind == "amounts":
        return gt == pred
    if kind == "time":
        m1 = re.match(r"\s*(\d{1,2})[:.](\d{2})", str(gt))
        m2 = re.match(r"\s*(\d{1,2})[:.](\d{2})", str(pred))
        return bool(m1 and m2 and (int(m1.group(1)), m1.group(2)) == (int(m2.group(1)), m2.group(2)))
    return str(gt) == str(pred)


def classify(kind, gt, pred) -> str:
    g, p = _empty(gt), _empty(pred)
    if g and p:
        return "true_null"
    if g and not p:
        return "hallucinated"
    if not g and p:
        return "missed"
    return "correct" if _match(kind, gt, pred) else "wrong"


@dataclass
class SampleScore:
    per_field: dict = field(default_factory=dict)
    verify_flag_fields: set = field(default_factory=set)
    latency: float = 0.0
    parse_ok: bool = True
    country: str | None = None


def score_sample(gt: dict, pred: dict | None, verify_report=None, latency: float = 0.0) -> SampleScore:
    s = SampleScore(latency=latency, parse_ok=pred is not None, country=gt.get("country"))
    pred = pred or {}
    spec = FIELD_SPEC + (FIELD_SPEC_V3 if "transaction_time" in gt else [])
    for path, kind in spec:
        s.per_field[path] = classify(kind, _get(gt, path), _get(pred, path))
    if verify_report is not None:
        s.verify_flag_fields = set(verify_report.error_fields)
    return s


@dataclass
class Aggregate:
    n: int = 0
    counts: dict = field(default_factory=lambda: dict(correct=0, wrong=0, missed=0, hallucinated=0, true_null=0))
    gt_present: int = 0
    gt_null: int = 0
    parse_fail: int = 0
    verify_caught: int = 0
    verify_errors_total: int = 0
    latency_sum: float = 0.0
    per_field: dict = field(default_factory=dict)  # path → Counter der Status

    @property
    def field_em(self):
        return self.counts["correct"] / self.gt_present if self.gt_present else 0.0

    @property
    def hallucination_rate(self):
        return self.counts["hallucinated"] / self.gt_null if self.gt_null else 0.0

    @property
    def verify_catch_rate(self):
        return self.verify_caught / self.verify_errors_total if self.verify_errors_total else 0.0

    @property
    def avg_latency(self):
        return self.latency_sum / self.n if self.n else 0.0


def aggregate(scores: list[SampleScore]) -> Aggregate:
    agg = Aggregate(n=len(scores))
    for s in scores:
        agg.latency_sum += s.latency
        if not s.parse_ok:
            agg.parse_fail += 1
        for path, status in s.per_field.items():
            agg.counts[status] += 1
            pf = agg.per_field.setdefault(path, dict(correct=0, wrong=0, missed=0, hallucinated=0, true_null=0))
            pf[status] += 1
            if status in ("correct", "wrong", "missed"):
                agg.gt_present += 1
            if status in ("true_null", "hallucinated"):
                agg.gt_null += 1
            base = path.split(".")[0]
            if base in VERIFIABLE and status in ("wrong", "hallucinated"):
                agg.verify_errors_total += 1
                if base in s.verify_flag_fields:
                    agg.verify_caught += 1
    return agg


def field_accuracy_table(agg: Aggregate) -> str:
    lines = [f"{'Feld':<26} {'EM':>6}  {'Halluz.':>7}  {'n':>4}"]
    for path, c in agg.per_field.items():
        present = c["correct"] + c["wrong"] + c["missed"]
        nulls = c["true_null"] + c["hallucinated"]
        em = f"{c['correct'] / present * 100:5.1f}%" if present else "   –  "
        hal = f"{c['hallucinated'] / nulls * 100:5.1f}%" if nulls else "   –  "
        lines.append(f"{path:<26} {em:>6}  {hal:>7}  {present:>4}")
    return "\n".join(lines)


def table_row(name: str, agg: Aggregate) -> str:
    return (f"{name:<32} {agg.field_em*100:6.1f}%  {agg.hallucination_rate*100:6.1f}%  "
            f"{agg.verify_catch_rate*100:6.1f}%  {agg.avg_latency:6.2f}s  {agg.parse_fail:>3}/{agg.n}")


TABLE_HEADER = (f"{'Modell / Modus':<32} {'FieldEM':>7}  {'Halluz.':>7}  {'V-Catch':>7}  {'Latenz':>7}  {'ParseFail':>9}")
