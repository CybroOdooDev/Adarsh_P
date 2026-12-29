# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpCapa(models.Model):
    _inherit = 'fp.capa'

    source = fields.Selection(selection_add=[('em', 'Environmental Monitoring')], ondelete={'em': 'set default'})
    em_sample_id = fields.Many2one('fp.em.sample', string='Environmental Sample', index='btree_not_null')

    def _fp_em_closed(self):
        """The closed CAPAs raised by environmental monitoring."""
        return self.filtered(lambda c: c.state == 'closed' and c.em_sample_id)

    def write(self, vals):
        """A closed environmental CAPA cannot be edited, reopened or cancelled by anyone."""
        if any(not k.startswith(('message_', 'activity_', 'my_activity')) for k in vals):
            locked = self._fp_em_closed()
            if locked:
                raise UserError(self.env._(
                    "%s is closed and cannot be edited.", ', '.join(locked.mapped('name'))))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_em_closed(self):
        if self._fp_em_closed():
            raise UserError(self.env._("A closed environmental CAPA cannot be deleted."))
