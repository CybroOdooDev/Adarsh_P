# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .fp_recipe_line import LOCKED_STATES


class FpRecipeStageParameter(models.Model):
    """Parameter target and limits on a process stage (a manufacturing operation), stored in fp_base unit
    (C, kg). The stages of a recipe version are the operations of its bill of materials."""

    _name = 'fp.recipe.stage.parameter'
    _description = 'Stage Parameter'
    _order = 'id'
    _rec_name = 'parameter_id'

    operation_id = fields.Many2one('mrp.routing.workcenter', string='Operation', required=True,
                                   ondelete='cascade', index=True)
    version_id = fields.Many2one(related='operation_id.fp_recipe_version_id', store=True, index=True)
    company_id = fields.Many2one('res.company', compute='_compute_company_id', store=True)
    parameter_id = fields.Many2one('fp.qc.parameter', string='Parameter', required=True)
    quantity_kind = fields.Selection(related='parameter_id.quantity_kind')
    unit_label = fields.Char(string='Unit', compute='_compute_unit_label')
    min_value = fields.Float(string='Min Limit (Base)')
    max_value = fields.Float(string='Max Limit (Base)')
    target_value = fields.Float(string='Target (Base)')
    display_min_value = fields.Float(
        string='Min Limit', compute='_compute_display_values', inverse='_inverse_display_min_value',
    )
    display_max_value = fields.Float(
        string='Max Limit', compute='_compute_display_values', inverse='_inverse_display_max_value',
    )
    display_target_value = fields.Float(
        string='Target', compute='_compute_display_values', inverse='_inverse_display_target_value',
    )
    is_ccp = fields.Boolean(string='CCP')

    @api.depends('operation_id.bom_id.company_id')
    def _compute_company_id(self):
        for rec in self:
            rec.company_id = rec.operation_id.bom_id.company_id

    @api.depends('parameter_id', 'company_id.fp_unit_system', 'company_id.fp_temperature_unit')
    def _compute_unit_label(self):
        fp_unit = self.env['fp.unit']
        for rec in self:
            company = rec.company_id or self.env.company
            if rec.quantity_kind in ('temperature', 'weight'):
                rec.unit_label = fp_unit.unit_label(rec.quantity_kind, company)
            else:
                rec.unit_label = rec.parameter_id.uom_name or ''

    @api.depends('min_value', 'max_value', 'target_value', 'quantity_kind',
                 'company_id.fp_unit_system', 'company_id.fp_temperature_unit')
    def _compute_display_values(self):
        fp_unit = self.env['fp.unit']
        for rec in self:
            company = rec.company_id or self.env.company
            rec.display_min_value = fp_unit.to_display(rec.quantity_kind, rec.min_value, company)
            rec.display_max_value = fp_unit.to_display(rec.quantity_kind, rec.max_value, company)
            rec.display_target_value = fp_unit.to_display(rec.quantity_kind, rec.target_value, company)

    def _inverse_display_min_value(self):
        fp_unit = self.env['fp.unit']
        for rec in self:
            rec.min_value = fp_unit.from_display(rec.quantity_kind, rec.display_min_value, rec.company_id or self.env.company)

    def _inverse_display_max_value(self):
        fp_unit = self.env['fp.unit']
        for rec in self:
            rec.max_value = fp_unit.from_display(rec.quantity_kind, rec.display_max_value, rec.company_id or self.env.company)

    def _inverse_display_target_value(self):
        fp_unit = self.env['fp.unit']
        for rec in self:
            rec.target_value = fp_unit.from_display(rec.quantity_kind, rec.display_target_value, rec.company_id or self.env.company)

    def _check_version_editable(self, operations):
        if self.env.context.get('fp_version_system_update') or self.env.context.get('install_mode'):
            return
        for version in operations.fp_recipe_version_id:
            if version.state in LOCKED_STATES:
                raise UserError(self.env._(
                    "Recipe version %s is %s and stage parameters cannot be edited.",
                    version.display_name, version.state,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        operation_ids = {vals['operation_id'] for vals in vals_list if vals.get('operation_id')}
        self._check_version_editable(self.env['mrp.routing.workcenter'].browse(operation_ids))
        return super().create(vals_list)

    def write(self, vals):
        self._check_version_editable(self.operation_id)
        return super().write(vals)

    def unlink(self):
        self._check_version_editable(self.operation_id)
        return super().unlink()
