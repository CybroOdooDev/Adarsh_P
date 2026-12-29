# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models

KG_PER_LB = 0.45359237


class FpUnit(models.AbstractModel):
    """Limits are stored in one base unit (Celsius, kilogram) and shown in the
    company unit. Conversions live here so every module rounds the same way."""

    _name = 'fp.unit'
    _description = 'Food Processing Unit Conversion'

    @api.model
    def temperature_to_display(self, value, company=None):
        company = company or self.env.company
        if company.fp_temperature_unit == 'f':
            return value * 9.0 / 5.0 + 32.0
        return value

    @api.model
    def temperature_from_display(self, value, company=None):
        company = company or self.env.company
        if company.fp_temperature_unit == 'f':
            return (value - 32.0) * 5.0 / 9.0
        return value

    @api.model
    def weight_to_display(self, value, company=None):
        company = company or self.env.company
        if company.fp_unit_system == 'imperial':
            return value / KG_PER_LB
        return value

    @api.model
    def weight_from_display(self, value, company=None):
        company = company or self.env.company
        if company.fp_unit_system == 'imperial':
            return value * KG_PER_LB
        return value

    @api.model
    def to_display(self, kind, value, company=None):
        converter = {
            'temperature': self.temperature_to_display,
            'weight': self.weight_to_display,
        }.get(kind)
        return converter(value, company) if converter else value

    @api.model
    def from_display(self, kind, value, company=None):
        converter = {
            'temperature': self.temperature_from_display,
            'weight': self.weight_from_display,
        }.get(kind)
        return converter(value, company) if converter else value

    @api.model
    def unit_label(self, kind, company=None):
        company = company or self.env.company
        if kind == 'temperature':
            return '\N{DEGREE SIGN}F' if company.fp_temperature_unit == 'f' else '\N{DEGREE SIGN}C'
        if kind == 'weight':
            return 'lb' if company.fp_unit_system == 'imperial' else 'kg'
        return ''
