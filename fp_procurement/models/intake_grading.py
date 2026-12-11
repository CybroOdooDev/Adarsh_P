from odoo import _, api, fields, models
from odoo.exceptions import UserError


class IntakeRateChart(models.Model):
    _name = 'intake.rate.chart'
    _description = 'Raw Material Intake Quality Rate Chart'
    _order = 'id desc'

    name = fields.Char(string='Chart Name', required=True)
    active = fields.Boolean(default=True)
    product_id = fields.Many2one(
        comodel_name='product.product',
        string='Raw Material',
        required=True,
    )
    partner_id = fields.Many2one(
        comodel_name='res.partner',
        string='Vendor',
        help='Optional: leave empty to apply to all vendors for this raw material.',
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        default=lambda self: self.env.company,
        required=True,
    )
    line_ids = fields.One2many(
        comodel_name='intake.rate.chart.line',
        inverse_name='chart_id',
        string='Quality Rules',
    )

    @api.model
    def _find_chart(self, product, partner=False):
        if not product:
            return self.browse()
        if partner:
            chart = self.search([
                ('product_id', '=', product.id),
                ('partner_id', '=', partner.id),
                ('active', '=', True),
            ], limit=1)
            if chart:
                return chart
        return self.search([
            ('product_id', '=', product.id),
            ('partner_id', '=', False),
            ('active', '=', True),
        ], limit=1)


class IntakeRateChartLine(models.Model):
    _name = 'intake.rate.chart.line'
    _description = 'Intake Rate Chart Rule'
    _order = 'parameter_name, min_value, id'

    chart_id = fields.Many2one(
        comodel_name='intake.rate.chart',
        string='Rate Chart',
        required=True,
        ondelete='cascade',
    )
    parameter_name = fields.Char(string='Parameter', required=True)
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
        tracking=True,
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
        return super().create(vals_list)

    @api.onchange('product_id', 'partner_id')
    def _onchange_product_partner(self):
        for rec in self:
            if rec.product_id and not rec.rate_chart_id:
                rec.rate_chart_id = self.env['intake.rate.chart']._find_chart(rec.product_id, rec.partner_id)

    @api.depends('base_price', 'line_ids.adjustment_amount', 'line_ids.is_out_of_spec')
    def _compute_prices(self):
        for rec in self:
            adj = sum(rec.line_ids.mapped('adjustment_amount'))
            rec.total_adjustment = adj
            rec.final_price = rec.base_price + adj
            rec.has_rejection = any(rec.line_ids.mapped('is_out_of_spec'))

    def action_grade(self):
        for rec in self:
            if not rec.rate_chart_id:
                rec.rate_chart_id = self.env['intake.rate.chart']._find_chart(rec.product_id, rec.partner_id)
            if not rec.rate_chart_id:
                raise UserError(_('Please select a Rate Chart before grading.'))
            for line in rec.line_ids:
                rule = rec.rate_chart_id.line_ids.filtered(
                    lambda r: r.parameter_name.strip().lower() == (line.parameter_name or '').strip().lower()
                    and r.min_value <= line.measured_value <= r.max_value
                )[:1]
                if rule:
                    if rule.adjustment_type == 'percentage':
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

    def action_approve(self):
        hooks = self.env['arrival.hooks']
        for rec in self:
            if rec.state not in ('graded', 'draft'):
                continue
            if rec.state == 'draft':
                rec.action_grade()
            if rec.has_rejection:
                raise UserError(_(
                    'Grading %s has out-of-spec readings in a reject range and cannot be approved. '
                    'Please reject it instead.'
                ) % rec.name)
            if rec.purchase_id:
                po_lines = rec.purchase_id.order_line.filtered(lambda l: l.product_id == rec.product_id)
                for po_line in po_lines:
                    old_price = po_line.price_unit
                    if old_price != rec.final_price:
                        po_line.price_unit = rec.final_price
                        hooks.log_change(
                            rec.purchase_id,
                            field=f'order_line[{rec.product_id.display_name}].price_unit',
                            old=old_price,
                            new=rec.final_price,
                            reason=_('Quality-adjusted price from Intake Grading %s') % rec.name,
                        )
            rec.state = 'approved'

    def action_reject(self):
        for rec in self:
            rec.state = 'rejected'
            self.env['arrival.ncr'].sudo().create({
                'gate_entry_id': rec.picking_id.gate_entry_ids[:1].id if rec.picking_id and rec.picking_id.gate_entry_ids else False,
                'reason': _('Intake Grading %s rejected for %s (out of specification).') % (
                    rec.name, rec.product_id.display_name
                ),
            })

    def action_reset_draft(self):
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
    parameter_name = fields.Char(string='Parameter', required=True)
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
