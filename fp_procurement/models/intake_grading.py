import json

from markupsafe import Markup, escape

from odoo import Command, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class IntakeRateChart(models.Model):
    _name = 'intake.rate.chart'
    _description = 'Raw Material Intake Quality Rate Chart'
    _order = 'id desc'

    name = fields.Char(string='Chart Name', required=True)
    active = fields.Boolean(default=True)
    product_ids = fields.Many2many(
        comodel_name='product.product',
        relation='intake_rate_chart_product_rel',
        column1='chart_id',
        column2='product_id',
        string='Raw Materials',
        required=True,
        help='Every raw material this chart prices. Materials with the same quality parameters '
             'and values can share one chart.',
    )
    partner_id = fields.Many2one(
        comodel_name='res.partner',
        string='Vendor',
        domain=[('is_company', '=', True)],
        help='Optional: leave empty to apply to all vendors for this raw material.',
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        default=lambda self: self.env.company,
        required=True,
    )
    parameter_ids = fields.One2many(
        comodel_name='intake.rate.chart.parameter',
        inverse_name='chart_id',
        string='Quality Rules',
        copy=True,
    )

    @api.constrains('product_ids', 'partner_id', 'company_id', 'active')
    def _check_unique_active_chart(self):
        for chart in self.filtered('active'):
            others = self.with_context(active_test=False).search([
                ('id', '!=', chart.id),
                ('active', '=', True),
                ('product_ids', 'in', chart.product_ids.ids),
                ('partner_id', '=', chart.partner_id.id),
                ('company_id', '=', chart.company_id.id),
            ])
            clash = chart.product_ids & others.product_ids
            if clash:
                raise ValidationError(_(
                    'An active rate chart already exists for %(products)s / %(vendor)s. '
                    'Archive it or remove the material from one of the charts.',
                    products=', '.join(clash.mapped('display_name')),
                    vendor=chart.partner_id.display_name or _('all vendors'),
                ))

    @api.model
    def _find_chart(self, product, partner=False):
        if not product:
            return self.browse()
        if partner:
            chart = self.search([
                ('product_ids', 'in', product.id),
                ('partner_id', '=', partner.id),
                ('active', '=', True),
            ], limit=1)
            if chart:
                return chart
        return self.search([
            ('product_ids', 'in', product.id),
            ('partner_id', '=', False),
            ('active', '=', True),
        ], limit=1)


