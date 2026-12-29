# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

# The types are configured here. The QC templates, triggers and checks take them from the specification, so a
# module that adds a type to the specification adds the same one to them.
SPEC_TYPES = [
    ('receipt', 'Incoming Raw Material'),
    ('in_process', 'In-process'),
    ('finished', 'Finished Goods'),
]
TEST_TYPES = [
    ('numeric', 'Numeric (limits)'),
    ('pass_fail', 'Pass / Fail'),
    ('text', 'Text / Observation'),
]


class FpQualitySpec(models.Model):
    _name = 'fp.quality.spec'
    _description = 'Specification'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'product_id, version desc'
    _fp_audit_fields = ('title', 'version', 'shelf_life_days')
    _fp_audit_state_field = 'state'

    name = fields.Char('Reference', default='New', readonly=True, copy=False)
    title = fields.Char(required=True, tracking=True)
    spec_type = fields.Selection(SPEC_TYPES, string='Specification Type', tracking=True)
    product_id = fields.Many2one(
        'product.product', required=True, tracking=True,
        domain="['|', ('product_tmpl_id.fp_is_food', '=', True), ('product_tmpl_id.fp_is_ingredient', '=', True)]",
        help="The food or ingredient product this specification applies to.")
    template_count = fields.Integer(compute='_compute_template_count', string='QC Templates')
    version = fields.Integer(default=1, readonly=True, copy=False, tracking=True)
    previous_spec_id = fields.Many2one('fp.quality.spec', readonly=True, copy=False)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('approved', 'Approved'),
        ('obsolete', 'Obsolete'),
    ], default='draft', tracking=True, copy=False)
    approved_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    approved_date = fields.Datetime(readonly=True, copy=False)
    shelf_life_days = fields.Integer(
        'Shelf Life (days)',
        help="Copied from the product when the product is chosen. Apply Shelf Life sets it back on the product.")
    storage_conditions = fields.Char()
    storage_class_id = fields.Many2one(
        'fp.storage.class', string='Storage Class',
        compute='_compute_storage_class_id', store=True,
        help="Storage class of the product; empty if none is set.")
    line_ids = fields.One2many('fp.quality.spec.line', 'spec_id', string='Parameters', copy=True)
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company)
    note = fields.Html()

    @api.depends('product_id.product_tmpl_id.fp_storage_class_id')
    def _compute_storage_class_id(self):
        """Show the storage class of the product."""
        for spec in self:
            spec.storage_class_id = spec.product_id.product_tmpl_id.fp_storage_class_id

    def _same_scope_domain(self):
        """Domain of the other approved specifications of the same product and type."""
        self.ensure_one()
        return [
            ('id', '!=', self.id), ('state', '=', 'approved'),
            ('product_id', '=', self.product_id.id),
            ('spec_type', '=', self.spec_type)]

    @api.model
    def _find_approved(self, product, check_type=None):
        """Approved specification of a product.
        ``check_type`` (receipt / in_process / finished) keeps only the specifications of that type."""
        domain = [('state', '=', 'approved')]
        if check_type:
            domain.append(('spec_type', '=', check_type))
        return self.search(domain + [('product_id', '=', product.id)], limit=1)

    @api.model_create_multi
    def create(self, vals_list):
        """Create specifications with a reference that includes the version."""
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self._next_reference(vals.get('version') or 1)
            if not vals.get('shelf_life_days') and vals.get('product_id'):
                vals['shelf_life_days'] = self._product_shelf_life(vals['product_id'])
        return super().create(vals_list)

    @api.model
    def _product_shelf_life(self, product_id):
        """Shelf life in days configured on the product (0 when it has no expiry)."""
        product = self.env['product.product'].browse(product_id)
        return product.expiration_time if product.use_expiration_date else 0

    @api.onchange('product_id')
    def _onchange_product_id_shelf_life(self):
        """Take the shelf life of the chosen product."""
        if self.product_id:
            self.shelf_life_days = self._product_shelf_life(self.product_id.id)

    @api.model
    def _next_reference(self, version):
        """SPEC/V<version>/<nnnn>: every version has its own running number."""
        code = f'fp.quality.spec.v{version}'
        seq = self.env['ir.sequence'].sudo()
        if not seq.search_count([('code', '=', code)], limit=1):
            seq.create({
                'name': f'Specification V{version}', 'code': code,
                'prefix': f'SPEC/V{version}/', 'padding': 4,
            })
        return seq.next_by_code(code)

    @api.depends('name', 'version', 'title')
    def _compute_display_name(self):
        """Display name: reference and title."""
        for spec in self:
            spec.display_name = f"{spec.name} - {spec.title}"

    @api.constrains('state', 'product_id', 'spec_type')
    def _check_single_approved(self):
        """Only one approved specification is allowed per product and type."""
        for spec in self.filtered(lambda s: s.state == 'approved'):
            if self.search_count(spec._same_scope_domain()):
                raise ValidationError(self.env._(
                    "Only one approved specification per product and type is allowed."))

    def _get_test_line_values(self):
        """Build the values of test lines from the specification parameters."""
        self.ensure_one()
        return [{
            'sequence': l.sequence, 'parameter_id': l.parameter_id.id, 'name': l.name, 'test_type': l.test_type,
            'method': l.method, 'unit': l.unit, 'has_min': l.has_min,
            'min_value': l.min_value, 'has_max': l.has_max, 'max_value': l.max_value,
            'defect_class': l.defect_class,
        } for l in self.line_ids]

    def action_approve(self):
        """Approve the specification and make the previous approved one obsolete (QA Manager only)."""
        if not self.env.user.has_group('fp_base.group_fp_qa_manager'):
            raise UserError(self.env._("Only a QA Manager can approve a specification."))
        for spec in self:
            if not spec.line_ids:
                raise UserError(self.env._("Add at least one parameter before approving."))
            previous = self.search(spec._same_scope_domain())
            previous.write({'state': 'obsolete'})
            spec.write({
                'state': 'approved',
                'approved_by_id': self.env.user.id,
                'approved_date': fields.Datetime.now(),
            })

    def action_obsolete(self):
        """Make the specification obsolete."""
        self.write({'state': 'obsolete'})

    def action_reset_draft(self):
        """Set the specification back to draft."""
        self.write({'state': 'draft'})

    def action_new_version(self):
        """Copy the specification as the next draft version."""
        self.ensure_one()
        new = self.copy({
            'version': self.version + 1,
            'previous_spec_id': self.id,
            'name': self._next_reference(self.version + 1),
        })
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name,
            'res_id': new.id, 'view_mode': 'form',
        }

    def action_apply_shelf_life(self):
        """Set the product shelf life from the specification (QA Manager only)."""
        if not self.env.user.has_group('fp_base.group_fp_qa_manager'):
            raise UserError(self.env._("Only a QA Manager can change the product shelf life."))
        for spec in self.filtered('shelf_life_days'):
            spec.product_id.sudo().write({
                'use_expiration_date': True, 'expiration_time': spec.shelf_life_days})

    def _compute_template_count(self):
        counts = dict(self.env['fp.quality.test.template']._read_group(
            [('spec_id', 'in', self.ids)], ['spec_id'], ['__count']))
        for spec in self:
            spec.template_count = counts.get(spec, 0)

    def action_view_templates(self):
        """Open the QC templates made from this specification."""
        self.ensure_one()
        templates = self.env['fp.quality.test.template'].search([('spec_id', '=', self.id)])
        action = {
            'type': 'ir.actions.act_window', 'name': self.env._('QC Templates'),
            'res_model': 'fp.quality.test.template', 'context': {'default_spec_id': self.id},
        }
        if len(templates) == 1:
            return {**action, 'view_mode': 'form', 'res_id': templates.id}
        return {**action, 'view_mode': 'list,form', 'domain': [('spec_id', '=', self.id)]}

    def action_create_template(self):
        """Create a QC template from the specification lines."""
        self.ensure_one()
        if not self.spec_type:
            raise UserError(self.env._("Select a specification type first."))
        template = self.env['fp.quality.test.template'].create({
            'name': self.env._("QC - %s", self.display_name),
            'spec_id': self.id,  # gives the type and the product
            'line_ids': [(0, 0, v) for v in self._get_test_line_values()],
        })
        return {
            'type': 'ir.actions.act_window', 'res_model': template._name,
            'res_id': template.id, 'view_mode': 'form',
        }

    def unlink(self):
        """Refuse to delete an approved specification; make it obsolete."""
        if any(s.state == 'approved' for s in self):
            raise UserError(self.env._("Approved specifications cannot be deleted; make them obsolete."))
        return super().unlink()


class FpQualitySpecLine(models.Model):
    _name = 'fp.quality.spec.line'
    _description = 'Specification Parameter'
    _order = 'sequence, id'

    spec_id = fields.Many2one('fp.quality.spec', required=True, ondelete='cascade')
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

    def write(self, vals):
        """Write the line; only draft specifications can be changed."""
        if any(l.spec_id.state != 'draft' for l in self):
            raise UserError(self.env._("Approved specifications are locked; create a new version."))
        return super().write(vals)

    def unlink(self):
        """Delete the line; only draft specifications can be changed."""
        if any(l.spec_id.state != 'draft' for l in self):
            raise UserError(self.env._("Approved specifications are locked; create a new version."))
        return super().unlink()
