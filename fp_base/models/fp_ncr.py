# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpNcr(models.Model):
    """Non-conformance report: what went wrong and what do we do. CAPA is raised
    from it; root-cause detail on QC checks lives in fp_quality."""

    _name = 'fp.ncr'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Non-Conformance Report'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_fields = ('severity', 'planned_deviation', 'hold_id')
    _fp_audit_state_field = 'state'

    name = fields.Char(required=True, copy=False, readonly=True, default='New')
    state = fields.Selection(
        [('open', 'Open'), ('review', 'Under review'), ('closed', 'Closed')],
        default='open', required=True, readonly=True, tracking=True, index=True,
    )
    description = fields.Text(required=True)
    source = fields.Char(help="Module or process that raised the NCR.")
    source_model = fields.Char()
    source_res_id = fields.Many2oneReference(model_field='source_model')
    lot_id = fields.Many2one('stock.lot', string='Lot', index='btree_not_null', check_company=True)
    hold_id = fields.Many2one('fp.hold', string='Hold', index='btree_not_null', ondelete='set null')
    hold_reason_id = fields.Many2one(related='hold_id.reason_id', string='Hold reason')
    severity = fields.Selection(
        [('minor', 'Minor'), ('major', 'Major'), ('critical', 'Critical')],
        default='minor', required=True, tracking=True,
    )
    planned_deviation = fields.Boolean(
        help="An approved deviation recorded before production (fp_batchrecord).",
    )
    plant_id = fields.Many2one('stock.warehouse', string='Plant', index='btree_not_null')
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)
    close_reason = fields.Text(readonly=True)
    closed_by = fields.Many2one('res.users', readonly=True)
    closed_date = fields.Datetime(readonly=True)
    capa_ids = fields.One2many('fp.capa', 'ncr_id', string='CAPA')
    capa_count = fields.Integer(compute='_compute_capa_count')
    qc_passed = fields.Boolean(
        compute='_compute_qc_passed', help="The QC check that raised this NCR has passed, so no CAPA is needed.")

    def _compute_qc_passed(self):
        """Flag the NCRs raised by a QC check that has since passed."""
        for ncr in self:
            check = ncr.source_model == 'fp.quality.check' and ncr.source_res_id \
                and self.env['fp.quality.check'].sudo().browse(ncr.source_res_id).exists()
            ncr.qc_passed = bool(check and check.state == 'pass')

    def _compute_capa_count(self):
        """Count the CAPAs raised from this NCR."""
        for ncr in self:
            ncr.capa_count = len(ncr.sudo().capa_ids)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.ncr') or 'New'
        return super().create(vals_list)

    def action_review(self):
        for ncr in self.filtered(lambda n: n.state == 'open'):
            ncr.state = 'review'
        return True

    def action_close(self, reason=None, hold_decision=None):
        """Close the NCR (Food Processing Manager, with a reason). Pass ``hold_decision``
        (release or reject) to close the linked hold in the same step."""
        if not (self.env.su or self.env.user.has_group('fp_base.group_fp_manager')):
            raise UserError(self.env._("Only a Food Processing Manager can close an NCR."))
        if not reason:
            raise UserError(self.env._("A reason is required to close an NCR."))
        for ncr in self.filtered(lambda n: n.state != 'closed'):
            if ncr.hold_id.state == 'open':
                if not hold_decision:
                    raise UserError(self.env._("Decide what happens to hold %s before closing.", ncr.hold_id.name))
                ncr.hold_id.action_close(hold_decision, reason)
            ncr.with_context(fp_reason=reason).write({
                'state': 'closed',
                'close_reason': reason,
                'closed_by': self.env.user.id,
                'closed_date': fields.Datetime.now(),
            })
        return True

    def _fp_create_capa(self):
        """Raise the CAPA of this NCR, carrying over its lot, product and description."""
        self.ensure_one()
        return self.env['fp.capa'].create({
            'title': self.name,
            'source': 'ncr', 'ncr_id': self.id, 'lot_id': self.lot_id.id,
            'product_id': self.lot_id.product_id.id,
            'description': self.description,
        })

    def _fp_complete_capa(self, vals):
        """The CAPA of a failed check, with its details, and the start of the NCR review. The hold may have opened
        the CAPA already: it is completed then, so that a failure never gets two."""
        self.ensure_one()
        capa = self.env['fp.capa'].sudo().search([('ncr_id', '=', self.id), ('state', '!=', 'cancel')], limit=1)
        if capa.check_id:
            return capa
        vals = {'title': self.name, 'source': 'ncr', 'ncr_id': self.id, 'description': self.description,
                'responsible_id': self.env.user.id, **vals}
        if capa:
            capa.write(vals)
        else:
            capa = capa.create(vals)
        self.sudo().action_review()
        return capa

    def action_create_capa(self):
        """Open a CAPA raised from this NCR, carrying over its lot, product and description."""
        self.ensure_one()
        if self.qc_passed:
            raise UserError(self.env._("The QC check passed, so no CAPA is needed."))
        capa = self._fp_create_capa()
        return {
            'type': 'ir.actions.act_window', 'res_model': capa._name,
            'res_id': capa.id, 'view_mode': 'form',
        }

    def action_view_capa(self):
        """Open the CAPAs linked to this NCR."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_capa')
        action['domain'] = [('ncr_id', '=', self.id)]
        action['context'] = {'default_ncr_id': self.id, 'default_source': 'ncr'}
        return action
