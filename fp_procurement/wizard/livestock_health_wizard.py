from odoo import _, api, fields, models
from odoo.exceptions import UserError


class LivestockHealthResultWizard(models.TransientModel):
    """Asks the health result of a batch when some of the tests of its health check failed."""
    _name = 'livestock.health.result.wizard'
    _description = 'Health Result of a Batch'

    check_id = fields.Many2one('fp.quality.check', required=True, ondelete='cascade')
    all_failed = fields.Boolean(help='Every test failed: the batch is rejected.')
    failed_tests = fields.Char(compute='_compute_failed_tests')
    health_result = fields.Selection(
        [('held', 'Held for Re-examination'), ('rejected', 'Rejected'), ('dead', 'Dead on Arrival')],
        string='Health Result', required=True)
    rejection_reason_id = fields.Many2one(
        'carcass.rejection.reason', string='Reason', domain="[('applies_to', 'in', ('animal', 'both'))]")
    outcome = fields.Selection(
        [('separate_slaughter', 'Slaughtered separately (suspect)'), ('condemned', 'Condemned and disposed of')],
        string='Outcome')

    @api.depends('check_id')
    def _compute_failed_tests(self):
        for wiz in self:
            wiz.failed_tests = ', '.join(wiz.check_id.line_ids.filtered(lambda l: l.state == 'fail').mapped('name'))

    def action_confirm(self):
        self.ensure_one()
        if self.all_failed and self.health_result == 'held':
            raise UserError(_('Every test failed: the batch is rejected or arrived dead.'))
        if self.health_result in ('held', 'rejected') and not self.rejection_reason_id:
            raise UserError(_('Choose the reason.'))
        if self.health_result == 'rejected' and not self.outcome:
            raise UserError(_('Choose what happens to the rejected animals.'))
        self.check_id.write({
            'health_result': self.health_result,
            'rejection_reason_id': self.rejection_reason_id.id if self.health_result != 'dead' else False,
            'outcome': self.outcome if self.health_result == 'rejected' else False,
        })
        self.check_id.action_validate()
        return {'type': 'ir.actions.act_window_close'}


class CarcassCheckResultWizard(models.TransientModel):
    """Asks how a carcass is decided when tests of its inspection check failed."""
    _name = 'carcass.check.result.wizard'
    _description = 'Carcass Decision after a Failed Inspection'

    check_id = fields.Many2one('fp.quality.check', required=True, ondelete='cascade')
    failed_tests = fields.Char(compute='_compute_failed_tests')
    inspection_result = fields.Selection(
        [('partial', 'Passed After Trimming'), ('cook_only', 'Passed for Cooking Only'), ('rejected', 'Rejected')],
        string='Inspection Result', required=True, default='rejected')
    rejected_weight = fields.Float(string='Trimmed Weight (kg)', help='Weight of the part that is cut off and rejected.')
    rejection_reason_id = fields.Many2one(
        'carcass.rejection.reason', string='Reason', domain="[('applies_to', 'in', ('carcass', 'both'))]")
    rejection_reason = fields.Text(string='Details')

    @api.depends('check_id')
    def _compute_failed_tests(self):
        for wiz in self:
            wiz.failed_tests = ', '.join(wiz.check_id.line_ids.filtered(lambda l: l.state == 'fail').mapped('name'))

    def action_confirm(self):
        self.ensure_one()
        carcass = self.check_id.carcass_id
        if not self.rejection_reason_id:
            raise UserError(_('Choose the reason for the decision.'))
        if carcass.state not in ('draft', 'retained'):
            raise UserError(_('Only carcasses awaiting inspection or retained can be decided.'))
        if self.inspection_result == 'partial' and self.rejected_weight <= 0:
            raise UserError(_('Enter the weight of the part that was trimmed off and rejected.'))
        carcass.write({
            'inspection_result': self.inspection_result,
            'rejected_weight': self.rejected_weight if self.inspection_result == 'partial' else 0.0,
            'rejection_reason_id': self.rejection_reason_id.id,
            'rejection_reason': self.rejection_reason or False,
        })
        self.check_id.with_context(fp_carcass_decided=True).action_validate()
        return {'type': 'ir.actions.act_window_close'}
