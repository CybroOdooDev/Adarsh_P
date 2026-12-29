# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class FpHoldReason(models.Model):
    _name = 'fp.hold.reason'
    _inherit = ['fp.master']
    _description = 'Hold Reason'
    _fp_audit_fields = ('name', 'code', 'active', 'creates_ncr', 'creates_capa', 'release_rule')

    creates_ncr = fields.Boolean(
        string='Creates an NCR', help="A hold with this reason opens a non-conformance report automatically.",
    )
    creates_capa = fields.Boolean(
        string='Creates a CAPA',
        help="A record held with this reason (a failed vehicle inspection, a water test, an environmental "
             "monitoring sample...) opens a CAPA together with its NCR. A CAPA needs an NCR, so tick "
             "Creates an NCR as well.",
    )
    release_rule = fields.Selection(
        [('manual', 'QA decision'), ('date', 'Release date')], default='manual', required=True,
    )

    _code_uniq = models.Constraint('unique(code)', "The hold reason code must be unique.")

    @api.onchange('creates_ncr')
    def _onchange_creates_ncr(self):
        if not self.creates_ncr:
            self.creates_capa = False  # a CAPA needs an NCR

    def write(self, vals):
        if vals.get('creates_ncr') is False:
            vals = dict(vals, creates_capa=False)
        return super().write(vals)

    @api.constrains('creates_ncr', 'creates_capa')
    def _check_capa_needs_ncr(self):
        for reason in self:
            if reason.creates_capa and not reason.creates_ncr:
                raise ValidationError(self.env._("A reason that creates a CAPA must create an NCR as well."))
