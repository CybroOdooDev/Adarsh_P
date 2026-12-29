# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

PACKING_STATES = [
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


class StockLot(models.Model):
    _inherit = 'stock.lot'

    fp_bulk_lot_id = fields.Many2one(
        'stock.lot', string='Source Bulk Lot', ondelete='set null', index='btree_not_null', copy=False,
        help="Bulk batch lot from which this packed lot was packaged.")
    fp_packed_lot_ids = fields.One2many(
        'stock.lot', 'fp_bulk_lot_id', string='Packed Lots',
        help="Finished packed lots produced from this bulk lot.")
    fp_packed_lot_count = fields.Integer(
        compute='_compute_fp_packed_lot_count',
        help="Number of finished packed lots produced from this bulk lot.")

    @api.depends('fp_packed_lot_ids')
    def _compute_fp_packed_lot_count(self):
        for lot in self:
            lot.fp_packed_lot_count = len(lot.fp_packed_lot_ids)

    def action_fp_view_packed_lots(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('stock.action_production_lot_form')
        action.update({'domain': [('fp_bulk_lot_id', '=', self.id)], 'context': {'create': False}})
        return action


class StockMove(models.Model):
    _inherit = 'stock.move'

    fp_packing_id = fields.Many2one(
        'fp.packing.order', string='Packing Order', ondelete='set null', index='btree_not_null', copy=False,
        help="Packing order that generated this stock move.")


class FpPackingOrder(models.Model):
    """Packing order: consumes a released bulk lot + packaging materials and produces a packed lot
    linked to the bulk lot (with capped expiry and optional Odoo stock.package)."""

    _name = 'fp.packing.order'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Packing Order'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_state_field = 'state'
    _fp_audit_fields = (
        'bulk_product_id', 'bulk_lot_id', 'bulk_qty',
        'packed_product_id', 'packed_lot_id', 'packed_qty', 'waste_qty', 'loss_qty', 'mb_reason',
    )

    name = fields.Char(
        copy=False, readonly=True, default='New',
        help="Unique reference number of this packing order.")
    state = fields.Selection(
        PACKING_STATES, default='draft', required=True, readonly=True, copy=False, tracking=True, index=True,
        help="Workflow state of the packing order.")
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True,
        help="Company owning this packing order.")
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', check_company=True, required=True,
        default=lambda self: self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1),
        help="Plant (warehouse) where packing takes place.")
    location_id = fields.Many2one(
        'stock.location', string='Source Location', check_company=True, required=True,
        domain="[('usage', '=', 'internal')]",
        compute='_compute_locations', store=True, readonly=False, precompute=True,
        help="Internal stock location from which bulk and packaging materials are consumed.")
    dest_location_id = fields.Many2one(
        'stock.location', string='Destination Location', check_company=True, required=True,
        domain="[('usage', '=', 'internal')]",
        compute='_compute_locations', store=True, readonly=False, precompute=True,
        help="Internal stock location where the packed lot is stored.")
    date_packing = fields.Datetime(
        string='Packing Date', default=fields.Datetime.now, copy=False,
        help="Date and time of packing used for packed lot expiration calculation.")
    operator_id = fields.Many2one(
        'res.users', string='Operator', default=lambda self: self.env.user, copy=False,
        help="Operator responsible for this packing order.")

    # Bulk input
    bulk_product_id = fields.Many2one(
        'product.product', string='Bulk Product', required=True, check_company=True,
        domain="[('is_storable', '=', True)]",
        help="Bulk product to be packed into finished retail or case units.")
    bulk_tracking = fields.Selection(
        related='bulk_product_id.tracking',
        help="Lot or serial number tracking method configured on the bulk product.")
    bulk_lot_id = fields.Many2one(
        'stock.lot', string='Bulk Lot', check_company=True, copy=False,
        domain="[('product_id', '=', bulk_product_id)]",
        help="Source bulk lot. Refused if expired, quarantined, rejected, or on hold.")
    bulk_uom_id = fields.Many2one(
        'uom.uom', string='Bulk Unit', required=True,
        compute='_compute_bulk_uom_id', store=True, readonly=False, precompute=True,
        help="Unit of measure of the bulk product.")
    bulk_qty = fields.Float(
        string='Bulk Qty', digits='Product Unit', required=True, default=0.0,
        help="Quantity of the bulk lot consumed by this packing order.")

    # Packaging materials
    packaging_line_ids = fields.One2many(
        'fp.packing.packaging.line', 'packing_id', string='Packaging Materials', copy=True,
        help="Packaging materials (pouches, jars, cartons, labels) consumed by this packing order.")

    # Packed output
    packed_product_id = fields.Many2one(
        'product.product', string='Packed Product', required=True, check_company=True,
        domain="[('is_storable', '=', True)]",
        help="Finished packed product produced from the bulk lot.")
    packed_tracking = fields.Selection(
        related='packed_product_id.tracking',
        help="Lot or serial number tracking method configured on the packed product.")
    packed_uom_id = fields.Many2one(
        'uom.uom', string='Packed Unit', required=True,
        compute='_compute_packed_uom_id', store=True, readonly=False, precompute=True,
        help="Unit of measure of the packed product (supports Odoo packaging UoMs).")
    packed_qty = fields.Float(
        string='Packed Qty', digits='Product Unit', required=True,
        compute='_compute_packed_qty', store=True, readonly=False, precompute=True,
        help="Quantity of packed product produced. Automatically calculated from Bulk Qty and product weight/unit, and editable for actual output.")
    packed_lot_name = fields.Char(
        string='New Packed Lot Name', copy=False,
        help="Optional lot number for the packed lot. Leave blank to auto-generate from the bulk lot.")
    packed_lot_id = fields.Many2one(
        'stock.lot', string='Packed Lot', check_company=True, copy=False,
        domain="[('product_id', '=', packed_product_id)]",
        help="Finished packed lot produced and linked back to the source bulk lot.")

    # Odoo standard packaging (stock.package / stock.package.type)
    package_type_id = fields.Many2one(
        'stock.package.type', string='Package Type',
        help="Optional Odoo package type (e.g. Carton, Pallet). When set, an Odoo Package is assigned to the output.")
    package_id = fields.Many2one(
        'stock.package', string='Package', copy=False,
        help="Odoo stock package holding the packed output (auto-created on completion if Package Type is set).")

    # Mass balance
    packed_equiv_qty = fields.Float(
        string='Packed Weight (Bulk Unit)', digits='Product Unit', compute='_compute_mass_balance', store=True,
        help="Packed quantity converted into the bulk unit for mass balance reconciliation.")
    waste_qty = fields.Float(
        string='Packing Waste', digits='Product Unit', default=0.0, copy=False,
        help="Rejected/damaged bulk product lost during packing (in bulk unit).")
    loss_qty = fields.Float(
        string='Process Loss', digits='Product Unit', default=0.0, copy=False,
        help="Unrecovered packing loss such as hopper/pipe residue (in bulk unit).")
    gap_qty = fields.Float(
        string='Unexplained Gap', digits='Product Unit', compute='_compute_mass_balance', store=True,
        help="Bulk Qty minus (Packed Weight + Packing Waste + Process Loss).")
    gap_pct = fields.Float(
        string='Gap (%)', digits=(16, 2), compute='_compute_mass_balance', store=True,
        help="Absolute unexplained gap as a percentage of Bulk Qty.")
    limit_pct = fields.Float(
        string='Gap Limit (%)', digits=(16, 2),
        default=lambda self: max(0.0, float(self.env['ir.config_parameter'].sudo().get_param('fp_production.mass_balance_limit_pct', 2.0) or 2.0)),
        help="Maximum allowed packing mass balance gap percentage before flagging.")
    mb_state = fields.Selection(
        MB_STATES, string='Mass Balance', compute='_compute_mass_balance', store=True, tracking=True,
        help="Mass balance status: Within Limit, Gap Over Limit, or Justified.")
    mb_reason = fields.Text(
        string='Gap Justification', copy=False,
        help="Manager justification when the packing mass balance gap exceeds the limit.")
    mb_justified_by_id = fields.Many2one(
        'res.users', string='Justified By', readonly=True, copy=False,
        help="Food Processing Manager who acknowledged the packing mass balance gap.")

    move_ids = fields.One2many(
        'stock.move', 'fp_packing_id', string='Stock Moves', readonly=True, copy=False,
        help="Stock moves created for bulk consumption, packaging consumption, and packed output.")
    move_count = fields.Integer(
        compute='_compute_move_count',
        help="Total number of stock moves generated by this packing order.")
    note = fields.Text(help="Optional remarks for this packing order.")

    @api.depends('plant_id')
    def _compute_locations(self):
        for rec in self:
            if rec.plant_id:
                rec.location_id = rec.plant_id.lot_stock_id
                rec.dest_location_id = rec.plant_id.lot_stock_id

    @api.depends('bulk_product_id')
    def _compute_bulk_uom_id(self):
        for rec in self:
            if rec.bulk_product_id:
                rec.bulk_uom_id = rec.bulk_product_id.uom_id

    @api.depends('packed_product_id')
    def _compute_packed_uom_id(self):
        for rec in self:
            if rec.packed_product_id:
                rec.packed_uom_id = rec.packed_product_id.uom_id

    def _bulk_to_packed_uom(self):
        """Convert bulk_qty from bulk_uom_id into packed_uom_id using UoM conversion or product weight."""
        self.ensure_one()
        if not self.bulk_qty or not self.bulk_uom_id or not self.packed_uom_id or not self.packed_product_id:
            return 0.0
        unit_uom = self.env.ref('uom.product_uom_unit', raise_if_not_found=False)
        if (unit_uom and self.bulk_uom_id == unit_uom and self.packed_uom_id == unit_uom
                and self.bulk_product_id.weight > 0 and self.packed_product_id.weight > 0):
            return self.bulk_qty * self.bulk_product_id.weight / self.packed_product_id.weight
        if self.bulk_uom_id == self.packed_uom_id:
            return self.bulk_qty
        if self.bulk_uom_id._has_common_reference(self.packed_uom_id):
            return self.bulk_uom_id._compute_quantity(self.bulk_qty, self.packed_uom_id, round=False)
        if self.packed_product_id.weight > 0:
            kg_uom = self.env.ref('uom.product_uom_kgm', raise_if_not_found=False)
            if kg_uom and self.bulk_uom_id == kg_uom:
                total_kg = self.bulk_qty
            elif kg_uom and self.bulk_uom_id._has_common_reference(kg_uom):
                total_kg = self.bulk_uom_id._compute_quantity(self.bulk_qty, kg_uom, round=False)
            else:
                total_kg = self.bulk_qty
            qty_in_base_uom = total_kg / self.packed_product_id.weight
            if self.packed_uom_id == self.packed_product_id.uom_id:
                return qty_in_base_uom
            if self.packed_product_id.uom_id._has_common_reference(self.packed_uom_id):
                return self.packed_product_id.uom_id._compute_quantity(
                    qty_in_base_uom, self.packed_uom_id, round=False)
            return qty_in_base_uom
        return 0.0

    @api.depends('bulk_product_id', 'bulk_qty', 'bulk_uom_id', 'packed_product_id', 'packed_uom_id')
    def _compute_packed_qty(self):
        for rec in self:
            if rec.state in ('done', 'cancel'):
                continue
            calc = rec._bulk_to_packed_uom()
            if calc > 0 or not rec.packed_qty:
                rec.packed_qty = calc

    @api.depends('move_ids')
    def _compute_move_count(self):
        for rec in self:
            rec.move_count = len(rec.move_ids)

    def _packed_to_bulk_uom(self):
        self.ensure_one()
        if not self.packed_qty or not self.packed_uom_id or not self.bulk_uom_id:
            return 0.0
        unit_uom = self.env.ref('uom.product_uom_unit', raise_if_not_found=False)
        # If both products are counted in Units (e.g. 1 kg bulk blocks -> 0.5 kg pouches), reconcile by weight
        if (unit_uom and self.bulk_uom_id == unit_uom and self.packed_uom_id == unit_uom
                and self.bulk_product_id.weight > 0 and self.packed_product_id.weight > 0):
            return self.packed_qty * self.packed_product_id.weight / self.bulk_product_id.weight
        if self.packed_uom_id == self.bulk_uom_id:
            return self.packed_qty
        if self.packed_uom_id._has_common_reference(self.bulk_uom_id):
            return self.packed_uom_id._compute_quantity(self.packed_qty, self.bulk_uom_id, round=False)
        # Cross-category (e.g. Units -> kg): convert via packed_product_id.weight (in kg)
        if self.packed_product_id.weight > 0:
            qty_in_base_uom = self.packed_uom_id._compute_quantity(
                self.packed_qty, self.packed_product_id.uom_id, round=False)
            kg_uom = self.env.ref('uom.product_uom_kgm', raise_if_not_found=False)
            total_kg = qty_in_base_uom * self.packed_product_id.weight
            if kg_uom and self.bulk_uom_id == kg_uom:
                return total_kg
            if kg_uom and kg_uom._has_common_reference(self.bulk_uom_id):
                return kg_uom._compute_quantity(total_kg, self.bulk_uom_id, round=False)
            return total_kg
        return 0.0

    @api.depends(
        'state', 'bulk_qty', 'bulk_uom_id', 'packed_qty', 'packed_uom_id', 'packed_product_id.weight',
        'waste_qty', 'loss_qty', 'limit_pct', 'mb_justified_by_id',
    )
    def _compute_mass_balance(self):
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        for rec in self:
            equiv = rec._packed_to_bulk_uom()
            gap_qty = (rec.bulk_qty or 0.0) - (equiv + (rec.waste_qty or 0.0) + (rec.loss_qty or 0.0))
            gap_pct = (abs(gap_qty) / rec.bulk_qty * 100.0) if rec.bulk_qty > 0 else 0.0
            rec.packed_equiv_qty = equiv
            rec.gap_qty = gap_qty
            rec.gap_pct = gap_pct

            if rec.state != 'done' or float_compare(rec.bulk_qty, 0.0, precision_digits=digits) <= 0:
                rec.mb_state = 'pending'
            elif rec.mb_justified_by_id:
                rec.mb_state = 'justified'
            elif gap_pct > (rec.limit_pct or 0.0):
                rec.mb_state = 'flagged'
            else:
                rec.mb_state = 'balanced'

    @api.constrains('bulk_qty', 'packed_qty', 'waste_qty', 'loss_qty', 'limit_pct')
    def _check_positive(self):
        for rec in self:
            if rec.bulk_qty < 0 or rec.packed_qty < 0 or rec.waste_qty < 0 or rec.loss_qty < 0 or rec.limit_pct < 0:
                raise ValidationError(self.env._("Quantities, waste, loss, and limit cannot be negative."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.packing.order') or 'New'
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get('fp_packing_internal'):
            allowed_done = {'mb_reason', 'mb_justified_by_id', 'note'}
            if (set(vals) - allowed_done) and self.filtered(lambda r: r.state in ('done', 'cancel')):
                raise UserError(self.env._("A completed or cancelled packing order cannot be modified."))
        return super().write(vals)

    def unlink(self):
        if self.filtered(lambda r: r.state == 'done'):
            raise UserError(self.env._("A completed packing order cannot be deleted."))
        return super().unlink()

    def _validate_inputs(self):
        self.ensure_one()
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        Quant = self.env['stock.quant'].sudo()
        WeighLine = self.env['fp.weigh.line']

        if self.bulk_product_id == self.packed_product_id:
            raise UserError(self.env._("Bulk Product and Packed Product must be different products."))
        if self.bulk_qty <= 0:
            raise UserError(self.env._("Bulk quantity must be greater than zero."))
        if self.packed_qty <= 0:
            raise UserError(self.env._("Packed quantity must be greater than zero."))
        if not self.bulk_uom_id._has_common_reference(self.bulk_product_id.uom_id):
            raise UserError(self.env._(
                "Bulk Unit (%s) is not compatible with %s.",
                self.bulk_uom_id.name, self.bulk_product_id.display_name))
        if not self.packed_uom_id._has_common_reference(self.packed_product_id.uom_id):
            raise UserError(self.env._(
                "Packed Unit (%s) is not compatible with %s.",
                self.packed_uom_id.name, self.packed_product_id.display_name))
        if not self.packed_uom_id._has_common_reference(self.bulk_uom_id) and self.packed_product_id.weight <= 0:
            raise UserError(self.env._(
                "Set the Weight (kg) on %s so mass balance can convert %s to %s.",
                self.packed_product_id.display_name, self.packed_uom_id.name, self.bulk_uom_id.name))

        if self.bulk_product_id.tracking == 'lot' and not self.bulk_lot_id:
            raise UserError(self.env._("Select a Bulk Lot for %s.", self.bulk_product_id.display_name))
        if self.bulk_lot_id:
            reason = WeighLine._fp_lot_block_reason(self.bulk_lot_id, self.bulk_product_id)
            if reason:
                raise UserError(reason)

        req_bulk = self.bulk_uom_id._compute_quantity(self.bulk_qty, self.bulk_product_id.uom_id, round=False)
        avail_bulk = Quant._get_available_quantity(
            self.bulk_product_id, self.location_id, lot_id=self.bulk_lot_id or None)
        if float_compare(req_bulk, avail_bulk, precision_digits=digits) > 0:
            raise UserError(self.env._(
                "Insufficient stock for %s in %s: required %.2f %s, available %.2f %s.",
                self.bulk_lot_id.display_name if self.bulk_lot_id else self.bulk_product_id.display_name,
                self.location_id.display_name, req_bulk, self.bulk_product_id.uom_id.name,
                avail_bulk, self.bulk_product_id.uom_id.name))

        if self.packed_lot_id and self.bulk_lot_id and self.packed_lot_id == self.bulk_lot_id:
            raise UserError(self.env._("Packed Lot cannot be the same as Bulk Lot."))
        custom_lot_name = (self.packed_lot_name or '').strip()
        if not self.packed_lot_id and custom_lot_name and self.packed_product_id.tracking == 'lot':
            dup_lot = self.env['stock.lot'].sudo().search_count([
                ('name', '=', custom_lot_name),
                ('product_id', '=', self.packed_product_id.id),
                ('company_id', 'in', (self.company_id.id, False)),
            ])
            if dup_lot:
                raise UserError(self.env._(
                    "Packed Lot '%s' already exists for %s. Select it in Packed Lot or enter a different name.",
                    custom_lot_name, self.packed_product_id.display_name))

        for pline in self.packaging_line_ids:
            if pline.qty <= 0:
                raise UserError(self.env._("Packaging quantity for %s must be greater than zero.", pline.product_id.display_name))
            if not pline.uom_id._has_common_reference(pline.product_id.uom_id):
                raise UserError(self.env._(
                    "Unit (%s) is not compatible with packaging %s.",
                    pline.uom_id.name, pline.product_id.display_name))
            if pline.product_id.tracking == 'lot' and not pline.lot_id:
                raise UserError(self.env._("Select a lot for packaging %s.", pline.product_id.display_name))
            if pline.lot_id:
                reason = WeighLine._fp_lot_block_reason(pline.lot_id, pline.product_id)
                if reason:
                    raise UserError(reason)
            req_pkg = pline.uom_id._compute_quantity(pline.qty, pline.product_id.uom_id, round=False)
            avail_pkg = Quant._get_available_quantity(
                pline.product_id, self.location_id, lot_id=pline.lot_id or None)
            if float_compare(req_pkg, avail_pkg, precision_digits=digits) > 0:
                raise UserError(self.env._(
                    "Insufficient stock for packaging %s in %s: required %.2f %s, available %.2f %s.",
                    pline.product_id.display_name, self.location_id.display_name,
                    req_pkg, pline.product_id.uom_id.name, avail_pkg, pline.product_id.uom_id.name))

    def action_start(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(self.env._("Only a draft packing order can be started."))
            rec._validate_inputs()
            rec.with_context(fp_packing_internal=True).write({'state': 'in_progress'})
        return True

    def _create_done_move(self, product, qty, uom, src_loc, dest_loc, lot, result_package=False):
        self.ensure_one()
        move = self.env['stock.move'].sudo().create({
            'product_id': product.id,
            'product_uom_qty': qty,
            'product_uom': uom.id,
            'location_id': src_loc.id,
            'location_dest_id': dest_loc.id,
            'origin': self.name,
            'company_id': self.company_id.id,
            'fp_packing_id': self.id,
        })
        move._action_confirm()
        ml_vals = {
            'lot_id': lot.id if lot else False,
            'quantity': qty,
            'picked': True,
            'result_package_id': result_package.id if result_package else False,
        }
        if move.move_line_ids:
            move.move_line_ids[:1].write(ml_vals)
        else:
            ml_vals.update({
                'move_id': move.id,
                'product_id': product.id,
                'product_uom_id': uom.id,
                'location_id': src_loc.id,
                'location_dest_id': dest_loc.id,
            })
            self.env['stock.move.line'].sudo().create(ml_vals)
        move.picked = True
        move._action_done()
        return move

    def _prepare_packed_lot_and_package(self, pack_dt):
        self.ensure_one()
        Lot = self.env['stock.lot'].sudo()
        tmpl = self.packed_product_id.product_tmpl_id
        lot = self.packed_lot_id
        if self.packed_product_id.tracking == 'lot' and not lot:
            base = self.bulk_lot_id.name if self.bulk_lot_id else self.name
            lot_name = (self.packed_lot_name or '').strip()
            if not lot_name:
                n = 1
                while True:
                    candidate = f"{base}-P{n:02d}"
                    exists = Lot.search_count([
                        ('name', '=', candidate),
                        ('product_id', '=', self.packed_product_id.id),
                        ('company_id', 'in', (self.company_id.id, False)),
                    ])
                    if not exists:
                        lot_name = candidate
                        break
                    n += 1
            lot = Lot.create({
                'name': lot_name,
                'product_id': self.packed_product_id.id,
                'company_id': self.company_id.id,
                'fp_bulk_lot_id': self.bulk_lot_id.id if self.bulk_lot_id else False,
            })
            self.with_context(fp_packing_internal=True).write({'packed_lot_id': lot.id})
        elif lot and self.bulk_lot_id and not lot.fp_bulk_lot_id:
            lot.write({'fp_bulk_lot_id': self.bulk_lot_id.id})

        if lot and tmpl.use_expiration_date:
            shelf_days = tmpl.expiration_time or 0
            target_exp = (pack_dt + timedelta(days=shelf_days)) if shelf_days > 0 else False
            cap_exp = self.bulk_lot_id.expiration_date if self.bulk_lot_id else False
            final_exp = min(target_exp, cap_exp) if (target_exp and cap_exp) else (target_exp or cap_exp)
            if final_exp:
                vals = {'expiration_date': final_exp}
                if tmpl.use_time:
                    vals['use_date'] = final_exp - timedelta(days=tmpl.use_time)
                if tmpl.removal_time:
                    vals['removal_date'] = final_exp - timedelta(days=tmpl.removal_time)
                if tmpl.alert_time:
                    vals['alert_date'] = final_exp - timedelta(days=tmpl.alert_time)
                lot.write(vals)

        pkg = self.package_id
        if self.package_type_id and not pkg:
            pkg = self.env['stock.package'].sudo().create({
                'package_type_id': self.package_type_id.id,
            })
            self.with_context(fp_packing_internal=True).write({'package_id': pkg.id})
        return lot, pkg

    def action_done(self):
        for rec in self:
            if rec.state not in ('draft', 'in_progress'):
                raise UserError(self.env._("Only draft or in-progress packing orders can be completed."))
            rec._validate_inputs()
            prod_loc = rec.bulk_product_id.property_stock_production
            if not prod_loc:
                raise UserError(self.env._("No production stock location configured for %s.", rec.bulk_product_id.display_name))

            pack_dt = rec.date_packing or fields.Datetime.now()
            rec._create_done_move(rec.bulk_product_id, rec.bulk_qty, rec.bulk_uom_id, rec.location_id, prod_loc, rec.bulk_lot_id)

            for pline in rec.packaging_line_ids:
                p_prod_loc = pline.product_id.property_stock_production or prod_loc
                pmove = rec._create_done_move(pline.product_id, pline.qty, pline.uom_id, rec.location_id, p_prod_loc, pline.lot_id)
                pline.with_context(fp_packing_internal=True).write({'move_id': pmove.id})

            packed_lot, pkg = rec._prepare_packed_lot_and_package(pack_dt)
            out_prod_loc = rec.packed_product_id.property_stock_production or prod_loc
            rec._create_done_move(
                rec.packed_product_id, rec.packed_qty, rec.packed_uom_id,
                out_prod_loc, rec.dest_location_id, packed_lot, result_package=pkg)

            rec.with_context(fp_packing_internal=True).write({'state': 'done', 'date_packing': pack_dt})
            if rec.mb_state == 'flagged':
                note = self.env._(
                    "Mass balance gap over limit on packing order %(name)s: Bulk %(bulk).2f vs Accounted "
                    "(Packed %(packed).2f + Waste %(wst).2f + Loss %(loss).2f); "
                    "Gap = %(gap).2f (%(pct).2f%% > %(lim).2f%% limit).",
                    name=rec.name, bulk=rec.bulk_qty, packed=rec.packed_equiv_qty,
                    wst=rec.waste_qty, loss=rec.loss_qty,
                    gap=rec.gap_qty, pct=rec.gap_pct, lim=rec.limit_pct,
                )
                rec.sudo().message_post(body=note)
                self.env['fp.alert'].notify('mass_balance_gap', rec, plant=rec.plant_id or None, body=note)
        return True

    def action_justify_gap(self):
        if not (self.env.su or any(self.env.user.has_group(g) for g in APPROVER_GROUPS)):
            raise UserError(self.env._("Only a Food Processing Manager can justify a gap."))
        for rec in self:
            if rec.mb_state != 'flagged':
                raise UserError(self.env._("Only a flagged mass balance gap can be justified."))
            reason = (rec.mb_reason or '').strip()
            if not reason:
                raise UserError(self.env._("Enter a Gap Justification reason before acknowledging."))
            rec.with_context(fp_packing_internal=True).write({'mb_justified_by_id': self.env.user.id})
            self.env['fp.override'].log(
                'mass_balance', rec,
                [self.env._("Packing mass balance gap %.2f%% (limit %.2f%%)", rec.gap_pct, rec.limit_pct)],
                reason,
            )
            rec.sudo().message_post(body=self.env._(
                "Mass balance gap justified by %(user)s. Reason: %(reason)s",
                user=self.env.user.name, reason=reason))
        return True

    def action_cancel(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(self.env._("A completed packing order cannot be cancelled."))
            rec.with_context(fp_packing_internal=True).write({'state': 'cancel'})
        return True

    def action_view_moves(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('stock.stock_move_action')
        action.update({'domain': [('fp_packing_id', '=', self.id)], 'context': {'create': False}})
        return action


class FpPackingPackagingLine(models.Model):
    _name = 'fp.packing.packaging.line'
    _description = 'Packing Order Packaging Material Line'
    _order = 'packing_id, sequence, id'
    _check_company_auto = True

    packing_id = fields.Many2one(
        'fp.packing.order', required=True, ondelete='cascade', index=True,
        help="Parent packing order.")
    sequence = fields.Integer(default=10, help="Display sequence.")
    company_id = fields.Many2one(
        related='packing_id.company_id', store=True,
        help="Company owning the parent packing order.")
    product_id = fields.Many2one(
        'product.product', string='Packaging Material', required=True, check_company=True,
        domain="[('is_storable', '=', True)]",
        help="Packaging material consumed (e.g. pouch, jar, carton, label).")
    tracking = fields.Selection(
        related='product_id.tracking',
        help="Lot or serial number tracking method configured on the packaging material.")
    lot_id = fields.Many2one(
        'stock.lot', string='Lot', check_company=True, copy=False,
        domain="[('product_id', '=', product_id)]",
        help="Lot of the packaging material if lot-tracked.")
    qty = fields.Float(
        string='Quantity', digits='Product Unit', required=True, default=1.0,
        help="Quantity of packaging material consumed.")
    uom_id = fields.Many2one(
        'uom.uom', string='Unit', required=True,
        compute='_compute_uom_id', store=True, readonly=False, precompute=True,
        help="Unit of measure for this packaging material.")
    move_id = fields.Many2one(
        'stock.move', string='Stock Move', readonly=True, copy=False, ondelete='set null',
        help="Stock move created when this packaging material is consumed on completion.")
    note = fields.Char(help="Optional remarks for this packaging material.")

    @api.depends('product_id')
    def _compute_uom_id(self):
        for line in self:
            if line.product_id:
                line.uom_id = line.product_id.uom_id
