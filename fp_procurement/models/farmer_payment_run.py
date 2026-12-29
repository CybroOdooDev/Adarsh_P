import base64
import csv
import io

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

PAYMENT_MODES = [('bank', 'Bank Transfer'), ('cash', 'Cash at Centre'), ('mobile', 'Mobile Money')]


class FpFarmerPaymentRun(models.Model):
    """Pays the posted bills of farmers in one go.

    Flow: *Load Bills* (from settlements, or every unpaid farmer bill) → review lines, put
    farmers on hold → *Approve* (checks bank accounts / wallets, unlocks the bank file and
    the cash sheet) → *Register Payments* (one payment per bill, in the journal of the
    farmer's payment mode, reconciled with the bill).
    """

    _name = 'fp.farmer.payment.run'
    _description = 'Farmer Payment Run'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'payment_date desc, id desc'
    _check_company_auto = True
    _fp_audit_fields = ('payment_date',)
    _fp_audit_state_field = 'state'

    name = fields.Char(required=True, copy=False, readonly=True, default='New')
    state = fields.Selection(
        [('draft', 'Draft'), ('approved', 'Approved'), ('paid', 'Paid'), ('cancelled', 'Cancelled')],
        default='draft', required=True, readonly=True, tracking=True, index=True, copy=False,
    )
    payment_date = fields.Date(required=True, default=fields.Date.context_today, tracking=True)
    settlement_ids = fields.Many2many(
        'fp.farmer.settlement', string='Settlements', check_company=True,
        domain="[('state', '=', 'billed'), ('company_id', '=', company_id)]",
        help='Pay the bills of these settlements. Leave empty to pay every unpaid farmer bill.',
    )
    centre_ids = fields.Many2many('fp.collection.centre', string='Centres', help='Leave empty for all centres.')
    bank_journal_id = fields.Many2one(
        'account.journal', string='Bank Journal', check_company=True,
        domain="[('type', '=', 'bank')]", default=lambda self: self._default_journal('bank'),
    )
    cash_journal_id = fields.Many2one(
        'account.journal', string='Cash Journal', check_company=True,
        domain="[('type', '=', 'cash')]", default=lambda self: self._default_journal('cash'),
    )
    mobile_journal_id = fields.Many2one(
        'account.journal', string='Mobile Money Journal', check_company=True,
        domain="[('type', 'in', ('bank', 'cash'))]",
        help='Journal of the mobile money float account. Empty = the bank journal.',
    )
    line_ids = fields.One2many('fp.farmer.payment.run.line', 'run_id', string='Payments')
    payment_ids = fields.Many2many('account.payment', compute='_compute_payment_ids', string='Registered Payments')
    payment_count = fields.Integer(compute='_compute_payment_ids')
    line_count = fields.Integer(string='Farmers', compute='_compute_totals', store=True)
    hold_count = fields.Integer(string='On Hold', compute='_compute_totals', store=True)
    amount_total = fields.Monetary(string='To Pay', compute='_compute_totals', store=True)
    amount_bank = fields.Monetary(string='By Bank', compute='_compute_totals', store=True)
    amount_cash = fields.Monetary(string='In Cash', compute='_compute_totals', store=True)
    amount_mobile = fields.Monetary(string='By Mobile Money', compute='_compute_totals', store=True)
    amount_on_hold = fields.Monetary(string='Held Back', compute='_compute_totals', store=True)
    bank_file = fields.Binary(string='Bank Transfer File', attachment=True, readonly=True, copy=False)
    bank_file_name = fields.Char(copy=False)
    mobile_file = fields.Binary(string='Mobile Money File', attachment=True, readonly=True, copy=False)
    mobile_file_name = fields.Char(copy=False)
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True, copy=False)
    approved_date = fields.Datetime(readonly=True, copy=False)
    currency_id = fields.Many2one(related='company_id.currency_id')
    note = fields.Text()
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.model
    def _default_journal(self, journal_type):
        return self.env['account.journal'].search([
            ('type', '=', journal_type), ('company_id', 'in', self.env.company.ids),
        ], limit=1)

    @api.depends('line_ids.payment_id')
    def _compute_payment_ids(self):
        for run in self:
            run.payment_ids = run.line_ids.payment_id
            run.payment_count = len(run.payment_ids)

    @api.depends('line_ids.amount', 'line_ids.on_hold', 'line_ids.payment_mode')
    def _compute_totals(self):
        for run in self:
            active = run.line_ids.filtered(lambda l: not l.on_hold)
            run.line_count = len(run.line_ids)
            run.hold_count = len(run.line_ids) - len(active)
            run.amount_total = sum(active.mapped('amount'))
            run.amount_bank = sum(active.filtered(lambda l: l.payment_mode == 'bank').mapped('amount'))
            run.amount_cash = sum(active.filtered(lambda l: l.payment_mode == 'cash').mapped('amount'))
            run.amount_mobile = sum(active.filtered(lambda l: l.payment_mode == 'mobile').mapped('amount'))
            run.amount_on_hold = sum((run.line_ids - active).mapped('amount'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.farmer.payment.run') or 'New'
        return super().create(vals_list)

    def unlink(self):
        if any(run.state not in ('draft', 'cancelled') for run in self):
            raise UserError(_('Only draft or cancelled payment runs can be deleted.'))
        return super().unlink()

    def _check_manager(self):
        if not (self.env.su or self.env.user.has_group('fp_procurement.group_collection_manager')):
            raise UserError(_('Only a Collection Manager can prepare and pay farmer payment runs.'))

    # ------------------------------------------------------------------ load
    def _bill_domain(self):
        self.ensure_one()
        domain = [
            ('move_type', '=', 'in_invoice'), ('state', '=', 'posted'), ('company_id', '=', self.company_id.id),
            ('partner_id.is_farmer', '=', True), ('payment_state', 'in', ('not_paid', 'partial')),
        ]
        if self.settlement_ids:
            domain.append(('id', 'in', self.settlement_ids.line_ids.bill_id.ids))
        if self.centre_ids:
            domain.append(('partner_id.collection_centre_id', 'in', self.centre_ids.ids))
        busy = self.env['fp.farmer.payment.run.line'].search([
            ('run_id.state', 'in', ('draft', 'approved')), ('run_id', '!=', self.id),
        ]).bill_id
        if busy:
            domain.append(('id', 'not in', busy.ids))
        return domain

    def action_load_bills(self):
        self._check_manager()
        SettlementLine = self.env['fp.farmer.settlement.line']
        for run in self:
            if run.state != 'draft':
                raise UserError(_('Bills can only be loaded into a draft payment run.'))
            unpaid_settlements = run.settlement_ids.filtered(
                lambda s: s.bill_ids.filtered(lambda m: m.state == 'draft'))
            if unpaid_settlements:
                raise UserError(_(
                    'Post the bills of %s first: only posted bills can be paid.',
                    ', '.join(unpaid_settlements.mapped('name')),
                ))
            run.line_ids.unlink()
            bills = self.env['account.move'].search(run._bill_domain(), order='partner_id, invoice_date, id')
            if not bills:
                raise UserError(_('There are no posted, unpaid farmer bills to pay for this selection.'))
            settlement_by_bill = {
                line.bill_id.id: line.settlement_id.id
                for line in SettlementLine.search([('bill_id', 'in', bills.ids)])
            }
            vals_list = []
            for bill in bills:
                farmer = bill.partner_id
                vals = {
                    'run_id': run.id,
                    'bill_id': bill.id,
                    'settlement_id': settlement_by_bill.get(bill.id, False),
                    'payment_mode': farmer.farmer_payment_mode or 'bank',
                    'bank_account_id': farmer._farmer_payout_bank().id,
                    'mobile_wallet': farmer.farmer_mobile_wallet,
                    'amount': bill.amount_residual,
                }
                if farmer.farmer_state == 'blocked':
                    vals.update(on_hold=True, hold_reason=_('Farmer is blocked'))
                vals_list.append(vals)
            self.env['fp.farmer.payment.run.line'].create(vals_list)
        return True

    # ------------------------------------------------------------------ approve
    def action_approve(self):
        self._check_manager()
        for run in self.filtered(lambda r: r.state == 'draft'):
            active = run.line_ids.filtered(lambda l: not l.on_hold)
            if not active:
                raise UserError(_('%s has nothing to pay: load bills or take farmers off hold.', run.name))
            problems = active.filtered('issue')
            if problems:
                raise UserError(_(
                    'Fix these lines or put them on hold first:\n%s',
                    '\n'.join(f'- {line.farmer_id.display_name}: {line.issue}' for line in problems),
                ))
            for mode in set(active.mapped('payment_mode')):
                if not run._journal_for(mode):
                    raise UserError(_(
                        'Set the journal used for %s payments on this run. No suitable journal? Create one '
                        '(type Cash for cash at centre) in Accounting > Configuration > Journals.',
                        dict(PAYMENT_MODES)[mode],
                    ))
            run.write({
                'state': 'approved',
                'approved_by_id': self.env.user.id,
                'approved_date': fields.Datetime.now(),
            })
        return True

    def action_reset_draft(self):
        self._check_manager()
        for run in self:
            if run.state not in ('approved', 'cancelled'):
                continue
            if run.line_ids.payment_id.filtered(lambda p: p.state != 'canceled'):
                raise UserError(_('%s still has registered payments.', run.name))
            run.line_ids.payment_id = False
            run.write({'state': 'draft', 'approved_by_id': False, 'approved_date': False,
                       'bank_file': False, 'bank_file_name': False,
                       'mobile_file': False, 'mobile_file_name': False})
        return True

    def _journal_for(self, mode):
        self.ensure_one()
        if mode == 'bank':
            return self.bank_journal_id
        if mode == 'cash':
            return self.cash_journal_id
        return self.mobile_journal_id or self.bank_journal_id

    # ------------------------------------------------------------------ payout files
    def _csv(self, header, rows, filename):
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(header)
        writer.writerows(rows)
        return base64.b64encode(buffer.getvalue().encode('utf-8'))

    def action_export_files(self):
        """Bank transfer CSV (bank lines) and mobile money CSV (mobile lines), for upload to the bank / provider."""
        self._check_manager()
        self.ensure_one()
        if self.state not in ('approved', 'paid'):
            raise UserError(_('Approve the payment run before exporting the payout files.'))
        active = self.line_ids.filtered(lambda l: not l.on_hold)
        date_str = fields.Date.to_string(self.payment_date)
        currency = self.currency_id.name
        vals = {'bank_file': False, 'bank_file_name': False, 'mobile_file': False, 'mobile_file_name': False}
        bank_lines = active.filtered(lambda l: l.payment_mode == 'bank')
        if bank_lines:
            rows = [[
                line.bank_account_id.acc_holder_name or line.farmer_id.name,
                line.farmer_id.farmer_code or '',
                line.bank_account_id.acc_number,
                line.bank_account_id.bank_name or '',
                line.bank_account_id.bank_bic or '',
                f'{line.amount:.2f}', currency, date_str, line._payment_memo(),
            ] for line in bank_lines]
            vals['bank_file_name'] = f"{self.name.replace('/', '_')}_bank.csv"
            vals['bank_file'] = self._csv(
                ['Beneficiary', 'Farmer Code', 'Account Number', 'Bank', 'BIC', 'Amount', 'Currency',
                 'Payment Date', 'Reference'], rows, vals['bank_file_name'])
        mobile_lines = active.filtered(lambda l: l.payment_mode == 'mobile')
        if mobile_lines:
            rows = [[
                line.farmer_id.name, line.farmer_id.farmer_code or '', line.mobile_wallet,
                line.farmer_id.farmer_mobile_provider or '', f'{line.amount:.2f}', currency, line._payment_memo(),
            ] for line in mobile_lines]
            vals['mobile_file_name'] = f"{self.name.replace('/', '_')}_mobile.csv"
            vals['mobile_file'] = self._csv(
                ['Name', 'Farmer Code', 'Mobile Number', 'Provider', 'Amount', 'Currency', 'Reference'], rows,
                vals['mobile_file_name'])
        if not (bank_lines or mobile_lines):
            raise UserError(_('This run has no bank transfer or mobile money payments; print the cash sheet instead.'))
        self.write(vals)
        files = [(vals[f'{key}_file_name'], base64.b64decode(vals[f'{key}_file'])) for key in ('bank', 'mobile')
                 if vals[f'{key}_file_name']]
        # keep a copy in the chatter (history of every export), then download the file(s) straight away
        self.message_post(body=_('Payout files exported: %s', ', '.join(name for name, _c in files)),
                          attachments=files)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'title': _('Payout files downloaded'),
                'message': _('%s: a copy is attached to the run. Upload it in your online banking or mobile money '
                             'portal, then click Register Payments once the money has gone out.',
                             ', '.join(name for name, _c in files)),
                'type': 'success',
                'next': {'type': 'ir.actions.act_url', 'url': f'/fp_procurement/payout_files/{self.id}',
                         'target': 'self'},
            },
        }

    # ------------------------------------------------------------------ pay
    def action_register_payments(self):
        self._check_manager()
        for run in self:
            if run.state != 'approved':
                raise UserError(_('Approve %s before registering the payments.', run.name))
            for line in run.line_ids.filtered(lambda l: not l.on_hold and not l.payment_id):
                line._check_payable()
                line.payment_id = line._register_payment()
            run.state = 'paid'
            run.message_post(body=_('%(count)s payments registered, %(amount)s paid.',
                                    count=len(run.payment_ids),
                                    amount=run.currency_id.format(run.amount_total)))
        return True

    def action_cancel(self):
        self._check_manager()
        for run in self:
            payments = run.line_ids.payment_id.filtered(lambda p: p.state != 'canceled')
            if payments.filtered('is_matched'):
                raise UserError(_(
                    'Some payments of %s are matched with a bank statement. Undo the bank reconciliation first.',
                    run.name,
                ))
            if payments:
                payments.sudo().action_draft()
                payments.sudo().action_cancel()
            run.state = 'cancelled'
        return True

    # ------------------------------------------------------------------ navigation
    def action_view_payments(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('account.action_account_payments_payable')
        action['domain'] = [('id', 'in', self.payment_ids.ids)]
        action['context'] = {'create': False}
        return action

    def action_view_bills(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_farmer_bills')
        action['domain'] = [('id', 'in', self.line_ids.bill_id.ids)]
        return action


class FpFarmerPaymentRunLine(models.Model):
    _name = 'fp.farmer.payment.run.line'
    _description = 'Farmer Payment Run Line'
    _order = 'run_id, centre_id, farmer_id, id'

    run_id = fields.Many2one('fp.farmer.payment.run', required=True, ondelete='cascade', index=True)
    run_state = fields.Selection(related='run_id.state', string='Run Status')
    company_id = fields.Many2one(related='run_id.company_id', store=True)
    bill_id = fields.Many2one('account.move', string='Bill', required=True, ondelete='restrict', index=True)
    farmer_id = fields.Many2one(related='bill_id.partner_id', string='Farmer', store=True, index=True)
    farmer_code = fields.Char(related='farmer_id.farmer_code')
    centre_id = fields.Many2one(related='farmer_id.collection_centre_id', string='Centre', store=True)
    settlement_id = fields.Many2one('fp.farmer.settlement', string='Settlement', readonly=True)
    bill_total = fields.Monetary(related='bill_id.amount_total', string='Bill Total')
    amount_residual = fields.Monetary(related='bill_id.amount_residual', string='Still Due')
    amount = fields.Monetary(string='To Pay', required=True)
    payment_mode = fields.Selection(PAYMENT_MODES, required=True, default='bank')
    bank_account_id = fields.Many2one(
        'res.partner.bank', string='Bank Account', domain="[('partner_id', '=', farmer_id)]",
    )
    mobile_wallet = fields.Char(string='Mobile Number')
    on_hold = fields.Boolean(string='Hold')
    hold_reason = fields.Char()
    issue = fields.Char(compute='_compute_issue', help='Why this line cannot be paid yet.')
    payment_id = fields.Many2one('account.payment', string='Payment', readonly=True, copy=False)
    payment_state = fields.Selection(related='payment_id.state', string='Payment Status')
    bill_payment_state = fields.Selection(related='bill_id.payment_state', string='Bill Payment')
    currency_id = fields.Many2one(related='run_id.currency_id')

    _bill_uniq = models.Constraint('unique(run_id, bill_id)', 'A bill can only be once in a payment run.')

    @api.depends('payment_mode', 'bank_account_id', 'mobile_wallet', 'amount', 'bill_id.amount_residual',
                 'bill_id.state', 'payment_id')
    def _compute_issue(self):
        for line in self:
            issue = False
            if line.payment_id:
                issue = False
            elif line.bill_id.state != 'posted':
                issue = _('Bill is not posted')
            elif line.currency_id.compare_amounts(line.bill_id.amount_residual, 0.0) <= 0:
                issue = _('Bill is already paid')
            elif line.currency_id.compare_amounts(line.amount, 0.0) <= 0:
                issue = _('Amount to pay must be above zero')
            elif line.currency_id.compare_amounts(line.amount, line.bill_id.amount_residual) > 0:
                issue = _('Amount is more than the amount due')
            elif line.payment_mode == 'bank' and not line.bank_account_id:
                issue = _('No bank account')
            elif line.payment_mode == 'mobile' and not line.mobile_wallet:
                issue = _('No mobile money number')
            line.issue = issue

    @api.onchange('payment_mode')
    def _onchange_payment_mode(self):
        for line in self:
            if line.payment_mode == 'bank' and not line.bank_account_id:
                line.bank_account_id = line.farmer_id._farmer_payout_bank()
            if line.payment_mode == 'mobile' and not line.mobile_wallet:
                line.mobile_wallet = line.farmer_id.farmer_mobile_wallet

    @api.constrains('on_hold', 'hold_reason')
    def _check_hold_reason(self):
        for line in self:
            if line.on_hold and not line.hold_reason:
                raise ValidationError(_('Give a reason for holding the payment of %s.', line.farmer_id.display_name))

    def write(self, vals):
        locked = {'amount', 'payment_mode', 'bank_account_id', 'mobile_wallet', 'on_hold', 'bill_id'}
        if locked & set(vals) and any(line.run_id.state != 'draft' for line in self):
            raise UserError(_('Reset the payment run to draft to change its lines.'))
        return super().write(vals)

    def _payment_memo(self):
        self.ensure_one()
        return f'{self.run_id.name} {self.bill_id.ref or self.bill_id.name}'

    def _check_payable(self):
        self.ensure_one()
        if self.issue:
            raise UserError(_('%(farmer)s: %(issue)s', farmer=self.farmer_id.display_name, issue=self.issue))

    def _register_payment(self):
        """Pay this bill through the standard payment wizard, so reconciliation is Odoo's own."""
        self.ensure_one()
        run = self.run_id
        vals = {
            'payment_date': run.payment_date,
            'journal_id': run._journal_for(self.payment_mode).id,
            'amount': self.amount,
            'communication': self._payment_memo(),
            'payment_difference_handling': 'open',
        }
        if self.payment_mode == 'bank':
            vals['partner_bank_id'] = self.bank_account_id.id
        wizard = self.env['account.payment.register'].sudo().with_context(
            active_model='account.move', active_ids=self.bill_id.ids,
        ).create(vals)
        payments = wizard._create_payments()
        return payments[:1]
