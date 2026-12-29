from odoo import _, api, fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    vendor_approved = fields.Boolean(
        string='Approved Vendor', readonly=True, copy=False, index=True,
        help='Set while the vendor has an approved, not expired vendor approval. Only approved vendors can be '
             'chosen on a gate entry.',
    )
    supplier_score = fields.Float(
        string='Supplier Score',
        digits=(5, 1),
        readonly=True,
        copy=False,
        help='Total of the latest confirmed scorecard.',
    )
    supplier_grade = fields.Selection(
        selection=[('a', 'A - Preferred'), ('b', 'B - Approved'), ('c', 'C - Conditional'), ('d', 'D - Unsatisfactory')],
        string='Supplier Grade',
        readonly=True,
        copy=False,
    )
    supplier_risk_level = fields.Selection(
        selection=[('low', 'Low'), ('medium', 'Medium'), ('high', 'High')],
        string='Supplier Risk',
        readonly=True,
        copy=False,
        index=True,
        help='Level of the latest rated risk assessment.',
    )
    supplier_risk_next_review = fields.Date(string='Next Risk Review', readonly=True, copy=False)
    supplier_next_audit_date = fields.Date(string='Next Audit Due', readonly=True, copy=False)
    scorecard_count = fields.Integer(compute='_compute_supplier_control_counts')
    risk_assessment_count = fields.Integer(compute='_compute_supplier_control_counts')
    supplier_audit_count = fields.Integer(compute='_compute_supplier_control_counts')
    certificate_count = fields.Integer(compute='_compute_supplier_control_counts')
    expired_certificate_count = fields.Integer(compute='_compute_supplier_control_counts')
    portal_user_count = fields.Integer(string='Portal Users', compute='_compute_portal_user_count')
    is_supplier_party = fields.Boolean(
        string='Is a Supplier',
        compute='_compute_is_supplier_party',
        help='True for partners that buy-side records exist for. Decides whether the supplier pages show in the portal.',
    )

    def _compute_supplier_control_counts(self):
        def count(model, domain):
            # users without access to the supplier control records see 0 instead of an error
            Model = self.env[model]
            return Model.search_count(domain) if Model.has_access('read') else 0

        for partner in self:
            domain = [('partner_id', '=', partner.id)]
            partner.scorecard_count = count('supplier.scorecard', domain)
            partner.risk_assessment_count = count('supplier.risk.assessment', domain)
            partner.supplier_audit_count = count('supplier.audit', domain)
            partner.certificate_count = count('supplier.certificate', domain)
            partner.expired_certificate_count = count(
                'supplier.certificate', domain + [('state', '=', 'expired'), ('review_state', '=', 'approved')]
            )

    def _compute_is_supplier_party(self):
        for partner in self:
            partner_sudo = partner.sudo()
            partner.is_supplier_party = bool(
                partner_sudo.supplier_rank > 0
                or self.env['vendor.approval'].sudo().search_count([('partner_id', '=', partner.id)])
                or self.env['supplier.certificate'].sudo().search_count([('partner_id', '=', partner.id)])
                or self.env['supplier.risk.assessment'].sudo().search_count([('partner_id', '=', partner.id)])
                or self.env['supplier.scorecard'].sudo().search_count([('partner_id', '=', partner.id)])
                or self.env['supplier.audit'].sudo().search_count([('partner_id', '=', partner.id)])
            )

    def _compute_portal_user_count(self):
        for partner in self:
            partner.portal_user_count = len(partner.sudo().user_ids.filtered('share'))

    def _refresh_supplier_control(self):
        """Copy the latest confirmed scorecard, rated assessment and audit date to the supplier."""
        for partner in self:
            card = self.env['supplier.scorecard'].sudo().search([
                ('partner_id', '=', partner.id), ('state', '=', 'confirmed'),
            ], order='date_to desc, id desc', limit=1)
            risk = self.env['supplier.risk.assessment'].sudo().search([
                ('partner_id', '=', partner.id), ('state', '=', 'done'),
            ], order='assessment_date desc, id desc', limit=1)
            audit = self.env['supplier.audit'].sudo().search([
                ('partner_id', '=', partner.id), ('state', '=', 'done'),
            ], order='completion_date desc, id desc', limit=1)
            partner.write({
                'supplier_score': card.total_score if card else 0.0,
                'supplier_grade': card.grade if card else False,
                'supplier_risk_level': risk.risk_level if risk else False,
                'supplier_risk_next_review': risk.next_review_date if risk else False,
                'supplier_next_audit_date': audit.next_audit_date if audit else False,
            })

    # ------------------------------------------------------------------
    # Smart buttons
    # ------------------------------------------------------------------
    def _supplier_control_action(self, xmlid, name):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(xmlid)
        action['name'] = name
        action['domain'] = [('partner_id', '=', self.id)]
        action['context'] = {'default_partner_id': self.id}
        return action

    def action_view_scorecards(self):
        return self._supplier_control_action('fp_procurement.action_supplier_scorecard', _('Scorecards'))

    def action_view_risk_assessments(self):
        return self._supplier_control_action('fp_procurement.action_supplier_risk_assessment', _('Risk Assessments'))

    def action_view_supplier_audits(self):
        return self._supplier_control_action('fp_procurement.action_supplier_audit', _('Audits'))

    def action_view_supplier_certificates(self):
        return self._supplier_control_action('fp_procurement.action_supplier_certificate', _('Certificates'))

    def _fp_sync_vendor_approved(self):
        """Approved Vendor = an approved vendor approval that is still valid today."""
        if not self:
            return
        approved = self.env['vendor.approval'].sudo().search([
            ('partner_id', 'in', self.ids), ('state', '=', 'approved'), ('valid_until', '>=', fields.Date.today()),
        ]).partner_id
        for partner in self.sudo():
            value = partner in approved
            if partner.vendor_approved != value:
                partner.vendor_approved = value
