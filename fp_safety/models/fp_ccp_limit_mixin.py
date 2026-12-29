# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class FpCcpLimitMixin(models.AbstractModel):
    """Critical limit of a CCP.

    Limits are stored in the base unit of the parameter (Celsius, kilogram) and
    shown and edited in the company unit through the ``*_display`` fields, so
    every module rounds and converts the same way (``fp.unit``).
    """

    _name = 'fp.ccp.limit.mixin'
    _description = 'CCP Critical Limit'

    parameter_id = fields.Many2one('fp.qc.parameter', string='Parameter', index=True)
    quantity_kind = fields.Selection(related='parameter_id.quantity_kind')
    limit_type = fields.Selection(
        [('min', 'At least'), ('max', 'At most'), ('range', 'Between')],
        string='Limit type', required=True,
    )
    min_limit = fields.Float(string='Minimum (base unit)', help="Stored in Celsius or kilogram.")
    max_limit = fields.Float(string='Maximum (base unit)', help="Stored in Celsius or kilogram.")
    min_limit_display = fields.Float(
        string='Minimum', compute='_compute_limit_display', inverse='_inverse_min_limit_display', digits=(16, 2))
    max_limit_display = fields.Float(
        string='Maximum', compute='_compute_limit_display', inverse='_inverse_max_limit_display', digits=(16, 2))
    limit_unit_label = fields.Char(string='Unit', compute='_compute_limit_display')
    limit_text = fields.Char(string='Critical limit', compute='_compute_limit_display')

    @api.depends('min_limit', 'max_limit', 'limit_type', 'quantity_kind', 'parameter_id.uom_name')
    @api.depends_context('company')
    def _compute_limit_display(self):
        unit = self.env['fp.unit']
        for rec in self:
            kind = rec.quantity_kind
            rec.min_limit_display = unit.to_display(kind, rec.min_limit)
            rec.max_limit_display = unit.to_display(kind, rec.max_limit)
            label = unit.unit_label(kind) or rec.parameter_id.uom_name or ''
            rec.limit_unit_label = label
            low = "%.2f %s" % (rec.min_limit_display, label)
            high = "%.2f %s" % (rec.max_limit_display, label)
            if rec.limit_type == 'min':
                rec.limit_text = "\N{GREATER-THAN OR EQUAL TO} %s" % low
            elif rec.limit_type == 'max':
                rec.limit_text = "\N{LESS-THAN OR EQUAL TO} %s" % high
            else:
                rec.limit_text = "%s \N{EN DASH} %s" % (low, high)

    def _inverse_min_limit_display(self):
        unit = self.env['fp.unit']
        for rec in self:
            rec.min_limit = unit.from_display(rec.quantity_kind, rec.min_limit_display)

    def _inverse_max_limit_display(self):
        unit = self.env['fp.unit']
        for rec in self:
            rec.max_limit = unit.from_display(rec.quantity_kind, rec.max_limit_display)

    @api.constrains('limit_type', 'min_limit', 'max_limit')
    def _check_limits(self):
        for rec in self:
            if rec.limit_type == 'range' and rec.min_limit > rec.max_limit:
                raise ValidationError(self.env._("The minimum limit cannot be above the maximum limit."))

    def fp_limit_ok(self, value):
        """True when ``value`` (in the base unit) respects the critical limit."""
        self.ensure_one()
        if self.limit_type in ('min', 'range') and value < self.min_limit:
            return False
        if self.limit_type in ('max', 'range') and value > self.max_limit:
            return False
        return True
