from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .product_template import COLLECTABLE_DOMAIN


class ResPartner(models.Model):
    """A farmer is a partner: vendor bills, payments and bank accounts work as for any supplier."""

    _inherit = 'res.partner'

    is_farmer = fields.Boolean(string='Is a Farmer', index=True, copy=False)
    farmer_code = fields.Char(string='Farmer Code', copy=False, readonly=True, index='btree_not_null')
    farmer_state = fields.Selection(
        [('draft', 'Registered'), ('active', 'Active'), ('suspended', 'Suspended'), ('blocked', 'Blocked')],
        string='Farmer Status', default='draft', copy=False, tracking=True,
        help='Only Active farmers can deliver at a collection centre.',
    )
    collection_centre_id = fields.Many2one(
        'fp.collection.centre', string='Home Centre', index='btree_not_null', tracking=True,
    )
    farmer_village = fields.Char(string='Village')
    farmer_national_id = fields.Char(string='National ID', copy=False, help='Government ID number of the farmer.')
    farmer_member_since = fields.Date(string='Member Since', copy=False)
    farmer_land_area = fields.Float(string='Land Area (ha)', digits=(10, 2))
    farmer_herd_size = fields.Integer(string='Herd / Stock Size', help='Number of animals, for dairy and livestock.')
    farmer_product_ids = fields.Many2many(
        'product.product', 'fp_farmer_product_rel', 'partner_id', 'product_id', string='Supplies',
        domain=COLLECTABLE_DOMAIN,
        help='Produce this farmer delivers.',
    )
    farmer_certification = fields.Selection(
        [('none', 'Conventional'), ('in_conversion', 'In Conversion'), ('organic', 'Certified Organic'),
         ('gap', 'GAP Certified')],
        string='Farming Certification', default='none',
    )
    farmer_certification_expiry = fields.Date(string='Certification Expiry')
    farmer_block_reason = fields.Text(string='Suspension / Block Reason', copy=False)

    # Payment details used by farmer payment runs
    farmer_payment_mode = fields.Selection(
        [('bank', 'Bank Transfer'), ('cash', 'Cash at Centre'), ('mobile', 'Mobile Money')],
        string='Payment Mode', default='bank', tracking=True,
        help='How this farmer is paid. Payment runs use it to pick the journal and the payout file.',
    )
    farmer_bank_account_id = fields.Many2one(
        'res.partner.bank', string='Payout Bank Account', copy=False,
        domain="[('partner_id', '=', id)]",
        help='Account paid by bank transfer. Empty = the first bank account of the farmer.',
    )
    farmer_mobile_wallet = fields.Char(string='Mobile Money Number', copy=False)
    farmer_mobile_provider = fields.Char(string='Mobile Money Provider')
    farmer_unpaid_amount = fields.Monetary(
        string='Unpaid Bills', compute='_compute_farmer_unpaid',
        help='Amount still due on posted farmer bills.',
    )
    farmer_unpaid_bill_count = fields.Integer(compute='_compute_farmer_unpaid')

    farmer_collection_count = fields.Integer(compute='_compute_farmer_counts')
    farmer_deduction_count = fields.Integer(compute='_compute_farmer_counts')
    farmer_open_balance = fields.Monetary(
        string='Open Deductions', compute='_compute_farmer_counts',
        help='Balance still to be recovered from advances, inputs and loans.',
    )

    _farmer_code_uniq = models.Constraint('unique(farmer_code)', 'The farmer code must be unique.')

    def _compute_farmer_counts(self):
        Collection = self.env['fp.farmer.collection']
        Deduction = self.env['fp.farmer.deduction']
        for partner in self:
            if not partner.is_farmer or not partner.id:
                partner.farmer_collection_count = 0
                partner.farmer_deduction_count = 0
                partner.farmer_open_balance = 0.0
                continue
            partner.farmer_collection_count = Collection.search_count([('farmer_id', '=', partner.id)])
            deductions = Deduction.search([('farmer_id', '=', partner.id)])
            partner.farmer_deduction_count = len(deductions)
            partner.farmer_open_balance = sum(deductions.filtered(lambda d: d.state == 'approved').mapped('balance'))

    def _compute_farmer_unpaid(self):
        farmers = self.filtered(lambda p: p.is_farmer and p.id)
        (self - farmers).farmer_unpaid_amount = 0.0
        (self - farmers).farmer_unpaid_bill_count = 0
        if not farmers:
            return
        groups = self.env['account.move'].sudo()._read_group(
            [('partner_id', 'in', farmers.ids), ('move_type', '=', 'in_invoice'), ('state', '=', 'posted'),
             ('payment_state', 'in', ('not_paid', 'partial'))],
            ['partner_id'], ['amount_residual:sum', '__count'],
        )
        totals = {partner.id: (residual, count) for partner, residual, count in groups}
        for partner in farmers:
            partner.farmer_unpaid_amount, partner.farmer_unpaid_bill_count = totals.get(partner.id, (0.0, 0))

    def _farmer_payout_bank(self):
        """Bank account a transfer goes to: the payout account, else the first one."""
        self.ensure_one()
        return self.farmer_bank_account_id or self.bank_ids[:1]

    def action_view_farmer_unpaid_bills(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_farmer_bills')
        action['domain'] = [('partner_id', '=', self.id), ('move_type', '=', 'in_invoice'),
                            ('state', '=', 'posted'), ('payment_state', 'in', ('not_paid', 'partial'))]
        return action

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('is_farmer') and not vals.get('farmer_code'):
                vals['farmer_code'] = self.env['ir.sequence'].next_by_code('fp.farmer') or False
                vals.setdefault('supplier_rank', 1)
                # ``ref`` is searched by name, so the farmer is found by code in every many2one.
                vals.setdefault('ref', vals['farmer_code'])
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('is_farmer'):
            for partner in self.filtered(lambda p: not p.farmer_code):
                partner.farmer_code = self.env['ir.sequence'].next_by_code('fp.farmer')
                if not partner.ref:
                    partner.ref = partner.farmer_code
                if not partner.supplier_rank:
                    partner.supplier_rank = 1
        return super().write(vals)

    # ------------------------------------------------------------------ lifecycle
    def _check_collection_manager(self):
        if not (self.env.su or self.env.user.has_group('fp_procurement.group_collection_supervisor')):
            raise UserError(_('Only a Collection Supervisor can change the farmer status.'))

    def action_farmer_activate(self):
        self._check_collection_manager()
        for partner in self:
            if not partner.collection_centre_id:
                raise UserError(_('Set the home collection centre of %s before activating.', partner.name))
            vals = {'farmer_state': 'active', 'farmer_block_reason': False}
            if not partner.farmer_member_since:
                vals['farmer_member_since'] = fields.Date.context_today(self)
            partner.write(vals)
        return True

    def action_farmer_suspend(self):
        self._check_collection_manager()
        self.write({'farmer_state': 'suspended'})
        return True

    def action_farmer_block(self):
        self._check_collection_manager()
        self.write({'farmer_state': 'blocked'})
        return True

    def _check_can_deliver(self):
        """Raise when a farmer may not deliver today."""
        for partner in self:
            if not partner.is_farmer:
                raise UserError(_('%s is not registered as a farmer.', partner.display_name))
            if partner.farmer_state != 'active':
                raise UserError(_(
                    'Farmer %(farmer)s is %(state)s and cannot deliver.',
                    farmer=partner.display_name,
                    state=dict(partner._fields['farmer_state']._description_selection(self.env))[partner.farmer_state],
                ))

    # ------------------------------------------------------------------ smart buttons
    def action_view_farmer_collections(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_farmer_collection')
        action['domain'] = [('farmer_id', '=', self.id)]
        action['context'] = {'default_farmer_id': self.id}
        return action

    def action_view_farmer_deductions(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_farmer_deduction')
        action['domain'] = [('farmer_id', '=', self.id)]
        action['context'] = {'default_farmer_id': self.id}
        return action
