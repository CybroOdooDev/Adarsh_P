# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

REWORK_STATES = [
    ('draft', 'Draft'),
    ('in_progress', 'In Progress'),
    ('done', 'Done'),
    ('cancel', 'Cancelled'),
]
REWORK_TYPES = [
    ('reprocess', 'Reprocess / Re-cook'),
    ('reblend', 'Re-blend into Batch'),
    ('repack', 'Re-pack / Re-label'),
    ('sort', 'Sort / Re-grade'),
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

    fp_rework_source_lot_id = fields.Many2one(
        'stock.lot', string='Rework Source Lot', ondelete='set null', index='btree_not_null', copy=False,
        help="Rejected source lot from which this reworked lot was produced.")
    fp_rework_child_lot_ids = fields.One2many(
        'stock.lot', 'fp_rework_source_lot_id', string='Reworked Lots',
        help="New lots produced by reworking this lot.")
    fp_rework_child_count = fields.Integer(
        compute='_compute_fp_rework_child_count',
        help="Number of reworked lots produced from this lot.")
    fp_allergen_ids = fields.Many2many(
        'fp.allergen', 'stock_lot_fp_allergen_rel', 'lot_id', 'allergen_id',
        string='Lot Allergens', compute='_compute_fp_lot_allergens', store=True, readonly=False, precompute=True,
        help="Allergens present in this lot, including allergens carried over from rework or bulk source lots.")
    fp_may_contain_allergen_ids = fields.Many2many(
        'fp.allergen', 'stock_lot_fp_may_contain_allergen_rel', 'lot_id', 'allergen_id',
        string='Lot May-Contain Allergens', compute='_compute_fp_lot_allergens', store=True, readonly=False, precompute=True,
        help="May-contain allergens for this lot, including any carried over from rework or bulk source lots.")

    @api.depends('fp_rework_child_lot_ids')
    def _compute_fp_rework_child_count(self):
        for lot in self:
            lot.fp_rework_child_count = len(lot.fp_rework_child_lot_ids)

    @api.depends(
        'product_id', 'product_id.product_tmpl_id.fp_allergen_ids',
        'product_id.product_tmpl_id.fp_may_contain_allergen_ids',
        'fp_rework_source_lot_id', 'fp_rework_source_lot_id.fp_allergen_ids',
        'fp_rework_source_lot_id.fp_may_contain_allergen_ids',
        'fp_bulk_lot_id', 'fp_bulk_lot_id.fp_allergen_ids',
        'fp_bulk_lot_id.fp_may_contain_allergen_ids',
    )
    def _compute_fp_lot_allergens(self):
        for lot in self:
            tmpl = lot.product_id.product_tmpl_id
            contains = tmpl.fp_allergen_ids
            may_contain = tmpl.fp_may_contain_allergen_ids
            if lot.fp_rework_source_lot_id:
                contains |= lot.fp_rework_source_lot_id.fp_allergen_ids
                may_contain |= lot.fp_rework_source_lot_id.fp_may_contain_allergen_ids
            if lot.fp_bulk_lot_id:
                contains |= lot.fp_bulk_lot_id.fp_allergen_ids
                may_contain |= lot.fp_bulk_lot_id.fp_may_contain_allergen_ids
            lot.fp_allergen_ids = [(6, 0, contains.ids)]
            lot.fp_may_contain_allergen_ids = [(6, 0, may_contain.ids)]

    def action_fp_view_reworked_lots(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('stock.action_production_lot_form')
        action.update({'domain': [('fp_rework_source_lot_id', '=', self.id)], 'context': {'create': False}})
        return action


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    fp_rework_prohibited = fields.Boolean(
        string='Prohibit Rework', default=False,
        help="When enabled, no rework material can be blended into this product (0% rework limit).")
    fp_max_rework_pct = fields.Float(
        string='Max Rework Limit (%)', digits=(16, 2), default=0.0,
        help="Maximum rework percentage allowed when blending rework into this product. "
             "Leave at 0 to use the company default from Settings.")


class StockMove(models.Model):
    _inherit = 'stock.move'

    fp_rework_id = fields.Many2one(
        'fp.rework.order', string='Rework Order', ondelete='set null', index='btree_not_null', copy=False,
        help="Rework order that generated this stock move.")


class FpReworkOrder(models.Model):
    """Rework order: consumes a rejected lot (plus optional fresh ingredients) and produces
    a new quarantined lot that keeps source lot lineage and inherited allergens."""

    _name = 'fp.rework.order'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Rework Order'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_state_field = 'state'
    _fp_audit_fields = (
        'source_product_id', 'source_lot_id', 'source_qty',
        'output_product_id', 'output_lot_id', 'output_qty',
        'waste_qty', 'loss_qty', 'allergen_override_reason', 'mb_reason',
    )

    name = fields.Char(
        copy=False, readonly=True, default='New',
        help="Unique reference number of this rework order.")
    state = fields.Selection(
        REWORK_STATES, default='draft', required=True, readonly=True, copy=False, tracking=True, index=True,
        help="Workflow state of the rework order.")
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True,
        help="Company owning this rework order.")
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', check_company=True, required=True,
        default=lambda self: self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1),
        help="Plant (warehouse) where rework takes place.")
    location_id = fields.Many2one(
        'stock.location', string='Source Location', check_company=True, required=True,
        domain="[('usage', '=', 'internal')]",
        compute='_compute_locations', store=True, readonly=False, precompute=True,
        help="Internal stock location from which the rejected lot and added ingredients are consumed.")
    dest_location_id = fields.Many2one(
        'stock.location', string='Destination Location', check_company=True, required=True,
        domain="[('usage', '=', 'internal')]",
        compute='_compute_locations', store=True, readonly=False, precompute=True,
        help="Internal stock location where the new reworked lot is placed in quarantine.")
    date_rework = fields.Datetime(
        string='Rework Date', default=fields.Datetime.now, copy=False,
        help="Date and time of rework used for output lot expiration calculation.")
    operator_id = fields.Many2one(
        'res.users', string='Operator', default=lambda self: self.env.user, copy=False,
        help="Operator responsible for executing this rework order.")
    rework_type = fields.Selection(
        REWORK_TYPES, string='Rework Method', default='reprocess', required=True,
        help="Method used to recover the rejected batch (e.g. reprocess, re-blend, re-pack, or sort).")
    rework_reason = fields.Text(
        string='Rework Reason',
        help="Reason the source lot was rejected and justification for reworking it.")

    # Source rejected lot
    source_product_id = fields.Many2one(
        'product.product', string='Source Product', required=True, check_company=True,
        domain="[('is_storable', '=', True)]",
        help="Product of the rejected lot being reworked.")
    source_tracking = fields.Selection(
        related='source_product_id.tracking',
        help="Lot or serial number tracking method of the source product.")
    source_lot_id = fields.Many2one(
        'stock.lot', string='Rejected Source Lot', check_company=True, copy=False,
        domain="[('product_id', '=', source_product_id), ('fp_status', '=', 'rejected')]",
        help="Rejected lot to rework. Its lineage and allergens are carried over to the new lot.")
    source_uom_id = fields.Many2one(
        'uom.uom', string='Source Unit', required=True,
        compute='_compute_source_uom_id', store=True, readonly=False, precompute=True,
        help="Unit of measure of the source lot quantity.")
    source_qty = fields.Float(
        string='Source Qty', digits='Product Unit', required=True, default=0.0,
        help="Quantity of the rejected source lot consumed by this rework order.")
    source_allergen_ids = fields.Many2many(
        'fp.allergen', related='source_lot_id.fp_allergen_ids', string='Source Lot Allergens',
        help="Allergens present on the rejected source lot.")
    source_may_contain_ids = fields.Many2many(
        'fp.allergen', related='source_lot_id.fp_may_contain_allergen_ids', string='Source Lot May Contain',
        help="May-contain allergens present on the rejected source lot.")

    # Optional added fresh ingredients
    added_line_ids = fields.One2many(
        'fp.rework.added.line', 'rework_id', string='Added Ingredients', copy=True,
        help="Optional fresh released ingredients blended into the rework batch.")

    # Output reworked lot
    output_product_id = fields.Many2one(
        'product.product', string='Output Product', required=True, check_company=True,
        domain="[('is_storable', '=', True)]",
        help="Finished or intermediate product produced by this rework order (typically the same product).")
    output_tracking = fields.Selection(
        related='output_product_id.tracking',
        help="Lot or serial number tracking method of the output product.")
    output_uom_id = fields.Many2one(
        'uom.uom', string='Output Unit', required=True,
        compute='_compute_output_uom_id', store=True, readonly=False, precompute=True,
        help="Unit of measure of the reworked output product.")
    output_qty = fields.Float(
        string='Output Qty', digits='Product Unit', required=True,
        compute='_compute_output_qty', store=True, readonly=False, precompute=True,
        help="Quantity of reworked product produced. Automatically calculated from Source Qty + Added Ingredients, and editable for actual output.")
    output_lot_name = fields.Char(
        string='New Rework Lot Name', copy=False,
        help="Optional lot number for the new reworked lot. Leave blank to auto-generate from the source lot.")
    output_lot_id = fields.Many2one(
        'stock.lot', string='Output Rework Lot', check_company=True, readonly=True, copy=False,
        help="New quarantined lot created on completion, linked to the source lot and carrying its allergens.")

    # Allergen carry-over & compatibility
    effective_allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_rework_effective_allergen_rel', 'rework_id', 'allergen_id',
        string='Carried-Over Allergens', compute='_compute_effective_allergens', store=True,
        help="Combined allergens from the rejected source lot, added ingredients, and output product.")
    effective_may_contain_ids = fields.Many2many(
        'fp.allergen', 'fp_rework_effective_may_contain_rel', 'rework_id', 'allergen_id',
        string='Carried-Over May Contain', compute='_compute_effective_allergens', store=True,
        help="Combined may-contain allergens from the rejected source lot, added ingredients, and output product.")
    undeclared_allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_rework_undeclared_allergen_rel', 'rework_id', 'allergen_id',
        string='Undeclared Allergens', compute='_compute_effective_allergens', store=True,
        help="Allergens carried over from source/added ingredients that are not declared on the output product.")
    allergen_mismatch = fields.Boolean(
        compute='_compute_effective_allergens', store=True,
        help="True when source or added ingredients introduce allergens not declared on the output product.")
    allergen_override_reason = fields.Text(
        string='Allergen Override Reason', copy=False,
        help="Manager justification when reworking into a product with undeclared allergens.")
    allergen_approved_by_id = fields.Many2one(
        'res.users', string='Allergen Approved By', readonly=True, copy=False,
        help="Food Processing Manager who approved an allergen mismatch override.")

    # Rework limit (%)
    rework_pct = fields.Float(
        string='Rework (%)', digits=(16, 2), compute='_compute_rework_limit', store=True,
        help="Percentage of rejected rework material in the blended batch: Source / (Source + Added) x 100.")
    max_rework_pct = fields.Float(
        string='Max Rework Limit (%)', digits=(16, 2),
        compute='_compute_max_rework_pct', store=True, readonly=False, precompute=True,
        help="Maximum allowed rework percentage for this batch. Rework orders exceeding this limit are blocked.")
    rework_limit_exceeded = fields.Boolean(
        compute='_compute_rework_limit', store=True,
        help="True when the blended rework percentage exceeds the maximum rework limit.")

    # Mass balance
    added_equiv_qty = fields.Float(
        string='Added Qty (Source Unit)', digits='Product Unit', compute='_compute_mass_balance', store=True,
        help="Total added fresh ingredients converted into the source unit.")
    output_equiv_qty = fields.Float(
        string='Output Qty (Source Unit)', digits='Product Unit', compute='_compute_mass_balance', store=True,
        help="Reworked output quantity converted into the source unit for mass balance reconciliation.")
    waste_qty = fields.Float(
        string='Rework Waste', digits='Product Unit', default=0.0, copy=False,
        help="Rejected/trimmed material discarded during rework (in source unit).")
    loss_qty = fields.Float(
        string='Process Loss', digits='Product Unit', default=0.0, copy=False,
        help="Unrecovered rework loss such as moisture or line residue (in source unit).")
    gap_qty = fields.Float(
        string='Unexplained Gap', digits='Product Unit', compute='_compute_mass_balance', store=True,
        help="Total Input (Source + Added) minus (Output + Waste + Loss).")
    gap_pct = fields.Float(
        string='Gap (%)', digits=(16, 2), compute='_compute_mass_balance', store=True,
        help="Absolute unexplained gap as a percentage of total input.")
    limit_pct = fields.Float(
        string='Gap Limit (%)', digits=(16, 2),
        default=lambda self: max(0.0, float(self.env['ir.config_parameter'].sudo().get_param('fp_production.mass_balance_limit_pct', 2.0) or 2.0)),
        help="Maximum allowed rework mass balance gap percentage before flagging.")
    mb_state = fields.Selection(
        MB_STATES, string='Mass Balance', compute='_compute_mass_balance', store=True, tracking=True,
        help="Mass balance status: Pending, Within Limit, Gap Over Limit, or Justified.")
    mb_reason = fields.Text(
        string='Gap Justification', copy=False,
        help="Manager justification when the rework mass balance gap exceeds the limit.")
    mb_justified_by_id = fields.Many2one(
        'res.users', string='Justified By', readonly=True, copy=False,
        help="Food Processing Manager who acknowledged the rework mass balance gap.")

    move_ids = fields.One2many(
        'stock.move', 'fp_rework_id', string='Stock Moves', readonly=True, copy=False,
        help="Stock moves created for source consumption, added ingredients, and reworked output.")
    move_count = fields.Integer(
        compute='_compute_move_count',
        help="Total number of stock moves generated by this rework order.")
    note = fields.Text(help="Optional remarks for this rework order.")

    @api.onchange('source_product_id')
    def _onchange_source_product_id(self):
        if self.source_product_id and not self.output_product_id:
            self.output_product_id = self.source_product_id

    @api.depends('plant_id')
    def _compute_locations(self):
        for rec in self:
            if rec.plant_id:
                rec.location_id = rec.plant_id.lot_stock_id
                rec.dest_location_id = rec.plant_id.lot_stock_id

    @api.depends('source_product_id')
    def _compute_source_uom_id(self):
        for rec in self:
            if rec.source_product_id:
                rec.source_uom_id = rec.source_product_id.uom_id

    @api.depends('output_product_id')
    def _compute_output_uom_id(self):
        for rec in self:
            if rec.output_product_id:
                rec.output_uom_id = rec.output_product_id.uom_id

    def _source_to_output_uom(self, qty_in_source):
        """Convert total input quantity from source_uom_id into output_uom_id."""
        self.ensure_one()
        if not qty_in_source or not self.source_uom_id or not self.output_uom_id or not self.output_product_id:
            return 0.0
        unit_uom = self.env.ref('uom.product_uom_unit', raise_if_not_found=False)
        if (unit_uom and self.source_uom_id == unit_uom and self.output_uom_id == unit_uom
                and self.source_product_id.weight > 0 and self.output_product_id.weight > 0):
            return qty_in_source * self.source_product_id.weight / self.output_product_id.weight
        if self.source_uom_id == self.output_uom_id:
            return qty_in_source
        if self.source_uom_id._has_common_reference(self.output_uom_id):
            return self.source_uom_id._compute_quantity(qty_in_source, self.output_uom_id, round=False)
        if self.output_product_id.weight > 0:
            kg_uom = self.env.ref('uom.product_uom_kgm', raise_if_not_found=False)
            if kg_uom and self.source_uom_id == kg_uom:
                total_kg = qty_in_source
            elif kg_uom and self.source_uom_id._has_common_reference(kg_uom):
                total_kg = self.source_uom_id._compute_quantity(qty_in_source, kg_uom, round=False)
            else:
                total_kg = qty_in_source
            qty_in_base_uom = total_kg / self.output_product_id.weight
            if self.output_uom_id == self.output_product_id.uom_id:
                return qty_in_base_uom
            if self.output_product_id.uom_id._has_common_reference(self.output_uom_id):
                return self.output_product_id.uom_id._compute_quantity(
                    qty_in_base_uom, self.output_uom_id, round=False)
            return qty_in_base_uom
        return 0.0

    @api.depends(
        'source_product_id', 'source_qty', 'source_uom_id',
        'output_product_id', 'output_uom_id',
        'added_line_ids.qty', 'added_line_ids.uom_id', 'added_line_ids.product_id',
    )
    def _compute_output_qty(self):
        for rec in self:
            if rec.state in ('done', 'cancel'):
                continue
            added_equiv = sum(
                rec._to_source_uom(line.qty, line.uom_id, line.product_id)
                for line in rec.added_line_ids
            )
            total_in = (rec.source_qty or 0.0) + added_equiv
            calc = rec._source_to_output_uom(total_in)
            if calc > 0 or not rec.output_qty:
                rec.output_qty = calc

    @api.depends('move_ids')
    def _compute_move_count(self):
        for rec in self:
            rec.move_count = len(rec.move_ids)

    @api.depends(
        'source_lot_id', 'source_lot_id.fp_allergen_ids', 'source_lot_id.fp_may_contain_allergen_ids',
        'source_product_id', 'source_product_id.product_tmpl_id.fp_allergen_ids',
        'source_product_id.product_tmpl_id.fp_may_contain_allergen_ids',
        'added_line_ids.product_id', 'added_line_ids.lot_id',
        'added_line_ids.lot_id.fp_allergen_ids', 'added_line_ids.lot_id.fp_may_contain_allergen_ids',
        'output_product_id', 'output_product_id.product_tmpl_id.fp_allergen_ids',
        'output_product_id.product_tmpl_id.fp_may_contain_allergen_ids',
    )
    def _compute_effective_allergens(self):
        for rec in self:
            contains = rec.output_product_id.product_tmpl_id.fp_allergen_ids
            may_contain = rec.output_product_id.product_tmpl_id.fp_may_contain_allergen_ids
            if rec.source_lot_id:
                contains |= rec.source_lot_id.fp_allergen_ids
                may_contain |= rec.source_lot_id.fp_may_contain_allergen_ids
            elif rec.source_product_id:
                contains |= rec.source_product_id.product_tmpl_id.fp_allergen_ids
                may_contain |= rec.source_product_id.product_tmpl_id.fp_may_contain_allergen_ids
            for line in rec.added_line_ids:
                if line.lot_id:
                    contains |= line.lot_id.fp_allergen_ids
                    may_contain |= line.lot_id.fp_may_contain_allergen_ids
                elif line.product_id:
                    contains |= line.product_id.product_tmpl_id.fp_allergen_ids
                    may_contain |= line.product_id.product_tmpl_id.fp_may_contain_allergen_ids
            rec.effective_allergen_ids = [(6, 0, contains.ids)]
            rec.effective_may_contain_ids = [(6, 0, may_contain.ids)]
            declared = rec.output_product_id.product_tmpl_id.fp_allergen_ids
            undeclared = contains - declared
            rec.undeclared_allergen_ids = [(6, 0, undeclared.ids)]
            rec.allergen_mismatch = bool(undeclared)

    def _to_source_uom(self, qty, uom, product):
        self.ensure_one()
        if not qty or not uom or not self.source_uom_id:
            return 0.0
        if uom == self.source_uom_id:
            return qty
        if uom._has_common_reference(self.source_uom_id):
            return uom._compute_quantity(qty, self.source_uom_id, round=False)
        unit_uom = self.env.ref('uom.product_uom_unit', raise_if_not_found=False)
        if (unit_uom and self.source_uom_id == unit_uom and uom == unit_uom
                and self.source_product_id.weight > 0 and product.weight > 0):
            return qty * product.weight / self.source_product_id.weight
        if product.weight > 0:
            qty_in_base = uom._compute_quantity(qty, product.uom_id, round=False)
            kg_uom = self.env.ref('uom.product_uom_kgm', raise_if_not_found=False)
            total_kg = qty_in_base * product.weight
            if kg_uom and self.source_uom_id == kg_uom:
                return total_kg
            if kg_uom and kg_uom._has_common_reference(self.source_uom_id):
                return kg_uom._compute_quantity(total_kg, self.source_uom_id, round=False)
            return total_kg
        return 0.0

    @api.depends(
        'state', 'source_qty', 'source_uom_id', 'output_qty', 'output_uom_id', 'output_product_id.weight',
        'added_line_ids.qty', 'added_line_ids.uom_id', 'added_line_ids.product_id.weight',
        'waste_qty', 'loss_qty', 'limit_pct', 'mb_justified_by_id',
    )
    def _compute_mass_balance(self):
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        for rec in self:
            added_equiv = sum(
                rec._to_source_uom(line.qty, line.uom_id, line.product_id)
                for line in rec.added_line_ids
            )
            output_equiv = rec._to_source_uom(rec.output_qty, rec.output_uom_id, rec.output_product_id)
            total_in = (rec.source_qty or 0.0) + added_equiv
            gap_qty = total_in - (output_equiv + (rec.waste_qty or 0.0) + (rec.loss_qty or 0.0))
            gap_pct = (abs(gap_qty) / total_in * 100.0) if total_in > 0 else 0.0
            rec.added_equiv_qty = added_equiv
            rec.output_equiv_qty = output_equiv
            rec.gap_qty = gap_qty
            rec.gap_pct = gap_pct

            if rec.state != 'done' or float_compare(total_in, 0.0, precision_digits=digits) <= 0:
                rec.mb_state = 'pending'
            elif rec.mb_justified_by_id:
                rec.mb_state = 'justified'
            elif gap_pct > (rec.limit_pct or 0.0):
                rec.mb_state = 'flagged'
            else:
                rec.mb_state = 'balanced'

    @api.depends('output_product_id', 'output_product_id.product_tmpl_id.fp_max_rework_pct',
                 'output_product_id.product_tmpl_id.fp_rework_prohibited')
    def _compute_max_rework_pct(self):
        default_limit = max(0.0, float(self.env['ir.config_parameter'].sudo().get_param('fp_production.rework_max_pct', 10.0) or 10.0))
        for rec in self:
            tmpl = rec.output_product_id.product_tmpl_id
            if tmpl.fp_rework_prohibited:
                rec.max_rework_pct = 0.0
            elif tmpl.fp_max_rework_pct > 0:
                rec.max_rework_pct = tmpl.fp_max_rework_pct
            else:
                rec.max_rework_pct = default_limit

    @api.depends('rework_type', 'source_qty', 'added_equiv_qty', 'max_rework_pct',
                 'output_product_id.product_tmpl_id.fp_rework_prohibited', 'added_line_ids')
    def _compute_rework_limit(self):
        for rec in self:
            tmpl = rec.output_product_id.product_tmpl_id
            total_in = (rec.source_qty or 0.0) + (rec.added_equiv_qty or 0.0)
            is_blend = rec.rework_type == 'reblend' or bool(rec.added_line_ids)
            if tmpl.fp_rework_prohibited and (rec.source_qty or 0.0) > 0:
                rec.rework_pct = (rec.source_qty / total_in * 100.0) if total_in > 0 else 100.0
                rec.rework_limit_exceeded = True
            elif is_blend and total_in > 0:
                pct = rec.source_qty / total_in * 100.0
                rec.rework_pct = pct
                rec.rework_limit_exceeded = pct > (rec.max_rework_pct or 0.0)
            else:
                rec.rework_pct = 0.0
                rec.rework_limit_exceeded = False

    @api.constrains('source_qty', 'output_qty', 'waste_qty', 'loss_qty', 'limit_pct', 'max_rework_pct')
    def _check_positive(self):
        for rec in self:
            if (rec.source_qty < 0 or rec.output_qty < 0 or rec.waste_qty < 0
                    or rec.loss_qty < 0 or rec.limit_pct < 0 or rec.max_rework_pct < 0):
                raise ValidationError(self.env._("Quantities, waste, loss, and limits cannot be negative."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.rework.order') or 'New'
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get('fp_rework_internal'):
            allowed_done = {'mb_reason', 'mb_justified_by_id', 'note'}
            if (set(vals) - allowed_done) and self.filtered(lambda r: r.state in ('done', 'cancel')):
                raise UserError(self.env._("A completed or cancelled rework order cannot be modified."))
        return super().write(vals)

    def unlink(self):
        if self.filtered(lambda r: r.state == 'done'):
            raise UserError(self.env._("A completed rework order cannot be deleted."))
        return super().unlink()

    def _validate_inputs(self, check_allergen_override=False):
        self.ensure_one()
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        Quant = self.env['stock.quant'].sudo()
        WeighLine = self.env['fp.weigh.line']

        if self.source_qty <= 0:
            raise UserError(self.env._("Source quantity must be greater than zero."))
        if self.output_qty <= 0:
            raise UserError(self.env._("Output quantity must be greater than zero."))
        if not (self.rework_reason or '').strip():
            raise UserError(self.env._("Enter a Rework Reason before starting or completing."))
        if self.source_product_id.tracking == 'lot' and self.output_product_id.tracking != 'lot':
            raise UserError(self.env._(
                "Output Product (%s) must be tracked by Lots to keep source lineage and allergens.",
                self.output_product_id.display_name))
        if not self.source_uom_id._has_common_reference(self.source_product_id.uom_id):
            raise UserError(self.env._(
                "Source Unit (%s) is not compatible with %s.",
                self.source_uom_id.name, self.source_product_id.display_name))
        if not self.output_uom_id._has_common_reference(self.output_product_id.uom_id):
            raise UserError(self.env._(
                "Output Unit (%s) is not compatible with %s.",
                self.output_uom_id.name, self.output_product_id.display_name))
        if not self.output_uom_id._has_common_reference(self.source_uom_id) and self.output_product_id.weight <= 0:
            raise UserError(self.env._(
                "Set the Weight (kg) on %s so mass balance can convert %s to %s.",
                self.output_product_id.display_name, self.output_uom_id.name, self.source_uom_id.name))

        if self.source_product_id.tracking == 'lot' and not self.source_lot_id:
            raise UserError(self.env._("Select a Rejected Source Lot for %s.", self.source_product_id.display_name))
        if self.source_lot_id:
            if self.source_lot_id.fp_status != 'rejected':
                raise UserError(self.env._(
                    "Lot %s has status '%s'. Only rejected lots can be reworked.",
                    self.source_lot_id.name, self.source_lot_id.fp_status))
            if self.source_lot_id.expiration_date and self.source_lot_id.expiration_date < fields.Datetime.now():
                raise UserError(self.env._(
                    "Lot %s is expired and cannot be reworked.", self.source_lot_id.name))

        req_src = self.source_uom_id._compute_quantity(self.source_qty, self.source_product_id.uom_id, round=False)
        avail_src = Quant._get_available_quantity(
            self.source_product_id, self.location_id, lot_id=self.source_lot_id or None)
        if float_compare(req_src, avail_src, precision_digits=digits) > 0:
            raise UserError(self.env._(
                "Insufficient stock for %s in %s: required %.2f %s, available %.2f %s.",
                self.source_lot_id.display_name if self.source_lot_id else self.source_product_id.display_name,
                self.location_id.display_name, req_src, self.source_product_id.uom_id.name,
                avail_src, self.source_product_id.uom_id.name))

        custom_lot_name = (self.output_lot_name or '').strip()
        if custom_lot_name and self.output_product_id.tracking == 'lot':
            dup = self.env['stock.lot'].sudo().search_count([
                ('name', '=', custom_lot_name),
                ('product_id', '=', self.output_product_id.id),
                ('company_id', 'in', (self.company_id.id, False)),
            ])
            if dup:
                raise UserError(self.env._(
                    "Output lot '%s' already exists for %s. Enter a different New Rework Lot Name.",
                    custom_lot_name, self.output_product_id.display_name))

        for line in self.added_line_ids:
            if line.qty <= 0:
                raise UserError(self.env._("Quantity for added ingredient %s must be greater than zero.", line.product_id.display_name))
            if not line.uom_id._has_common_reference(line.product_id.uom_id):
                raise UserError(self.env._(
                    "Unit (%s) is not compatible with %s.", line.uom_id.name, line.product_id.display_name))
            if line.product_id.tracking == 'lot' and not line.lot_id:
                raise UserError(self.env._("Select a lot for added ingredient %s.", line.product_id.display_name))
            if line.lot_id:
                reason = WeighLine._fp_lot_block_reason(line.lot_id, line.product_id)
                if reason:
                    raise UserError(reason)
            req_add = line.uom_id._compute_quantity(line.qty, line.product_id.uom_id, round=False)
            avail_add = Quant._get_available_quantity(
                line.product_id, self.location_id, lot_id=line.lot_id or None)
            if float_compare(req_add, avail_add, precision_digits=digits) > 0:
                raise UserError(self.env._(
                    "Insufficient stock for %s in %s: required %.2f %s, available %.2f %s.",
                    line.product_id.display_name, self.location_id.display_name,
                    req_add, line.product_id.uom_id.name, avail_add, line.product_id.uom_id.name))

        if check_allergen_override and self.allergen_mismatch and not self.allergen_approved_by_id:
            names = ', '.join(self.undeclared_allergen_ids.mapped('name'))
            raise UserError(self.env._(
                "Allergen mismatch: source/added ingredients contain allergens (%s) not declared on %s. "
                "A Food Processing Manager must approve the Allergen Override first.",
                names, self.output_product_id.display_name))

        if self.rework_limit_exceeded:
            if self.output_product_id.product_tmpl_id.fp_rework_prohibited:
                raise UserError(self.env._(
                    "Rework is prohibited for %s (0%% rework limit).",
                    self.output_product_id.display_name))
            raise UserError(self.env._(
                "Rework limit exceeded for %(product)s: %(pct).2f%% rework exceeds the %(lim).2f%% maximum allowed.",
                product=self.output_product_id.display_name, pct=self.rework_pct, lim=self.max_rework_pct))

    def action_start(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(self.env._("Only a draft rework order can be started."))
            rec._validate_inputs(check_allergen_override=False)
            rec.with_context(fp_rework_internal=True).write({'state': 'in_progress'})
        return True

    def action_approve_allergen_override(self):
        if not (self.env.su or any(self.env.user.has_group(g) for g in APPROVER_GROUPS)):
            raise UserError(self.env._("Only a Food Processing Manager can approve an allergen override."))
        for rec in self:
            if not rec.allergen_mismatch:
                raise UserError(self.env._("There is no allergen mismatch to approve."))
            reason = (rec.allergen_override_reason or '').strip()
            if not reason:
                raise UserError(self.env._("Enter an Allergen Override Reason before approving."))
            rec.with_context(fp_rework_internal=True).write({'allergen_approved_by_id': self.env.user.id})
            names = ', '.join(rec.undeclared_allergen_ids.mapped('name'))
            self.env['fp.override'].log(
                'allergen_rework', rec,
                [self.env._("Undeclared rework allergens: %s", names)],
                reason,
            )
            rec.sudo().message_post(body=self.env._(
                "Allergen override approved by %(user)s for undeclared allergens (%(allergens)s). Reason: %(reason)s",
                user=self.env.user.name, allergens=names, reason=reason))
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
            'fp_rework_id': self.id,
        })
        move._action_confirm()
        ml_vals = {
            'lot_id': lot.id if lot else False,
            'quantity': qty,
            'picked': True,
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

    def _create_output_lot(self, rework_dt):
        self.ensure_one()
        if self.output_product_id.tracking != 'lot':
            return False
        Lot = self.env['stock.lot'].sudo()
        tmpl = self.output_product_id.product_tmpl_id
        lot_name = (self.output_lot_name or '').strip()
        if not lot_name:
            base = self.source_lot_id.name if self.source_lot_id else self.name
            n = 1
            while True:
                candidate = f"{base}-RWK{n:02d}"
                exists = Lot.search_count([
                    ('name', '=', candidate),
                    ('product_id', '=', self.output_product_id.id),
                    ('company_id', 'in', (self.company_id.id, False)),
                ])
                if not exists:
                    lot_name = candidate
                    break
                n += 1

        lot_vals = {
            'name': lot_name,
            'product_id': self.output_product_id.id,
            'company_id': self.company_id.id,
            'fp_rework_source_lot_id': self.source_lot_id.id if self.source_lot_id else False,
            'fp_allergen_ids': [(6, 0, self.effective_allergen_ids.ids)],
            'fp_may_contain_allergen_ids': [(6, 0, self.effective_may_contain_ids.ids)],
        }
        if tmpl.fp_is_food:
            lot_vals['fp_qa_state'] = 'quarantine'

        if tmpl.use_expiration_date:
            shelf_days = tmpl.expiration_time or 0
            target_exp = (rework_dt + timedelta(days=shelf_days)) if shelf_days > 0 else False
            cap_exp = self.source_lot_id.expiration_date if self.source_lot_id else False
            final_exp = min(target_exp, cap_exp) if (target_exp and cap_exp) else (target_exp or cap_exp)
            if final_exp:
                lot_vals['expiration_date'] = final_exp
                if tmpl.use_time:
                    lot_vals['use_date'] = final_exp - timedelta(days=tmpl.use_time)
                if tmpl.removal_time:
                    lot_vals['removal_date'] = final_exp - timedelta(days=tmpl.removal_time)
                if tmpl.alert_time:
                    lot_vals['alert_date'] = final_exp - timedelta(days=tmpl.alert_time)

        lot = Lot.with_context(fp_reason='Created from rework order').create(lot_vals)
        self.with_context(fp_rework_internal=True).write({'output_lot_id': lot.id})
        return lot

    def action_done(self):
        for rec in self:
            if rec.state not in ('draft', 'in_progress'):
                raise UserError(self.env._("Only draft or in-progress rework orders can be completed."))
            rec._validate_inputs(check_allergen_override=True)
            prod_loc = rec.source_product_id.property_stock_production
            if not prod_loc:
                raise UserError(self.env._("No production stock location configured for %s.", rec.source_product_id.display_name))

            rework_dt = rec.date_rework or fields.Datetime.now()
            rec.with_context(fp_rework_consume=True)._create_done_move(
                rec.source_product_id, rec.source_qty, rec.source_uom_id,
                rec.location_id, prod_loc, rec.source_lot_id)

            for line in rec.added_line_ids:
                a_prod_loc = line.product_id.property_stock_production or prod_loc
                amove = rec._create_done_move(
                    line.product_id, line.qty, line.uom_id,
                    rec.location_id, a_prod_loc, line.lot_id)
                line.with_context(fp_rework_internal=True).write({'move_id': amove.id})

            out_lot = rec._create_output_lot(rework_dt)
            out_prod_loc = rec.output_product_id.property_stock_production or prod_loc
            rec._create_done_move(
                rec.output_product_id, rec.output_qty, rec.output_uom_id,
                out_prod_loc, rec.dest_location_id, out_lot)

            rec.with_context(fp_rework_internal=True).write({'state': 'done', 'date_rework': rework_dt})
            if rec.mb_state == 'flagged':
                note = self.env._(
                    "Mass balance gap over limit on rework order %(name)s: Input %(inp).2f vs Accounted "
                    "(Output %(out).2f + Waste %(wst).2f + Loss %(loss).2f); "
                    "Gap = %(gap).2f (%(pct).2f%% > %(lim).2f%% limit).",
                    name=rec.name, inp=rec.source_qty + rec.added_equiv_qty, out=rec.output_equiv_qty,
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
            rec.with_context(fp_rework_internal=True).write({'mb_justified_by_id': self.env.user.id})
            self.env['fp.override'].log(
                'mass_balance', rec,
                [self.env._("Rework mass balance gap %.2f%% (limit %.2f%%)", rec.gap_pct, rec.limit_pct)],
                reason,
            )
            rec.sudo().message_post(body=self.env._(
                "Mass balance gap justified by %(user)s. Reason: %(reason)s",
                user=self.env.user.name, reason=reason))
        return True

    def action_cancel(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(self.env._("A completed rework order cannot be cancelled."))
            rec.with_context(fp_rework_internal=True).write({'state': 'cancel'})
        return True

    def action_view_moves(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('stock.stock_move_action')
        action.update({'domain': [('fp_rework_id', '=', self.id)], 'context': {'create': False}})
        return action


class FpReworkAddedLine(models.Model):
    _name = 'fp.rework.added.line'
    _description = 'Rework Order Added Ingredient Line'
    _order = 'rework_id, sequence, id'
    _check_company_auto = True

    rework_id = fields.Many2one(
        'fp.rework.order', required=True, ondelete='cascade', index=True,
        help="Parent rework order.")
    sequence = fields.Integer(default=10, help="Display sequence.")
    company_id = fields.Many2one(
        related='rework_id.company_id', store=True,
        help="Company owning the parent rework order.")
    product_id = fields.Many2one(
        'product.product', string='Ingredient', required=True, check_company=True,
        domain="[('is_storable', '=', True)]",
        help="Fresh ingredient added during rework.")
    tracking = fields.Selection(
        related='product_id.tracking',
        help="Lot or serial number tracking method of the added ingredient.")
    lot_id = fields.Many2one(
        'stock.lot', string='Lot', check_company=True, copy=False,
        domain="[('product_id', '=', product_id), ('fp_status', '=', 'released')]",
        help="Released lot of the added ingredient. Held, quarantined, rejected, or expired lots are refused.")
    qty = fields.Float(
        string='Quantity', digits='Product Unit', required=True, default=1.0,
        help="Quantity of added ingredient consumed.")
    uom_id = fields.Many2one(
        'uom.uom', string='Unit', required=True,
        compute='_compute_uom_id', store=True, readonly=False, precompute=True,
        help="Unit of measure for this added ingredient.")
    move_id = fields.Many2one(
        'stock.move', string='Stock Move', readonly=True, copy=False, ondelete='set null',
        help="Stock move created when this added ingredient is consumed on completion.")
    note = fields.Char(help="Optional remarks for this added ingredient.")

    @api.depends('product_id')
    def _compute_uom_id(self):
        for line in self:
            if line.product_id:
                line.uom_id = line.product_id.uom_id
