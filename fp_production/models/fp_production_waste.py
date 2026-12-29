# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpWasteCategory(models.Model):
    """What the waste is: trimmings, spillage, rejects, spoiled product, by-product..."""

    _name = 'fp.waste.category'
    _description = 'Production Waste Category'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    quality_loss = fields.Boolean(
        string='Counts as rejects',
        help="Waste of this category is product made wrong (rejects, spoiled, contaminated). It lowers the "
             "Quality factor of OEE. Normal process waste such as peel or trimmings does not.")
    default_disposal_id = fields.Many2one('fp.waste.disposal', string='Usual disposal')
    note = fields.Text()

    _code_uniq = models.Constraint('unique(code)', "The waste category code must be unique.")


class FpWasteDisposal(models.Model):
    """Where the waste goes, and what that costs per unit (negative when it is sold, e.g. as animal feed)."""

    _name = 'fp.waste.disposal'
    _description = 'Waste Disposal Method'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    currency_id = fields.Many2one('res.currency', compute='_compute_currency_id')
    cost_per_unit = fields.Monetary(
        string='Disposal cost per unit', currency_field='currency_id',
        help="Cost of disposing of one unit (e.g. one kg) of waste this way. Use a negative cost when the waste "
             "is sold (animal feed, by-product).")
    note = fields.Text()

    _code_uniq = models.Constraint('unique(code)', "The disposal method code must be unique.")

    @api.depends('company_id')
    def _compute_currency_id(self):
        for disposal in self:
            disposal.currency_id = (disposal.company_id or self.env.company).currency_id


class FpProductionWaste(models.Model):
    """Waste recorded during production: quantity, category and disposal, with its cost (the ingredients lost
    plus the disposal). It does not move stock: process waste is part of the yield loss of the order."""

    _name = 'fp.production.waste'
    _inherit = ['mail.thread']
    _description = 'Production Waste'
    _order = 'date desc, id desc'

    name = fields.Char(string='Reference', default='/', readonly=True, copy=False)
    order_id = fields.Many2one('mrp.production', string='Manufacturing order', required=True, index=True,
                               ondelete='cascade', domain="[('fp_stage_ids', '!=', False), ('state', 'in', ('confirmed', 'progress', 'to_close'))]")
    stage_id = fields.Many2one('fp.process.stage', string='Stage', index=True, ondelete='set null',
                               domain="[('order_id', '=', order_id)]")
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    category_id = fields.Many2one('fp.waste.category', string='Category', required=True)
    quality_loss = fields.Boolean(related='category_id.quality_loss', store=True, string='Reject')
    disposal_id = fields.Many2one('fp.waste.disposal', string='Disposal', required=True,
                                  compute='_compute_disposal_id', store=True, readonly=False, precompute=True)
    qty = fields.Float(string='Quantity', required=True, digits='Product Unit')
    uom_id = fields.Many2one(related='order_id.product_uom_id', string='Unit')
    shift = fields.Selection(related='order_id.fp_shift', store=True, string='Shift')
    loss_reason_id = fields.Many2one(related='stage_id.loss_reason_id', store=True, string='Stage loss reason')
    note = fields.Text()
    user_id = fields.Many2one('res.users', string='Recorded by', default=lambda self: self.env.user, readonly=True)
    product_id = fields.Many2one(related='order_id.product_id', store=True, string='Product')
    lot_id = fields.Many2one(related='order_id.fp_lot_id', string='Batch')
    workcenter_id = fields.Many2one(related='stage_id.workcenter_id', store=True, string='Production line')
    plant_id = fields.Many2one(related='order_id.fp_plant_id', store=True, string='Plant')
    company_id = fields.Many2one(related='order_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    material_unit_cost = fields.Monetary(
        string='Ingredient cost per unit', currency_field='currency_id', compute='_compute_material_unit_cost',
        store=True, precompute=True,
        help="Cost of the ingredients of the order per unit of its input, frozen when the waste is recorded.")
    material_cost = fields.Monetary(string='Ingredients lost', compute='_compute_cost', store=True)
    disposal_cost = fields.Monetary(string='Disposal cost', compute='_compute_cost', store=True)
    total_cost = fields.Monetary(string='Waste cost', compute='_compute_cost', store=True)

    @api.depends('category_id')
    def _compute_disposal_id(self):
        for waste in self:
            if waste.category_id.default_disposal_id and not waste.disposal_id:
                waste.disposal_id = waste.category_id.default_disposal_id

    @api.depends('order_id', 'stage_id')
    def _compute_material_unit_cost(self):
        for waste in self:
            order = waste.order_id or waste.stage_id.order_id
            if not waste.material_unit_cost and order:
                waste.material_unit_cost = order._fp_ingredient_unit_cost()
            else:
                waste.material_unit_cost = waste.material_unit_cost

    @api.depends('qty', 'material_unit_cost', 'disposal_id.cost_per_unit')
    def _compute_cost(self):
        for waste in self:
            waste.material_cost = waste.qty * waste.material_unit_cost
            waste.disposal_cost = waste.qty * waste.disposal_id.cost_per_unit
            waste.total_cost = waste.material_cost + waste.disposal_cost

    @api.constrains('qty')
    def _check_qty(self):
        for waste in self:
            if waste.qty <= 0:
                raise UserError(self.env._("The waste quantity must be positive."))

    @api.constrains('stage_id', 'order_id')
    def _check_stage_order(self):
        for waste in self:
            if waste.stage_id and waste.stage_id.order_id != waste.order_id:
                raise UserError(self.env._("Stage %s belongs to another manufacturing order.",
                                           waste.stage_id.display_name))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('order_id') and vals.get('stage_id'):
                vals['order_id'] = self.env['fp.process.stage'].browse(vals['stage_id']).order_id.id
        wastes = super().create(vals_list)
        for waste in wastes:
            waste._check_order_open()
            waste.sudo().write({'name': self.env['ir.sequence'].next_by_code('fp.production.waste') or '/'})
        return wastes

    def write(self, vals):
        if set(vals) - {'name', 'material_unit_cost', 'note'}:
            for waste in self:
                waste._check_order_open()
        return super().write(vals)

    def unlink(self):
        for waste in self:
            waste._check_order_open()
        return super().unlink()

    def _check_order_open(self):
        if self.env.su:
            return
        if self.order_id.state in ('done', 'cancel'):
            raise UserError(self.env._(
                "%s is closed: its waste can no longer change.", self.order_id.name))
