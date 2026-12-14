![BelegBench](assets/belegbench-banner.png)

# BelegBench

Benchmark für die Extraktion strukturierter Daten aus Belegen der Schweiz, Deutschlands und Österreichs – Rechnungen,
Kassenbons, Mahnungen, Lieferscheine, mehrseitige Rechnungen und E-Rechnungen in Deutsch, Französisch und Italienisch.

BelegBench misst, wie vollständig und korrekt ein Modell die Angaben eines Belegs als JSON wiedergibt und wie häufig es Werte
ausgibt, die auf dem Beleg nicht stehen. Alle Belege sind synthetisch erzeugt; die Ground Truth ist vollständig, arithmetisch
konsistent und enthält ausschließlich gedruckte Angaben. BelegBench ist die Referenz für
[Belegant](https://huggingface.co/keyvan-ai/belegant-4b).

Datensatz: **[huggingface.co/datasets/keyvan-ai/belegbench](https://huggingface.co/datasets/keyvan-ai/belegbench)**

| Config | Version | Belege | Inhalt |
|---|---|---|---|
| `v3-de` · `v3-at` · `v3-ch` | v3 | 3 668 · 3 217 · 3 115 | Kassenbons, neue Belegarten, Mehrseiter, Sonderfälle, Fotos, E-Rechnungen |
| `de` · `at` · `ch` | v2 | je 3 334 | A4-Rechnungen, Gutschriften, Kleinbetragsrechnungen, Scans |
| `ch-v1` | v1 | 300 | Schweizer QR-Rechnungen |

## Benchmark ausführen

```bash
pip install git+https://github.com/Keyvanhardani/belegbench
# v3, Config de, 500 zufällige Belege
python -m belegbench.run_eval --model <modell> --base-url http://localhost:8000/v1 --config v3-de --n 500 --seed 1 --mode verified
# nur Kassenbons aus Österreich
python -m belegbench.run_eval --model <modell> --base-url http://localhost:8000/v1 --config v3-at --prefix r --mode verified
```

Unterstützt werden OpenAI-kompatible Endpunkte (`/v1/chat/completions`) und die Ollama-Chat-API. Modi: `raw` (freies JSON),
`schema` (striktes JSON-Schema), `verified` (Schema, Übernahme der Zahlfelder aus dem QR-Code, deterministische Prüfungen).
Metriken: Field-EM, Halluzinationsrate, Verify-Catch-Rate, Parse-Fehler und Latenz – gesamt, je Feld und bei v3 je Spur.

## v3 (0.3.0)

10 000 Belege in sechs Spuren, je Land eine Config. Der Präfix der `image_id` bzw. das Feld
`track` kennzeichnet die Spur; mit `--prefix` lässt sich eine einzelne Spur auswerten.

| Spur | Präfix | Inhalt | DE | AT | CH | Summe |
|---|---|---|---|---|---|---|
| receipt | `r` | Kassenbons | 1 000 | 1 000 | 1 000 | 3 000 |
| newtype | `n` | Mahnungen, Lieferscheine, Abschlags- und Schlussrechnungen | 667 | 667 | 666 | 2 000 |
| multipage | `m` | Mehrseitige Rechnungen | 334 | 333 | 333 | 1 000 |
| hard | `h` | Sonderfälle | 400 | 300 | 300 | 1 000 |
| photo | `p` | A4-Belege als Smartphone-Foto | 667 | 667 | 666 | 2 000 |
| einvoice | `e` | E-Rechnungen (ZUGFeRD / Factur-X, EN 16931) | 600 | 250 | 150 | 1 000 |
| **Summe** | | | **3 668** | **3 217** | **3 115** | **10 000** |

- **Kassenbons:** Thermodruck 58 / 80 mm, je Land 40 % sauber, 30 % gescannt, 30 % fotografiert. DE mit TSE-Angaben
  (657 Bons zusätzlich mit DSFinV-K-QR-Code), AT mit RKSV-Code (971 Bons),
  CH mit Rappenrundung bei Barzahlung; Bar-, Karten- und Mobilzahlung, Rückgeld, Rabatte, Pfand, Kartenzahlungsbelege auf demselben Bon.
- **Neue Belegarten:** 600 Mahnungen (Mahnstufe, Mahngebühr, neue Zahlungsfrist), 401
  Lieferscheine (ohne Preise), 399 Abschlagsrechnungen und 600
  Schlussrechnungen mit Abzug geleisteter Abschläge.
- **Mehrseiter:** 12 bis 48 Positionen auf 2 bis 4 Seiten mit wiederholtem Tabellenkopf und Seitenzählung;
  alle Seiten werden gemeinsam übergeben.
- **Sonderfälle:** Fremdwährung, Reverse Charge, Skonto, abgezogene Abschläge, Kleinunternehmer, gemischte Steuersätze,
  Rabattzeilen, Gutschriften, sehr kleine und sehr große Beträge, Lohnanteil.
- **Fotos:** A4-Belege auf realistischen Unterlagen mit Perspektive, Licht, Schatten, Unschärfe und Rauschen; jedes Foto erfüllt
  eine Mindestauflösung des Belegs.
- **E-Rechnungen:** PDF/A-3 mit eingebettetem CII-XML (Profil EN 16931). Neben dem Bild enthält jede Zeile das Hybrid-PDF
  (`einvoice_pdf`), sodass auch XML-basierte Verfahren geprüft werden können.

**Schema v3:** 45 Felder – die 35 Felder aus v2 und zehn neue: `transaction_time`, `payment_method` (cash · card · mobile · voucher · mixed), `amount_tendered`,
`change`, `cash_rounding`, `register_id`, `tse_transaction_number`, `original_invoice_number`, `advance_payments_total`,
`reminder_fee`; neue Belegarten `receipt`, `reminder`, `delivery_note`, `advance_invoice`, `final_invoice`.
Belege mit DSFinV-K- oder RKSV-Code liefern im Modus `verified` zusätzlich Betrag, Zeitpunkt und Belegnummer aus dem Code.

**Rechtsstand 2026:** Belegdaten 05.01.–27.11.2026. AT: 4,9 % auf ausgewählte Grundnahrungsmittel ab 01.07.2026;
DE: 7 % auf Speisen in der Gastronomie ab 01.01.2026; CH: 8,1 / 2,6 / 3,8 %.

### Qualitätssicherung

- Beträge, Steuerbeträge und Summen sind arithmetisch konsistent; IBAN, QR-Referenz, Creditor Reference (RF),
  UID / USt-IdNr. / ATU und Steuernummern tragen gültige Prüfziffern.
- Jeder Wert der Ground Truth wird nach dem Rendern auf dem Beleg nachgewiesen (Druckzeilen bzw. PDF-Textebene). Belege ohne
  vollständigen Nachweis werden verworfen und durch ein Szenario derselben Spur, desselben Landes und derselben Erfassungsart ersetzt.
- Jeder QR-Code wird nach dem Rendern zurückgelesen; Swiss QR, EPC-QR, DSFinV-K- und RKSV-Codes werden gegen die Ground Truth
  abgeglichen. Codes, die auf Scans oder Fotos nicht mehr lesbar sind, sind in `qr_readable` markiert.
- E-Rechnungen: XSD-Prüfung beim Erzeugen, Abgleich des Gesamtbetrags aus dem eingebetteten CII-XML, alle 1 000 Dateien mit Mustang gegen EN 16931 (Schematron) und PDF/A-3 validiert: gültig. Hinweise ohne Fehler: PEPPOL-EN16931-R008 bei 989 Dateien.
- Abschließende Prüfung des gesamten Testsets: 10 000 Belege, 0 Fehler;
  keine Firma aus v2.

## Grundsatz der Ground Truth

Die Ground Truth enthält ausschließlich Angaben, die auf dem Beleg gedruckt sind. Ist eine Angabe nicht vorhanden, ist das Feld
`null`. Gibt ein Modell für ein solches Feld einen Wert aus, wird das als Halluzination gezählt. Die **Halluzinationsrate**
(Anteil der Felder mit Ground Truth `null`, für die ein Wert ausgegeben wurde) ist neben **Field-EM** (exakte Treffer über die
gedruckten Felder) die zentrale Kennzahl.

## Ergebnisse

Modus `verified`, [Belegant-4B](https://huggingface.co/keyvan-ai/belegant-4b) (Stand Dezember 2026, bf16-Gewichte). Belege und Lieferanten des Testsets sind nicht im Training enthalten.

### v3 – vollständiges Testset

| Modell | Config | n | Field-EM | Halluzinationsrate | Parse-Fehler |
|---|---|---|---|---|---|
| Belegant-4B | `v3-de` | 3 668 | 98,3 % | 1,5 % | 1/3 668 |
| Belegant-4B | `v3-at` | 3 217 | 99,2 % | 0,9 % | 0/3 217 |
| Belegant-4B | `v3-ch` | 3 115 | 98,8 % | 0,4 % | 4/3 115 |

Je Spur (Field-EM / Halluzinationsrate):

| Spur | DE Field-EM | DE Halluz. | AT Field-EM | AT Halluz. | CH Field-EM | CH Halluz. |
|---|---|---|---|---|---|---|
| `r` receipt | 99,0 % | < 0,1 % | 99,2 % | 0,0 % | 98,9 % | 0,1 % |
| `n` newtype | 97,1 % | 1,3 % | 98,0 % | 1,0 % | 97,5 % | 0,4 % |
| `m` multipage | 98,2 % | 3,0 % | 99,6 % | 1,9 % | 98,9 % | 0,8 % |
| `h` hard | 97,9 % | 2,6 % | 99,0 % | 2,2 % | 98,6 % | 0,6 % |
| `p` photo | 98,7 % | 1,9 % | 99,7 % | 1,4 % | 99,7 % | 0,5 % |
| `e` einvoice | 98,7 % | 2,9 % | 99,8 % | 1,9 % | 99,8 % | 0,8 % |

### v2 – je Config n = 300 (Seed 1)

| Modell | Config | n | Field-EM | Halluzinationsrate | Parse-Fehler |
|---|---|---|---|---|---|
| Belegant-4B | `ch` | 300 | 98,7 % | 1,7 % | 0/300 |
| Belegant-4B | `de` | 300 | 96,8 % | 6,6 % | 0/300 |
| Belegant-4B | `at` | 300 | 98,8 % | 3,1 % | 0/300 |

### v1 – Config `ch-v1`

| Modell | Config | n | Field-EM | Halluzinationsrate | Parse-Fehler |
|---|---|---|---|---|---|
| Belegant-4B | `ch-v1` | 300 | > 99,9 % | 0,0 % | 0/300 |

*Field-EM und Halluzinationsrate wie oben definiert; Ergebnisdateien in `belegbench/results/`.*

## Paket

- `belegbench/schema.py` – Extraktionsschema (45 Felder, pydantic) und striktes JSON-Schema
- `belegbench/checks.py` – deterministische Prüfungen (IBAN mod-97, QR-Referenz, RF / ISO 11649, CHE-UID, USt-IdNr., ATU) und
  QR-Parser (Swiss QR, EPC, DSFinV-K, RKSV)
- `belegbench/metrics.py` – Field-EM, Halluzinationsrate, Verify-Catch-Rate
- `belegbench/run_eval.py` – Eval-Harness

## Lizenz

Apache-2.0