class IntakeRateChartParameter(models.Model):
    """One quality parameter of a rate chart with all of its conditions (bands)."""
    _name = 'intake.rate.chart.parameter'
    _description = 'Intake Rate Chart Parameter'
    _order = 'id'

    chart_id = fields.Many2one(
        comodel_name='intake.rate.chart',
        string='Rate Chart',
        required=True,
        ondelete='cascade',
    )
    parameter_id = fields.Many2one(
        comodel_name='fp.qc.parameter',
        string='Parameter',
        domain=[('is_vehicle_inspection', '=', False), ('is_livestock_check', '=', False)],
        required=True,
        ondelete='restrict',
    )
    line_ids = fields.One2many(
        comodel_name='intake.rate.chart.line',
        inverse_name='group_id',
        string='Conditions',
        copy=True,
    )
    condition_count = fields.Integer(string='Conditions', compute='_compute_summary')
    summary = fields.Char(string='Summary', compute='_compute_summary')

    _chart_parameter_uniq = models.Constraint(
        'unique(chart_id, parameter_id)',
        'A parameter can only appear once in a rate chart. Add more conditions to it instead.',
    )

    @api.depends('parameter_id.uom_name', 'line_ids.min_value', 'line_ids.max_value', 'line_ids.adjustment_type',
                 'line_ids.adjustment_value', 'line_ids.is_reject_range')
    def _compute_summary(self):
        for rec in self:
            parts = []
            unit = rec.parameter_id.uom_name
            name = rec.parameter_id.display_name or _('Value')
            for line in rec.line_ids.sorted(lambda l: (l.min_value, l.max_value)):
                value = abs(line.adjustment_value)
                suffix = '%' if line.adjustment_type == 'percentage' else _(' per unit')
                if line.is_reject_range:
                    effect = _('reject the intake')
                elif not line.adjustment_value:
                    effect = _('keep the price unchanged')
                elif line.adjustment_value < 0:
                    effect = _('reduce the price by %(value)g%(suffix)s', value=value, suffix=suffix)
                else:
                    effect = _('increase the price by %(value)g%(suffix)s', value=value, suffix=suffix)
                span = '%g and %g' % (line.min_value, line.max_value)
                if unit:
                    span = '%s %s' % (span, unit)
                parts.append(_('If %(name)s is between %(span)s: %(effect)s', name=name, span=span, effect=effect))
            rec.condition_count = len(rec.line_ids)
            rec.summary = ' | '.join(parts)

    def _check_condition_ranges(self, partial=False):
        """Every condition needs min <= max and no two conditions of the parameter may overlap.

        With partial=True (used while the user is still typing in the pop-up) a row that looks
        unfinished is ignored: a bare 0 - 0, or a Min above a Max that is still 0. The complete
        check runs when the chart is saved."""
        for rec in self:
            name = rec.parameter_id.display_name or _('this parameter')
            lines = rec.line_ids
            if partial:
                lines = lines.filtered(lambda l: not (
                    (l.min_value == 0 and l.max_value == 0) or (l.max_value == 0 and l.min_value > 0)
                ))
            for line in lines:
                if line.min_value > line.max_value:
                    raise ValidationError(_(
                        'Rule "%(param)s": Min Value (%(min)s) cannot be greater than Max Value (%(max)s).',
                        param=name, min=line.min_value, max=line.max_value,
                    ))
            ordered = sorted(lines, key=lambda l: (l.min_value, l.max_value))
            for first, second in zip(ordered, ordered[1:]):
                if second.min_value <= first.max_value:
                    raise ValidationError(_(
                        'Rule "%(param)s" range %(min)s - %(max)s overlaps with %(omin)s - %(omax)s.',
                        param=name, min=second.min_value, max=second.max_value,
                        omin=first.min_value, omax=first.max_value,
                    ))

    @api.onchange('line_ids')
    def _onchange_line_ids_check_ranges(self):
        # Runs when a condition is committed in the pop-up, so a clash is reported at once
        # instead of only when the whole rate chart is saved.
        self._check_condition_ranges(partial=True)

    @api.depends('parameter_id')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = rec.parameter_id.display_name or _('New Parameter')


