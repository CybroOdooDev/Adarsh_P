from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class FpFarmerSettlement(models.Model):
    """Periodic payment run for farmers (for example every 10 days or monthly).

    *Compute* gathers the confirmed, unsettled collections of the period per farmer and
    the deductions due. *Create Bills* makes one vendor bill per farmer: collection lines
    at their rates plus negative deduction lines. Payment then follows the normal
    Accounting flow (register payment, batch payment, bank file).
    """

    _name = 'fp.farmer.settlement'
    _description = 'Farmer Settlement'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'date_to desc, id desc'
    _check_company_auto = True
    _fp_audit_fields = ('date_from', 'date_to')
    _fp_audit_state_field = 'state'

    name = fields.Char(required=True, copy=False, readonly=True, default='New')
    state = fields.Selection(
        [('draft', 'Draft'), ('computed', 'Computed'), ('billed', 'Billed'), ('cancelled', 'Cancelled')],
        default='draft', required=True, readonly=True, tracking=True, index=True, copy=False,
    )
    date_from = fields.Date(string='From', required=True, tracking=True)
    date_to = fields.Date(string='To', required=True, tracking=True)
    bill_date = fields.Date(string='Bill Date', help='Defaults to the last day of the period.')
    centre_ids = fields.Many2many('fp.collection.centre', string='Centres', help='Leave empty for all centres.')
    farmer_ids = fields.Many2many(
        'res.partner', 'fp_farmer_settlement_farmer_rel', 'settlement_id', 'partner_id', string='Only Farmers',
        domain="[('is_farmer', '=', True)]", help='Leave empty for all farmers.',
    )
    apply_deductions = fields.Boolean(default=True, help='Recover approved deductions in this settlement.')
    journal_id = fields.Many2one(
        'account.journal', string='Bill Journal', check_company=True,
        domain="[('type', '=', 'purchase')]", default=lambda self: self._default_journal(),
    )
    line_ids = fields.One2many('fp.farmer.settlement.line', 'settlement_id', string='Farmers', readonly=True)
    collection_ids = fields.One2many('fp.farmer.collection', 'settlement_id', string='Collections', readonly=True)
    bill_ids = fields.Many2many('account.move', string='Bills', compute='_compute_bill_ids')
    bill_count = fields.Integer(compute='_compute_bill_ids')
    farmer_count = fields.Integer(compute='_compute_totals', store=True)
    total_qty = fields.Float(string='Quantity', compute='_compute_totals', store=True, digits='Product Unit')
    gross_amount = fields.Monetary(string='Gross', compute='_compute_totals', store=True)
    deduction_amount = fields.Monetary(string='Deductions', compute='_compute_totals', store=True)
    net_amount = fields.Monetary(string='Net Payable', compute='_compute_totals', store=True)
    amount_paid = fields.Monetary(string='Paid', compute='_compute_payment_status', store=True)
    amount_due = fields.Monetary(string='Still Due', compute='_compute_payment_status', store=True)
    payment_status = fields.Selection(
        [('none', 'Not Billed'), ('not_paid', 'Not Paid'), ('partial', 'Partly Paid'), ('paid', 'Paid')],
        compute='_compute_payment_status', store=True, index=True,
        help='Payment progress of the posted bills of this settlement.',
    )
    payment_run_count = fields.Integer(compute='_compute_payment_run_count')
    currency_id = fields.Many2one(related='company_id.currency_id')
    note = fields.Text()
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.depends('state', 'line_ids.bill_id.state', 'line_ids.bill_id.amount_residual',
                 'line_ids.bill_id.amount_total')
    def _compute_payment_status(self):
        for rec in self:
            bills = rec.line_ids.bill_id.filtered(lambda m: m.state == 'posted')
            if rec.state != 'billed' or not bills:
                rec.amount_paid = rec.amount_due = 0.0
                rec.payment_status = 'none'
                continue
            rec.amount_due = sum(bills.mapped('amount_residual'))
            rec.amount_paid = sum(bills.mapped('amount_total')) - rec.amount_due
            if rec.currency_id.is_zero(rec.amount_due):
                rec.payment_status = 'paid'
            elif rec.currency_id.is_zero(rec.amount_paid):
                rec.payment_status = 'not_paid'
            else:
                rec.payment_status = 'partial'

    def _compute_payment_run_count(self):
        Run = self.env['fp.farmer.payment.run']
        for rec in self:
            rec.payment_run_count = Run.search_count([('settlement_ids', 'in', rec.ids)]) if rec.id else 0

    @api.model
    def _default_journal(self):
        return self.env['account.journal'].search([
            ('type', '=', 'purchase'), ('company_id', 'in', self.env.company.ids),
        ], limit=1)

    @api.depends('line_ids.bill_id')
    def _compute_bill_ids(self):
        for rec in self:
            rec.bill_ids = rec.line_ids.bill_id
            rec.bill_count = len(rec.bill_ids)

    @api.depends('line_ids.quantity', 'line_ids.gross_amount', 'line_ids.deduction_amount')
    def _compute_totals(self):
        for rec in self:
            rec.farmer_count = len(rec.line_ids)
            rec.total_qty = sum(rec.line_ids.mapped('quantity'))
            rec.gross_amount = sum(rec.line_ids.mapped('gross_amount'))
            rec.deduction_amount = sum(rec.line_ids.mapped('deduction_amount'))
            rec.net_amount = rec.gross_amount - rec.deduction_amount

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for rec in self:
            if rec.date_to < rec.date_from:
                raise UserError(_('The settlement end date cannot be before its start date.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.farmer.settlement') or 'New'
        return super().create(vals_list)

    def unlink(self):
        if any(rec.state not in ('draft', 'cancelled') for rec in self):
            raise UserError(_('Only draft or cancelled settlements can be deleted.'))
        return super().unlink()

    def _check_manager(self):
        if not (self.env.su or self.env.user.has_group('fp_procurement.group_collection_manager')):
            raise UserError(_('Only a Collection Manager can run farmer settlements.'))

    # ------------------------------------------------------------------ compute
    def _collection_domain(self):
        self.ensure_one()
        domain = [
            ('state', '=', 'confirmed'), ('settlement_id', '=', False), ('company_id', '=', self.company_id.id),
            ('collection_date', '>=', self.date_from), ('collection_date', '<=', self.date_to),
        ]
        if self.centre_ids:
            domain.append(('centre_id', 'in', self.centre_ids.ids))
        if self.farmer_ids:
            domain.append(('farmer_id', 'in', self.farmer_ids.ids))
        return domain

    def _release(self):
        """Give back the collections and drop the lines of a not yet billed settlement."""
        self.collection_ids.with_context(fp_collection_force=True).write({'settlement_id': False})
        self.line_ids.unlink()

    def action_compute(self):
        self._check_manager()
        Collection = self.env['fp.farmer.collection']
        Deduction = self.env['fp.farmer.deduction']
        for rec in self.filtered(lambda r: r.state in ('draft', 'computed')):
            rec._release()
            collections = Collection.search(rec._collection_domain())
            if not collections:
                raise UserError(_('No confirmed, unsettled collections in this period.'))
            by_farmer = defaultdict(lambda: Collection)
            for collection in collections:
                by_farmer[collection.farmer_id] |= collection
            line_vals = []
            for farmer, farmer_collections in by_farmer.items():
                gross = sum(farmer_collections.mapped('amount'))
                deduction_vals = []
                if rec.apply_deductions:
                    room = gross
                    deductions = Deduction.search([
                        ('farmer_id', '=', farmer.id), ('state', '=', 'approved'),
                        ('company_id', '=', rec.company_id.id), ('date', '<=', rec.date_to),
                    ], order='date, id')
                    for deduction in deductions:
                        amount = min(deduction._due_amount(), room)
                        if rec.currency_id.compare_amounts(amount, 0.0) <= 0:
                            continue
                        deduction_vals.append((0, 0, {'deduction_id': deduction.id, 'amount': amount}))
                        room -= amount
                line_vals.append({
                    'settlement_id': rec.id,
                    'farmer_id': farmer.id,
                    'collection_count': len(farmer_collections),
                    'quantity': sum(farmer_collections.mapped('quantity')),
                    'gross_amount': gross,
                    'deduction_line_ids': deduction_vals,
                })
            self.env['fp.farmer.settlement.line'].create(line_vals)
            collections.with_context(fp_collection_force=True).write({'settlement_id': rec.id})
            rec.state = 'computed'
        return True

    # ------------------------------------------------------------------ billing
    def action_create_bills(self):
        self._check_manager()
        for rec in self.filtered(lambda r: r.state == 'computed'):
            if not rec.journal_id:
                raise UserError(_('Set the bill journal of %s.', rec.name))
            Move = self.env['account.move'].sudo()
            for line in rec.line_ids:
                line.bill_id = Move.create(rec._prepare_bill_vals(line))
            rec.collection_ids.with_context(fp_collection_force=True).write({'state': 'settled'})
            rec.state = 'billed'
            rec.line_ids.deduction_line_ids.deduction_id._refresh_state()
        return True

    def _prepare_bill_vals(self, line):
        self.ensure_one()
        collections = self.collection_ids.filtered(lambda c: c.farmer_id == line.farmer_id)
        grouped = defaultdict(float)
        for collection in collections:
            grouped[(collection.product_id, collection.rate)] += collection.quantity
        invoice_lines = []
        for (product, rate), qty in sorted(grouped.items(), key=lambda item: (item[0][0].id, item[0][1])):
            invoice_lines.append((0, 0, {
                'product_id': product.id,
                'name': _('%(product)s collected %(start)s to %(end)s',
                          product=product.display_name, start=self.date_from, end=self.date_to),
                'quantity': qty,
                'price_unit': rate,
            }))
        for deduction_line in line.deduction_line_ids:
            deduction = deduction_line.deduction_id
            invoice_lines.append((0, 0, {
                'product_id': deduction.type_id.product_id.id,
                'name': _('Recovery %(ref)s: %(type)s', ref=deduction.name, type=deduction.type_id.name),
                'quantity': 1,
                'price_unit': -deduction_line.amount,
                'tax_ids': [(6, 0, [])],
            }))
        return {
            'move_type': 'in_invoice',
            'partner_id': line.farmer_id.id,
            'journal_id': self.journal_id.id,
            'invoice_date': self.bill_date or self.date_to,
            'ref': f'{self.name} / {line.farmer_id.farmer_code or line.farmer_id.name}',
            'invoice_origin': self.name,
            'company_id': self.company_id.id,
            'invoice_line_ids': invoice_lines,
        }

    def action_post_bills(self):
        self._check_manager()
        self.bill_ids.filtered(lambda m: m.state == 'draft').sudo().action_post()
        return True

    def action_cancel(self):
        self._check_manager()
        for rec in self:
            if rec.bill_ids.filtered(lambda m: m.state == 'posted'):
                raise UserError(_('Reset the posted bills of %s to draft (or reverse them) first.', rec.name))
        for rec in self:
            bills = rec.bill_ids
            deductions = rec.line_ids.deduction_line_ids.deduction_id
            rec.collection_ids.with_context(fp_collection_force=True).write({'state': 'confirmed'})
            rec._release()
            bills.filtered(lambda m: m.state == 'draft').sudo().unlink()
            rec.state = 'cancelled'
            deductions._compute_balance()
            deductions._refresh_state()
        return True

    def action_reset_draft(self):
        self.filtered(lambda r: r.state == 'cancelled').write({'state': 'draft'})
        return True

    def action_view_bills(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('account.action_move_in_invoice_type')
        action['domain'] = [('id', 'in', self.bill_ids.ids)]
        action['context'] = {'default_move_type': 'in_invoice'}
        return action

    # ------------------------------------------------------------------ payment
    def action_create_payment_run(self):
        """Start a payment run for the posted, unpaid bills of these settlements."""
        self._check_manager()
        if any(rec.state != 'billed' for rec in self):
            raise UserError(_('Only billed settlements can be paid.'))
        if self.bill_ids.filtered(lambda m: m.state == 'draft'):
            raise UserError(_('Post the bills first: only posted bills can be paid.'))
        run = self.env['fp.farmer.payment.run'].create({
            'settlement_ids': [(6, 0, self.ids)],
            'company_id': self[:1].company_id.id,
        })
        run.action_load_bills()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'fp.farmer.payment.run',
            'res_id': run.id,
            'view_mode': 'form',
        }

    def action_view_payment_runs(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_farmer_payment_run')
        action['domain'] = [('settlement_ids', 'in', self.ids)]
        action['context'] = {'default_settlement_ids': [(6, 0, self.ids)]}
        return action

    def action_view_collections(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_farmer_collection')
        action['domain'] = [('settlement_id', '=', self.id)]
        action['context'] = {}
        return action


class FpFarmerSettlementLine(models.Model):
    _name = 'fp.farmer.settlement.line'
    _description = 'Farmer Settlement Line'
    _order = 'settlement_id, farmer_id'

    settlement_id = fields.Many2one('fp.farmer.settlement', required=True, ondelete='cascade', index=True)
    farmer_id = fields.Many2one('res.partner', string='Farmer', required=True, index=True)
    farmer_code = fields.Char(related='farmer_id.farmer_code')
    centre_id = fields.Many2one(related='farmer_id.collection_centre_id', string='Centre')
    bank_account_id = fields.Many2one(
        'res.partner.bank', string='Bank Account', compute='_compute_bank_account_id',
    )
    collection_count = fields.Integer(string='Deliveries')
    quantity = fields.Float(digits='Product Unit')
    gross_amount = fields.Monetary(string='Gross')
    deduction_line_ids = fields.One2many('fp.farmer.settlement.deduction', 'line_id', string='Deduction Lines')
    deduction_amount = fields.Monetary(string='Deductions', compute='_compute_net', store=True)
    net_amount = fields.Monetary(string='Net Payable', compute='_compute_net', store=True)
    bill_id = fields.Many2one('account.move', string='Bill', readonly=True, copy=False)
    bill_state = fields.Selection(related='bill_id.state', string='Bill Status')
    payment_state = fields.Selection(related='bill_id.payment_state', string='Payment')
    amount_residual = fields.Monetary(related='bill_id.amount_residual', string='Still Due')
    payment_mode = fields.Selection(related='farmer_id.farmer_payment_mode', string='Payment Mode')
    currency_id = fields.Many2one(related='settlement_id.currency_id')

    @api.depends('gross_amount', 'deduction_line_ids.amount')
    def _compute_net(self):
        for line in self:
            line.deduction_amount = sum(line.deduction_line_ids.mapped('amount'))
            line.net_amount = line.gross_amount - line.deduction_amount

    def _compute_bank_account_id(self):
        for line in self:
            line.bank_account_id = line.farmer_id._farmer_payout_bank() if line.farmer_id else False


class FpFarmerSettlementDeduction(models.Model):
    _name = 'fp.farmer.settlement.deduction'
    _description = 'Deduction Recovered in a Settlement'

    line_id = fields.Many2one('fp.farmer.settlement.line', required=True, ondelete='cascade', index=True)
    settlement_id = fields.Many2one(related='line_id.settlement_id', store=True, index=True)
    deduction_id = fields.Many2one('fp.farmer.deduction', required=True, ondelete='restrict', index=True)
    type_id = fields.Many2one(related='deduction_id.type_id')
    amount = fields.Monetary(required=True)
    currency_id = fields.Many2one(related='line_id.currency_id')
