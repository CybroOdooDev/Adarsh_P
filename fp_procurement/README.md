# Gate Entry & Weighbridge Management (`gate_weighbridge`)

Manage vehicles arriving at and leaving the premises, record their weighments on a weighbridge, and link both to Purchase Orders and Stock Receipts (via the auto-installed `gate_weighbridge_stock` bridge module).

## Dependencies
- `base`
- `mail`

## Integration Hook Layer (`arrival.hooks`)

The abstract model `arrival.hooks` in `models/arrival_hooks.py` provides a clean integration boundary for `fp_base` and other suite modules. Each hook has a working local default:

| Hook Method | Inputs | Default Behaviour | `fp_base` Replacement |
|---|---|---|---|
| `log_change(record, field, old, new, reason)` | `record` (Model), `field` (str), `old` (any), `new` (any), `reason` (str) | Posts a chatter message on `record` and creates an immutable `arrival.audit.log` row (create-only; `write`/`unlink` raise `UserError`). | Replace with `fp_base` centralized audit logging. |
| `require_signature(record, meaning, password=None)` | `record` (Model), `meaning` (str), `password` (str, optional) | Opens `arrival.signature.wizard` for password re-entry if `password` is not provided; verifies credentials and logs who, when, and meaning via `log_change`. | Replace with `fp_base` e-signature service. |
| `raise_hold(record, reason)` | `record` (Model), `reason` (str) | Sets `on_hold = True` on `record` and creates an `arrival.ncr` note (`open` state). | Replace with `fp_base` hold management and NCR workflow. |
| `check_receipt_rules(picking)` | `picking` (`stock.picking`) | Returns a list of blocking messages if any linked inward `gate.entry` is `on_hold` or lacks a `done` weighbridge ticket. Called from `stock.picking.button_validate` in `gate_weighbridge_stock`. | Replace with `fp_base` `receipt` gate event. |
| `check_supplier_approved(partner)` | `partner` (`res.partner`) | Checks `partner.supplier_approved` and `partner.certificate_valid_until >= today`. | Replace with `fp_base` supplier-approval data. |
