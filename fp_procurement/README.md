# Gate Entry & Weighbridge Management (`gate_weighbridge`)

Manage vehicles arriving at and leaving the premises, record their weighments on a weighbridge, and link both to Purchase Orders and Stock Receipts (via the auto-installed `gate_weighbridge_stock` bridge module).

## Dependencies
- `fp_base` (audit log, alerts, NCR, score providers, dashboard cards)
- `mail`, `portal`, `purchase`, `stock`

## Integration Hook Layer (`arrival.hooks`)

The abstract model `arrival.hooks` in `models/arrival_hooks.py` provides a clean integration boundary for `fp_base` and other suite modules. Each hook has a working local default:

| Hook Method | Inputs | Default Behaviour | `fp_base` Replacement |
|---|---|---|---|
| `log_change(record, field, old, new, reason)` | `record` (Model), `field` (str), `old` (any), `new` (any), `reason` (str) | Posts one formatted chatter note on `record` and writes an immutable `fp.audit.log` row (fp_base). | Already uses `fp_base` audit logging. |
| `require_signature(record, meaning, password=None)` | `record` (Model), `meaning` (str), `password` (str, optional) | Opens `arrival.signature.wizard` for password re-entry if `password` is not provided; verifies credentials and logs who, when, and meaning via `log_change`. | Replace with `fp_base` e-signature service. |
| `raise_hold(record, reason)` | `record` (Model), `reason` (str) | Sets `on_hold = True` on `record` and creates an `arrival.ncr` note (`open` state). | Replace with `fp_base` hold management and NCR workflow. |
| `check_receipt_rules(picking)` | `picking` (`stock.picking`) | Returns a list of blocking messages if any linked inward `gate.entry` is `on_hold` or lacks a `done` weighbridge ticket. Called from `stock.picking.button_validate` in `gate_weighbridge_stock`. | Replace with `fp_base` `receipt` gate event. |
| `check_supplier_approved(partner)` | `partner` (`res.partner`) | True when the supplier has an approved, in-date `vendor.approval` and no mandatory certificate is missing or expired. | |
| `check_supplier_certificates(partner)` | `partner` (`res.partner`) | Returns the messages for mandatory certificate types that are missing or expired. Also used by `check_receipt_rules` for incoming receipts. | |

## Weighbridge chatter

Reweigh and Reopen post a single formatted note (status change, cleared tare/net weight, reason) and write the
change with its reason to the `fp_base` audit log (`fp.audit.log`). The ticket inherits `fp.audit.mixin`, so every
weight and state change is logged. Net weight stays 0 until the tare weight is recorded.

## Supplier control

| Feature | Where | How it works |
|---|---|---|
| Scorecard | Supplier Control > Scorecards; criteria in Configuration > Scorecard Criteria | Each card is scored on the **active** criteria. A criterion is either *calculated* (fed by one suite input: on-time delivery, quality acceptance, weighbridge accuracy, vehicle inspection, latest audit, certificate compliance) or *manual* (the evaluator enters the score). Add a criterion to start scoring on it; archive one to stop. **Apply Criteria** (draft cards) refreshes the calculated lines and adds any missing manual lines. A manual line removed from a card returns on the next Apply while its criterion is active. Confirmed by a Gate Manager; vendor approval needs a confirmed scorecard at or above `fp_procurement.min_scorecard_score` (default 60). |
| Risk rating and questionnaires | Supplier Control > Risk Assessments, Configuration > Risk Questionnaires | Questions carry a risky answer, a weight and a critical flag. Score = risky points / possible points. 25+ is Medium, 50+ or any critical risky answer is High. A questionnaire can be sent to the supplier portal. |
| Audit scheduling | Supplier Control > Audits | Daily scheduler plans the next audit 30 days before it falls due (High 6 months, Medium 12, Low 24; parameters `fp_procurement.audit_months_high/medium/low`). Findings with SCAR; major and critical findings open an `fp.ncr`. |
| Certificate expiry control | Supplier Control > Certificates, Configuration > Certificate Types | Types marked Mandatory block gate entry, vendor approval and receipt when missing or expired. Daily scheduler refreshes validity and sends `certificate_expiry` alerts. |
| Supplier portal | `/my/supplier`, Supplier Portal menu | Suppliers upload certificates (reviewed by a Gate Manager), answer questionnaires, view shared scorecards and audits and answer SCARs. Portal access is granted from the supplier form (Supplier Control tab). |
