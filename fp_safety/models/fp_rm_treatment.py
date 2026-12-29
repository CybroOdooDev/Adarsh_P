# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpRmTreatment(models.Model):
    """A treatment given to a raw material lot before use: washing, sanitising, steam, irradiation,
    fumigation, thawing and so on. Each controlled parameter is recorded against its limit; a
    parameter out of limit holds the lot and opens an NCR with a corrective action."""

    _name = 'fp.rm.treatment'
    _inherit = ['fp.prp.mixin']
    _description = 'Raw Material Treatment Record'
    _fp_audit_fields = ('treatment_type', 'lot_id', 'agent', 'quantity')
    _fp_sequence = 'fp.rm.treatment'

    treatment_type = fields.Selection([
        ('washing', 'Washing'), ('sanitising', 'Sanitising / chlorine dip'), ('steam', 'Steam treatment'),
        ('irradiation', 'Irradiation'), ('fumigation', 'Fumigation'), ('thawing', 'Thawing'),
        ('sorting', 'Sorting / trimming'), ('cooling', 'Chilling / freezing'), ('other', 'Other'),
    ], string='Treatment', required=True, default='washing', tracking=True)
    product_id = fields.Many2one(
        'product.product', string='Raw material', required=True, index=True,
        domain="[('stock_quant_ids.location_id.usage', '=', 'internal'), "
               "('stock_quant_ids.location_id.warehouse_id', '=', plant_id), ('stock_quant_ids.quantity', '>', 0)]")
    lot_id = fields.Many2one(
        'stock.lot', string='Lot', required=True, index=True, check_company=True,
        domain="[('product_id', '=', product_id), ('quant_ids.location_id.usage', '=', 'internal'), "
               "('quant_ids.location_id.warehouse_id', '=', plant_id), ('quant_ids.quantity', '>', 0)]")
    quantity = fields.Float(digits='Product Unit', help="Quantity treated.")
    agent = fields.Char(string='Treatment agent', help="Chemical, gas or medium used, if any.")
    line_ids = fields.One2many('fp.rm.treatment.line', 'treatment_id', string='Parameters', copy=True)
    result_state = fields.Selection(
        [('pass', 'Within limits'), ('fail', 'Out of limit')], compute='_compute_result_state', store=True,
        index=True)

    capa_count = fields.Integer(compute='_compute_capa_count')

    @api.depends('ncr_id.capa_ids')
    def _compute_capa_count(self):
        for rec in self:
            rec.capa_count = len(rec.ncr_id.sudo().capa_ids)

    def copy(self, default=None):
        """A copy is a new record: a failed parameter raises its finding when it is signed."""
        return super(FpRmTreatment, self.with_context(fp_skip_finding=True)).copy(default)

    @api.onchange('lot_id')
    def _onchange_lot_id(self):
        """Fill the raw material and the quantity in stock of the lot in the plant."""
        if not self.lot_id:
            return
        self.product_id = self.lot_id.product_id
        quants = self.env['stock.quant'].search([
            ('lot_id', '=', self.lot_id.id), ('location_id.usage', '=', 'internal'),
            ('location_id.warehouse_id', '=', self.plant_id.id)])
        self.quantity = sum(quants.mapped('quantity'))

    def action_view_capa(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_capa')
        action['domain'] = [('ncr_id', '=', self.ncr_id.id)]
        action['context'] = {'default_ncr_id': self.ncr_id.id, 'default_source': 'ncr'}
        return action

    def action_view_ncr(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.ncr', 'res_id': self.ncr_id.id,
                'view_mode': 'form', 'views': [(False, 'form')]}

    def action_view_hold(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.hold', 'res_id': self.hold_id.id,
                'view_mode': 'form', 'views': [(False, 'form')]}

    @api.depends('line_ids.state')
    def _compute_result_state(self):
        for rec in self:
            rec.result_state = 'fail' if 'fail' in rec.line_ids.mapped('state') else 'pass'

    @api.onchange('product_id', 'plant_id')
    def _onchange_product_id(self):
        """Keep only a raw material, and a lot of it, that is in stock in the plant's warehouse."""
        quants = self.env['stock.quant'].search([
            ('location_id.usage', '=', 'internal'), ('location_id.warehouse_id', '=', self.plant_id.id),
            ('quantity', '>', 0)]) if self.plant_id else self.env['stock.quant']
        if self.product_id and self.plant_id and self.product_id not in quants.product_id:
            self.product_id = False
        if self.lot_id and (self.lot_id.product_id != self.product_id or not self.lot_id.quant_ids.filtered(
                lambda q: q.location_id.usage == 'internal' and q.quantity > 0
                and q.location_id.warehouse_id == self.plant_id)):
            self.lot_id = False

    @api.constrains('lot_id', 'product_id')
    def _check_lot_product(self):
        for rec in self:
            if rec.lot_id.product_id != rec.product_id:
                raise UserError(self.env._("The lot does not belong to the raw material."))

    def action_sign(self):
        """A parameter edited after saving can still be a failure: raise it before signing."""
        for rec in self.filtered(lambda r: r.state == 'draft' and r.result_state == 'fail' and not r.ncr_id):
            rec._fp_raise_finding()
        return super().action_sign()

    # ----- prerequisite register hooks ------------------------------------
    def _fp_is_finding(self):
        return self.result_state == 'fail'

    def _fp_finding_note(self):
        failed = self.line_ids.filtered(lambda l: l.state == 'fail')
        return self.env._(
            "%(treatment)s of %(product)s lot %(lot)s is out of limit (%(name)s): %(params)s.",
            treatment=dict(self._fields['treatment_type'].selection).get(self.treatment_type, ''),
            product=self.product_id.display_name, lot=self.lot_id.name, name=self.name,
            params=', '.join("%s %s" % (l.name, l.actual) for l in failed))

    def _fp_hold_reason(self):
        return 'rm_treatment_failed'

    def _fp_lot(self):
        return self.lot_id

    def _fp_severity(self):
        return 'critical' if self.treatment_type in ('irradiation', 'fumigation', 'sanitising') else 'major'

    def _fp_alert_code(self):
        return 'prp_rm_treatment_failed'

    def _fp_action_text(self):
        return self.env._("Keep the lot on hold, decide on re-treatment or rejection, and fix the cause.")


class FpRmTreatmentParameter(models.Model):
    """Controlled parameter of a treatment (temperature, contact time, concentration, dose...)
    with its unit and default limits, picked on the treatment record."""

    _name = 'fp.rm.treatment.parameter'
    _description = 'Raw Material Treatment Parameter Master'
    _order = 'name'

    name = fields.Char('Parameter', required=True, translate=True,
                       help="Temperature, contact time, concentration, dose...")
    unit = fields.Char()
    min_limit = fields.Float('Default minimum', digits=(16, 3))
    max_limit = fields.Float('Default maximum', digits=(16, 3))
    active = fields.Boolean(default=True)

    _name_uniq = models.Constraint('unique(name)', 'This parameter already exists.')


class FpRmTreatmentLine(models.Model):
    _name = 'fp.rm.treatment.line'
    _description = 'Raw Material Treatment Parameter'
    _order = 'treatment_id, sequence, id'

    treatment_id = fields.Many2one('fp.rm.treatment', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    parameter_id = fields.Many2one('fp.rm.treatment.parameter', string='Parameter', index=True)
    name = fields.Char(
        'Parameter name', compute='_compute_from_parameter', store=True, readonly=False, required=True)
    unit = fields.Char(compute='_compute_from_parameter', store=True, readonly=False)
    min_limit = fields.Float(digits=(16, 3), compute='_compute_from_parameter', store=True, readonly=False)
    max_limit = fields.Float(digits=(16, 3), compute='_compute_from_parameter', store=True, readonly=False)
    actual = fields.Float(digits=(16, 3), required=True)
    state = fields.Selection(
        [('pass', 'Within limit'), ('fail', 'Out of limit')], compute='_compute_state', store=True)

    @api.depends('parameter_id')
    def _compute_from_parameter(self):
        for line in self.filtered('parameter_id'):
            line.name = line.parameter_id.name
            line.unit = line.parameter_id.unit
            line.min_limit = line.parameter_id.min_limit
            line.max_limit = line.parameter_id.max_limit

    @api.depends('actual', 'min_limit', 'max_limit')
    def _compute_state(self):
        for line in self:
            low = line.min_limit and line.actual < line.min_limit
            high = line.max_limit and line.actual > line.max_limit
            line.state = 'fail' if (low or high) else 'pass'

    @api.constrains('min_limit', 'max_limit')
    def _check_limits(self):
        for line in self:
            if line.max_limit and line.min_limit > line.max_limit:
                raise UserError(self.env._("The lower limit of %s cannot be above its upper limit.", line.name))

    def _check_unsigned(self):
        if self.env.context.get('fp_prp_internal'):
            return
        if self.treatment_id.filtered(lambda t: t.state == 'signed'):
            raise UserError(self.env._("A signed treatment record cannot be changed."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('parameter_id') and not vals.get('name'):
                param = self.env['fp.rm.treatment.parameter'].browse(vals['parameter_id'])
                vals.setdefault('unit', param.unit)
                vals.setdefault('min_limit', param.min_limit)
                vals.setdefault('max_limit', param.max_limit)
                vals['name'] = param.name
        lines = super().create(vals_list)
        lines._check_unsigned()
        return lines

    def write(self, vals):
        self._check_unsigned()
        return super().write(vals)

    def unlink(self):
        self._check_unsigned()
        return super().unlink()
