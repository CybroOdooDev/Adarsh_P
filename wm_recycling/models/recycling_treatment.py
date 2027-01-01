from odoo import api, fields, models
from odoo.exceptions import UserError


class WasteBatchTreatment(models.Model):
    _inherit = 'waste.batch'

    treatment_method = fields.Selection([
        ('recycling', 'Recycling / Material Recovery'),
        ('incineration', 'Incineration (Energy Recovery)'),
        ('landfill', 'Landfill Disposal'),
        ('composting', 'Composting'),
        ('anaerobic_digestion', 'Anaerobic Digestion'),
        ('chemical_treatment', 'Chemical / Thermal Treatment'),
        ('final_destruction', 'Final Destruction'),
    ], string='Treatment Method', default='recycling', required=True, tracking=True)
    disposal_order_ids = fields.One2many(
        'wm.disposal.order',
        'waste_batch_id',
        string='Disposal Orders',
    )
    disposal_order_count = fields.Integer(
        string='Disposal Order Count',
        compute='_compute_disposal_order_count',
    )

    @api.depends('disposal_order_ids')
    def _compute_disposal_order_count(self):
        for batch in self:
            batch.disposal_order_count = len(batch.disposal_order_ids)

    def action_create_disposal_order(self):
        self.ensure_one()
        if self.treatment_method == 'recycling':
            raise UserError(self.env._("Select a non-recycling treatment method to create a Disposal Order."))
        qty = sum(
            ln.remaining_qty if self.sorted_batch_ids else ln.quantity
            for ln in self.line_ids
        )
        order = self.env['wm.disposal.order'].create({
            'waste_batch_id': self.id,
            'treatment_method': self.treatment_method,
            'destroyed_weight': qty,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Disposal Order'),
            'res_model': 'wm.disposal.order',
            'res_id': order.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_view_disposal_orders(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Disposal Orders'),
            'res_model': 'wm.disposal.order',
            'view_mode': 'list,form',
            'domain': [('waste_batch_id', '=', self.id)],
            'context': {'default_waste_batch_id': self.id},
        }

    def write(self, vals):
        res = super().write(vals)
        if vals.get('status') == 'disposed':
            for batch in self:
                if batch.inspection_state == 'failed' and not batch.disposal_order_ids:
                    method = batch.treatment_method if batch.treatment_method != 'recycling' else 'final_destruction'
                    self.env['wm.disposal.order'].create({
                        'waste_batch_id': batch.id,
                        'treatment_method': method,
                        'destroyed_weight': sum(batch.line_ids.mapped('quantity')),
                    })
        return res


class RecyclingOrderTreatmentCompat(models.Model):
    _inherit = 'recycling.order'

    treatment_method = fields.Selection(
        related='waste_batch_id.treatment_method',
        string='Treatment Method',
        readonly=True,
    )
    disposal_facility_id = fields.Many2one('wm.disposal.facility', string='Treatment / Disposal Facility')
    destruction_date = fields.Datetime(string='Treatment / Destruction Date')
    destroyed_weight = fields.Float(string='Treated / Destroyed Weight (kg)')
    witness_name = fields.Char(string='Supervisor / Witness')
    destruction_certificate_ref = fields.Char(string='Certificate of Destruction Ref.')
    destruction_certificate_file = fields.Binary(string='Certificate Document')
    destruction_certificate_filename = fields.Char(string='Certificate Filename')
    treatment_notes = fields.Text(string='Treatment / Destruction Notes')
