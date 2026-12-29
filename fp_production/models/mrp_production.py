# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
import contextlib
from contextvars import ContextVar
from datetime import timedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare, sql

# Set only by the code of this module (never by an RPC context): lets the workflow write the fields users
# cannot write.
_WORKFLOW = ContextVar('fp_production_workflow', default=False)

SHIFTS = [('morning', 'Morning'), ('evening', 'Evening'), ('night', 'Night')]
# Manufacturing order states in which its process stages can run.
RUNNING_STATES = ('confirmed', 'progress', 'to_close')


@contextlib.contextmanager
def production_workflow():
    token = _WORKFLOW.set(True)
    try:
        yield
    finally:
        _WORKFLOW.reset(token)


def production_workflow_active():
    return _WORKFLOW.get()


class MrpProduction(models.Model):
    """Food production runs on the standard manufacturing order. When its recipe version has process stages,
    confirming the order creates the batch lot and copies the stages; the stages run in sequence with their
    parameter readings; the last stage creates the finished-goods QC check; and the order can be produced only
    when every stage is done, the batch is not on hold and the check has passed."""

    _inherit = 'mrp.production'

    def init(self):
        """Databases made before work centers replaced the production lines: the order's old line column
        (already holding work centers, see fp_base) becomes its work center."""
        super().init()
        cr = self.env.cr
        if sql.column_exists(cr, 'mrp_production', 'fp_line_id'):
            cr.execute("""UPDATE mrp_production SET fp_workcenter_id = fp_line_id
                           WHERE fp_line_id IS NOT NULL AND fp_workcenter_id IS NULL""")
            cr.execute("ALTER TABLE mrp_production DROP COLUMN fp_line_id")

    fp_plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', compute='_compute_fp_plant_id', store=True, readonly=False,
        precompute=True, check_company=True, help="Plant (warehouse) of the order, from its operation type.")

    fp_production_area_id = fields.Many2one(
        'fp.production.area', string='Production area', check_company=True, index='btree_not_null', tracking=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]"
               " + ([('plant_id', '=', fp_plant_id)] if fp_plant_id else [])",
        help="Area of the plant where the order is made. Choosing it lists only its production lines.")
    fp_workcenter_id = fields.Many2one(
        'mrp.workcenter', string='Production line', check_company=True, index='btree_not_null', tracking=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]"
               " + ([('area_id', '=', fp_production_area_id)] if fp_production_area_id else"
               " (['|', ('plant_id', '=', False), ('plant_id', '=', fp_plant_id)] if fp_plant_id else []))",
        help="Production line all process stages run on. Empty: each stage runs on the production line "
             "of its recipe stage. Line cleaning, detectors and allergen changeover are checked on it when a stage "
             "starts.")
    fp_shift = fields.Selection(SHIFTS, string='Shift', tracking=True)
    fp_batch_number = fields.Char(
        string='Batch number', copy=False, tracking=True,
        help="Name of the batch lot created at confirmation. Empty: the next lot number is used.")
    fp_state = fields.Selection(
        [('draft', 'Draft'), ('confirmed', 'Confirmed'), ('in_progress', 'In Progress'), ('qc', 'Quality Check'),
         ('done', 'Done'), ('cancel', 'Cancelled')],
        string='Food production status', compute='_compute_fp_state', store=True, index=True,
        help="Draft, Confirmed, In Progress (a stage started), Quality Check (produced, batch in quarantine until "
             "the finished-goods check passes), Done.")
    fp_stage_ids = fields.One2many('fp.process.stage', 'order_id', string='Process stages', copy=False)
    fp_has_stages = fields.Boolean(compute='_compute_fp_progress')
    fp_lot_id = fields.Many2one('stock.lot', string='Batch', compute='_compute_fp_lot_id')
    fp_qc_check_ids = fields.One2many('fp.quality.check', 'fp_production_id', string='QC checks')
    fp_qc_count = fields.Integer(compute='_compute_fp_qc')
    fp_pending_check_count = fields.Integer(string='Checks to do', compute='_compute_fp_qc')
    fp_qc_state = fields.Selection(
        [('none', 'Not started'), ('waiting', 'To validate'), ('pass', 'Passed'), ('fail', 'Failed')],
        string='Quality Check', compute='_compute_fp_qc')
    fp_open_hold_count = fields.Integer(string='Open holds', compute='_compute_fp_holds')
    fp_on_hold = fields.Boolean(string='On hold', compute='_compute_fp_holds', search='_search_fp_on_hold')
    fp_current_stage_id = fields.Many2one('fp.process.stage', string='Current stage', compute='_compute_fp_progress')
    fp_stage_progress = fields.Char(string='Stages done', compute='_compute_fp_progress')
    fp_reading_count = fields.Integer(compute='_compute_fp_readings')
    fp_deviation_count = fields.Integer(string='Deviations', compute='_compute_fp_readings')
    # yield, waste and OEE of the whole order, from its stages
    fp_waste_ids = fields.One2many('fp.production.waste', 'order_id', string='Waste')
    fp_input_qty = fields.Float(string='Input', compute='_compute_fp_performance', digits='Product Unit')
    fp_expected_output_qty = fields.Float(string='Expected output', compute='_compute_fp_performance',
                                          digits='Product Unit')
    fp_output_qty = fields.Float(string='Actual output', compute='_compute_fp_performance', digits='Product Unit',
                                 help="Output of the last completed stage.")
    fp_yield_pct = fields.Float(string='Overall yield (%)', compute='_compute_fp_performance')
    fp_loss_qty = fields.Float(string='Loss vs expected', compute='_compute_fp_performance', digits='Product Unit')
    fp_waste_qty = fields.Float(string='Waste', compute='_compute_fp_performance', digits='Product Unit')
    fp_waste_count = fields.Integer(compute='_compute_fp_performance')
    fp_waste_cost = fields.Monetary(string='Waste cost', compute='_compute_fp_performance',
                                    currency_field='fp_currency_id')
    fp_currency_id = fields.Many2one(related='company_id.currency_id', string='Currency')
    fp_downtime_minutes = fields.Float(string='Downtime (min)', compute='_compute_fp_performance')
    fp_stop_count = fields.Integer(string='Stops', compute='_compute_fp_performance')
    fp_availability_pct = fields.Float(string='Availability (%)', compute='_compute_fp_performance')
    fp_performance_pct = fields.Float(string='Performance (%)', compute='_compute_fp_performance')
    fp_quality_pct = fields.Float(string='Quality (%)', compute='_compute_fp_performance')
    fp_oee_pct = fields.Float(string='OEE (%)', compute='_compute_fp_performance')
    fp_weigh_line_ids = fields.One2many('fp.weigh.line', 'order_id', string='Weigh-up lines', copy=False)
    fp_weigh_count = fields.Integer(compute='_compute_fp_weigh')

    # Mass balance: Input = Output + By-Products + Waste + Loss
    fp_mb_input_qty = fields.Float(
        string='Total Input', digits='Product Unit', compute='_compute_fp_mass_balance', store=True,
        help="Total consumed ingredient quantity converted to the order's unit (excluding packaging).")
    fp_mb_output_qty = fields.Float(
        string='Good Output', digits='Product Unit', compute='_compute_fp_mass_balance', store=True,
        help="Quantity of good finished product produced on this order.")
    fp_mb_byproduct_qty = fields.Float(
        string='By-Products', digits='Product Unit', compute='_compute_fp_mass_balance', store=True,
        help="Total produced by-product quantity converted to the order's unit.")
    fp_mb_scrap_qty = fields.Float(
        string='Scrap', digits='Product Unit', compute='_compute_fp_mass_balance', store=True,
        help="Total done scrap quantity recorded on this order.")
    fp_mb_extra_waste_qty = fields.Float(
        string='Additional Waste', digits='Product Unit', default=0.0, copy=False,
        help="Non-scrap floor waste recorded during production (in order unit).")
    fp_mb_waste_qty = fields.Float(
        string='Total Waste', digits='Product Unit', compute='_compute_fp_mass_balance', store=True,
        help="Combined scrap and additional waste (Scrap + Additional Waste).")
    fp_mb_loss_qty = fields.Float(
        string='Process Loss', digits='Product Unit', default=0.0, copy=False,
        help="Expected or measured process loss such as evaporation or line cling (in order unit).")
    fp_mb_gap_qty = fields.Float(
        string='Unexplained Gap', digits='Product Unit', compute='_compute_fp_mass_balance', store=True,
        help="Input minus (Output + By-Products + Waste + Loss).")
    fp_mb_gap_pct = fields.Float(
        string='Gap (%)', digits=(16, 2), compute='_compute_fp_mass_balance', store=True,
        help="Absolute unexplained gap as a percentage of Total Input.")
    fp_mb_limit_pct = fields.Float(
        string='Gap Limit (%)', digits=(16, 2), default=lambda self: self._fp_default_mb_limit(), copy=False,
        help="Maximum allowed mass balance gap percentage before the order is flagged.")
    fp_mb_state = fields.Selection(
        [('pending', 'Pending'), ('balanced', 'Within Limit'), ('flagged', 'Gap Over Limit'), ('justified', 'Justified')],
        string='Mass Balance', compute='_compute_fp_mass_balance', store=True, tracking=True, index=True,
        help="Mass balance status: Within Limit, Gap Over Limit, or Justified.")
    fp_mb_reason = fields.Text(
        string='Gap Justification', copy=False,
        help="Manager justification when the mass balance gap exceeds the allowed limit.")
    fp_mb_justified_by_id = fields.Many2one(
        'res.users', string='Justified By', readonly=True, copy=False,
        help="Production or Food Processing Manager who acknowledged the mass balance gap.")

    @api.depends('picking_type_id')
    def _compute_fp_plant_id(self):
        for production in self:
            production.fp_plant_id = production.picking_type_id.warehouse_id or production.fp_plant_id

    @api.depends('lot_producing_ids')
    def _compute_fp_lot_id(self):
        for production in self:
            production.fp_lot_id = production.lot_producing_ids[:1]

    @api.depends('fp_qc_check_ids.state', 'fp_qc_check_ids.check_type')
    def _compute_fp_qc(self):
        for production in self:
            all_checks = production.sudo().fp_qc_check_ids.filtered(lambda c: c.state != 'cancel')
            production.fp_qc_count = len(all_checks)
            production.fp_pending_check_count = len(all_checks.filtered(lambda c: c.state in ('draft', 'in_progress')))
            checks = all_checks.filtered(lambda c: c.check_type == 'finished')
            if not checks:
                production.fp_qc_state = 'none'
            elif checks.filtered(lambda c: c.state == 'pass'):
                production.fp_qc_state = 'pass'
            elif checks.filtered(lambda c: c.state in ('draft', 'in_progress')):
                production.fp_qc_state = 'waiting'
            else:
                production.fp_qc_state = 'fail'

    @api.depends('state', 'fp_stage_ids.state', 'fp_qc_check_ids.state', 'fp_qc_check_ids.check_type')
    def _compute_fp_state(self):
        for production in self:
            stages = production.fp_stage_ids
            if production.state == 'cancel':
                production.fp_state = 'cancel'
            elif production.state == 'draft':
                production.fp_state = 'draft'
            elif production.state == 'done':
                passed = production.sudo().fp_qc_check_ids.filtered(
                    lambda c: c.check_type == 'finished' and c.state == 'pass')
                production.fp_state = 'qc' if stages and not passed else 'done'
            elif production.state in ('progress', 'to_close') or stages.filtered(lambda s: s.state != 'pending'):
                production.fp_state = 'in_progress'
            else:
                production.fp_state = 'confirmed'

    @api.depends('lot_producing_ids.fp_hold_ids.state')
    def _compute_fp_holds(self):
        for production in self:
            count = len(production.sudo().lot_producing_ids.fp_hold_ids.filtered(lambda h: h.state == 'open'))
            production.fp_open_hold_count = count
            production.fp_on_hold = bool(count)

    def _search_fp_on_hold(self, operator, value):
        if operator not in ('=', '!='):
            raise UserError(self.env._("Unsupported search on On hold."))
        held = self.env['fp.hold'].sudo().search([('state', '=', 'open'), ('lot_id', '!=', False)]).lot_id
        positive = (operator == '=') == bool(value)
        return [('lot_producing_ids', 'in' if positive else 'not in', held.ids)]

    @api.depends('fp_stage_ids.state', 'fp_stage_ids.sequence')
    def _compute_fp_progress(self):
        for production in self:
            stages = production.fp_stage_ids.sorted(lambda s: (s.sequence, s.id))
            production.fp_has_stages = bool(stages)
            production.fp_current_stage_id = stages.filtered(lambda s: s.state != 'done')[:1]
            done = len(stages.filtered(lambda s: s.state == 'done'))
            production.fp_stage_progress = f"{done} / {len(stages)}" if stages else False

    @api.depends('fp_stage_ids.reading_ids.result', 'fp_stage_ids.reading_ids.state')
    def _compute_fp_readings(self):
        for production in self:
            readings = production.fp_stage_ids.reading_ids
            production.fp_reading_count = len(readings)
            production.fp_deviation_count = len(readings.filtered(
                lambda r: r.result == 'deviation' and r.state == 'confirmed'))

    @api.depends('fp_stage_ids.input_qty', 'fp_stage_ids.output_qty', 'fp_stage_ids.target_yield_pct',
                 'fp_stage_ids.state', 'fp_stage_ids.loss_qty', 'fp_stage_ids.elapsed_minutes',
                 'fp_stage_ids.run_minutes', 'fp_stage_ids.downtime_minutes', 'fp_stage_ids.good_qty',
                 'fp_stage_ids.stop_count', 'fp_waste_ids.qty', 'fp_waste_ids.total_cost')
    def _compute_fp_performance(self):
        for production in self:
            stages = production.fp_stage_ids.sorted(lambda s: (s.sequence, s.id))
            done = stages.filtered(lambda s: s.state == 'done')
            first_input = stages[:1].input_qty
            expected = first_input
            for stage in stages:
                expected *= (stage.target_yield_pct or 100.0) / 100.0
            output = done[-1:].output_qty
            elapsed = sum(done.mapped('elapsed_minutes'))
            run = sum(done.mapped('run_minutes'))
            planned = sum(done.mapped('expected_duration'))
            total_output = sum(done.mapped('output_qty'))
            availability = run / elapsed if elapsed else 0.0
            performance = (min(planned / run, 1.0) if run else 1.0) if planned else (1.0 if done else 0.0)
            quality = sum(done.mapped('good_qty')) / total_output if total_output else 0.0
            wastes = production.fp_waste_ids
            production.update({
                'fp_input_qty': first_input,
                'fp_expected_output_qty': expected,
                'fp_output_qty': output,
                'fp_yield_pct': output * 100.0 / first_input if first_input and output else 0.0,
                'fp_loss_qty': sum(stages.mapped('loss_qty')),
                'fp_waste_qty': sum(wastes.mapped('qty')),
                'fp_waste_count': len(wastes),
                'fp_waste_cost': sum(wastes.mapped('total_cost')),
                'fp_downtime_minutes': sum(stages.mapped('downtime_minutes')),
                'fp_stop_count': sum(stages.mapped('stop_count')),
                'fp_availability_pct': availability * 100.0,
                'fp_performance_pct': performance * 100.0 if done else 0.0,
                'fp_quality_pct': quality * 100.0,
                'fp_oee_pct': availability * performance * quality * 100.0,
            })

    def _fp_ingredient_moves(self):
        """Component moves measured like the product (kg with kg, litre with litre): the ingredients that go
        into the first stage. Packaging counted in units is left out."""
        self.ensure_one()
        unit = self.product_uom_id
        return self.sudo().move_raw_ids.filtered(
            lambda m: m.state != 'cancel' and m.product_uom and unit and m.product_uom._has_common_reference(unit))

    def _fp_ingredient_input_qty(self):
        """Input of the first stage: the ingredients in the product's unit, else the quantity to produce."""
        self.ensure_one()
        qty = sum(m.product_uom._compute_quantity(m.product_uom_qty, self.product_uom_id, round=False)
                  for m in self._fp_ingredient_moves())
        return qty or self.product_qty

    def _fp_ingredient_unit_cost(self):
        """Cost of all the components of the order per unit of input: what one unit of waste lost."""
        self.ensure_one()
        quantity = self.fp_stage_ids.sorted(lambda s: (s.sequence, s.id))[:1].input_qty \
            or self._fp_ingredient_input_qty()
        cost = sum(m.product_id.standard_price * m.product_qty
                   for m in self.sudo().move_raw_ids.filtered(lambda m: m.state != 'cancel'))
        return cost / quantity if quantity else 0.0

    @api.depends('fp_weigh_line_ids.state')
    def _compute_fp_weigh(self):
        for production in self:
            active = production.fp_weigh_line_ids.filtered(lambda l: l.state != 'cancelled')
            production.fp_weigh_count = len(active)

    @api.model
    def _fp_default_mb_limit(self):
        return max(0.0, float(self.env['ir.config_parameter'].sudo().get_param('fp_production.mass_balance_limit_pct', 2.0) or 2.0))

    def _fp_to_mo_uom(self, qty, from_uom):
        """Convert ``qty`` in ``from_uom`` to this MO's ``uom_id``; return 0.0 if incompatible."""
        self.ensure_one()
        if not qty or not from_uom or not self.product_uom_id:
            return 0.0
        if from_uom == self.product_uom_id:
            return qty
        try:
            return from_uom._compute_quantity(qty, self.product_uom_id, round=False)
        except UserError:
            return 0.0

    @api.depends(
        'state', 'qty_produced', 'product_uom_id',
        'move_raw_ids.state', 'move_raw_ids.quantity', 'move_raw_ids.product_uom',
        'move_finished_ids.state', 'move_finished_ids.quantity', 'move_finished_ids.product_uom',
        'fp_mb_extra_waste_qty', 'fp_mb_loss_qty', 'fp_mb_limit_pct', 'fp_mb_justified_by_id',
    )
    def _compute_fp_mass_balance(self):
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        Scrap = self.env['stock.scrap'].sudo() if 'stock.scrap' in self.env else False
        for production in self:
            packaging_products = production.fp_recipe_version_id.line_ids.filtered(
                lambda l: l.line_type == 'packaging').mapped('product_id')
            raw_moves = production.move_raw_ids.filtered(
                lambda m, pkgs=packaging_products: m.state == 'done' and m.product_id not in pkgs)
            input_qty = sum(production._fp_to_mo_uom(m.quantity, m.product_uom) for m in raw_moves)
            output_qty = production.qty_produced if production.state == 'done' else 0.0
            byproduct_qty = sum(
                production._fp_to_mo_uom(m.quantity, m.product_uom)
                for m in production.move_byproduct_ids.filtered(lambda m: m.state == 'done')
            )
            scraps = Scrap.search([('production_id', '=', production.id), ('state', '=', 'done')]) if Scrap else ()
            scrap_qty = sum(
                production._fp_to_mo_uom(
                    s.scrap_qty, getattr(s, 'product_uom_id', False) or getattr(s, 'uom_id', False))
                for s in scraps
            )
            waste_qty = scrap_qty + (production.fp_mb_extra_waste_qty or 0.0)
            loss_qty = production.fp_mb_loss_qty or 0.0
            gap_qty = input_qty - (output_qty + byproduct_qty + waste_qty + loss_qty)
            gap_pct = (abs(gap_qty) / input_qty * 100.0) if input_qty > 0 else 0.0

            production.fp_mb_input_qty = input_qty
            production.fp_mb_output_qty = output_qty
            production.fp_mb_byproduct_qty = byproduct_qty
            production.fp_mb_scrap_qty = scrap_qty
            production.fp_mb_waste_qty = waste_qty
            production.fp_mb_gap_qty = gap_qty
            production.fp_mb_gap_pct = gap_pct

            if production.state != 'done' or float_compare(input_qty, 0.0, precision_digits=digits) <= 0:
                production.fp_mb_state = 'pending'
            elif production.fp_mb_justified_by_id:
                production.fp_mb_state = 'justified'
            elif gap_pct > (production.fp_mb_limit_pct or 0.0):
                production.fp_mb_state = 'flagged'
            else:
                production.fp_mb_state = 'balanced'

    @api.constrains('fp_mb_extra_waste_qty', 'fp_mb_loss_qty', 'fp_mb_limit_pct')
    def _check_fp_mass_balance_non_negative(self):
        for production in self:
            if production.fp_mb_extra_waste_qty < 0 or production.fp_mb_loss_qty < 0 or production.fp_mb_limit_pct < 0:
                raise UserError(self.env._("Mass balance waste, loss, and limit cannot be negative."))

    def _fp_check_mass_balance(self):
        """Flag and alert when a completed MO's mass balance gap exceeds its limit."""
        if not self.env.user.has_group('fp_production.group_fp_mass_balance'):
            return
        for production in self.filtered(lambda p: p.state == 'done' and p.fp_mb_state == 'flagged'):
            note = self.env._(
                "Mass balance gap over limit on %(order)s: Input %(inp).2f vs Accounted "
                "(Output %(out).2f + By-Products %(byp).2f + Waste %(wst).2f + Loss %(loss).2f); "
                "Gap = %(gap).2f (%(pct).2f%% > %(lim).2f%% limit).",
                order=production.name, inp=production.fp_mb_input_qty,
                out=production.fp_mb_output_qty, byp=production.fp_mb_byproduct_qty,
                wst=production.fp_mb_waste_qty, loss=production.fp_mb_loss_qty,
                gap=production.fp_mb_gap_qty, pct=production.fp_mb_gap_pct, lim=production.fp_mb_limit_pct,
            )
            production.sudo().message_post(body=note)
            self.env['fp.alert'].notify(
                'mass_balance_gap', production, plant=production.fp_plant_id or None, body=note)

    def action_fp_justify_mass_balance(self):
        """Allow a Production Manager or Food Processing Manager to justify a flagged mass balance gap."""
        approver_groups = ('fp_base.group_fp_manager',)
        if not (self.env.su or any(self.env.user.has_group(g) for g in approver_groups)):
            raise UserError(self.env._("Only a Production Manager or Food Processing Manager can justify a gap."))
        for production in self:
            if production.fp_mb_state != 'flagged':
                raise UserError(self.env._("Only a flagged mass balance gap can be justified."))
            reason = (production.fp_mb_reason or '').strip()
            if not reason:
                raise UserError(self.env._("Enter a Gap Justification reason before acknowledging."))
            production.sudo().write({
                'fp_mb_justified_by_id': self.env.user.id,
            })
            self.env['fp.override'].log(
                'mass_balance', production,
                [self.env._("Mass balance gap %.2f%% (limit %.2f%%)",
                            production.fp_mb_gap_pct, production.fp_mb_limit_pct)],
                reason,
            )
            production.sudo().message_post(body=self.env._(
                "Mass balance gap justified by %(user)s. Reason: %(reason)s",
                user=self.env.user.name, reason=reason))
        return True

    @api.onchange('fp_recipe_id')
    def _onchange_fp_recipe_id_fp_production(self):
        """Pick product and recipe: the active version and its bill of materials follow the recipe."""
        recipe = self.fp_recipe_id
        if not recipe:
            return
        if self.product_id.product_tmpl_id != recipe.product_tmpl_id:
            self.product_id = recipe.product_tmpl_id.product_variant_id
        version = recipe.active_version_id
        if version and self.fp_recipe_version_id != version:
            self.fp_recipe_version_id = version
        if version.bom_id:
            self.bom_id = version.bom_id
        if recipe.plant_id and not self.fp_plant_id:
            self.fp_plant_id = recipe.plant_id

    @api.onchange('fp_production_area_id')
    def _onchange_fp_production_area_id(self):
        """The area brings its plant; a line of another area is cleared."""
        if self.fp_production_area_id:
            self.fp_plant_id = self.fp_production_area_id.plant_id
            if self.fp_workcenter_id and self.fp_workcenter_id.area_id != self.fp_production_area_id:
                self.fp_workcenter_id = False

    @api.onchange('fp_workcenter_id')
    def _onchange_fp_workcenter_id(self):
        """The line brings its area and plant."""
        if self.fp_workcenter_id.area_id:
            self.fp_production_area_id = self.fp_workcenter_id.area_id
        if self.fp_workcenter_id.plant_id:
            self.fp_plant_id = self.fp_workcenter_id.plant_id

    @api.constrains('fp_workcenter_id', 'fp_plant_id')
    def _check_fp_workcenter_plant(self):
        for production in self:
            line = production.fp_workcenter_id
            if line and production.fp_plant_id and line.plant_id and line.plant_id != production.fp_plant_id:
                raise UserError(self.env._("Production line %(line)s is not in plant %(plant)s.",
                                           line=line.display_name, plant=production.fp_plant_id.display_name))

    def write(self, vals):
        if not _WORKFLOW.get() and 'fp_recipe_version_id' in vals and self.filtered('fp_stage_ids'):
            raise UserError(self.env._(
                "The recipe version of a manufacturing order cannot change once its process stages are created."))
        result = super().write(vals)
        if 'fp_workcenter_id' in vals:
            # the order's work center moves its stages that have not started (empty: back to the recipe's)
            with production_workflow():
                for stage in self.fp_stage_ids.filtered(lambda s: s.state == 'pending').sudo():
                    stage.workcenter_id = stage.order_id.fp_workcenter_id or stage.operation_id.workcenter_id
            self._fp_move_work_orders()
        return result

    @api.model_create_multi
    def create(self, vals_list):
        productions = super().create(vals_list)
        productions.filtered('fp_workcenter_id')._fp_move_work_orders()
        return productions

    def _fp_move_work_orders(self):
        """The work orders that have not started run on the order's production line, like its stages (empty: back to
        the line of their operation)."""
        for production in self.sudo():
            for workorder in production.workorder_ids.filtered(lambda w: w.state in ('blocked', 'ready')):
                line = production.fp_workcenter_id or workorder.operation_id.workcenter_id
                if line and workorder.workcenter_id != line:
                    workorder.workcenter_id = line

    # ------------------------------------------------------------------
    # Confirm: batch lot and process stages
    # ------------------------------------------------------------------
    def _fp_uses_stages(self):
        """Normal orders whose recipe version has process stages. R&D trial orders run without them: fp_recipe
        holds their output as non-saleable."""
        self.ensure_one()
        return bool(self.fp_recipe_version_id.stage_ids) and not self.fp_is_trial

    def _fp_confirm_problems(self):
        """What stops a staged order from being confirmed, as a list of messages."""
        self.ensure_one()
        problems = []
        version = self.fp_recipe_version_id
        if version.allergen_review_needed:
            problems.append(self.env._("The allergens of recipe version %s must be reviewed first.",
                                       version.display_name))
        batch = self.fp_batch_number
        if batch and self.env['stock.lot'].sudo().search_count([
                ('name', '=', batch), ('product_id', '=', self.product_id.id),
                ('company_id', 'in', (self.company_id.id, False))]):
            problems.append(self.env._("Batch number %s is already used for this product.", batch))
        if self.product_id.tracking != 'lot':
            problems.append(self.env._(
                "%s must be tracked by lots: the batch lot carries the holds and the finished-goods check "
                "(product › Inventory › Track Inventory: By Lots).", self.product_id.display_name))
        return problems

    def _fp_has_finished_tests(self):
        self.ensure_one()
        template = self.env['fp.quality.test.template'].sudo()._find_for(self.product_id, 'finished')
        if template and template.line_ids:
            return True
        return bool(self.env['fp.quality.spec'].sudo()._find_approved(self.product_id, 'finished'))

    def action_confirm(self):
        staged = self.filtered(lambda p: p.state == 'draft' and not p.fp_stage_ids and p._fp_uses_stages())
        for production in staged:
            problems = production._fp_confirm_problems()
            if problems:
                raise UserError(self.env._("%(order)s cannot be confirmed:\n%(problems)s", order=production.name,
                                           problems='\n'.join(f"• {p}" for p in problems)))
        result = super().action_confirm()
        for production in staged.filtered(lambda p: p.state not in ('draft', 'cancel')):
            if not production.lot_producing_ids:
                lot_vals = production._prepare_stock_lot_values()
                if production.fp_batch_number:
                    lot_vals['name'] = production.fp_batch_number
                production.lot_producing_ids = [Command.create(lot_vals)]
            production.fp_batch_number = production.lot_producing_ids[:1].name
            version = production.fp_recipe_version_id
            self.env['fp.process.stage']._fp_create_from_version(production, version)
            production._fp_generate_weigh_lines()
            production.message_post(body=self.env._(
                "Process stages from recipe version %(version)s: %(count)s stages; batch %(lot)s.",
                version=version.display_name, count=len(production.fp_stage_ids),
                lot=production.lot_producing_ids[:1].name))
            if not production._fp_has_finished_tests():
                production.message_post(body=production._fp_no_tests_message())
        return result

    def _fp_generate_weigh_lines(self):
        """Create weigh-up lines for each raw ingredient move on confirmed staged orders."""
        if not self.env.user.has_group('fp_production.group_fp_weigh_dispense'):
            return
        WeighLine = self.env['fp.weigh.line'].sudo()
        default_tol = max(0.0, float(self.env['ir.config_parameter'].sudo().get_param('fp_production.weigh_default_tolerance_pct', 1.0) or 1.0))
        for production in self:
            existing_moves = production.fp_weigh_line_ids.mapped('move_id')
            recipe_lines = production.fp_recipe_version_id.line_ids.filtered(
                lambda l: l.line_type == 'ingredient') if production.fp_recipe_version_id else self.env['fp.recipe.line']
            recipe_by_product = {}
            for rline in recipe_lines:
                recipe_by_product.setdefault(rline.product_id.id, rline)
            vals_list = []
            seq = 10
            for move in production.move_raw_ids.filtered(lambda m: m.state != 'cancel' and m.product_uom_qty > 0):
                if move in existing_moves:
                    continue
                rline = recipe_by_product.get(move.product_id.id)
                tol = rline.tolerance_pct if (rline and rline.tolerance_pct > 0) else default_tol
                stage = False
                if rline and rline.operation_id:
                    stage = production.fp_stage_ids.filtered(lambda s: s.operation_id == rline.operation_id)[:1]
                vals_list.append({
                    'sequence': seq,
                    'order_id': production.id,
                    'move_id': move.id,
                    'stage_id': stage.id if stage else False,
                    'product_id': move.product_id.id,
                    'uom_id': move.product_uom.id,
                    'target_qty': move.product_uom_qty,
                    'tolerance_pct': tol,
                })
                seq += 10
            if vals_list:
                WeighLine.create(vals_list)

    def _fp_no_tests_message(self):
        return self.env._(
            "%s has no finished-goods QC tests yet: create a QC test template of type Finished Goods for it "
            "(Quality Control › QC Templates), then click Create Finished Check: the batch stays in quarantine "
            "until a finished-goods check passes.",
            self.product_id.display_name)

    # ------------------------------------------------------------------
    # Stage hooks
    # ------------------------------------------------------------------
    def _fp_stage_started(self, stage):
        """The first stage starts production: the quantity to produce and the component quantities are set, so
        the order is In Progress."""
        self.ensure_one()
        production = self.sudo()
        if production.state == 'confirmed':
            if not production.qty_producing:
                production.qty_producing = production.product_qty - production.qty_produced
            production.set_qty_producing()
            production.action_start()
            production._fp_reapply_weigh_sync()

    def _fp_reapply_weigh_sync(self):
        """Preserve weighed lots and quantities on component moves after MRP recalculates quantities."""
        for production in self:
            for wline in production.fp_weigh_line_ids.filtered(lambda l: l.state in ('weighed', 'approved')):
                wline._fp_sync_to_move()

    def _fp_stage_done(self, stage):
        """The last stage done: the order is ready to produce its output."""
        self.ensure_one()
        if all(s.state == 'done' for s in self.fp_stage_ids):
            self.sudo().message_post(body=self.env._(
                "All process stages done: produce the order (Produce All). The batch then goes to quarantine "
                "for its finished-goods check."))

    def action_fp_create_finished_check(self):
        """Create the finished-goods check when it could not be created at production (no QC tests then)."""
        for production in self:
            if production.state != 'done' or not production.fp_stage_ids:
                raise UserError(self.env._("Produce %s first.", production.name))
            if production.fp_qc_state != 'none':
                raise UserError(self.env._("%s already has a finished-goods check.", production.name))
            if not production._fp_has_finished_tests():
                raise UserError(production._fp_no_tests_message())
            check = production._fp_create_finished_check()
            production.sudo().message_post(body=self.env._("Finished-goods check %s created.", check.name))
        return True

    def _fp_after_production(self):
        """Output produced: the batch lot goes to quarantine and its finished-goods check is created."""
        for production in self:
            lot = production.fp_lot_id
            if lot and lot.fp_qa_state != 'quarantine':
                lot.sudo().with_context(fp_reason=self.env._("Produced by %s: waiting for the finished-goods check.",
                                                             production.name)).write({'fp_qa_state': 'quarantine'})
            if not production._fp_has_finished_tests():
                production.sudo().message_post(body=production._fp_no_tests_message())
                continue
            check = production._fp_create_finished_check()
            production.sudo().message_post(body=self.env._(
                "Produced: batch %(lot)s is in quarantine until finished-goods check %(check)s passes.",
                lot=lot.name, check=check.name))

    def _fp_create_finished_check(self):
        self.ensure_one()
        check = self.env['fp.quality.check'].sudo().create({
            'check_type': 'finished', 'product_id': self.product_id.id, 'lot_id': self.fp_lot_id.id,
            'lot_qty': self.product_qty, 'origin': self.name, 'company_id': self.company_id.id,
            'fp_production_id': self.id,
        })
        if not check.line_ids:
            raise UserError(self.env._(
                "%s has no finished-goods QC tests: create a QC test template of type Finished Goods for it.",
                self.product_id.display_name))
        return check

    def _fp_apply_finished_expiry(self):
        """Set finished-lot expiration_date to production date + shelf life, capped by earliest ingredient expiry."""
        for production in self:
            lot = production.fp_lot_id or production.lot_producing_ids[:1]
            tmpl = production.product_id.product_tmpl_id
            if not lot or not tmpl.use_expiration_date:
                continue
            prod_dt = production.date_finished or fields.Datetime.now()
            shelf_days = tmpl.expiration_time or 0
            target_expiry = (prod_dt + timedelta(days=shelf_days)) if shelf_days > 0 else False
            consumed_mls = production.move_raw_ids.sudo().move_line_ids.filtered(
                lambda ml: ml.state == 'done' and ml.quantity > 0 and ml.lot_id.expiration_date)
            earliest_ml = min(consumed_mls, key=lambda ml: ml.lot_id.expiration_date, default=False)
            cap_expiry = earliest_ml.lot_id.expiration_date if earliest_ml else False

            if target_expiry and cap_expiry:
                final_expiry = min(target_expiry, cap_expiry)
            else:
                final_expiry = target_expiry or cap_expiry
            if not final_expiry:
                continue

            vals = {'expiration_date': final_expiry}
            if tmpl.use_time:
                vals['use_date'] = final_expiry - timedelta(days=tmpl.use_time)
            if tmpl.removal_time:
                vals['removal_date'] = final_expiry - timedelta(days=tmpl.removal_time)
            if tmpl.alert_time:
                vals['alert_date'] = final_expiry - timedelta(days=tmpl.alert_time)
            lot.sudo().write(vals)

            capped = bool(cap_expiry and (not target_expiry or cap_expiry < target_expiry))
            if capped:
                msg = self.env._(
                    "Finished batch %(lot)s expiry capped to %(expiry)s by ingredient %(prod)s "
                    "(lot %(ing_lot)s, expires %(ing_exp)s).",
                    lot=lot.name,
                    expiry=fields.Datetime.to_string(final_expiry)[:10],
                    prod=earliest_ml.product_id.display_name,
                    ing_lot=earliest_ml.lot_id.name,
                    ing_exp=fields.Datetime.to_string(cap_expiry)[:10],
                )
            else:
                msg = self.env._(
                    "Finished batch %(lot)s expiry set to %(expiry)s (production date + %(days)s days shelf life).",
                    lot=lot.name,
                    expiry=fields.Datetime.to_string(final_expiry)[:10],
                    days=shelf_days,
                )
            production.sudo().message_post(body=msg)
            lot.sudo().message_post(body=msg)

    def _fp_on_check_passed(self, check):
        """A passed finished-goods check: fp_base releases the quarantined batch and the order is done."""
        self.ensure_one()
        if check.check_type != 'finished':
            return
        self.sudo().message_post(body=self.env._(
            "Finished-goods check %(check)s passed: batch %(lot)s leaves quarantine.", check=check.name,
            lot=self.fp_lot_id.name))

    # ------------------------------------------------------------------
    # Produce and cancel
    # ------------------------------------------------------------------
    def _fp_weigh_problems(self):
        """Return blocking weigh-up problem messages for this manufacturing order."""
        self.ensure_one()
        if not self.env.user.has_group('fp_production.group_fp_weigh_dispense') or not self.fp_weigh_line_ids:
            return []
        problems = []
        pending_weigh = self.fp_weigh_line_ids.filtered(lambda l: l.state == 'pending')
        if pending_weigh:
            problems.append(self.env._(
                "Complete weigh-up for: %s.", ', '.join(pending_weigh.mapped('product_id.display_name'))))
        approval_weigh = self.fp_weigh_line_ids.filtered(lambda l: l.state == 'needs_approval')
        if approval_weigh:
            problems.append(self.env._(
                "Supervisor approval required for weigh-up: %s.",
                ', '.join(approval_weigh.mapped('product_id.display_name'))))
        active_moves = self.fp_weigh_line_ids.filtered(
            lambda l: l.state not in ('rejected', 'cancelled')).mapped('move_id')
        unresolved_rejected = self.fp_weigh_line_ids.filtered(
            lambda l: l.state == 'rejected' and (not l.move_id or l.move_id not in active_moves))
        if unresolved_rejected:
            problems.append(self.env._(
                "Re-weigh rejected ingredient(s): %s.",
                ', '.join(unresolved_rejected.mapped('product_id.display_name'))))
        return problems

    def _fp_consumption_problems(self):
        """Enforce that consumed lots on the MO match accepted weigh-up lots and none are held/unusable."""
        self.ensure_one()
        if not self.env.user.has_group('fp_production.group_fp_weigh_dispense') or not self.fp_weigh_line_ids:
            return []
        problems = []
        WeighLine = self.env['fp.weigh.line']
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        accepted = self.fp_weigh_line_ids.filtered(lambda l: l.state in ('weighed', 'approved'))
        by_move = {}
        for wline in accepted:
            by_move.setdefault(wline.move_id.id, WeighLine)
            by_move[wline.move_id.id] |= wline
        for move in self.move_raw_ids.filtered(lambda m: m.state not in ('done', 'cancel') and m.product_uom_qty > 0):
            active_mls = move.move_line_ids.filtered(lambda ml: ml.quantity > 0)
            for ml in active_mls:
                if ml.lot_id:
                    block_msg = WeighLine._fp_lot_block_reason(ml.lot_id, move.product_id)
                    if block_msg and block_msg not in problems:
                        problems.append(block_msg)
            wlines = by_move.get(move.id)
            if not wlines:
                continue
            expected = {}
            for w in wlines:
                key = w.lot_id.id or False
                expected[key] = expected.get(key, 0.0) + w.actual_qty
            actual = {}
            for ml in active_mls:
                key = ml.lot_id.id or False
                actual[key] = actual.get(key, 0.0) + ml.quantity
            mismatch = set(expected) != set(actual) or any(
                float_compare(exp_qty, actual.get(k, 0.0), precision_digits=digits) != 0
                for k, exp_qty in expected.items()
            )
            if mismatch:
                Lot = self.env['stock.lot']

                def _fmt(lot_qty_map, lot_model=Lot):
                    return ', '.join(
                        f"{lot_model.browse(k).name if k else 'No Lot'} ({v:.3f})"
                        for k, v in lot_qty_map.items()
                    ) or '-'

                problems.append(self.env._(
                    "Consumed lot(s) for %(product)s do not match the weighed lot(s): "
                    "weighed %(exp)s vs move %(got)s.",
                    product=move.product_id.display_name, exp=_fmt(expected), got=_fmt(actual)))
        return problems

    def _fp_done_problems(self):
        """What stops a staged order from being produced."""
        self.ensure_one()
        problems = []
        open_stages = self.fp_stage_ids.filtered(lambda s: s.state != 'done')
        if open_stages:
            problems.append(self.env._("Complete the process stages: %s.",
                                       ', '.join(open_stages.sorted('sequence').mapped('name'))))
        if self.fp_on_hold:
            problems.append(self.env._("Batch %s is on hold: QA must release it first.", self.fp_lot_id.name))
        waiting = self.sudo().fp_qc_check_ids.filtered(lambda c: c.state in ('draft', 'in_progress'))
        if waiting:
            problems.append(self.env._("Validate the in-process check %s.", ', '.join(waiting.mapped('name'))))
        problems.extend(self._fp_weigh_problems())
        problems.extend(self._fp_consumption_problems())
        return problems

    def button_plan(self):
        for production in self.filtered('fp_weigh_line_ids'):
            problems = production._fp_weigh_problems()
            if problems:
                raise UserError(self.env._(
                    "%(order)s cannot be planned yet:\n%(problems)s",
                    order=production.name, problems='\n'.join(f"• {p}" for p in problems)))
        return super().button_plan()

    def _fp_check_rework_limit(self):
        default_limit = max(0.0, float(self.env['ir.config_parameter'].sudo().get_param('fp_production.rework_max_pct', 10.0) or 10.0))
        for production in self:
            tmpl = production.product_id.product_tmpl_id
            limit = 0.0 if tmpl.fp_rework_prohibited else (
                tmpl.fp_max_rework_pct if tmpl.fp_max_rework_pct > 0 else default_limit
            )
            rework_qty = 0.0
            total_qty = 0.0
            for move in production.move_raw_ids.filtered(lambda m: m.state != 'cancel'):
                for ml in move.move_line_ids:
                    q = ml.quantity or 0.0
                    if q <= 0:
                        continue
                    if ml.product_uom_id and production.product_uom_id and ml.product_uom_id._has_common_reference(production.product_uom_id):
                        q = ml.product_uom_id._compute_quantity(q, production.product_uom_id, round=False)
                    total_qty += q
                    if ml.lot_id and ml.lot_id.fp_rework_source_lot_id:
                        rework_qty += q
            if rework_qty > 0 and total_qty > 0:
                rework_pct = rework_qty / total_qty * 100.0
                if rework_pct > limit:
                    raise UserError(self.env._(
                        "Rework limit exceeded on %(order)s for %(product)s: %(pct).2f%% reworked lots "
                        "exceeds the %(lim).2f%% maximum allowed.",
                        order=production.name, product=production.product_id.display_name,
                        pct=rework_pct, lim=limit))

    def button_mark_done(self):
        self._fp_check_rework_limit()
        for production in self.filtered('fp_stage_ids'):
            problems = production._fp_done_problems()
            if problems:
                raise UserError(self.env._("%(order)s cannot be produced yet:\n%(problems)s", order=production.name,
                                           problems='\n'.join(f"• {p}" for p in problems)))
        staged = self.filtered('fp_stage_ids')
        result = super().button_mark_done()
        done_orders = self.filtered(lambda p: p.state == 'done')
        done_orders._fp_apply_finished_expiry()
        done_orders._fp_check_mass_balance()
        staged.filtered(lambda p: p.state == 'done' and not p.fp_qc_check_ids.filtered(
            lambda c: c.check_type == 'finished'))._fp_after_production()
        return result

    def action_cancel(self):
        self.sudo().fp_qc_check_ids.filtered(lambda c: c.state in ('draft', 'in_progress')).action_cancel()
        self.sudo().fp_weigh_line_ids.filtered(
            lambda l: l.state in ('pending', 'needs_approval')
        ).with_context(fp_weigh_internal=True).write({'state': 'cancelled'})
        self.fp_stage_ids._fp_close_logs(fields.Datetime.now())
        return super().action_cancel()

    # ------------------------------------------------------------------
    # Smart buttons
    # ------------------------------------------------------------------
    def action_fp_view_qc(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_base.action_fp_quality_check')
        action.update({'domain': [('fp_production_id', '=', self.id)], 'context': {'create': False}})
        return action

    def action_fp_view_readings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_production.fp_process_reading_action')
        action.update({'domain': [('order_id', '=', self.id)], 'context': {'search_default_group_stage': 1}})
        return action

    def action_fp_view_deviations(self):
        action = self.action_fp_view_readings()
        action['domain'] = [('order_id', '=', self.id), ('result', '=', 'deviation'), ('state', '=', 'confirmed')]
        return action

    def action_fp_view_waste(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_production.fp_production_waste_action')
        action.update({'domain': [('order_id', '=', self.id)], 'context': {'default_order_id': self.id}})
        return action

    def action_fp_view_downtime(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_production.fp_stage_downtime_action')
        action.update({'domain': [('fp_production_id', '=', self.id)], 'context': {}})
        return action

    def action_fp_view_holds(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_base.fp_hold_action')
        action.update({'domain': [('lot_id', 'in', self.lot_producing_ids.ids)], 'context': {}})
        return action

    def action_fp_view_weigh_lines(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_production.fp_weigh_line_action')
        action.update({'domain': [('order_id', '=', self.id)], 'context': {'default_order_id': self.id}})
        return action

    def action_fp_open_replenishment(self):
        return self.env.ref('stock.action_replenishment').sudo().read()[0]