class IntakeRateChartLine(models.Model):
    _name = 'intake.rate.chart.line'
    _description = 'Intake Rate Chart Rule'
    _order = 'parameter_id, min_value, id'

    group_id = fields.Many2one(
        comodel_name='intake.rate.chart.parameter',
        string='Chart Parameter',
        required=True,
        ondelete='cascade',
    )
    chart_id = fields.Many2one(
        related='group_id.chart_id',
        string='Rate Chart',
        store=True,
        precompute=True,
        index=True,
    )
    parameter_id = fields.Many2one(
        related='group_id.parameter_id',
        string='Parameter',
        store=True,
        precompute=True,
        index=True,
    )
    min_value = fields.Float(string='Min Value', required=True, default=0.0)
    max_value = fields.Float(string='Max Value', required=True, default=0.0)
    adjustment_type = fields.Selection(
        selection=[('fixed', 'Fixed per UoM'), ('percentage', 'Percentage (%)')],
        string='Adjustment Type',
        default='fixed',
        required=True,
    )
    adjustment_value = fields.Float(string='Adjustment Value', default=0.0)
    is_reject_range = fields.Boolean(
        string='Reject Range',
        default=False,
        help='If a measured value falls in this range, the intake is flagged for rejection.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('is_reject_range'):
                vals['adjustment_value'] = 0.0
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('is_reject_range'):
            vals = dict(vals, adjustment_value=0.0)
        res = super().write(vals)
        if 'adjustment_value' in vals or 'adjustment_type' in vals:
            self.filtered('is_reject_range').filtered('adjustment_value').adjustment_value = 0.0
        return res

    @api.onchange('is_reject_range')
    def _onchange_is_reject_range(self):
        for rule in self:
            if rule.is_reject_range:
                rule.adjustment_value = 0.0

    @api.depends('parameter_id')
    def _compute_display_name(self):
        for rule in self:
            rule.display_name = rule.parameter_id.display_name or _('New Rule')

    @api.constrains('group_id', 'min_value', 'max_value')
    def _check_range(self):
        self.group_id._check_condition_ranges()


class IntakeGrading(models.Model):
    _name = 'intake.grading'
    _description = 'Raw Material Intake Grading'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(
        string='Reference',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
    )
    picking_id = fields.Many2one(
        comodel_name='stock.picking',
        string='Receipt',
        tracking=True,
    )
    purchase_id = fields.Many2one(
        comodel_name='purchase.order',
        string='Purchase Order',
        tracking=True,
    )
    partner_id = fields.Many2one(
        comodel_name='res.partner',
        string='Vendor',
        tracking=True,
    )
    product_id = fields.Many2one(
        comodel_name='product.product',
        string='Raw Material',
        required=True,
        tracking=True,
    )
    rate_chart_id = fields.Many2one(
        comodel_name='intake.rate.chart',
        string='Rate Chart',
        compute='_compute_rate_chart_id',
        store=True,
        readonly=False,
        precompute=True,
        tracking=True,
        help='Picked automatically from the raw material and vendor while the grading is a draft; '
             'it can be changed by hand.',
    )
    base_price = fields.Float(
        string='Base Unit Price',
        digits='Product Price',
        default=0.0,
    )
    total_adjustment = fields.Float(
        string='Total Adjustment',
        digits='Product Price',
        compute='_compute_prices',
        store=True,
    )
    final_price = fields.Float(
        string='Final Unit Price',
        digits='Product Price',
        compute='_compute_prices',
        store=True,
    )
    has_rejection = fields.Boolean(
        string='Has Out-of-Spec Rejection',
        compute='_compute_prices',
        store=True,
    )
    price_backup = fields.Text(
        string='PO Price Backup',
        copy=False,
        help='JSON {po_line_id: original price} saved on approval so it can be restored.',
    )
    state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('graded', 'Graded'),
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
        ],
        string='Status',
        default='draft',
        required=True,
        tracking=True,
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        default=lambda self: self.env.company,
        required=True,
    )
    line_ids = fields.One2many(
        comodel_name='intake.grading.line',
        inverse_name='grading_id',
        string='Quality Readings',
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('intake.grading') or _('New')
        gradings = super().create(vals_list)
        # A grading created without readings (receipt button, import) gets one per chart parameter.
        for grading in gradings.filtered(lambda g: not g.line_ids and g.rate_chart_id):
            grading.line_ids = grading._chart_reading_commands()
        return gradings

    def _chart_reading_commands(self):
        """Commands that leave exactly one reading per parameter of the rate chart: readings of
        parameters the chart does not use are dropped, missing ones are added empty."""
        self.ensure_one()
        wanted = self.rate_chart_id.parameter_ids.parameter_id
        commands = [Command.delete(line.id) for line in self.line_ids if line.parameter_id not in wanted]
        have = self.line_ids.parameter_id
        commands += [Command.create({'parameter_id': parameter.id}) for parameter in wanted - have]
        return commands

    @api.onchange('rate_chart_id')
    def _onchange_rate_chart_id(self):
        for rec in self:
            if rec.state in (False, 'draft'):
                rec.line_ids = rec._chart_reading_commands()

    @api.depends('product_id', 'partner_id')
    def _compute_rate_chart_id(self):
        RateChart = self.env['intake.rate.chart']
        for rec in self:
            if rec.state in (False, 'draft'):
                rec.rate_chart_id = RateChart._find_chart(rec.product_id, rec.partner_id)

    @api.depends('base_price', 'line_ids.adjustment_amount', 'line_ids.is_out_of_spec')
    def _compute_prices(self):
        for rec in self:
            adj = sum(rec.line_ids.mapped('adjustment_amount'))
            rec.total_adjustment = adj
            rec.final_price = max(rec.base_price + adj, 0.0)
            rec.has_rejection = any(rec.line_ids.mapped('is_out_of_spec'))

    def action_grade(self):
        # Gradings that still need readings: their parameters are added empty and the user is asked
        # to fill them in first. This is a notification, not an error, so the added lines are kept.
        needs_values = self.browse()
        added = self.env['fp.qc.parameter']
        for rec in self:
            if not rec.rate_chart_id:
                rec.rate_chart_id = self.env['intake.rate.chart']._find_chart(rec.product_id, rec.partner_id)
            if not rec.rate_chart_id:
                raise UserError(_('Please select a Rate Chart before grading.'))
            commands = [c for c in rec._chart_reading_commands() if c[0] == Command.CREATE]
            if commands:
                before = rec.line_ids.parameter_id
                rec.line_ids = commands
                added |= rec.line_ids.parameter_id - before
                needs_values |= rec
        if needs_values:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'type': 'warning',
                    'title': _('Enter the measured values'),
                    'message': _(
                        'Readings were added from the rate chart: %(params)s. '
                        'Enter the measured values, then press Grade again.',
                        params=', '.join(added.mapped('display_name')),
                    ),
                    'sticky': False,
                    'next': {'type': 'ir.actions.act_window_close'},
                },
            }
        for rec in self:
            for line in rec.line_ids:
                rule = rec.rate_chart_id.parameter_ids.line_ids.filtered(
                    lambda r: r.parameter_id == line.parameter_id
                    and r.min_value <= line.measured_value <= r.max_value
                )[:1]
                if rule:
                    if rule.is_reject_range:
                        adj = 0.0  # a rejected reading is never priced
                    elif rule.adjustment_type == 'percentage':
                        adj = rec.base_price * (rule.adjustment_value / 100.0)
                    else:
                        adj = rule.adjustment_value
                    line.write({
                        'matched_rule_id': rule.id,
                        'adjustment_amount': adj,
                        'is_out_of_spec': rule.is_reject_range,
                    })
                else:
                    line.write({
                        'matched_rule_id': False,
                        'adjustment_amount': 0.0,
                        'is_out_of_spec': False,
                    })
            rec.state = 'graded'

    def _check_can_decide(self):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only Gate Managers can approve or reject an Intake Grading.'))

    def _check_completeness(self):
        """Every reading must match a rule and every chart parameter must be measured."""
        self.ensure_one()
        unmatched = self.line_ids.filtered(lambda l: not l.matched_rule_id)
        if unmatched:
            raise UserError(_(
                'Grading %(name)s has readings with no matching rule in the rate chart: %(params)s. '
                'Fix the chart ranges or the reading before approving.',
                name=self.name,
                params=', '.join('%s = %s' % (l.parameter_id.display_name, l.measured_value) for l in unmatched),
            ))
        missing = [
            parameter.display_name
            for parameter in self.rate_chart_id.parameter_ids.parameter_id - self.line_ids.parameter_id
        ]
        if missing:
            raise UserError(_(
                'Grading %(name)s is missing readings for: %(params)s.',
                name=self.name, params=', '.join(missing),
            ))

    def _apply_po_price(self):
        """Write final_price on the PO lines of this product, saving the originals."""
        self.ensure_one()
        if not self.purchase_id:
            return
        if self.purchase_id.state == 'cancel':
            raise UserError(_('Purchase Order %s is cancelled; its price cannot be updated.') % self.purchase_id.name)
        po_lines = self.purchase_id.order_line.filtered(lambda l: l.product_id == self.product_id)
        for po_line in po_lines:
            if po_line.qty_invoiced:
                raise UserError(_(
                    'PO line %(line)s on %(po)s is already (partly) invoiced; its price cannot be changed.',
                    line=po_line.display_name, po=self.purchase_id.name,
                ))
            if po_line.price_unit != self.base_price:
                raise UserError(_(
                    'PO line %(line)s price (%(price)s) differs from the grading base price (%(base)s). '
                    'It was changed or already adjusted by another grading. '
                    'Reset the other grading or update the base price, then grade again.',
                    line=po_line.display_name, price=po_line.price_unit, base=self.base_price,
                ))
        hooks = self.env['arrival.hooks']
        backup = {}
        for po_line in po_lines:
            old_price = po_line.price_unit
            backup[str(po_line.id)] = old_price
            if old_price != self.final_price:
                po_line.price_unit = self.final_price
                hooks.log_change(
                    self.purchase_id,
                    field=f'order_line[{self.product_id.display_name}].price_unit',
                    old=old_price,
                    new=self.final_price,
                    reason=_('Quality-adjusted price from Intake Grading %s') % self.name,
                )
        self.price_backup = json.dumps(backup)

    def _restore_po_price(self):
        hooks = self.env['arrival.hooks']
        for rec in self.filtered('price_backup'):
            backup = json.loads(rec.price_backup)
            for line_id, old_price in backup.items():
                po_line = self.env['purchase.order.line'].browse(int(line_id)).exists()
                if not po_line or po_line.price_unit == old_price:
                    continue
                if po_line.qty_invoiced:
                    raise UserError(_(
                        'PO line %s is already invoiced; the original price cannot be restored.'
                    ) % po_line.display_name)
                current = po_line.price_unit
                po_line.price_unit = old_price
                hooks.log_change(
                    po_line.order_id,
                    field=f'order_line[{rec.product_id.display_name}].price_unit',
                    old=current,
                    new=old_price,
                    reason=_('Price restored: Intake Grading %s was reverted') % rec.name,
                )
            rec.price_backup = False

    def action_approve(self):
        self._check_can_decide()
        for rec in self:
            if rec.state not in ('graded', 'draft'):
                continue
            rec.action_grade()
            if rec.has_rejection:
                raise UserError(_(
                    'Grading %s has out-of-spec readings in a reject range and cannot be approved. '
                    'Please reject it instead.'
                ) % rec.name)
            rec._check_completeness()
            rec._apply_po_price()
            rec.state = 'approved'

    def action_reject(self):
        self._check_can_decide()
        for rec in self:
            rec._restore_po_price()
            rec.state = 'rejected'
            self.env['arrival.ncr'].sudo().create({
                'gate_entry_id': rec.picking_id.gate_entry_ids[:1].id if rec.picking_id and rec.picking_id.gate_entry_ids else False,
                'reason': _('Intake Grading %s rejected for %s (out of specification).') % (
                    rec.name, rec.product_id.display_name
                ),
            })

    def _retest_note(self):
        """Chatter note with the readings and result about to be replaced by a retest."""
        self.ensure_one()
        rows = Markup('').join(
            Markup('<li>%s: %g &rarr; %s</li>') % (
                line.parameter_id.display_name,
                line.measured_value,
                _('Reject') if line.is_out_of_spec
                else (_('Adjustment %+.2f') % line.adjustment_amount if line.matched_rule_id else _('Not graded')),
            )
            for line in self.line_ids
        )
        return Markup('<p>%s</p><ul>%s</ul>') % (
            escape(_('Retest requested. Previous result (%(state)s), final price %(price).2f:',
                     state=dict(self._fields['state']._description_selection(self.env)).get(self.state),
                     price=self.final_price)),
            rows,
        )

    def action_retest(self):
        self._check_can_decide()
        for rec in self:
            rec.message_post(body=rec._retest_note())
        self._restore_po_price()
        self.mapped('line_ids').write({
            'matched_rule_id': False,
            'adjustment_amount': 0.0,
            'is_out_of_spec': False,
        })
        self.write({'state': 'draft'})


class IntakeGradingLine(models.Model):
    _name = 'intake.grading.line'
    _description = 'Intake Grading Reading'
    _order = 'id'

    grading_id = fields.Many2one(
        comodel_name='intake.grading',
        string='Intake Grading',
        required=True,
        ondelete='cascade',
    )
    parameter_id = fields.Many2one(
        comodel_name='fp.qc.parameter',
        string='Parameter',
        domain=[('is_vehicle_inspection', '=', False), ('is_livestock_check', '=', False)],
        required=True,
        ondelete='restrict',
    )
    measured_value = fields.Float(string='Measured Value', required=True, default=0.0)
    matched_rule_id = fields.Many2one(
        comodel_name='intake.rate.chart.line',
        string='Matched Rule',
        readonly=True,
    )
    adjustment_amount = fields.Float(
        string='Price Adjustment',
        digits='Product Price',
        readonly=True,
        default=0.0,
    )
    is_out_of_spec = fields.Boolean(
        string='Out of Spec (Reject)',
        readonly=True,
        default=False,
    )
