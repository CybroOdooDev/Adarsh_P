# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError

VERIFIER_GROUPS = ('fp_safety.group_fp_food_safety', 'fp_base.group_fp_manager')
LOCKED_WHEN_VERIFIED = {'ncr_id', 'description', 'action_taken', 'responsible_id', 'due_date'}


class FpCorrectiveAction(models.Model):
    """What is done about a non-conformance, who does it and who checks it.
    An NCR cannot be closed while one of its actions is not verified."""

    _name = 'fp.corrective.action'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Corrective Action'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_fields = ('ncr_id', 'responsible_id', 'due_date')
    _fp_audit_state_field = 'state'

    name = fields.Char(copy=False, readonly=True, default='New')
    ncr_id = fields.Many2one('fp.ncr', string='NCR', required=True, index=True, ondelete='restrict', tracking=True)
    description = fields.Text(string='Action to take', required=True)
    responsible_id = fields.Many2one(
        'res.users', string='Responsible', required=True, default=lambda self: self.env.user, tracking=True)
    due_date = fields.Date(tracking=True)
    state = fields.Selection(
        [('open', 'Open'), ('done', 'To verify'), ('verified', 'Verified')],
        default='open', required=True, readonly=True, copy=False, tracking=True, index=True,
    )
    action_taken = fields.Text(help="What was actually done.")
    done_by = fields.Many2one('res.users', readonly=True, copy=False)
    done_date = fields.Datetime(readonly=True, copy=False)
    verification_note = fields.Text(help="What QA checked to confirm the action worked. Required to verify or to send back.")
    verified_by = fields.Many2one('res.users', readonly=True, copy=False)
    verified_date = fields.Datetime(readonly=True, copy=False)
    lot_id = fields.Many2one(related='ncr_id.lot_id', store=True)
    plant_id = fields.Many2one(related='ncr_id.plant_id', store=True, index='btree_not_null')
    company_id = fields.Many2one(related='ncr_id.company_id', store=True, index=True)
    overdue = fields.Boolean(compute='_compute_overdue', search='_search_overdue')

    @api.depends('due_date', 'state')
    def _compute_overdue(self):
        today = fields.Date.context_today(self)
        for action in self:
            action.overdue = bool(action.due_date and action.due_date < today and action.state == 'open')

    def _search_overdue(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise UserError(self.env._("Unsupported search on Overdue."))
        today = fields.Date.context_today(self)
        late = ['&', '&', ('due_date', '!=', False), ('due_date', '<', today), ('state', '=', 'open')]
        return late if (operator == '=') == value else ['!'] + late

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.corrective.action') or 'New'
        actions = super().create(vals_list)
        for ncr in actions.ncr_id:
            if ncr.state == 'closed':
                raise UserError(self.env._("NCR %s is closed. Corrective actions cannot be added.", ncr.name))
            # work has started on the NCR
            ncr.sudo().action_review()
        return actions

    def write(self, vals):
        if LOCKED_WHEN_VERIFIED & set(vals) and self.filtered(lambda action: action.state == 'verified'):
            raise UserError(self.env._("A verified corrective action cannot be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_worked(self):
        if self.filtered(lambda action: action.state != 'open'):
            raise UserError(self.env._("Only an open corrective action can be deleted."))

    # ----- workflow ------------------------------------------------------

    def _check_verifier(self):
        if not (self.env.su or any(self.env.user.has_group(xmlid) for xmlid in VERIFIER_GROUPS)):
            raise UserError(self.env._("Only a Food Safety Admin or a Food Processing Manager can verify an action."))

    def action_done(self):
        for action in self:
            if action.state != 'open':
                raise UserError(self.env._("Only an open action can be marked done."))
            if not (action.action_taken or '').strip():
                raise UserError(self.env._("Describe what was done in 'Action taken' first."))
        self.write({'state': 'done', 'done_by': self.env.user.id, 'done_date': fields.Datetime.now()})
        return True

    def action_verify(self):
        self._check_verifier()
        for action in self:
            if action.state != 'done':
                raise UserError(self.env._("Only an action marked done can be verified."))
            if not (action.verification_note or '').strip():
                raise UserError(self.env._("Write what you checked in 'Verification note' first."))
        self.write({'state': 'verified', 'verified_by': self.env.user.id, 'verified_date': fields.Datetime.now()})
        return True

    def action_send_back(self):
        """Verification failed: the action goes back to its owner."""
        self._check_verifier()
        for action in self:
            if action.state != 'done':
                raise UserError(self.env._("Only an action marked done can be sent back."))
            if not (action.verification_note or '').strip():
                raise UserError(self.env._("Write why the action is not accepted in 'Verification note' first."))
        self.write({'state': 'open', 'done_by': False, 'done_date': False})
        return True
