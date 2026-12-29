# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .fp_quality_spec import SPEC_TYPES, TEST_TYPES

CHECK_TYPES = SPEC_TYPES  # configured on the specification


class FpQualityTestTemplate(models.Model):
    _name = 'fp.quality.test.template'
    _description = 'QC Template'
    _inherit = ['mail.thread']
    _order = 'name'

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True)
    check_type = fields.Selection(
        CHECK_TYPES, required=True, compute='_compute_check_type', store=True, precompute=True,
        readonly=False, tracking=True,
        help="The type of the specification the template was created from, so choose the type on the "
             "specification.")
    stage = fields.Char(help="Process stage this template applies to (mix, cook, cool, fill, pack...).")
    spec_id = fields.Many2one(
        'fp.quality.spec', string='Specification', domain="[('state', '=', 'approved')]")
    product_id = fields.Many2one(
        'product.product', string='Product', compute='_compute_product_id', store=True, readonly=False,
        index='btree_not_null',
        help="The product this template tests. It follows the product of the specification the template "
             "was created from, so choose the product on the specification.")
    blocking = fields.Boolean(
        default=True,
        help="Blocking checks must pass before the receipt can be validated.")
    auto_create_lot = fields.Boolean(
        string='Create Lot on Confirm', default=True,
        help="When the receipt is confirmed, create a lot for lot-tracked products that have none "
             "yet, so the check shows it straight away. Receipt lines can still be changed to "
             "the supplier's lot number before the check is validated.")
    release_on_pass = fields.Boolean(
        string='Release Lot on Pass', default=True,
        help="When every check of a quarantined lot passes the lot is released automatically.")
    line_ids = fields.One2many('fp.quality.test.line', 'template_id', string='Tests', copy=True)
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company)
    note = fields.Html()

    def action_load_from_spec(self):
        """Replace the template lines with the parameters of its specification."""
        for template in self:
            if not template.spec_id:
                continue
            template.line_ids = [(5, 0, 0)] + [
                (0, 0, vals) for vals in template.spec_id._get_test_line_values()]

    @api.depends('spec_id.spec_type')
    def _compute_check_type(self):
        """A template made from a specification has the type of that specification."""
        for template in self:
            template.check_type = template.spec_id.spec_type or template.check_type or 'receipt'

    @api.depends('spec_id.product_id')
    def _compute_product_id(self):
        """A template made from a specification follows the product of that specification."""
        for template in self:
            if template.spec_id:
                template.product_id = template.spec_id.product_id
            elif not template.product_id:
                template.product_id = False

    @api.model
    def _find_for(self, product, check_type):
        """Template of a product: its own one, else the one without product, which is for every matching product.
        If several match, the most recently created one wins. A template of another product is never used, and an
        approved specification of the product itself goes before the template without product."""
        if not product:
            return self.browse()
        templates = self.search(
            [('check_type', '=', check_type), ('product_id', 'in', product.ids + [False])], order='id desc')
        own = templates.filtered('product_id')[:1]
        if own or self.env['fp.quality.spec'].sudo()._find_approved(product, check_type).line_ids:
            return own
        return templates.filtered(lambda t: t.line_ids and t._fp_covers(product))[:1]

    def _fp_covers(self, product):
        """Tell whether this template without product is meant for the product: the products its specification
        type can be made for."""
        self.ensure_one()
        tmpl = product.product_tmpl_id
        if self.spec_id.spec_type == 'receipt':
            return tmpl.fp_is_ingredient
        return True


class FpQualityTestLine(models.Model):
    _name = 'fp.quality.test.line'
    _description = 'QC Test Template Line'
    _order = 'sequence, id'

    template_id = fields.Many2one('fp.quality.test.template', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    parameter_id = fields.Many2one('fp.qc.parameter', string='QC Parameter')
    name = fields.Char('Parameter', required=True, copy=True)
    test_type = fields.Selection(TEST_TYPES, required=True, default='numeric')
    method = fields.Char('Test Method')
    unit = fields.Char()
    has_min = fields.Boolean('Lower Limit', default=True)
    min_value = fields.Float('Min', digits=(16, 4))
    has_max = fields.Boolean('Upper Limit', default=True)
    max_value = fields.Float('Max', digits=(16, 4))
    defect_class = fields.Selection(
        [('critical', 'Critical'), ('major', 'Major'), ('minor', 'Minor')],
        string='Defect Class', default='major', required=True,
        help="Severity of a failure of this parameter. The worst failed class sets the NCR severity.")

    @api.onchange('parameter_id')
    def _onchange_parameter_id(self):
        """Take the name and unit of the chosen QC parameter."""
        if self.parameter_id:
            self.name = self.parameter_id.name
            self.unit = self.unit or self.parameter_id.uom_name

    @api.constrains('has_min', 'has_max', 'min_value', 'max_value', 'test_type')
    def _check_limits(self):
        """A numeric parameter needs a range: at least one limit, and a minimum not above the maximum."""
        for line in self:
            if line.test_type != 'numeric':
                continue
            if not (line.has_min or line.has_max):
                raise ValidationError(self.env._(
                    "Parameter '%s' is numeric: set a lower limit, an upper limit or both.", line.name))
            if line.has_min and line.has_max and line.min_value > line.max_value:
                raise ValidationError(
                    self.env._("Parameter '%s': minimum is greater than maximum.", line.name))

    def _to_check_line_values(self):
        """Build the values of a check line from this template line."""
        self.ensure_one()
        return {
            'sequence': self.sequence,
            'parameter_id': self.parameter_id.id,
            'name': self.name,
            'test_type': self.test_type,
            'method': self.method,
            'unit': self.unit,
            'has_min': self.has_min,
            'min_value': self.min_value,
            'has_max': self.has_max,
            'max_value': self.max_value,
            'defect_class': self.defect_class,
        }
