from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .product_template import COLLECTABLE_DOMAIN


class FpFarmerCollection(models.Model):
    """One delivery of one farmer at one centre in one shift: quantity, rate and amount.

    Draft slips are priced live from the product (its shift price or its Cost); confirming freezes the rate. A slip
    can be rejected at the centre instead (with a reason). Confirmed slips are booked into the
    centre's stock, leave it with a Centre Dispatch transfer and are paid through a farmer settlement.
    """

    _name = 'fp.farmer.collection'
    _description = 'Farmer Collection'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'collection_date desc, shift_id, id desc'
    _check_company_auto = True
    _fp_audit_fields = ('quantity', 'rate', 'farmer_id', 'product_id')
    _fp_audit_state_field = 'state'

    name = fields.Char(required=True, copy=False, readonly=True, default='New', index='trigram')
    state = fields.Selection(
        [('draft', 'Draft'), ('confirmed', 'Confirmed'), ('rejected', 'Rejected'),
         ('settled', 'Settled'), ('cancelled', 'Cancelled')],
        default='draft', required=True, readonly=True, tracking=True, index=True, copy=False,
    )
    collection_date = fields.Date(
        string='Date', required=True, default=fields.Date.context_today, index=True, tracking=True,
    )
    shift_id = fields.Many2one(
        'fp.collection.shift', string='Shift', tracking=True, default=lambda self: self._default_shift(),
        help='Required when Shift-based collection is on (Settings > Food Processing).',
    )
    centre_id = fields.Many2one(
        'fp.collection.centre', string='Centre', required=True, index=True, tracking=True, check_company=True,
        default=lambda self: self._default_centre(),
    )
    farmer_id = fields.Many2one(
        'res.partner', string='Farmer', required=True, index=True, tracking=True,
        domain="[('is_farmer', '=', True), ('farmer_state', '=', 'active'), ('vendor_approved', '=', True)]",
    )
    farmer_code = fields.Char(related='farmer_id.farmer_code', string='Farmer Code')
    product_id = fields.Many2one(
        'product.product', string='Product', required=True, tracking=True, domain=COLLECTABLE_DOMAIN,
    )
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    quantity = fields.Float(string='Quantity', digits='Product Unit', required=True, tracking=True)
    container_count = fields.Integer(string='Cans / Crates / Bags')
    rate = fields.Monetary(string='Rate', compute='_compute_rate', store=True, readonly=False, tracking=True)
    amount = fields.Monetary(string='Amount', compute='_compute_amount', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    reject_reason = fields.Text(readonly=True, copy=False)
    settlement_id = fields.Many2one(
        'fp.farmer.settlement', string='Settlement', readonly=True, copy=False, index='btree_not_null',
    )
    shift_sheet_id = fields.Many2one(
        'fp.collection.shift.sheet', string='Shift Sheet', copy=False, index='btree_not_null', ondelete='restrict',
    )
    stock_move_ids = fields.One2many('stock.move', 'fp_collection_id', string='Stock Moves', readonly=True)
    stock_booked = fields.Boolean(
        string='In Centre Stock', readonly=True, copy=False,
        help='The delivery is booked into the stock of its centre (set on confirmation).',
    )
    note = fields.Text()
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    _quantity_positive = models.Constraint('CHECK(quantity > 0)', 'The collected quantity must be above zero.')

    @api.constrains('product_id')
    def _check_collectable_product(self):
        for rec in self:
            if rec.product_id and not rec.product_id.fp_farmer_collectable:
                raise ValidationError(_(
                    '%s is not a product collected from farmers. Tick "Collected from Farmers" on the product first.',
                    rec.product_id.display_name,
                ))

    @api.model
    def _default_centre(self):
        centres = self.env['fp.collection.centre'].search([('user_ids', 'in', self.env.uid)], limit=2)
        return centres if len(centres) == 1 else False

    # ------------------------------------------------------------------ pricing
    @api.model
    def _default_shift(self):
        Shift = self.env['fp.collection.shift']
        return Shift._current_shift() if Shift._shift_collection_enabled() else False

    def _collection_price(self):
        """Price per unit from the product: its shift price, or its Cost."""
        self.ensure_one()
        return self.product_id._fp_collection_price(self.shift_id, self.company_id)

    @api.depends('product_id', 'shift_id', 'company_id')
    def _compute_rate(self):
        for rec in self:
            if rec.state not in ('draft', False):
                # a confirmed or rejected rate never moves
                rec.rate = rec.rate
                continue
            rec.rate = rec._collection_price() if rec.product_id else 0.0

    @api.depends('rate', 'quantity')
    def _compute_amount(self):
        for rec in self:
            rec.amount = rec.currency_id.round(rec.rate * rec.quantity) if rec.currency_id else rec.rate * rec.quantity

    @api.onchange('farmer_id')
    def _onchange_farmer_id(self):
        if self.farmer_id:
            if not self.centre_id and self.farmer_id.collection_centre_id:
                self.centre_id = self.farmer_id.collection_centre_id
            if not self.product_id and len(self.farmer_id.farmer_product_ids) == 1:
                self.product_id = self.farmer_id.farmer_product_ids

    @api.onchange('farmer_id', 'shift_id', 'collection_date', 'product_id')
    def _onchange_duplicate_warning(self):
        if not (self.farmer_id and self.collection_date and self.product_id):
            return
        domain = [
            ('farmer_id', '=', self.farmer_id.id), ('shift_id', '=', self.shift_id.id),
            ('collection_date', '=', self.collection_date), ('product_id', '=', self.product_id.id),
            ('state', 'not in', ('cancelled', 'rejected')),
        ]
        if self._origin.id:
            domain.append(('id', '!=', self._origin.id))
        if self.search_count(domain):
            where = _('in this shift') if self.shift_id else _('on this day')
            return {'warning': {
                'title': _('Second delivery'),
                'message': _('%(farmer)s has already delivered this product %(where)s. Check it is not a duplicate.',
                             farmer=self.farmer_id.name, where=where),
            }}

    # ------------------------------------------------------------------ CRUD
    @api.model_create_multi
    def create(self, vals_list):
        Sheet = self.env['fp.collection.shift.sheet']
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.farmer.collection') or 'New'
            if vals.get('shift_sheet_id'):
                sheet = Sheet.browse(vals['shift_sheet_id'])
                if sheet.state != 'open':
                    raise UserError(_('Shift sheet %s is closed: reopen it to add deliveries.', sheet.name))
                # a row of a shift sheet always belongs to the sheet's centre, date, shift and product
                vals.update(sheet._collection_defaults())
        return super().create(vals_list)

    def write(self, vals):
        # a booked delivery whose quantity, product or centre changes is taken out of stock and booked again
        rebook = self.browse()
        if {'quantity', 'product_id', 'centre_id'} & set(vals):
            rebook = self.filtered(lambda r: r.stock_booked and r.state != 'settled')
            rebook._stock_unbook()
        result = self._write_checked(vals)
        if rebook:
            rebook._stock_book()
        return result

    def _write_checked(self, vals):
        locked = {'quantity', 'rate', 'farmer_id', 'product_id', 'centre_id', 'collection_date', 'shift_id'}
        if locked & set(vals) and not self.env.context.get('fp_collection_force'):
            for rec in self:
                if rec.state == 'settled':
                    raise UserError(_('%s is settled and can no longer be changed.', rec.name))
        moved = {'product_id', 'centre_id', 'collection_date', 'shift_id'} & set(vals)
        if moved and not self.env.context.get('fp_collection_force'):
            for rec in self.filtered('shift_sheet_id'):
                defaults = rec.shift_sheet_id._collection_defaults()
                new = dict(vals)
                if 'collection_date' in new:
                    new['collection_date'] = fields.Date.to_date(new['collection_date'])
                if any(new[f] != defaults[f] for f in moved):
                    raise UserError(_('%s belongs to a shift sheet: its centre, date, shift and product follow the sheet.',
                                      rec.name))
        return super().write(vals)

    # ------------------------------------------------------------------ stock
    def _stock_lot_name(self):
        self.ensure_one()
        name = '%s/%s' % (self.centre_id.code or self.centre_id.id, self.collection_date.strftime('%Y%m%d'))
        return '%s/%s' % (name, self.shift_id.code or self.shift_id.id) if self.shift_id else name

    def _stock_book(self):
        """Book confirmed deliveries into the stock of their centre: one receipt per centre and shift."""
        Stock = self.env['fp.collection.stock']
        todo = self.filtered(lambda r: r.state in ('confirmed', 'settled') and not r.stock_booked)
        if not todo:
            return
        groups = {}
        for rec in todo:
            groups.setdefault((rec.centre_id, rec.collection_date, rec.shift_id, rec.company_id), []).append(rec)
        for (centre, _date, _shift, company), recs in groups.items():
            location = Stock._centre_location(centre)
            picking_type = Stock._picking_type(centre.warehouse_id, 'collection')
            sheet = recs[0].shift_sheet_id
            origin = sheet.name if sheet and all(r.shift_sheet_id == sheet for r in recs) else recs[0].name
            picking = self.env['stock.picking']
            for rec in recs:
                move = Stock._book(
                    Stock._supplier_location(), location, rec.product_id, rec.quantity, company, rec.name,
                    picking_type=picking_type, picking=picking, lot_name=rec._stock_lot_name(),
                    price_unit=rec.rate, move_vals={'fp_collection_id': rec.id, 'partner_id': rec.farmer_id.id},
                )
                picking = picking or move.picking_id
                if picking and picking.origin != origin:
                    picking.origin = origin
        todo.with_context(fp_collection_force=True).sudo().write({'stock_booked': True})

    def _stock_lots(self):
        """[(lot, qty)] of these deliveries that are in centre stock (booked minus returned)."""
        Stock = self.env['fp.collection.stock']
        totals = {}
        moves = self.sudo().stock_move_ids
        for lot, qty in Stock._lot_quantities(moves.filtered(lambda m: m.location_id.usage == 'supplier')):
            totals[lot] = totals.get(lot, 0.0) + qty
        for lot, qty in Stock._lot_quantities(moves.filtered(lambda m: m.location_dest_id.usage == 'supplier')):
            totals[lot] = totals.get(lot, 0.0) - qty
        return [(lot, qty) for lot, qty in totals.items() if qty > 0]

    def _stock_unbook(self):
        """Take booked deliveries out of centre stock again (cancel, back to draft, corrections)."""
        Stock = self.env['fp.collection.stock']
        booked = self.filtered('stock_booked')
        if not booked:
            return
        for rec in booked:
            lots = rec._stock_lots()
            qty = sum(q for _lot, q in lots)
            Stock._book(
                Stock._centre_location(rec.centre_id), Stock._supplier_location(), rec.product_id, qty,
                rec.company_id, _('Reversal of %s', rec.name), lots=lots,
                move_vals={'fp_collection_id': rec.id, 'partner_id': rec.farmer_id.id},
            )
        booked.with_context(fp_collection_force=True).sudo().write({'stock_booked': False})

    def unlink(self):
        if any(rec.state not in ('draft', 'cancelled') for rec in self):
            raise UserError(_('Only draft or cancelled collections can be deleted.'))
        return super().unlink()

    # ------------------------------------------------------------------ actions
    def _check_centre_user(self):
        user = self.env.user
        if self.env.su or user.has_group('fp_procurement.group_collection_supervisor'):
            return
        for rec in self:
            if user not in rec.centre_id.user_ids:
                raise UserError(_('You are not a clerk of centre %s.', rec.centre_id.display_name))

    def action_confirm(self):
        self._check_centre_user()
        for rec in self.filtered(lambda r: r.state == 'draft'):
            rec.farmer_id._check_can_deliver()
            if not rec.shift_id and self.env['fp.collection.shift']._shift_collection_enabled():
                raise UserError(_('%s: set the shift of the delivery.', rec.name))
            rate = rec._collection_price()
            # a supervisor may overrule the product price on a draft; the override is logged by the audit mixin
            manual = (rec.rate and not rec.currency_id.is_zero(rec.rate - rate)
                      and (self.env.su or self.env.user.has_group('fp_procurement.group_collection_supervisor')))
            if manual:
                rate = rec.rate
            if rate <= 0:
                raise UserError(_(
                    'No collection price for %(product)s: set its Cost (or the %(shift)s price) on the product.',
                    product=rec.product_id.display_name, shift=rec.shift_id.name or _('shift'),
                ))
            rec.write({'state': 'confirmed', 'rate': rate})
            if manual:
                rec.message_post(body=_('Rate %(rate)s set by hand instead of product price %(price)s.',
                                        rate=rate, price=rec._collection_price()))
        self._stock_book()
        return True

    def action_reject(self):
        """Reject a draft slip at the centre; the note is kept as the reason."""
        self._check_centre_user()
        for rec in self.filtered(lambda r: r.state == 'draft'):
            rec.write({'state': 'rejected', 'reject_reason': rec.note or _('Rejected at the centre.'), 'rate': 0.0})
        return True

    def action_cancel(self):
        for rec in self:
            if rec.state == 'settled':
                raise UserError(_('%s is settled and cannot be cancelled.', rec.name))
        self._stock_unbook()
        self.write({'state': 'cancelled'})
        return True

    def action_reset_draft(self):
        for rec in self:
            if rec.state not in ('rejected', 'cancelled', 'confirmed') or rec.settlement_id:
                raise UserError(_('%s cannot go back to draft.', rec.name))
        self._stock_unbook()
        self.write({'state': 'draft', 'reject_reason': False})
        self._compute_rate()
        return True

