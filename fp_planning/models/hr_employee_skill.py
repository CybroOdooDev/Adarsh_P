# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models


class HrEmployeeSkill(models.Model):
    _inherit = 'hr.employee.skill'

    fp_cert_status = fields.Selection([
        ('valid', 'Valid'),
        ('expiring_soon', 'Expiring Soon'),
        ('expired', 'Expired'),
    ], string='Certification Status', compute='_compute_fp_cert_status')

    @api.depends('valid_to', 'is_certification')
    def _compute_fp_cert_status(self):
        today = fields.Date.context_today(self)
        soon = today + timedelta(days=30)
        for rec in self:
            if not rec.valid_to:
                rec.fp_cert_status = 'valid'
            elif rec.valid_to < today:
                rec.fp_cert_status = 'expired'
            elif rec.valid_to <= soon:
                rec.fp_cert_status = 'expiring_soon'
            else:
                rec.fp_cert_status = 'valid'

