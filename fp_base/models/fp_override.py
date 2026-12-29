# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpOverride(models.Model):
    """Every override of a hold or gate, with who and why. Append-only."""

    _name = 'fp.override'
    _description = 'Food Processing Override Log'
    _order = 'id desc'

    event = fields.Char(required=True, readonly=True, index=True)
    res_model = fields.Char(string='Model', readonly=True)
    res_id = fields.Many2oneReference(string='Record', model_field='res_model', readonly=True)
    record_name = fields.Char(readonly=True)
    failures = fields.Text(readonly=True)
    reason = fields.Text(required=True, readonly=True)
    user_id = fields.Many2one('res.users', required=True, readonly=True, default=lambda self: self.env.user)
    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    event_date = fields.Datetime(required=True, readonly=True, default=fields.Datetime.now)

    @api.model
    def check_override_allowed(self):
        if not (self.env.su or self.env.user.has_group('fp_base.group_fp_manager')):
            raise UserError(self.env._("Only a Food Processing Manager can override a block."))

    @api.model
    def log(self, event, record, failures, reason):
        values = {
            'event': event,
            'failures': '\n'.join(failures),
            'reason': reason,
        }
        if record and record._name != 'fp.override' and len(record) == 1:
            values.update(res_model=record._name, res_id=record.id, record_name=record.display_name)
        return self.sudo().create(values)

    def write(self, vals):
        raise UserError(self.env._("Override records cannot be edited."))

    def unlink(self):
        raise UserError(self.env._("Override records cannot be deleted."))
