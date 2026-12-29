from odoo import _, fields, models
from odoo.exceptions import UserError


class VehicleInspection(models.Model):
    _name = 'vehicle.inspection'
    _description = 'Vehicle & Container Inspection'
    _inherit = ['mail.thread']
    _order = 'inspection_datetime desc, id desc'

    gate_entry_id = fields.Many2one(
        comodel_name='gate.entry',
        string='Gate Entry',
        required=True,
        ondelete='cascade',
    )
    inspector_id = fields.Many2one(
        comodel_name='res.users',
        string='Inspector',
        default=lambda self: self.env.user,
        required=True,
    )
    inspection_datetime = fields.Datetime(
        string='Inspection Date/Time',
        default=fields.Datetime.now,
        required=True,
    )
    container_number = fields.Char(string='Container / Trailer No.')
    seal_no = fields.Char(string='Seal No.')
    seal_intact = fields.Boolean(string='Seal Intact', default=False)
    temperature = fields.Float(string='Temperature (°C)')
    cleanliness_ok = fields.Boolean(string='Cleanliness', default=False)
    pest_free = fields.Boolean(string='Pest Free', default=False)
    odor_free = fields.Boolean(string='Odor Free', default=False)
    load_secured = fields.Boolean(string='Load Secured', default=False)
    documents_complete = fields.Boolean(string='Documents Complete', default=False)
    vehicle_inspection_ok = fields.Boolean(string='Vehicle Condition', default=False)
    inspection_notes = fields.Text(string='Inspection Notes')
    state = fields.Selection(
        selection=[('draft', 'Draft'), ('passed', 'Passed'), ('failed', 'Failed')],
        string='Status',
        default='draft',
        required=True,
        tracking=True,
    )

    _CHECKLIST = (
        'seal_intact', 'cleanliness_ok', 'pest_free', 'odor_free',
        'load_secured', 'documents_complete', 'vehicle_inspection_ok',
    )

    def action_pass(self):
        for rec in self:
            unticked = [rec._fields[name].string for name in self._CHECKLIST if not rec[name]]
            if unticked:
                raise UserError(_(
                    'The inspection cannot pass until every check is ticked. Missing: %s. '
                    'Use Fail if the vehicle did not meet them.',
                    ', '.join(unticked),
                ))
        self.write({'state': 'passed'})

    def action_fail(self):
        for rec in self:
            rec.write({'state': 'failed'})
            reason = rec.inspection_notes or _('Vehicle & container inspection failed.')
            self.env['arrival.hooks'].raise_hold(rec.gate_entry_id, reason)
