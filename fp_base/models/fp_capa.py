# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpCapa(models.Model):
    _name = 'fp.capa'
    _description = 'Corrective and Preventive Action'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'id desc'
    _fp_audit_fields = ('corrective_action', 'preventive_action', 'due_date')
    _fp_audit_state_field = 'state'

    name = fields.Char('Reference', default='New', readonly=True, copy=False)
    title = fields.Char(required=True, tracking=True)
    state = fields.Selection([
        ('new', 'New'),
        ('analysis', 'Analysis'),
        ('action', 'Actions'),
        ('verification', 'Effectiveness Check'),
        ('closed', 'Closed'),
        ('cancel', 'Cancelled'),
    ], default='new', tracking=True, copy=False, group_expand='_group_expand_states')
    source = fields.Selection([
        ('check', 'QC Check'), ('oos', 'OOS'), ('ncr', 'NCR'), ('audit', 'Audit'), ('supplier', 'Supplier (SCAR)'),
        ('management_review', 'Management Review'), ('other', 'Other'),
    ], default='other', tracking=True)
    ncr_id = fields.Many2one('fp.ncr', string='NCR', index='btree_not_null')
    hold_reason_id = fields.Many2one(related='ncr_id.hold_reason_id', string='Hold reason')
    check_id = fields.Many2one('fp.quality.check', string='QC Check')
    oos_id = fields.Many2one('fp.quality.oos', string='OOS Investigation')
    # No manual priority: a CAPA raised from an NCR takes that NCR's severity.
    severity = fields.Selection(related='ncr_id.severity', string='NCR Severity', store=True)
    product_id = fields.Many2one('product.product')
    lot_id = fields.Many2one('stock.lot', domain="[('product_id', '=', product_id)]")
    partner_id = fields.Many2one(
        'res.partner', string='Vendor / Partner',
        help="Vendor for a supplier corrective action request (debit note / return follow-up).")
    description = fields.Text('Problem Description', required=True)
    responsible_id = fields.Many2one('res.users', string='Responsible', tracking=True,
                                     default=lambda s: s.env.user)
    due_date = fields.Date(tracking=True)
    is_overdue = fields.Boolean(compute='_compute_is_overdue', search='_search_is_overdue')
    containment = fields.Text('Containment / Correction')
    corrective_action = fields.Text(tracking=True)
    preventive_action = fields.Text(tracking=True)
    effectiveness_check = fields.Text('Effectiveness Verification')
    closed_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    closed_date = fields.Date(readonly=True, copy=False)
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company)

    @api.model
    def _group_expand_states(self, states, domain):
        """Show every CAPA stage as a kanban column, even the empty ones."""
        return ['new', 'analysis', 'action', 'verification', 'closed']

    @api.model_create_multi
    def create(self, vals_list):
        """Give each new CAPA its next reference number."""
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.capa') or 'New'
        return super().create(vals_list)

    @api.depends('due_date', 'state')
    def _compute_is_overdue(self):
        """Flag CAPAs past their due date that are not yet closed or cancelled."""
        today = fields.Date.context_today(self)
        for capa in self:
            capa.is_overdue = bool(
                capa.due_date and capa.due_date < today and capa.state not in ('closed', 'cancel'))

    def _search_is_overdue(self, operator, value):
        """Search CAPAs by the overdue flag (past due date and still open)."""
        today = fields.Date.context_today(self)
        positive = (operator == '=' and value) or (operator == '!=' and not value) \
            or (operator == 'in' and True in value) or (operator == 'not in' and False in value)
        domain = [('due_date', '<', today), ('state', 'not in', ('closed', 'cancel'))]
        return domain if positive else ['!', '&'] + domain

    def action_start_analysis(self):
        """Move the CAPA to the analysis stage."""
        self.write({'state': 'analysis'})

    def action_to_actions(self):
        """Move the CAPA to the action stage."""
        self.write({'state': 'action'})

    def action_to_verification(self):
        """Move the CAPA to verification once a corrective or preventive action is described."""
        for capa in self:
            if not (capa.corrective_action or capa.preventive_action):
                raise UserError(self.env._("Describe the corrective or preventive action first."))
        self.write({'state': 'verification'})

    def action_close(self):
        """Close the CAPA after the effectiveness check is recorded (QA Manager only)."""
        if not self.env.user.has_group('fp_base.group_fp_manager'):
            raise UserError(self.env._("Only a Food Processing Manager can close a CAPA."))
        for capa in self:
            if not capa.effectiveness_check:
                raise UserError(self.env._("Record the effectiveness verification before closing."))
        self.write({
            'state': 'closed', 'closed_by_id': self.env.user.id,
            'closed_date': fields.Date.context_today(self),
        })

    def _fp_auto_close(self, reason):
        """Close the CAPAs automatically (their cause went away, e.g. the QC check passed on retest).

        The reason is kept as the effectiveness record and in the chatter; no role check, the
        decision was made by the system when the check passed.
        """
        for capa in self.filtered(lambda c: c.state not in ('closed', 'cancel')):
            capa.write({
                'state': 'closed', 'closed_by_id': self.env.user.id,
                'closed_date': fields.Date.context_today(self),
                'effectiveness_check': capa.effectiveness_check or reason,
            })
            capa.message_post(body=self.env._("CAPA closed automatically: %s", reason))

    def action_reopen(self):
        """Reopen a closed CAPA back to the analysis stage."""
        self.write({'state': 'analysis', 'closed_by_id': False, 'closed_date': False})

    def action_cancel(self):
        """Cancel the CAPA."""
        self.write({'state': 'cancel'})
