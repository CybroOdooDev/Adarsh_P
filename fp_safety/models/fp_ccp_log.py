# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError

# A reading is evidence: once saved, these cannot change. A wrong reading is
# answered with a new reading and a note, never an edit.
IMMUTABLE_FIELDS = {
    'plan_ccp_id', 'value', 'value_display', 'reading_date', 'lot_id', 'operator_id',
    'equipment_id', 'parameter_id', 'limit_type', 'min_limit', 'max_limit', 'min_limit_display', 'max_limit_display',
}


class FpCcpLog(models.Model):
    """One monitoring reading of a CCP. It is judged against the critical limit
    of the plan at the time of the reading; a failure opens a hold and an NCR."""

    _name = 'fp.ccp.log'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.ccp.limit.mixin']
    _description = 'CCP Monitoring Reading'
    _order = 'reading_date desc, id desc'
    _check_company_auto = True

    name = fields.Char(copy=False, readonly=True, default='New')
    plan_ccp_id = fields.Many2one(
        'fp.haccp.plan.ccp', string='CCP', required=True, index=True, ondelete='restrict',
        domain="[('plan_id.state', '=', 'active')]",
    )
    plan_id = fields.Many2one(related='plan_ccp_id.plan_id', store=True, index=True)
    ccp_id = fields.Many2one(related='plan_ccp_id.ccp_id', store=True)
    step_id = fields.Many2one(related='plan_ccp_id.step_id', store=True)
    reading_date = fields.Datetime(string='Reading time', required=True, default=fields.Datetime.now, index=True)
    operator_id = fields.Many2one('res.users', string='Operator', required=True, default=lambda self: self.env.user)
    value = fields.Float(string='Reading (base unit)', help="Stored in Celsius or kilogram.")
    value_display = fields.Float(
        string='Reading', compute='_compute_value_display', inverse='_inverse_value_display', digits=(16, 2))
    lot_id = fields.Many2one(
        'stock.lot', string='Lot', index='btree_not_null', check_company=True,
        domain="[('product_id.product_tmpl_id', '=', product_tmpl_id)] if product_tmpl_id else []")
    product_tmpl_id = fields.Many2one('product.template', string='Product', index='btree_not_null')
    plant_id = fields.Many2one(related='plan_id.plant_id', store=True, index='btree_not_null')
    line_id = fields.Many2one(related='plan_id.line_id', store=True, index='btree_not_null')
    result = fields.Selection(
        [('pass', 'Within limit'), ('fail', 'Deviation')],
        compute='_compute_result', store=True, index=True,
    )
    deviation_reason = fields.Char(compute='_compute_deviation_reason')
    line_warning = fields.Char(
        compute='_compute_line_warning',
        help="Shown when the line of the HACCP plan has no verified cleaning that is still valid.")
    equipment_id = fields.Many2one(
        'maintenance.equipment', string='Instrument', index='btree_not_null', check_company=True,
        help="Thermometer, probe or scale used. It must be in calibration.")
    note = fields.Text(help="Comment on the reading. A correction is a new reading, not an edit.")
    hold_id = fields.Many2one('fp.hold', string='Hold', readonly=True, copy=False, ondelete='set null')
    ncr_id = fields.Many2one('fp.ncr', string='NCR', readonly=True, copy=False, ondelete='set null')
    hold_reason_id = fields.Many2one(related='hold_id.reason_id', string='Hold reason')
    hold_reason_note = fields.Text(related='hold_id.reason_note', string='Deviation reason')
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    # ----- values --------------------------------------------------------

    @api.depends('value', 'quantity_kind')
    @api.depends_context('company')
    def _compute_value_display(self):
        unit = self.env['fp.unit']
        for log in self:
            log.value_display = unit.to_display(log.quantity_kind, log.value)

    def _inverse_value_display(self):
        unit = self.env['fp.unit']
        for log in self.with_context(fp_ccp_log_internal=True):
            log.value = unit.from_display(log.quantity_kind, log.value_display)

    @api.onchange('product_tmpl_id')
    def _onchange_product_tmpl_id(self):
        if self.lot_id and self.product_tmpl_id and self.lot_id.product_id.product_tmpl_id != self.product_tmpl_id:
            self.lot_id = False

    @api.onchange('value_display')
    def _onchange_value_display(self):
        # The inverse only runs on save; the form needs the base value now to judge the reading.
        self.value = self.env['fp.unit'].from_display(self.quantity_kind, self.value_display)

    @api.depends('value', 'limit_type', 'min_limit', 'max_limit')
    def _compute_result(self):
        for log in self:
            log.result = 'pass' if log.fp_limit_ok(log.value) else 'fail'

    @api.depends('result', 'value_display', 'limit_type', 'min_limit_display', 'max_limit_display', 'limit_unit_label')
    def _compute_deviation_reason(self):
        for log in self:
            if log.result != 'fail':
                log.deviation_reason = False
                continue
            label = log.limit_unit_label or ''
            if log.limit_type in ('min', 'range') and log.value < log.min_limit:
                bound = self.env._("below the minimum of %(limit).2f %(unit)s", limit=log.min_limit_display, unit=label)
            else:
                bound = self.env._("above the maximum of %(limit).2f %(unit)s", limit=log.max_limit_display, unit=label)
            log.deviation_reason = self.env._(
                "Reading %(value).2f %(unit)s is %(bound)s.", value=log.value_display, unit=label, bound=bound)

    def _fp_line_not_ready_message(self):
        """Text naming the sanitation plans that leave the line of this reading not ready, or False."""
        self.ensure_one()
        plan = self.plan_id
        if not plan:
            return False
        now = fields.Datetime.now()
        hold_message = plan.line_id.area_id._fp_hold_message()
        if hold_message:
            return hold_message
        not_ready = self.env['fp.sanitation.plan']._fp_plans_for(plan.plant_id, plan.line_id).filtered(
            lambda sanitation: sanitation._fp_readiness_on(now) != 'ready')
        if not not_ready:
            return False
        return self.env._(
            "%(line)s is not ready for CCP monitoring (HACCP plan %(plan)s).\n"
            "It has no verified cleaning that is still valid. Cleaning plan: %(plans)s.\n"
            "Complete and verify a cleaning for this line, then enter the reading.",
            line=(plan.line_id or plan.plant_id).display_name,
            plans=", ".join(not_ready.mapped('name')), plan=plan.reference)

    @api.depends('plan_id', 'reading_date')
    def _compute_line_warning(self):
        for log in self:
            log.line_warning = log._fp_line_not_ready_message()

    @api.onchange('plan_ccp_id')
    def _onchange_plan_ccp_id(self):
        plan_ccp = self.plan_ccp_id
        self.parameter_id = plan_ccp.parameter_id
        self.limit_type = plan_ccp.limit_type
        self.min_limit = plan_ccp.min_limit
        self.max_limit = plan_ccp.max_limit
        products = plan_ccp.plan_id.product_tmpl_ids
        self.product_tmpl_id = products if len(products) == 1 else False
        message = self._fp_line_not_ready_message()
        if message:
            return {'warning': {'title': self.env._("Line not ready"), 'message': message}}

    # ----- life cycle ----------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.ccp.log') or 'New'
            plan_ccp = self.env['fp.haccp.plan.ccp'].browse(vals.get('plan_ccp_id'))
            if plan_ccp:
                # The limit of the plan at the time of the reading is kept on the reading.
                vals.setdefault('parameter_id', plan_ccp.parameter_id.id)
                vals.setdefault('limit_type', plan_ccp.limit_type)
                vals.setdefault('min_limit', plan_ccp.min_limit)
                vals.setdefault('max_limit', plan_ccp.max_limit)
                products = plan_ccp.plan_id.product_tmpl_ids
                if len(products) == 1:
                    vals.setdefault('product_tmpl_id', products.id)
        logs = super().create(vals_list)
        for log in logs:
            message = log.line_id.area_id._fp_hold_message()
            if message:
                raise UserError(message)
            self.env['fp.gate'].enforce('ccp_entry', log)
        logs.filtered(lambda log: log.result == 'fail')._fp_raise_deviation()
        return logs

    def write(self, vals):
        if not self.env.context.get('fp_ccp_log_internal') and IMMUTABLE_FIELDS & set(vals):
            raise UserError(self.env._(
                "A saved reading cannot be changed. Add a note, or enter a new reading to correct it."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_logged(self):
        raise UserError(self.env._("Readings are records and cannot be deleted."))

    # ----- deviation -----------------------------------------------------

    def _fp_open_capa(self, ncr):
        """Raise the CAPA with the corrective action the plan defines for this CCP, so the
        operator sees what to do and QA has something to close."""
        self.ensure_one()
        plan_ccp = self.plan_ccp_id
        action_text = plan_ccp.corrective_action or self.env._(
            "Find the cause of the deviation and decide what happens to the affected product.")
        return ncr._fp_open_capa(action_text, plan_ccp.responsible_id)

    def _fp_raise_deviation(self):
        """A reading outside the critical limit holds the lot, opens an NCR and alerts."""
        for log in self:
            note = self.env._(
                "%(ccp)s: %(reason)s The reading is outside the critical limit (%(limit)s). "
                "Plan %(plan)s, step %(step)s.",
                ccp=log.plan_ccp_id.name, reason=log.deviation_reason, limit=log.limit_text,
                plan=log.plan_id.reference, step=log.step_id.name)
            hold = self.env['fp.hold'].create_hold(
                lot=log.lot_id or None, reason_code='ccp_deviation', source_module='fp_safety',
                note=note, plant=log.plant_id or None, target=None if log.lot_id else log)
            if hold.ncr_id:
                hold.ncr_id.sudo().write({'source_model': log._name, 'source_res_id': log.id})
                log._fp_open_capa(hold.ncr_id)
            log.with_context(fp_ccp_log_internal=True).write({'hold_id': hold.id, 'ncr_id': hold.ncr_id.id})
            self.env['fp.alert'].notify('ccp_deviation', log, plant=log.plant_id or None, body=note)
