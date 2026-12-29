# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

DISASSEMBLY_STATES = [
    ('draft', 'Draft'),
    ('in_progress', 'In Progress'),
    ('done', 'Done'),
    ('cancel', 'Cancelled'),
]
MB_STATES = [
    ('pending', 'Pending'),
    ('balanced', 'Within Limit'),
    ('flagged', 'Gap Over Limit'),
    ('justified', 'Justified'),
]
APPROVER_GROUPS = ('fp_base.group_fp_manager',)


class StockMove(models.Model):
    _inherit = 'stock.move'

    fp_disassembly_id = fields.Many2one(
        'fp.disassembly', string='Disassembly Order', ondelete='set null', index='btree_not_null', copy=False)


class FpDisassembly(models.Model):
    """Multi-output disassembly order: consumes 1 source lot and produces many weighed output lots."""

    _name = 'fp.disassembly'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Multi-Output Disassembly Order'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_state_field = 'state'
    _fp_audit_fields = ('product_id', 'lot_id', 'input_qty', 'loss_qty', 'mb_reason')

    name = fields.Char(
        copy=False, readonly=True, default='New',
        help="Unique reference number of this disassembly order.")
    state = fields.Selection(
        DISASSEMBLY_STATES, default='draft', required=True, readonly=True, copy=False, tracking=True, index=True,
        help="Workflow state of the disassembly order.")
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True,
        help="Company owning this disassembly order.")
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', check_company=True, required=True,
        default=lambda self: self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1),
        help="Plant (warehouse) where the disassembly takes place.")
    location_id = fields.Many2one(
        'stock.location', string='Source Location', check_company=True, required=True,
        domain="[('usage', '=', 'internal')]",
        compute='_compute_locations', store=True, readonly=False, precompute=True,
        help="Internal stock location from which the input lot is consumed.")
    dest_location_id = fields.Many2one(
        'stock.location', string='Destination Location', check_company=True, required=True,
        domain="[('usage', '=', 'internal')]",
        compute='_compute_locations', store=True, readonly=False, precompute=True,
        help="Internal stock location where output lots are stored.")

    product_id = fields.Many2one(
        'product.product', string='Input Product', required=True, check_company=True,
        domain="[('is_storable', '=', True)]",
        help="Source bulk/carcass/raw product to be disassembled into multiple outputs.")
    tracking = fields.Selection(related='product_id.tracking')
    lot_id = fields.Many2one(
        'stock.lot', string='Input Lot', check_company=True, copy=False,
        domain="[('product_id', '=', product_id)]",
        help="Source lot to consume. Blocked if expired, quarantined, rejected, or on hold.")
    uom_id = fields.Many2one(
        'uom.uom', string='Unit', required=True,
        compute='_compute_uom_id', store=True, readonly=False, precompute=True,
        help="Unit of measure for the input quantity and mass balance.")
    input_qty = fields.Float(
        string='Input Qty', digits='Product Unit', required=True, default=0.0,
        help="Total quantity of the input lot consumed in this disassembly.")

    date_disassembly = fields.Datetime(
        string='Disassembly Date', default=fields.Datetime.now, copy=False,
        help="Date and time of disassembly used to compute output lot expiration dates.")
    operator_id = fields.Many2one(
        'res.users', string='Operator', default=lambda self: self.env.user, copy=False,
        help="Operator responsible for this disassembly order.")

    line_ids = fields.One2many(
        'fp.disassembly.line', 'disassembly_id', string='Output Lines', copy=True,
        help="Weighed output cuts, grades, by-products, and waste produced from the input lot.")
    move_ids = fields.One2many('stock.move', 'fp_disassembly_id', string='Stock Moves', readonly=True, copy=False)
    move_count = fields.Integer(compute='_compute_move_count')

    # Mass balance summary
    total_output_qty = fields.Float(
        string='Main Output', digits='Product Unit', compute='_compute_mass_balance', store=True,
        help="Total net weight of main output lines converted to the input unit.")
    total_byproduct_qty = fields.Float(
        string='By-Products', digits='Product Unit', compute='_compute_mass_balance', store=True,
        help="Total net weight of by-product lines converted to the input unit.")
    total_waste_qty = fields.Float(
        string='Waste', digits='Product Unit', compute='_compute_mass_balance', store=True,
        help="Total net weight of waste lines converted to the input unit.")
    loss_qty = fields.Float(
        string='Process Loss', digits='Product Unit', default=0.0, copy=False,
        help="Unrecovered process loss such as moisture evaporation or trim loss.")
    gap_qty = fields.Float(
        string='Unexplained Gap', digits='Product Unit', compute='_compute_mass_balance', store=True,
        help="Input Qty minus (Main Output + By-Products + Waste + Process Loss).")
    gap_pct = fields.Float(
        string='Gap (%)', digits=(16, 2), compute='_compute_mass_balance', store=True,
        help="Absolute unexplained gap as a percentage of Input Qty.")
    limit_pct = fields.Float(
        string='Gap Limit (%)', digits=(16, 2),
        default=lambda self: max(0.0, float(self.env['ir.config_parameter'].sudo().get_param('fp_production.mass_balance_limit_pct', 2.0) or 2.0)),
        help="Maximum allowed mass balance gap percentage before flagging.")
    mb_state = fields.Selection(
        MB_STATES, string='Mass Balance', compute='_compute_mass_balance', store=True, tracking=True,
        help="Mass balance status: Within Limit, Gap Over Limit, or Justified.")
    mb_reason = fields.Text(
        string='Gap Justification', copy=False,
        help="Manager justification when the mass balance gap exceeds the allowed limit.")
    mb_justified_by_id = fields.Many2one(
        'res.users', string='Justified By', readonly=True, copy=False,
        help="Production or Food Processing Manager who acknowledged the gap.")
    note = fields.Text(help="Optional remarks for this disassembly order.")

    @api.depends('plant_id')
    def _compute_locations(self):
        for rec in self:
            if rec.plant_id:
                rec.location_id = rec.plant_id.lot_stock_id
                rec.dest_location_id = rec.plant_id.lot_stock_id

    @api.depends('product_id')
    def _compute_uom_id(self):
        for rec in self:
            if rec.product_id and not rec.uom_id:
                rec.uom_id = rec.product_id.uom_id

    @api.depends('move_ids')
    def _compute_move_count(self):
        for rec in self:
            rec.move_count = len(rec.move_ids)

    def _to_input_uom(self, qty, from_uom):
        self.ensure_one()
        if not qty or not from_uom or not self.uom_id:
            return 0.0
        if from_uom == self.uom_id:
            return qty
        try:
            return from_uom._compute_quantity(qty, self.uom_id, round=False)
        except UserError:
            return 0.0

    @api.depends(
        'state', 'input_qty', 'uom_id', 'loss_qty', 'limit_pct', 'mb_justified_by_id',
        'line_ids.output_type', 'line_ids.net_weight', 'line_ids.uom_id',
    )
    def _compute_mass_balance(self):
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        for rec in self:
            main_qty = sum(rec._to_input_uom(l.net_weight, l.uom_id)
                           for l in rec.line_ids.filtered(lambda l: l.output_type == 'main'))
            byp_qty = sum(rec._to_input_uom(l.net_weight, l.uom_id)
                          for l in rec.line_ids.filtered(lambda l: l.output_type == 'byproduct'))
            waste_qty = sum(rec._to_input_uom(l.net_weight, l.uom_id)
                            for l in rec.line_ids.filtered(lambda l: l.output_type == 'waste'))
            loss_qty = rec.loss_qty or 0.0
            gap_qty = (rec.input_qty or 0.0) - (main_qty + byp_qty + waste_qty + loss_qty)
            gap_pct = (abs(gap_qty) / rec.input_qty * 100.0) if rec.input_qty > 0 else 0.0

            rec.total_output_qty = main_qty
            rec.total_byproduct_qty = byp_qty
            rec.total_waste_qty = waste_qty
            rec.gap_qty = gap_qty
            rec.gap_pct = gap_pct

            if rec.state != 'done' or float_compare(rec.input_qty, 0.0, precision_digits=digits) <= 0:
                rec.mb_state = 'pending'
            elif rec.mb_justified_by_id:
                rec.mb_state = 'justified'
            elif gap_pct > (rec.limit_pct or 0.0):
                rec.mb_state = 'flagged'
            else:
                rec.mb_state = 'balanced'

    @api.constrains('input_qty', 'loss_qty', 'limit_pct')
    def _check_positive(self):
        for rec in self:
            if rec.input_qty < 0 or rec.loss_qty < 0 or rec.limit_pct < 0:
                raise ValidationError(self.env._("Input quantity, loss, and limit cannot be negative."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.disassembly') or 'New'
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get('fp_disassembly_internal'):
            allowed_done = {'mb_reason', 'mb_justified_by_id', 'note'}
            if (set(vals) - allowed_done) and self.filtered(lambda r: r.state in ('done', 'cancel')):
                raise UserError(self.env._("A completed or cancelled disassembly order cannot be modified."))
        return super().write(vals)

    def _validate_input(self):
        self.ensure_one()
        if self.input_qty <= 0:
            raise UserError(self.env._("Input quantity must be greater than zero."))
        if self.product_id.tracking == 'lot' and not self.lot_id:
            raise UserError(self.env._("Select an input lot for %s.", self.product_id.display_name))
        if self.lot_id:
            reason = self.env['fp.weigh.line']._fp_lot_block_reason(self.lot_id, self.product_id)
            if reason:
                raise UserError(reason)

    def action_start(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(self.env._("Only a draft disassembly order can be started."))
            rec._validate_input()
            rec.with_context(fp_disassembly_internal=True).write({'state': 'in_progress'})
        return True

    def _create_done_move(self, product, qty, uom, src_loc, dest_loc, lot):
        self.ensure_one()
        move = self.env['stock.move'].sudo().create({
            'product_id': product.id,
            'product_uom_qty': qty,
            'product_uom': uom.id,
            'location_id': src_loc.id,
            'location_dest_id': dest_loc.id,
            'origin': self.name,
            'company_id': self.company_id.id,
            'fp_disassembly_id': self.id,
        })
        move._action_confirm()
        if move.move_line_ids:
            move.move_line_ids[:1].write({'lot_id': lot.id if lot else False, 'quantity': qty, 'picked': True})
        else:
            self.env['stock.move.line'].sudo().create({
                'move_id': move.id,
                'product_id': product.id,
                'product_uom_id': uom.id,
                'location_id': src_loc.id,
                'location_dest_id': dest_loc.id,
                'lot_id': lot.id if lot else False,
                'quantity': qty,
                'picked': True,
            })
        move.picked = True
        move._action_done()
        return move

    def _assign_output_lot_and_expiry(self, line, idx, dis_dt):
        self.ensure_one()
        Lot = self.env['stock.lot'].sudo()
        tmpl = line.product_id.product_tmpl_id
        lot = line.lot_id
        if line.product_id.tracking == 'lot' and not lot:
            base = self.lot_id.name if self.lot_id else self.name
            lot_name = (line.lot_name or '').strip()
            if not lot_name:
                n = idx
                while True:
                    candidate = f"{base}-{n:02d}"
                    exists = Lot.search_count([
                        ('name', '=', candidate),
                        ('product_id', '=', line.product_id.id),
                        ('company_id', 'in', (self.company_id.id, False)),
                    ])
                    if not exists:
                        lot_name = candidate
                        break
                    n += 1
            lot = Lot.create({
                'name': lot_name,
                'product_id': line.product_id.id,
                'company_id': self.company_id.id,
            })
            line.with_context(fp_disassembly_internal=True).write({'lot_id': lot.id})

        if lot and tmpl.use_expiration_date:
            shelf_days = tmpl.expiration_time or 0
            target_exp = (dis_dt + timedelta(days=shelf_days)) if shelf_days > 0 else False
            cap_exp = self.lot_id.expiration_date if self.lot_id else False
            if target_exp and cap_exp:
                final_exp = min(target_exp, cap_exp)
            else:
                final_exp = target_exp or cap_exp
            if final_exp:
                vals = {'expiration_date': final_exp}
                if tmpl.use_time:
                    vals['use_date'] = final_exp - timedelta(days=tmpl.use_time)
                if tmpl.removal_time:
                    vals['removal_date'] = final_exp - timedelta(days=tmpl.removal_time)
                if tmpl.alert_time:
                    vals['alert_date'] = final_exp - timedelta(days=tmpl.alert_time)
                lot.write(vals)
        return lot

    def action_done(self):
        for rec in self:
            if rec.state not in ('draft', 'in_progress'):
                raise UserError(self.env._("Only draft or in-progress disassembly orders can be completed."))
            rec._validate_input()
            active_lines = rec.line_ids.filtered(lambda l: l.net_weight > 0)
            if not active_lines:
                raise UserError(self.env._("Add at least one weighed output line before completing."))
            prod_loc = rec.product_id.property_stock_production
            if not prod_loc:
                raise UserError(self.env._("No production stock location configured for %s.", rec.product_id.display_name))

            dis_dt = rec.date_disassembly or fields.Datetime.now()
            rec._create_done_move(rec.product_id, rec.input_qty, rec.uom_id, rec.location_id, prod_loc, rec.lot_id)

            for idx, line in enumerate(active_lines.filtered(lambda l: l.output_type != 'waste'), 1):
                out_lot = rec._assign_output_lot_and_expiry(line, idx, dis_dt)
                out_prod_loc = line.product_id.property_stock_production or prod_loc
                move = rec._create_done_move(
                    line.product_id, line.net_weight, line.uom_id, out_prod_loc, rec.dest_location_id, out_lot)
                line.with_context(fp_disassembly_internal=True).write({'move_id': move.id})

            rec.with_context(fp_disassembly_internal=True).write({
                'state': 'done',
                'date_disassembly': dis_dt,
            })
            if rec.mb_state == 'flagged':
                note = self.env._(
                    "Mass balance gap over limit on disassembly %(name)s: Input %(inp).2f vs Accounted "
                    "(Output %(out).2f + By-Products %(byp).2f + Waste %(wst).2f + Loss %(loss).2f); "
                    "Gap = %(gap).2f (%(pct).2f%% > %(lim).2f%% limit).",
                    name=rec.name, inp=rec.input_qty, out=rec.total_output_qty,
                    byp=rec.total_byproduct_qty, wst=rec.total_waste_qty, loss=rec.loss_qty,
                    gap=rec.gap_qty, pct=rec.gap_pct, lim=rec.limit_pct,
                )
                rec.sudo().message_post(body=note)
                self.env['fp.alert'].notify('mass_balance_gap', rec, plant=rec.plant_id or None, body=note)
        return True

    def action_justify_gap(self):
        if not (self.env.su or any(self.env.user.has_group(g) for g in APPROVER_GROUPS)):
            raise UserError(self.env._("Only a Production Manager or Food Processing Manager can justify a gap."))
        for rec in self:
            if rec.mb_state != 'flagged':
                raise UserError(self.env._("Only a flagged mass balance gap can be justified."))
            reason = (rec.mb_reason or '').strip()
            if not reason:
                raise UserError(self.env._("Enter a Gap Justification reason before acknowledging."))
            rec.with_context(fp_disassembly_internal=True).write({'mb_justified_by_id': self.env.user.id})
            self.env['fp.override'].log(
                'mass_balance', rec,
                [self.env._("Disassembly mass balance gap %.2f%% (limit %.2f%%)", rec.gap_pct, rec.limit_pct)],
                reason,
            )
            rec.sudo().message_post(body=self.env._(
                "Mass balance gap justified by %(user)s. Reason: %(reason)s",
                user=self.env.user.name, reason=reason))
        return True

    def action_cancel(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(self.env._("A completed disassembly order cannot be cancelled."))
            rec.with_context(fp_disassembly_internal=True).write({'state': 'cancel'})
        return True

    def action_view_moves(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('stock.stock_move_action')
        action.update({'domain': [('fp_disassembly_id', '=', self.id)], 'context': {'create': False}})
        return action


class FpDisassemblyLine(models.Model):
    _name = 'fp.disassembly.line'
    _description = 'Disassembly Weighed Output Line'
    _order = 'disassembly_id, sequence, id'
    _check_company_auto = True

    disassembly_id = fields.Many2one(
        'fp.disassembly', required=True, ondelete='cascade', index=True,
        help="Parent disassembly order.")
    sequence = fields.Integer(default=10, help="Display sequence.")
    company_id = fields.Many2one(related='disassembly_id.company_id', store=True)
    product_id = fields.Many2one(
        'product.product', string='Output Product', required=True, check_company=True,
        domain="[('is_storable', '=', True)]",
        help="Cut, grade, by-product, or waste product produced from the input lot.")
    tracking = fields.Selection(related='product_id.tracking')
    uom_id = fields.Many2one(
        'uom.uom', string='Unit', required=True,
        compute='_compute_uom_id', store=True, readonly=False, precompute=True,
        help="Unit of measure for this output line.")
    output_type = fields.Selection(
        [('main', 'Main Output'), ('byproduct', 'By-Product'), ('waste', 'Waste')],
        default='main', required=True,
        help="Classification for stock output and mass balance.")
    lot_name = fields.Char(
        string='New Lot Name', copy=False,
        help="Optional lot number to create on completion. Leave blank to auto-generate from the input lot.")
    lot_id = fields.Many2one(
        'stock.lot', string='Output Lot', check_company=True, copy=False,
        domain="[('product_id', '=', product_id)]",
        help="Output lot produced (auto-created on completion if blank for lot-tracked products).")
    tare_weight = fields.Float(
        string='Tare Weight', digits='Product Unit', default=0.0,
        help="Weight of the empty container before adding the cut/output.")
    gross_weight = fields.Float(
        string='Gross Weight', digits='Product Unit', default=0.0,
        help="Total weight of container plus output. When > 0, Net Weight = Gross Weight - Tare Weight.")
    net_weight = fields.Float(
        string='Net Weight', digits='Product Unit',
        compute='_compute_net_weight', store=True, readonly=False, precompute=True,
        help="Actual net weight of this output (Gross - Tare, or entered directly).")
    move_id = fields.Many2one('stock.move', string='Stock Move', readonly=True, copy=False, ondelete='set null')
    note = fields.Char(help="Optional remarks for this output line.")

    @api.depends('product_id')
    def _compute_uom_id(self):
        for line in self:
            if line.product_id and not line.uom_id:
                line.uom_id = line.product_id.uom_id

    @api.depends('gross_weight', 'tare_weight')
    def _compute_net_weight(self):
        for line in self:
            if line.gross_weight > 0:
                line.net_weight = line.gross_weight - line.tare_weight

    @api.constrains('tare_weight', 'gross_weight', 'net_weight')
    def _check_weights(self):
        for line in self:
            if line.tare_weight < 0 or line.gross_weight < 0:
                raise ValidationError(self.env._("Weights cannot be negative."))
            if line.gross_weight > 0 and line.gross_weight <= line.tare_weight:
                raise ValidationError(self.env._("Gross weight must be greater than tare weight."))
            if line.net_weight < 0:
                raise ValidationError(self.env._("Weights cannot be negative."))
