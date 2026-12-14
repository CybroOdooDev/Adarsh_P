from odoo import fields, models


class ArrivalSignatureWizard(models.TransientModel):
    _name = 'arrival.signature.wizard'
    _description = 'Arrival Electronic Signature Wizard'

    res_model = fields.Char(string='Model', required=True)
    res_id = fields.Integer(string='Record ID', required=True)
    meaning = fields.Char(string='Meaning', required=True, readonly=True)
    password = fields.Char(string='Password', required=True)

    def action_sign(self):
        self.ensure_one()
        record = self.env[self.res_model].browse(self.res_id)
        self.env['arrival.hooks'].require_signature(record, self.meaning, password=self.password)
        return {'type': 'ir.actions.act_window_close'}
