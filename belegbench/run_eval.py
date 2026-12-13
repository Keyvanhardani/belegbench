#!/usr/bin/env python3
"""BelegBench Eval-Harness (CH / DE / AT).

  # HF-Datensatz (Configs v3-ch | v3-de | v3-at, v2: ch | de | at, v1: ch-v1)
  python -m belegbench.run_eval --model <modell> --base-url http://localhost:8000/v1 --config v3-de --n 500 --seed 1
  # nur eine Spur (r Kassenbon, n neue Belegarten, m Mehrseiter, h Sonderfälle, p Foto, e E-Rechnung)
  python -m belegbench.run_eval --model <modell> --base-url http://localhost:8000/v1 --config v3-at --prefix r
  # lokaler Build (Verzeichnis mit labels/ + images/)
  python -m belegbench.run_eval --model <modell> --base-url http://localhost:8000/v1 --local ./build/ch --n 50

Modi:
  raw       Prompt + freies JSON (Basismodell wie es ist)
  schema    zusätzlich striktes JSON-Schema (Constrained Decoding, response_format)
  verified  schema + QR-Oracle-Merge (Zahlfelder aus dem dekodierten QR) + deterministischer Verifier
            (Belegant-Pipeline; für "belegant"-Modus wird bei installiertem `belegant` dessen System-Prompt verwendet)
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures as cf
import io
import json
import os
import random
import time
from pathlib import Path

import httpx

from belegbench import checks, metrics
from belegbench.schema import KEY_TEMPLATE, Beleg, response_format

COUNTRY_HINTS = {
    "CH": ("Schweizer Beleg: Beträge im Format 1'234.50 (Apostroph-Tausender, Punkt-Dezimal) → als Zahl 1234.50. "
           "MWST-Sätze 8.1 / 2.6 / 3.8 / 0. UID im Format CHE-123.456.789 (ggf. mit Zusatz MWST). PLZ 4-stellig. "
           "QR-IBAN (Institutsnummer 30000–31999) → reference_type QRR mit 27-stelliger Referenz; RF… → SCOR; sonst NON. "
           "Der Zahlteil enthält nur Zahldaten – Rechnungsnummer, Datum, Positionen stehen im Rechnungskörper."),
    "DE": ("Deutscher Beleg: Beträge im Format 1.234,56 € → als Zahl 1234.56. MwSt-Sätze 19 / 7 / 0. "
           "USt-IdNr. DE123456789, Steuernummer im Landesformat (z. B. 133/8150/8159). PLZ 5-stellig. "
           "Referenzen: RF… → SCOR, sonst NON; einen freien Verwendungszweck in payment_reference. "
           "Kleinunternehmer (§ 19 UStG) → vat_note small_business; § 13b UStG → reverse_charge; § 4 UStG → exempt."),
    "AT": ("Österreichischer Beleg: Beträge im Format 1.234,56 € → als Zahl 1234.56. USt-Sätze 20 / 10 / 13 / 4,9 (ausgewählte "
           "Grundnahrungsmittel seit 01.07.2026) / 0. "
           "UID ATU12345678, Steuernummer 12-345/6789. PLZ 4-stellig. Monatsname 'Jänner' = Januar. "
           "Referenzen: RF… → SCOR, sonst NON; Zahlungsreferenz/Verwendungszweck in payment_reference. "
           "Kleinunternehmer (§ 6 Abs 1 Z 27 UStG) → vat_note small_business; Übergang der Steuerschuld → reverse_charge."),
}

SYSTEM_BASE = (
    "Du bist ein präziser Extraktor für Rechnungen und Belege aus der Schweiz, Deutschland und Österreich. "
    "Antworte ausschliesslich mit gültigem JSON.\n\n"
    "REGELN:\n"
    "(1) NULL-DISZIPLIN: Steht ein Wert nicht lesbar auf dem Beleg, gib null. Rate nie. Erfinde keine IBANs, Beträge, Referenzen, Daten oder Nummern.\n"
    "(2) Zahlen ohne Währungssymbole, Daten als ISO YYYY-MM-DD, IBAN ohne Leerzeichen.\n"
    "(3) Nur gedruckte Werte: Ein Fälligkeitsdatum nur, wenn es als Datum gedruckt ist; ein Leistungsdatum nur, wenn es steht "
    "('Leistungsdatum entspricht Rechnungsdatum' zählt als Leistungsdatum = Rechnungsdatum).\n"
    "(4) line_items exakt wie gedruckt (Menge, Einheit, Einzelpreis, MwSt-Satz, Zeilentotal); vat_breakdown nur die gedruckten Steuerzeilen.\n"
    "(5) document_type: invoice | credit_note (Gutschrift/Rechnungskorrektur/Storno) | small_amount (Kleinbetragsrechnung/Quittung) | "
    "receipt (Kassenbon) | advance_invoice (Abschlags-/Teilrechnung) | final_invoice (Schlussrechnung) | reminder (Zahlungserinnerung/Mahnung) | "
    "delivery_note (Lieferschein ohne Preise).\n"
    "(5a) Kassenbon: transaction_time wie gedruckt (HH:MM oder HH:MM:SS); payment_method cash | card | mobile | voucher | mixed; "
    "amount_tendered (gegeben) und change (Rückgeld) nur bei Barzahlung; register_id = Kassen-Nr. im Kopf, fehlt sie: die gedruckte Kassen-Seriennr. bzw. Kassen-ID; tse_transaction_number = TSE-Transaktion; "
    "invoice_number = Bon-/Beleg-Nr. des Kassensystems (nicht die Beleg-Nr. des Kartenterminals); Steuerkennzeichen (A/B/1/2) über die MwSt-Tabelle "
    "in vat_rate der Positionen auflösen; cash_rounding = Rappenrundung.\n"
    "(5b) Schlussrechnung/Anzahlung: total = Gesamtbetrag brutto, advance_payments_total = Summe der abgezogenen Abschläge, amount = Zahlbetrag. "
    "Mahnung: original_invoice_number = gemahnte Rechnung, total = offener Betrag, reminder_fee = Mahngebühr, amount = Gesamtbetrag. "
    "Lieferschein: keine Preise, keine Beträge.\n"
    "(6) Verwende GENAU diese Schlüssel, fehlender Wert = null:\n"
)


def system_prompt(country: str | None) -> str:
    hint = COUNTRY_HINTS.get(country or "", "")
    return SYSTEM_BASE + json.dumps(KEY_TEMPLATE, ensure_ascii=False) + ("\n\n" + hint if hint else "")


INSTRUCTION = "Extrahiere alle Felder dieses Belegs als JSON nach dem Schema."


def to_data_uri(img_bytes: bytes, max_dim: int = 2560) -> str:
    from PIL import Image
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    if max(img.size) > max_dim:
        s = max_dim / max(img.size)
        img = img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def extract_json(text: str | None) -> dict | None:
    if not text:
        return None
    import re
    t = re.sub(r"```(?:json)?", "", text).strip()
    i, j = t.find("{"), t.rfind("}")
    if i == -1 or j == -1 or j < i:
        return None
    try:
        return json.loads(t[i:j + 1])
    except json.JSONDecodeError:
        return None


def loads_beleg(text: str | None) -> dict | None:
    d = extract_json(text)
    if d is None:
        return None
    try:
        return Beleg.model_validate(d).model_dump(mode="json")
    except Exception:  # noqa: BLE001
        # ungültige Einzelfelder entfernen statt den Beleg zu verwerfen
        from pydantic import ValidationError
        for _ in range(20):
            try:
                return Beleg.model_validate(d).model_dump(mode="json")
            except ValidationError as e:
                dropped = False
                for err in e.errors():
                    loc = err.get("loc", ())
                    cur = d
                    for p in loc[:-1]:
                        cur = cur.get(p) if isinstance(cur, dict) else (cur[p] if isinstance(cur, list) and isinstance(p, int) and p < len(cur) else None)
                        if cur is None:
                            break
                    if isinstance(cur, dict) and loc and loc[-1] in cur:
                        cur.pop(loc[-1]); dropped = True
                if not dropped:
                    return None
        return None


# --------------------------------------------------------------------------- Inferenz
def call(ep: dict, img_bytes: bytes, system: str, instruction: str, use_schema: bool, timeout: float) -> tuple[str, float]:
    if ":1143" in ep["base_url"]:
        return _call_ollama(ep, img_bytes, system, instruction, timeout)
    return _call_v1(ep, img_bytes, system, instruction, use_schema, timeout)


def _call_ollama(ep, img_bytes, system, instruction, timeout):
    img_b64 = to_data_uri(img_bytes).split(",", 1)[1]
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": instruction, "images": [img_b64]}]
    body = {"model": ep["model"], "think": False, "stream": False, "messages": msgs,
            "options": {"temperature": 0, "num_predict": 3072, "repeat_penalty": 1.1}}
    base = ep["base_url"].rsplit("/v1", 1)[0].rstrip("/")
    t0 = time.time()
    r = httpx.post(base + "/api/chat", json=body, timeout=timeout)
    r.raise_for_status()
    return r.json()["message"]["content"], time.time() - t0


def _call_v1(ep, img_bytes, system, instruction, use_schema, timeout):
    imgs = img_bytes if isinstance(img_bytes, list) else [img_bytes]
    parts = [{"type": "image_url", "image_url": {"url": to_data_uri(b)}} for b in imgs]
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": parts + [{"type": "text", "text": instruction}]}]
    body = {"model": ep["model"], "temperature": 0, "max_tokens": 3584, "messages": msgs,
            "chat_template_kwargs": {"enable_thinking": False}}
    if use_schema:
        body["response_format"] = response_format()
    headers = {"Content-Type": "application/json"}
    if ep.get("key"):
        headers["Authorization"] = f"Bearer {ep['key']}"
    t0 = time.time()
    r = httpx.post(ep["base_url"].rstrip("/") + "/chat/completions", json=body, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"], time.time() - t0


# --------------------------------------------------------------------------- Daten
TRACK_PREFIX = {"r": "receipt", "n": "newtype", "m": "multipage", "h": "hard", "p": "photo", "e": "einvoice"}


def _bytes(img: dict) -> bytes:
    return img["bytes"] if img.get("bytes") else Path(img["path"]).read_bytes()


def iter_hf(repo: str, config: str, n: int, seed: int | None, prefix: str | None = None):
    from datasets import Image as HFImage, load_dataset
    ds = load_dataset(repo, config, split="test")
    # Originaldateien statt Dekodieren und PNG-Neukodierung: schneller und byte-gleich mit dem Datensatz
    ds = ds.cast_column("image", HFImage(decode=False))
    if "pages" in ds.column_names:
        ds = ds.cast_column("pages", type(ds.features["pages"])(HFImage(decode=False)))
    if prefix:
        if "track" not in ds.column_names:
            raise SystemExit(f"--prefix gilt nur für v3-Configs (Spalte 'track' fehlt in {config})")
        ds = ds.filter(lambda t: t == TRACK_PREFIX[prefix], input_columns=["track"])
    idx = list(range(len(ds)))
    if seed is not None:
        random.Random(seed).shuffle(idx)
    if n:
        idx = idx[:n]
    for i in idx:
        row = ds[i]
        pages = row.get("pages") or []
        image = [_bytes(p) for p in pages] if len(pages) > 1 else _bytes(row["image"])   # Mehrseiter: alle Seiten
        yield {"id": row["image_id"], "image": image, "gt": json.loads(row["ground_truth"]),
               "qr_payload": row.get("qr_payload"), "country": row["country"], "track": row.get("track")}


def iter_local(d: Path, n: int, seed: int | None, prefix: str | None = None):
    labels = sorted((d / "labels").glob(f"{prefix}_*.json" if prefix else "*.json"))
    if seed is not None:
        random.Random(seed).shuffle(labels)
    if n:
        labels = labels[:n]
    for lp in labels:
        lab = json.loads(lp.read_text(encoding="utf-8"))
        gt = lab["ground_truth"]
        paths = lab.get("image_paths") or [lab["image_path"]]
        imgs = [(d / p).read_bytes() for p in paths]
        yield {"id": lab["image_id"], "image": imgs if len(imgs) > 1 else imgs[0], "gt": gt,
               "qr_payload": lab.get("qr_payload"), "country": gt.get("country") or lab.get("country", "CH"),
               "track": lab.get("track")}


# --------------------------------------------------------------------------- Eval
def run_one(sample: dict, mode: str, ep: dict, timeout: float, no_system: bool, country_hint: bool) -> metrics.SampleScore:
    system = None if no_system else system_prompt(sample["country"] if country_hint else None)
    use_schema = mode in ("schema", "verified")
    try:
        content, lat = call(ep, sample["image"], system, INSTRUCTION, use_schema, timeout)
    except httpx.HTTPStatusError:
        if not use_schema:
            raise
        content, lat = call(ep, sample["image"], system, INSTRUCTION, False, timeout)
    pred = loads_beleg(content)
    report = None
    if mode == "verified" and pred is not None:
        if sample.get("qr_payload"):
            pred = checks.merge_oracle(pred, sample["qr_payload"])
        report = checks.verify(pred, checks.qr_oracle(sample.get("qr_payload")))
    return metrics.score_sample(sample["gt"], pred, report, lat)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--mode", choices=["raw", "schema", "verified"], default="raw")
    ap.add_argument("--base-url", default=os.environ.get("BELEGBENCH_BASE_URL", "http://localhost:11434/v1"))
    ap.add_argument("--key", default=os.environ.get("BELEGBENCH_API_KEY", ""))
    ap.add_argument("--dataset", default="keyvan-ai/belegbench")
    ap.add_argument("--config", default="v3-ch", help="v3-ch | v3-de | v3-at | ch | de | at | ch-v1")
    ap.add_argument("--local", default=None, help="lokales Verzeichnis (labels/ + images/) statt HF")
    ap.add_argument("--prefix", default=None, choices=sorted(TRACK_PREFIX),
                    help="v3: nur eine Spur (r Kassenbon, n neue Belegarten, m Mehrseiter, h Sonderfälle, p Foto, e E-Rechnung)")
    ap.add_argument("--n", type=int, default=0, help="0 = alle")
    ap.add_argument("--seed", type=int, default=None, help="Zufallsauswahl der n Belege (sonst die ersten n)")
    ap.add_argument("--workers", type=int, default=int(os.environ.get("BELEGBENCH_WORKERS", "2")))
    ap.add_argument("--timeout", type=float, default=300.0)
    ap.add_argument("--no-system", action="store_true")
    ap.add_argument("--no-country-hint", action="store_true")
    ap.add_argument("--label", default=None)
    ap.add_argument("--out", default="belegbench/results")
    a = ap.parse_args()
    label = a.label or a.model
    samples = list(iter_local(Path(a.local), a.n, a.seed, a.prefix) if a.local else iter_hf(a.dataset, a.config, a.n, a.seed, a.prefix))
    ep = {"base_url": a.base_url, "model": a.model, "key": a.key}
    cfg = (Path(a.local).name if a.local else a.config) + (f"-{a.prefix}" if a.prefix else "")
    print(f"BelegBench: {label} [{a.mode}] · {cfg} · {len(samples)} Belege · {a.base_url} · {a.workers} Worker", flush=True)

    scores, errs, by_track = [], 0, {}
    with cf.ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(run_one, s, a.mode, ep, a.timeout, a.no_system, not a.no_country_hint): s for s in samples}
        for i, f in enumerate(cf.as_completed(futs), 1):
            try:
                sc = f.result()
                scores.append(sc)
                by_track.setdefault(futs[f].get("track") or "-", []).append(sc)
                print(f"  [{i}/{len(samples)}] ok        ", end="\r", flush=True)
            except Exception as e:  # noqa: BLE001
                errs += 1
                print(f"  [{i}/{len(samples)}] FEHLER {futs[f]['id']}: {type(e).__name__}: {str(e)[:120]}", flush=True)

    agg = metrics.aggregate(scores)
    print("\n\n" + metrics.TABLE_HEADER)
    print(metrics.table_row(f"{label} [{a.mode}] {cfg}", agg))
    print(f"\ncorrect={agg.counts['correct']} wrong={agg.counts['wrong']} missed={agg.counts['missed']} "
          f"halluziniert={agg.counts['hallucinated']} true_null={agg.counts['true_null']} | Inferenz-Fehler={errs}\n")
    print(metrics.field_accuracy_table(agg))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    res = {"model": label, "mode": a.mode, "config": cfg, "n": agg.n, "field_em": round(agg.field_em, 4),
           "hallucination_rate": round(agg.hallucination_rate, 4), "verify_catch_rate": round(agg.verify_catch_rate, 4),
           "avg_latency": round(agg.avg_latency, 3), "parse_fail": agg.parse_fail, "inference_errors": errs,
           "counts": agg.counts, "per_field": agg.per_field}
    if len(by_track) > 1:                       # v3: Auswertung je Spur
        res["per_track"] = {}
        for t, lst in sorted(by_track.items()):
            g = metrics.aggregate(lst)
            res["per_track"][t] = {"n": g.n, "field_em": round(g.field_em, 4), "hallucination_rate": round(g.hallucination_rate, 4),
                                   "parse_fail": g.parse_fail, "avg_latency": round(g.avg_latency, 3), "counts": g.counts}
            print(metrics.table_row(f"  Spur {t}", g))
    fn = out / f"{label.replace('/', '_').replace(':', '_')}_{cfg}_{a.mode}.json"
    fn.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print("→", fn)


if __name__ == "__main__":
    main()
