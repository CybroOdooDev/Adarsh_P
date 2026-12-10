from odoo import _, fields, models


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
    temperature_ok = fields.Boolean(string='Temperature OK', default=False)
    cleanliness_ok = fields.Boolean(string='Cleanliness OK', default=False)
    pest_free = fields.Boolean(string='Pest Free', default=False)
    odor_free = fields.Boolean(string='Odor Free', default=False)
    load_secured = fields.Boolean(string='Load Secured', default=False)
    documents_complete = fields.Boolean(string='Documents Complete', default=False)
    vehicle_inspection_ok = fields.Boolean(string='Vehicle Condition OK', default=False)
    inspection_notes = fields.Text(string='Inspection Notes')
    state = fields.Selection(
        selection=[('draft', 'Draft'), ('passed', 'Passed'), ('failed', 'Failed')],
        string='Status',
        default='draft',
        required=True,
        tracking=True,
    )

    def action_pass(self):
        self.write({'state': 'passed'})

    def action_fail(self):
        for rec in self:
            rec.write({'state': 'failed'})
            reason = rec.inspection_notes or _('Vehicle & container inspection failed.')
            self.env['arrival.hooks'].raise_hold(rec.gate_entry_id, reason)
