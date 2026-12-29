# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpClosureWizard(models.TransientModel):
    """Asked after a passed retest or calibration: close the NCR and CAPA of the
    failure now, or keep them open for verification.

    Any module can use it: ``return self.env['fp.closure.wizard']._fp_open_for(ncrs, message)``
    from the button that records the pass.
    """

    _name = 'fp.closure.wizard'
    _description = 'NCR and CAPA Closure Decision'

    message = fields.Text(readonly=True)
    ncr_ids = fields.Many2many('fp.ncr', string='NCR', readonly=True)
    capa_ids = fields.Many2many('fp.capa', string='CAPA', readonly=True)
    decision = fields.Selection(
        [('keep', 'Keep open for verification'), ('close', 'Close now')], required=True, default='keep')
    verification = fields.Text(
        string='Verification result',
        help="How it was checked that the problem is solved. Recorded on the CAPA and as the NCR close reason.")
    hold_decision = fields.Selection(
        [('release', 'Release'), ('reject', 'Reject')], help="What happens to the open hold of the NCR.")
    has_open_hold = fields.Boolean(compute='_compute_has_open_hold')

    @api.depends('ncr_ids')
    def _compute_has_open_hold(self):
        for wizard in self:
            wizard.has_open_hold = 'open' in wizard.ncr_ids.hold_id.mapped('state')

    @api.model
    def _fp_open_for(self, ncrs, message, capas=None):
        """Action opening the wizard for what is still open among these NCRs, their CAPAs
        and ``capas``. False when nothing is left to decide."""
        ncrs = ncrs.sudo()
        capas = ncrs.capa_ids | (capas.sudo() if capas else self.env['fp.capa'])
        ncrs = ncrs.filtered(lambda ncr: ncr.state != 'closed')
        capas = capas.filtered(lambda capa: capa.state not in ('closed', 'cancel'))
        if not ncrs and not capas:
            return False
        wizard = self.create({
            'message': message, 'ncr_ids': [(6, 0, ncrs.ids)], 'capa_ids': [(6, 0, capas.ids)]})
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Close NCR and CAPA?"),
            'res_model': self._name, 'res_id': wizard.id, 'view_mode': 'form',
            'views': [(False, 'form')], 'target': 'new',
        }

    def _fp_may_close(self, ncrs, capas):
        """Whether someone who is not a Food Processing Manager may close these records.
        Extended by modules whose own roles decide the pass."""
        return False

    def action_confirm(self):
        self.ensure_one()
        ncrs = self.env['fp.ncr'].browse(self.ncr_ids.ids).filtered(lambda ncr: ncr.state != 'closed')
        capas = self.env['fp.capa'].browse(self.capa_ids.ids).filtered(
            lambda capa: capa.state not in ('closed', 'cancel'))
        if self.decision == 'keep':
            body = self.env._("Kept open for verification. %s", self.message or '')
            for ncr in ncrs.sudo():
                ncr.message_post(body=body, author_id=self.env.user.partner_id.id)
                ncr.action_review()
            for capa in capas.sudo():
                capa.message_post(body=body, author_id=self.env.user.partner_id.id)
                if capa.corrective_action or capa.preventive_action:
                    capa.action_to_verification()
            return {'type': 'ir.actions.act_window_close'}
        manager = self.env.user.has_group('fp_base.group_fp_manager')
        if not manager and not self._fp_may_close(ncrs, capas):
            raise UserError(self.env._(
                "Only a Food Processing Manager can close an NCR or CAPA. Keep them open for verification."))
        if not self.verification:
            raise UserError(self.env._("Enter the verification result before closing."))
        if manager:
            for capa in capas:
                capa.effectiveness_check = capa.effectiveness_check or self.verification
                capa.action_close()
        else:
            capas.sudo()._fp_auto_close(self.verification)
            ncrs = ncrs.sudo()
        for ncr in ncrs:
            ncr.action_close(self.verification, self.hold_decision)
        return {'type': 'ir.actions.act_window_close'}
