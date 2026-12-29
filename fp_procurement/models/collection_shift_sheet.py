from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .product_template import COLLECTABLE_DOMAIN


class FpCollectionShiftSheet(models.Model):
    """The collection register of one centre for one shift and product.

    The clerk opens the sheet at the start of the shift and enters every delivery in one
    grid: farmer and quantity, with the rate and amount worked out on each row. *Close
    Shift* confirms all rows still in draft (rows rejected at the centre stay rejected),
    compares the total with the bulk quantity measured at the centre, and freezes the sheet.
    """

    _name = 'fp.collection.shift.sheet'
    _description = 'Collection Shift Sheet'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'collection_date desc, shift_id, centre_id, id desc'
    _check_company_auto = True
    _fp_audit_fields = ('measured_qty',)
    _fp_audit_state_field = 'state'

    name = fields.Char(required=True, copy=False, readonly=True, default='New', index='trigram')
    state = fields.Selection(
        [('open', 'Open'), ('closed', 'Closed'), ('cancelled', 'Cancelled')],
        default='open', required=True, readonly=True, tracking=True, index=True, copy=False,
    )
    centre_id = fields.Many2one(
        'fp.collection.centre', string='Centre', required=True, index=True, tracking=True, check_company=True,
        default=lambda self: self.env['fp.farmer.collection']._default_centre(),
    )
    collection_date = fields.Date(
        string='Date', required=True, default=fields.Date.context_today, index=True, tracking=True,
    )
    shift_id = fields.Many2one(
        'fp.collection.shift', string='Shift', required=True, tracking=True, default=lambda self: self._default_shift(),
    )
    product_id = fields.Many2one(
        'product.product', string='Product', required=True, tracking=True, domain=COLLECTABLE_DOMAIN,
    )
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    user_id = fields.Many2one('res.users', string='Opened By', default=lambda self: self.env.user, readonly=True)
    closed_by_id = fields.Many2one('res.users', string='Closed By', readonly=True, copy=False)
    closed_date = fields.Datetime(readonly=True, copy=False)

    collection_ids = fields.One2many('fp.farmer.collection', 'shift_sheet_id', string='Deliveries')
    entry_count = fields.Integer(string='Delivery Count', compute='_compute_totals', store=True)
    farmer_count = fields.Integer(string='Farmers', compute='_compute_totals', store=True)
    total_qty = fields.Float(string='Accepted Quantity', digits='Product Unit', compute='_compute_totals', store=True)
    rejected_count = fields.Integer(string='Rejected', compute='_compute_totals', store=True)
    rejected_qty = fields.Float(string='Rejected Quantity', digits='Product Unit', compute='_compute_totals', store=True)
    total_amount = fields.Monetary(string='Amount', compute='_compute_totals', store=True)
    avg_rate = fields.Monetary(string='Average Rate', compute='_compute_totals', store=True)

    measured_qty = fields.Float(
        string='Measured Bulk Quantity', digits='Product Unit', tracking=True,
        help='Quantity in the bulk tank / store at the end of the shift (dip, flow meter or weighing). '
             'Compared with the accepted quantity of the rows.',
    )
    variance_qty = fields.Float(string='Variance', digits='Product Unit', compute='_compute_variance', store=True,
                                help='Measured minus accepted. Negative = less in the tank than recorded.')
    variance_pct = fields.Float(string='Variance %', digits=(12, 2), compute='_compute_variance', store=True)
    variance_tolerance = fields.Float(
        string='Tolerance %', digits=(12, 2), default=lambda self: self._default_tolerance(),
    )
    over_tolerance = fields.Boolean(compute='_compute_variance', store=True)
    variance_reason = fields.Text(help='Required to close a shift whose variance is over tolerance.')
    absent_farmer_count = fields.Integer(string='Not Delivered', compute='_compute_absent_farmers')

    currency_id = fields.Many2one(related='company_id.currency_id')
    note = fields.Text()
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    # ------------------------------------------------------------------ defaults
    @api.model
    def _default_shift(self):
        return self.env['fp.collection.shift']._current_shift()

    @api.model
    def _default_tolerance(self):
        return float(self.env['ir.config_parameter'].sudo().get_param('fp_procurement.shift_variance_tolerance', 0.5) or 0.5)

    @api.onchange('centre_id')
    def _onchange_centre_id(self):
        """Pick the product when the centre's farmers supply only one."""
        if self.centre_id and not self.product_id:
            products = self.centre_id.farmer_ids.farmer_product_ids
            if len(products) == 1:
                self.product_id = products

    # ------------------------------------------------------------------ computes
    @api.depends('collection_ids.state', 'collection_ids.quantity', 'collection_ids.amount',
                 'collection_ids.farmer_id')
    def _compute_totals(self):
        for sheet in self:
            rows = sheet.collection_ids.filtered(lambda c: c.state != 'cancelled')
            rejected = rows.filtered(lambda c: c.state == 'rejected')
            accepted = rows - rejected
            sheet.entry_count = len(rows)
            sheet.farmer_count = len(rows.farmer_id)
            sheet.total_qty = sum(accepted.mapped('quantity'))
            sheet.rejected_count = len(rejected)
            sheet.rejected_qty = sum(rejected.mapped('quantity'))
            sheet.total_amount = sum(accepted.mapped('amount'))
            sheet.avg_rate = sheet.total_amount / sheet.total_qty if sheet.total_qty else 0.0

    @api.depends('measured_qty', 'total_qty', 'variance_tolerance')
    def _compute_variance(self):
        for sheet in self:
            if not sheet.measured_qty:
                sheet.variance_qty = sheet.variance_pct = 0.0
                sheet.over_tolerance = False
                continue
            sheet.variance_qty = sheet.measured_qty - sheet.total_qty
            sheet.variance_pct = sheet.variance_qty / sheet.total_qty * 100.0 if sheet.total_qty else 100.0
            sheet.over_tolerance = abs(sheet.variance_pct) > sheet.variance_tolerance

    def _absent_farmers(self):
        self.ensure_one()
        farmers = self.env['res.partner'].search([
            ('is_farmer', '=', True), ('farmer_state', '=', 'active'), ('vendor_approved', '=', True),
            ('collection_centre_id', '=', self.centre_id.id),
        ])
        if self.product_id:
            farmers = farmers.filtered(lambda f: not f.farmer_product_ids or self.product_id in f.farmer_product_ids)
        return farmers - self.collection_ids.filtered(lambda c: c.state != 'cancelled').farmer_id

    def _compute_absent_farmers(self):
        for sheet in self:
            sheet.absent_farmer_count = len(sheet._absent_farmers()) if sheet.centre_id and sheet.id else 0

    # ------------------------------------------------------------------ constraints
    @api.constrains('centre_id', 'collection_date', 'shift_id', 'product_id', 'state')
    def _check_one_sheet(self):
        for sheet in self.filtered(lambda s: s.state != 'cancelled'):
            if self.search_count([
                ('id', '!=', sheet.id), ('state', '!=', 'cancelled'), ('centre_id', '=', sheet.centre_id.id),
                ('collection_date', '=', sheet.collection_date), ('shift_id', '=', sheet.shift_id.id),
                ('product_id', '=', sheet.product_id.id),
            ]):
                raise ValidationError(_(
                    'There is already a shift sheet for %(centre)s, %(shift)s on %(date)s for %(product)s.',
                    centre=sheet.centre_id.display_name, shift=sheet.shift_id.name, date=sheet.collection_date,
                    product=sheet.product_id.display_name,
                ))

    # ------------------------------------------------------------------ CRUD
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env['fp.collection.shift']._shift_collection_enabled():
            raise UserError(_('Shift sheets need Shift-based collection (Settings > Food Processing).'))
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.collection.shift.sheet') or 'New'
        sheets = super().create(vals_list)
        sheets._check_centre_user()
        return sheets

    def write(self, vals):
        header = {'centre_id', 'collection_date', 'shift_id', 'product_id', 'company_id'} & set(vals)
        if header and any(sheet.collection_ids for sheet in self):
            raise UserError(_('The centre, date, shift and product of a sheet with deliveries cannot be changed.'))
        return super().write(vals)

    def unlink(self):
        for sheet in self:
            if sheet.collection_ids.filtered(lambda c: c.state not in ('draft', 'cancelled')):
                raise UserError(_('%s has confirmed deliveries: cancel the sheet instead.', sheet.name))
        self.collection_ids.unlink()
        return super().unlink()

    def _collection_defaults(self):
        self.ensure_one()
        return {
            'centre_id': self.centre_id.id,
            'collection_date': self.collection_date,
            'shift_id': self.shift_id.id,
            'product_id': self.product_id.id,
            'company_id': self.company_id.id,
        }

    # ------------------------------------------------------------------ actions
    def _check_centre_user(self):
        user = self.env.user
        if self.env.su or user.has_group('fp_procurement.group_collection_supervisor'):
            return
        for sheet in self:
            if user not in sheet.centre_id.user_ids:
                raise UserError(_('You are not a clerk of centre %s.', sheet.centre_id.display_name))

    def action_close(self):
        self._check_centre_user()
        for sheet in self:
            if sheet.state != 'open':
                continue
            rows = sheet.collection_ids.filtered(lambda c: c.state != 'cancelled')
            if not rows:
                raise UserError(_('%s has no deliveries. Cancel it if nothing was collected.', sheet.name))
            rows.filtered(lambda c: c.state == 'draft').action_confirm()
            if sheet.over_tolerance and not sheet.variance_reason:
                raise UserError(_(
                    'The measured quantity differs from the recorded deliveries by %(pct).2f %% (tolerance '
                    '%(tol).2f %%). Explain the variance before closing the shift.',
                    pct=sheet.variance_pct, tol=sheet.variance_tolerance,
                ))
            sheet.write({'state': 'closed', 'closed_by_id': self.env.user.id, 'closed_date': fields.Datetime.now()})
            if sheet.over_tolerance and sheet.centre_id.manager_id:
                sheet.activity_schedule(
                    'mail.mail_activity_data_todo', user_id=sheet.centre_id.manager_id.id,
                    summary=_('Shift variance %.2f %%', sheet.variance_pct),
                    note=sheet.variance_reason,
                )
        return True

    def action_reopen(self):
        if not (self.env.su or self.env.user.has_group('fp_procurement.group_collection_supervisor')):
            raise UserError(_('Only a Collection Supervisor can reopen a closed shift.'))
        for sheet in self.filtered(lambda s: s.state == 'closed'):
            if sheet.collection_ids.filtered(lambda c: c.settlement_id):
                raise UserError(_('%s has settled deliveries and cannot be reopened.', sheet.name))
            sheet.write({'state': 'open', 'closed_by_id': False, 'closed_date': False})
        return True

    def action_cancel(self):
        self._check_centre_user()
        for sheet in self:
            if sheet.collection_ids.filtered(lambda c: c.state in ('confirmed', 'settled')):
                raise UserError(_('%s has confirmed deliveries: reset them to draft first.', sheet.name))
            sheet.collection_ids.filtered(lambda c: c.state == 'draft').action_cancel()
            sheet.state = 'cancelled'
        return True

    def action_view_absent_farmers(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_farmer')
        action['domain'] = [('id', 'in', self._absent_farmers().ids)]
        action['name'] = _('Not Delivered: %s', self.name)
        return action

    def action_view_collections(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_farmer_collection')
        action['domain'] = [('shift_sheet_id', '=', self.id)]
        action['context'] = {}
        return action
