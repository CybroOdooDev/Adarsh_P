from odoo import fields, models


class GateReasonWizard(models.TransientModel):
    _name = 'gate.reason.wizard'
    _description = 'Gate & Weighbridge Reason Wizard'

    action_type = fields.Selection(
        selection=[
            ('refuse_entry', 'Refuse Entry'),
            ('override_exit', 'Override Exit'),
            ('reweigh', 'Reweigh Ticket'),
            ('reopen', 'Reopen Ticket'),
        ],
        string='Action Type',
        required=True,
    )
    gate_entry_id = fields.Many2one(
        comodel_name='gate.entry',
        string='Gate Entry',
    )
    ticket_id = fields.Many2one(
        comodel_name='weighbridge.ticket',
        string='Weighbridge Ticket',
    )
    reason = fields.Text(
        string='Reason',
        required=True,
        help='Provide a clear reason for this action.',
    )

    def action_confirm(self):
        self.ensure_one()
        if self.action_type == 'refuse_entry' and self.gate_entry_id:
            self.gate_entry_id.action_refuse_entry(reason=self.reason)
        elif self.action_type == 'override_exit' and self.gate_entry_id:
            self.gate_entry_id.action_mark_exited(override_reason=self.reason)
        elif self.action_type == 'reweigh' and self.ticket_id:
            self.ticket_id.action_reweigh(reason=self.reason)
        elif self.action_type == 'reopen' and self.ticket_id:
            self.ticket_id.action_reopen(reason=self.reason)
        return {'type': 'ir.actions.act_window_close'}
