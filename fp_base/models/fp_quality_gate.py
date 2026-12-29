# -*- coding: utf-8 -*-
from odoo import api, models


class FpGateCheck(models.AbstractModel):
    _inherit = 'fp.gate.check'

    @api.model
    def _fp_gate_rules(self, event, record):
        """Add the QC rule to the receipt gate: blocking checks must pass (a retested lab error does not block)."""
        failures = super()._fp_gate_rules(event, record)
        if event == 'receipt_validate' and record and record._name == 'stock.picking':
            checks = record.sudo().fp_check_ids

            def superseded(check):
                """A check that failed on a lab error and was retested successfully."""
                # failed on a laboratory error (every OOS invalidated) and retested successfully
                return (check.state == 'fail' and check.oos_ids
                        and all(o.conclusion == 'invalid' for o in check.oos_ids)
                        and any(c.state == 'pass' and c.move_id == check.move_id
                                and c.product_id == check.product_id for c in checks))

            blocking = checks.filtered(
                lambda c: c.blocking and c.state not in ('pass', 'cancel') and not superseded(c))
            if blocking:
                failures.append(('qc_checks_open', self.env._(
                    "Quality checks must pass before validating %(picking)s: %(checks)s",
                    picking=record.name, checks=', '.join(blocking.mapped('name')))))
        return failures


class FpScoreProvider(models.AbstractModel):
    _inherit = 'fp.score.provider'

    @api.model
    def _fp_scores(self, partner, date_from=None, date_to=None):
        """Add the share of received lots that passed QC to the supplier score."""
        scores = super()._fp_scores(partner, date_from, date_to)
        domain = [
            ('check_type', '=', 'receipt'), ('state', 'in', ('pass', 'fail')),
            ('picking_id.partner_id', 'child_of', partner.commercial_partner_id.ids),
        ]
        if date_from:
            domain.append(('date_done', '>=', date_from))
        if date_to:
            domain.append(('date_done', '<=', date_to))
        data = self.env['fp.quality.check'].sudo()._read_group(domain, ['state'], ['__count'])
        counts = dict(data)
        total = sum(counts.values())
        if total:
            scores.append({
                'code': 'quality_acceptance',
                'label': self.env._("QC acceptance of received lots"),
                'value': 100.0 * counts.get('pass', 0) / total,
                'weight': 40.0,
            })
        return scores


class FpSectionProvider(models.AbstractModel):
    _inherit = 'fp.section.provider'

    @api.model
    def _fp_sections(self, batch):
        """Add the QC results of the lot to the batch record sections."""
        sections = super()._fp_sections(batch)
        lot = False
        for fname in ('lot_producing_id', 'lot_id'):
            if fname in batch._fields and batch[fname]:
                lot = batch[fname]
                break
        if not lot:
            return sections
        checks = self.env['fp.quality.check'].sudo().search(
            [('lot_id', '=', lot.id), ('state', 'in', ('pass', 'fail'))])
        lines = []
        for check in checks:
            for line in check.line_ids:
                lines.append({
                    'label': f"{check.name} - {line.name}",
                    'value': f"{line.measured_value:g} {line.unit or ''}".strip()
                             if line.test_type == 'numeric'
                             else ((line.result_select if line.test_type == 'pass_fail' else line.result_text) or ''),
                })
        if lines:
            sections.append({
                'sequence': 40, 'module': 'fp_quality',
                'title': self.env._("Quality control results"), 'lines': lines,
            })
        return sections
