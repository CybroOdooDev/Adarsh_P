# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import UserError


class FpNcr(models.Model):
    """CAPA raised from food safety deviations. Closing is blocked until the CAPA is closed."""

    _inherit = 'fp.ncr'

    def _fp_em_closed(self):
        """The closed NCRs raised by environmental monitoring."""
        return self.filtered(lambda n: n.state == 'closed' and n.source_model == 'fp.em.sample')

    def write(self, vals):
        """A closed environmental NCR cannot be edited by anyone."""
        if any(not k.startswith(('message_', 'activity_', 'my_activity')) for k in vals):
            locked = self._fp_em_closed()
            if locked:
                raise UserError(self.env._(
                    "%s is closed and cannot be edited.", ', '.join(locked.mapped('name'))))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_em_closed(self):
        if self._fp_em_closed():
            raise UserError(self.env._("A closed environmental NCR cannot be deleted."))

    def _fp_open_capa(self, action_text, responsible=None):
        """Raise the CAPA of this NCR with the corrective action the plan defines, and
        start the NCR review: work has begun on it."""
        self.ensure_one()
        capa = self.env['fp.capa'].sudo().create({
            'title': self.name,
            'source': 'ncr',
            'ncr_id': self.id,
            'lot_id': self.lot_id.id,
            'product_id': self.lot_id.product_id.id,
            'description': self.description,
            'corrective_action': action_text,
            'responsible_id': (responsible or self.env.user).id,
        })
        self.sudo().action_review()
        return capa

    def _fp_check_capa_closed(self):
        self.ensure_one()
        capas = self.sudo().capa_ids.filtered(lambda capa: capa.state != 'cancel')
        pending = capas.filtered(lambda capa: capa.state != 'closed')
        if pending:
            raise UserError(self.env._(
                "NCR %(ncr)s still has CAPAs that are not closed: %(capas)s.",
                ncr=self.name, capas=', '.join(pending.mapped('name'))))
        if self.source == 'fp_safety' and not capas:
            raise UserError(self.env._(
                "NCR %s comes from food safety and needs a closed CAPA before it can be closed.", self.name))

    def action_close(self, reason=None, hold_decision=None):
        for ncr in self.filtered(lambda n: n.state != 'closed'):
            ncr._fp_check_capa_closed()
        return super().action_close(reason=reason, hold_decision=hold_decision)
