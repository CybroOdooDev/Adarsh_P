from odoo import _, api, fields, models
from odoo.exceptions import UserError


class FpFarmerDeductionType(models.Model):
    _name = 'fp.farmer.deduction.type'
    _description = 'Farmer Deduction Type'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection(
        [('advance', 'Cash Advance'), ('input', 'Feed / Seed / Inputs'), ('loan', 'Loan Instalment'),
         ('fee', 'Fee / Levy'), ('other', 'Other')],
        default='other', required=True,
    )
    product_id = fields.Many2one(
        'product.product', string='Bill Line Product', required=True,
        help='Service product used for the negative line on the farmer bill. Its expense account books the recovery.',
    )
    active = fields.Boolean(default=True)

    _code_uniq = models.Constraint('unique(code)', 'The deduction type code must be unique.')


class FpFarmerDeduction(models.Model):
    """Money a farmer owes: an advance, inputs sold on credit, a loan or a fee.

    It is recovered from settlements, at most ``instalment_amount`` per settlement
    (0 = the whole balance), and never more than the farmer earned in that period.
    """

    _name = 'fp.farmer.deduction'
    _description = 'Farmer Deduction'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'date desc, id desc'
    _check_company_auto = True
    _fp_audit_fields = ('amount', 'instalment_amount')
    _fp_audit_state_field = 'state'

    name = fields.Char(required=True, copy=False, readonly=True, default='New')
    farmer_id = fields.Many2one(
        'res.partner', string='Farmer', required=True, index=True, tracking=True,
        domain="[('is_farmer', '=', True)]",
    )
    centre_id = fields.Many2one(related='farmer_id.collection_centre_id', store=True, string='Centre')
    type_id = fields.Many2one('fp.farmer.deduction.type', string='Type', required=True, tracking=True)
    kind = fields.Selection(related='type_id.kind', store=True)
    date = fields.Date(required=True, default=fields.Date.context_today, tracking=True)
    description = fields.Char()
    amount = fields.Monetary(string='Total Amount', required=True, tracking=True)
    instalment_amount = fields.Monetary(
        string='Per Settlement', tracking=True, help='Most recovered in one settlement. 0 = whole balance at once.',
    )
    recovered_amount = fields.Monetary(compute='_compute_balance', store=True)
    balance = fields.Monetary(compute='_compute_balance', store=True)
    line_ids = fields.One2many('fp.farmer.settlement.deduction', 'deduction_id', string='Recoveries', readonly=True)
    payment_ref = fields.Char(string='Payment / Issue Reference', help='Cash voucher, input issue slip or loan agreement.')
    state = fields.Selection(
        [('draft', 'Draft'), ('approved', 'Approved'), ('closed', 'Recovered'), ('cancelled', 'Cancelled')],
        default='draft', required=True, readonly=True, tracking=True, index=True, copy=False,
    )
    currency_id = fields.Many2one(related='company_id.currency_id')
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'The deduction amount must be above zero.')
    _instalment_positive = models.Constraint('CHECK(instalment_amount >= 0)', 'The instalment cannot be negative.')

    @api.depends('amount', 'line_ids.amount', 'line_ids.settlement_id.state')
    def _compute_balance(self):
        for rec in self:
            recovered = sum(rec.line_ids.filtered(lambda l: l.settlement_id.state == 'billed').mapped('amount'))
            rec.recovered_amount = recovered
            rec.balance = rec.amount - recovered

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.farmer.deduction') or 'New'
        return super().create(vals_list)

    def unlink(self):
        if any(rec.state not in ('draft', 'cancelled') for rec in self):
            raise UserError(_('Only draft or cancelled deductions can be deleted.'))
        return super().unlink()

    def action_approve(self):
        if not (self.env.su or self.env.user.has_group('fp_procurement.group_collection_supervisor')):
            raise UserError(_('Only a Collection Supervisor can approve a deduction.'))
        self.filtered(lambda r: r.state == 'draft').write({'state': 'approved'})
        return True

    def action_cancel(self):
        for rec in self:
            if rec.recovered_amount:
                raise UserError(_('%s is partly recovered and cannot be cancelled.', rec.name))
        self.write({'state': 'cancelled'})
        return True

    def action_reset_draft(self):
        self.filtered(lambda r: r.state == 'cancelled').write({'state': 'draft'})
        return True

    def _refresh_state(self):
        for rec in self:
            if rec.state == 'approved' and rec.currency_id.is_zero(rec.balance):
                rec.state = 'closed'
            elif rec.state == 'closed' and not rec.currency_id.is_zero(rec.balance):
                rec.state = 'approved'

    def _due_amount(self):
        """Amount to recover in the next settlement, before capping at the farmer's earnings."""
        self.ensure_one()
        due = self.balance
        if self.instalment_amount:
            due = min(due, self.instalment_amount)
        return max(due, 0.0)
