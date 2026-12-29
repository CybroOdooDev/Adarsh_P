from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

PARAM_APPROVAL_VALUE = 'fp_procurement.shrinkage_approval_value'


class FpShrinkage(models.Model):
    """A quantity lost in storage (spoiled, damaged, dried out, eaten by pests ...) at a collection centre or at the
    plant. Confirming it takes the quantity out of stock into the scrap location, like a scrap."""
    _name = 'fp.shrinkage'
    _description = 'Shrinkage'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date desc, id desc'

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default=lambda self: _('New'))
    date = fields.Datetime(string='Date', required=True, default=fields.Datetime.now, tracking=True)
    place = fields.Selection(
        [('centre', 'Collection Centre'), ('plant', 'Plant')], string='Where', required=True, default='plant',
        tracking=True, help='Where the shrinkage happened.',
    )
    centre_id = fields.Many2one(
        'fp.collection.centre', string='Collection Centre', tracking=True, check_company=True,
        domain="[('location_id', '!=', False)]",
    )
    warehouse_id = fields.Many2one(
        'stock.warehouse', string='Plant', tracking=True, check_company=True,
        default=lambda self: self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1),
    )
    parent_location_id = fields.Many2one('stock.location', compute='_compute_parent_location')
    location_id = fields.Many2one(
        'stock.location', string='Storage Location', required=True, tracking=True, check_company=True,
        compute='_compute_location_id', store=True, readonly=False, precompute=True,
        domain="[('id', 'child_of', parent_location_id), ('usage', '=', 'internal')]",
        help='The storage area the quantity was lost from.',
    )
    product_id = fields.Many2one(
        'product.product', string='Product', required=True, tracking=True, check_company=True,
        domain="[('is_storable', '=', True)]",
    )
    tracking = fields.Selection(related='product_id.tracking')
    lot_id = fields.Many2one(
        'stock.lot', string='Lot', tracking=True, check_company=True,
        domain="[('product_id', '=', product_id)]",
    )
    quantity = fields.Float(string='Shrinkage Quantity', required=True, digits='Product Unit', tracking=True)
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    available_qty = fields.Float(
        string='Available', compute='_compute_available_qty', digits='Product Unit',
        help='On hand in the storage location (and lot) before this shrinkage.',
    )
    qty_before = fields.Float(string='On Hand Before', digits='Product Unit', readonly=True, copy=False,
                              help='Quantity on hand in the location (and lot) when the shrinkage was confirmed.')
    shrinkage_pct = fields.Float(
        string='Shrinkage %', compute='_compute_shrinkage_pct', store=True, digits=(5, 2),
        help='Quantity lost as a share of what was on hand when it was confirmed.',
    )
    unit_cost = fields.Float(string='Unit Cost', digits='Product Price', compute='_compute_value', store=True)
    value = fields.Monetary(string='Value Lost', compute='_compute_value', store=True, currency_field='currency_id')
    currency_id = fields.Many2one(related='company_id.currency_id')
    reason_id = fields.Many2one(
        'fp.loss.reason', string='Reason', required=True, tracking=True,
        help='Why the quantity was lost (Configuration > Loss Reasons).',
    )
    reason_category = fields.Selection(related='reason_id.category', store=True, string='Reason Type')
    cause = fields.Selection(
        [('spoilage', 'Spoilage / rotting'), ('damage', 'Damage / breakage'), ('moisture', 'Moisture / weight loss'),
         ('pest', 'Pests / rodents'), ('temperature', 'Temperature failure'), ('expiry', 'Expired'),
         ('spillage', 'Spillage / leakage'), ('theft', 'Theft / missing'), ('other', 'Other')],
        string='Cause', required=True, default='spoilage', tracking=True,
    )
    description = fields.Text(string='What Happened')
    reported_by_id = fields.Many2one('res.users', string='Reported By', default=lambda self: self.env.user,
                                     required=True, tracking=True)
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True, copy=False)
    needs_approval = fields.Boolean(compute='_compute_needs_approval')
    state = fields.Selection(
        [('draft', 'Draft'), ('to_approve', 'To Approve'), ('done', 'Confirmed'), ('cancel', 'Cancelled')],
        string='Status', default='draft', required=True, tracking=True, copy=False,
    )
    move_id = fields.Many2one('stock.move', string='Stock Move', readonly=True, copy=False)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)

    _quantity_positive = models.Constraint('CHECK(quantity > 0)', 'The shrinkage quantity must be positive.')

    # ------------------------------------------------------------------ computes
    @api.depends('place', 'centre_id', 'warehouse_id')
    def _compute_parent_location(self):
        for rec in self:
            rec.parent_location_id = (rec.centre_id.location_id if rec.place == 'centre'
                                      else rec.warehouse_id.view_location_id)

    @api.depends('place', 'centre_id', 'warehouse_id')
    def _compute_location_id(self):
        for rec in self:
            rec.location_id = (rec.centre_id.location_id if rec.place == 'centre'
                               else rec.warehouse_id.lot_stock_id)

    @api.depends('product_id', 'lot_id', 'location_id', 'state')
    def _compute_available_qty(self):
        for rec in self:
            if not (rec.product_id and rec.location_id):
                rec.available_qty = 0.0
                continue
            domain = [('product_id', '=', rec.product_id.id), ('location_id', 'child_of', rec.location_id.id)]
            if rec.lot_id:
                domain.append(('lot_id', '=', rec.lot_id.id))
            qty = sum(self.env['stock.quant'].sudo().search(domain).mapped('quantity'))
            rec.available_qty = qty + (rec.quantity if rec.state == 'done' else 0.0)

    @api.depends('product_id', 'quantity')
    def _compute_value(self):
        for rec in self:
            rec.unit_cost = rec.product_id.standard_price
            rec.value = rec.quantity * rec.unit_cost

    @api.depends('quantity', 'qty_before')
    def _compute_shrinkage_pct(self):
        for rec in self:
            rec.shrinkage_pct = rec.quantity / rec.qty_before * 100.0 if rec.qty_before > 0 else 0.0

    @api.depends('value')
    def _compute_needs_approval(self):
        limit = float(self.env['ir.config_parameter'].sudo().get_param(PARAM_APPROVAL_VALUE, 0.0) or 0.0)
        for rec in self:
            rec.needs_approval = bool(limit) and rec.value > limit

    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.lot_id and self.lot_id.product_id != self.product_id:
            self.lot_id = False

    @api.constrains('place', 'centre_id', 'warehouse_id')
    def _check_place(self):
        for rec in self:
            if rec.place == 'centre' and not rec.centre_id:
                raise ValidationError(_('Choose the collection centre where the shrinkage happened.'))
            if rec.place == 'plant' and not rec.warehouse_id:
                raise ValidationError(_('Choose the plant where the shrinkage happened.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.shrinkage') or _('New')
        return super().create(vals_list)

    def unlink(self):
        if any(rec.state == 'done' for rec in self):
            raise UserError(_('A confirmed shrinkage cannot be deleted.'))
        return super().unlink()

    # ------------------------------------------------------------------ actions
    def _check_before_confirm(self):
        for rec in self:
            if rec.state not in ('draft', 'to_approve'):
                raise UserError(_('Only draft shrinkage can be confirmed.'))
            if rec.product_id.tracking in ('lot', 'serial') and not rec.lot_id:
                raise UserError(_('Choose the lot of %s that was lost.', rec.product_id.display_name))
            if rec.product_id.uom_id.compare(rec.quantity, rec.available_qty) > 0:
                raise UserError(_(
                    'Only %(available)s %(uom)s of %(product)s is on hand in %(location)s%(lot)s; '
                    'the shrinkage cannot be more than that.',
                    available=rec.available_qty, uom=rec.uom_id.name, product=rec.product_id.display_name,
                    location=rec.location_id.display_name, lot=f' (lot {rec.lot_id.name})' if rec.lot_id else ''))

    def action_confirm(self):
        """Confirm, or send for approval when the value is above the approval limit and the user is not a manager."""
        self._check_before_confirm()
        is_manager = self.env.user.has_group('fp_base.group_fp_manager')
        for rec in self:
            if rec.needs_approval and not is_manager:
                rec.state = 'to_approve'
                rec.activity_schedule(
                    'mail.mail_activity_data_todo',
                    summary=_('Approve shrinkage %s', rec.name),
                    note=_('%(qty)s %(uom)s of %(product)s lost (%(value)s).', qty=rec.quantity, uom=rec.uom_id.name,
                           product=rec.product_id.display_name, value=rec.value),
                    user_id=(self.env.ref('fp_base.group_fp_manager').all_user_ids[:1] or self.env.user).id,
                )
            else:
                rec._do_shrinkage()
        return True

    def action_approve(self):
        if not self.env.user.has_group('fp_base.group_fp_manager'):
            raise UserError(_('Only a Food Processing Manager can approve shrinkage.'))
        self._check_before_confirm()
        for rec in self:
            rec.approved_by_id = self.env.user
            rec._do_shrinkage()
            rec.activity_feedback(['mail.mail_activity_data_todo'])
        return True

    def _do_shrinkage(self):
        """Take the quantity out of the storage location into the scrap location."""
        self.ensure_one()
        # the same location as a scrap order of the company takes by default
        dest = self.env['stock.location'].sudo().search(
            [('company_id', '=', self.company_id.id), ('usage', '=', 'inventory')], order='id', limit=1)
        if not dest:
            raise UserError(_('No scrap location is set up for %s.', self.company_id.name))
        before = self.available_qty
        move = self.env['stock.move'].sudo().create({
            'product_id': self.product_id.id, 'product_uom_qty': self.quantity, 'product_uom': self.uom_id.id,
            'location_id': self.location_id.id, 'location_dest_id': dest.id, 'origin': self.name,
            'company_id': self.company_id.id,
            'move_line_ids': [(0, 0, {
                'product_id': self.product_id.id, 'quantity': self.quantity, 'lot_id': self.lot_id.id,
                'location_id': self.location_id.id, 'location_dest_id': dest.id,
            })],
        })
        move._action_confirm()
        move.picked = True
        move._action_done()
        self.write({'state': 'done', 'move_id': move.id, 'qty_before': before})

    def action_cancel(self):
        if any(rec.state == 'done' for rec in self):
            raise UserError(_('A confirmed shrinkage cannot be cancelled: the stock has already been taken out.'))
        self.write({'state': 'cancel'})
        self.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def action_reset_draft(self):
        self.filtered(lambda r: r.state == 'cancel').write({'state': 'draft'})
        return True

    def action_print(self):
        return self.env.ref('fp_procurement.action_report_fp_shrinkage').report_action(self)


class FpCollectionCentre(models.Model):
    _inherit = 'fp.collection.centre'

    shrinkage_count = fields.Integer(compute='_compute_shrinkage_count')

    def _compute_shrinkage_count(self):
        counts = dict(self.env['fp.shrinkage']._read_group(
            [('centre_id', 'in', self.ids), ('state', '!=', 'cancel')], ['centre_id'], ['__count']))
        for centre in self:
            centre.shrinkage_count = counts.get(centre, 0)

    def action_view_shrinkage(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_shrinkage')
        action['domain'] = [('centre_id', '=', self.id)]
        action['context'] = {'default_place': 'centre', 'default_centre_id': self.id, 'search_default_not_cancelled': 1}
        return action
