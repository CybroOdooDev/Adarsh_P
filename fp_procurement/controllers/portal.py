import base64
from urllib.parse import quote

from werkzeug.exceptions import NotFound

from odoo import _, fields, http
from odoo.http import request

from odoo.addons.portal.controllers.portal import CustomerPortal

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class SupplierPortal(CustomerPortal):
    """Supplier portal: certificates, risk questionnaires, scorecards and audits of the
    logged-in supplier. Every record is read with sudo after checking that it belongs to the
    supplier's own company, so no portal access rights on the models are needed."""

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _supplier(self):
        return request.env.user.partner_id.commercial_partner_id

    def _owned(self, model, record_id):
        record = request.env[model].sudo().browse(record_id).exists()
        if not record or record.partner_id.commercial_partner_id != self._supplier():
            raise NotFound()
        return record

    def _supplier_domain(self, extra=None):
        return [('partner_id', 'child_of', self._supplier().id)] + (extra or [])

    def _notify_staff(self, record, subject, body):
        request.env['fp.alert'].sudo().notify('supplier_portal_submission', record, subject=subject, body=body)

    def _supplier_counts(self):
        """Counts shown on the Supplier Portal overview."""
        env = request.env
        return {
            'supplier_certificate_count': env['supplier.certificate'].sudo().search_count(self._supplier_domain()),
            'supplier_questionnaire_count': env['supplier.risk.assessment'].sudo().search_count(
                self._supplier_domain([('state', 'in', ('sent', 'submitted', 'done'))])),
            'supplier_scorecard_count': env['supplier.scorecard'].sudo().search_count(
                self._supplier_domain([('state', '=', 'confirmed'), ('portal_visible', '=', True)])),
            'supplier_audit_count': env['supplier.audit'].sudo().search_count(
                self._supplier_domain([('state', '!=', 'cancelled'), ('portal_visible', '=', True)])),
        }

    def _supplier_values(self, page_name, **extra):
        values = {'page_name': page_name, 'supplier': self._supplier()}
        values.update(extra)
        return values

    # ------------------------------------------------------------------
    # overview
    # ------------------------------------------------------------------
    @http.route('/my/supplier', type='http', auth='user', website=True)
    def supplier_overview(self, **kw):
        return request.render('fp_procurement.portal_supplier_overview', self._supplier_values(
            'supplier_overview',
            counts=self._supplier_counts(),
        ))

    # ------------------------------------------------------------------
    # certificates
    # ------------------------------------------------------------------
    @http.route('/my/supplier/certificates', type='http', auth='user', website=True)
    def supplier_certificates(self, **kw):
        env = request.env
        return request.render('fp_procurement.portal_supplier_certificates', self._supplier_values(
            'supplier_certificates',
            certificates=env['supplier.certificate'].sudo().search(self._supplier_domain()),
            cert_types=env['supplier.certificate.type'].sudo().search([]),
            success=kw.get('success'),
            error=kw.get('error'),
        ))

    @http.route('/my/supplier/certificates/submit', type='http', auth='user', methods=['POST'], website=True)
    def supplier_certificate_submit(self, type_id=None, certificate_no=None, issuing_body=None,
                                    issue_date=None, expiry_date=None, document=None, **kw):
        env = request.env
        ctype = env['supplier.certificate.type'].sudo().browse(int(type_id or 0)).exists()
        try:
            expiry = fields.Date.to_date(expiry_date) if expiry_date else None
            issued = fields.Date.to_date(issue_date) if issue_date else None
        except (TypeError, ValueError):
            expiry = issued = None
        content = document.read() if document and getattr(document, 'filename', '') else b''
        if not ctype or not expiry or not content:
            return request.redirect('/my/supplier/certificates?error=%s' % quote(_('Select a type, enter the expiry date and attach the certificate.')))
        if len(content) > MAX_UPLOAD_BYTES:
            return request.redirect('/my/supplier/certificates?error=%s' % quote(_('The file is larger than 10 MB.')))
        if issued and expiry < issued:
            return request.redirect('/my/supplier/certificates?error=%s' % quote(_('The expiry date is before the issue date.')))
        cert = env['supplier.certificate'].sudo().create({
            'partner_id': self._supplier().id,
            'type_id': ctype.id,
            'certificate_no': certificate_no,
            'issuing_body': issuing_body,
            'issue_date': issued,
            'expiry_date': expiry,
            'document': base64.b64encode(content).decode('ascii'),
            'document_filename': document.filename,
            'review_state': 'pending',
            'source': 'portal',
        })
        self._notify_staff(
            cert,
            _('Certificate uploaded by %s') % cert.partner_id.display_name,
            _('%(type)s uploaded from the supplier portal. Review it to make it count for the expiry control.')
            % {'type': ctype.name},
        )
        return request.redirect('/my/supplier/certificates?success=1')

    @http.route('/my/supplier/certificate/<int:cert_id>/download', type='http', auth='user', website=True)
    def supplier_certificate_download(self, cert_id, **kw):
        cert = self._owned('supplier.certificate', cert_id)
        if not cert.document:
            raise NotFound()
        stream = request.env['ir.binary']._get_stream_from(cert, 'document', filename_field='document_filename')
        return stream.get_response(as_attachment=True)

    # ------------------------------------------------------------------
    # risk questionnaires
    # ------------------------------------------------------------------
    @http.route('/my/supplier/questionnaires', type='http', auth='user', website=True)
    def supplier_questionnaires(self, **kw):
        assessments = request.env['supplier.risk.assessment'].sudo().search(
            self._supplier_domain([('state', 'in', ('sent', 'submitted', 'done'))]))
        return request.render('fp_procurement.portal_supplier_questionnaires', self._supplier_values(
            'supplier_questionnaires', assessments=assessments))

    @http.route('/my/supplier/questionnaire/<int:assessment_id>', type='http', auth='user', website=True)
    def supplier_questionnaire(self, assessment_id, **kw):
        assessment = self._owned('supplier.risk.assessment', assessment_id)
        if assessment.state not in ('sent', 'submitted', 'done'):
            raise NotFound()
        return request.render('fp_procurement.portal_supplier_questionnaire', self._supplier_values(
            'supplier_questionnaire', assessment=assessment, error=kw.get('error')))

    @http.route('/my/supplier/questionnaire/<int:assessment_id>/submit', type='http', auth='user',
                methods=['POST'], website=True)
    def supplier_questionnaire_submit(self, assessment_id, **post):
        assessment = self._owned('supplier.risk.assessment', assessment_id)
        if assessment.state != 'sent':
            raise NotFound()
        for answer in assessment.answer_ids:
            vals = {}
            if answer.answer_type == 'yes_no':
                value = post.get('answer_%s' % answer.id)
                vals['answer'] = value if value in ('yes', 'no') else False
            vals['text_answer'] = (post.get('text_%s' % answer.id) or '').strip() or False
            answer.write(vals)
        missing = assessment.answer_ids.filtered(lambda a: a.answer_type == 'yes_no' and not a.answer)
        if missing:
            return request.redirect(
                '/my/supplier/questionnaire/%s?error=%s' % (assessment.id, quote(_('Please answer every Yes / No question.'))))
        assessment.action_submit()
        self._notify_staff(
            assessment,
            _('Questionnaire answered by %s') % assessment.partner_id.display_name,
            _('%s was answered from the supplier portal and is ready to be rated.') % assessment.name,
        )
        return request.redirect('/my/supplier/questionnaire/%s' % assessment.id)

    # ------------------------------------------------------------------
    # scorecards
    # ------------------------------------------------------------------
    @http.route('/my/supplier/scorecards', type='http', auth='user', website=True)
    def supplier_scorecards(self, **kw):
        scorecards = request.env['supplier.scorecard'].sudo().search(
            self._supplier_domain([('state', '=', 'confirmed'), ('portal_visible', '=', True)]))
        return request.render('fp_procurement.portal_supplier_scorecards', self._supplier_values(
            'supplier_scorecards', scorecards=scorecards))

    @http.route('/my/supplier/scorecard/<int:card_id>', type='http', auth='user', website=True)
    def supplier_scorecard(self, card_id, **kw):
        card = self._owned('supplier.scorecard', card_id)
        if card.state != 'confirmed' or not card.portal_visible:
            raise NotFound()
        return request.render('fp_procurement.portal_supplier_scorecard', self._supplier_values(
            'supplier_scorecard', card=card))

    # ------------------------------------------------------------------
    # audits and corrective action requests
    # ------------------------------------------------------------------
    @http.route('/my/supplier/audits', type='http', auth='user', website=True)
    def supplier_audits(self, **kw):
        audits = request.env['supplier.audit'].sudo().search(
            self._supplier_domain([('state', '!=', 'cancelled'), ('portal_visible', '=', True)]))
        return request.render('fp_procurement.portal_supplier_audits', self._supplier_values(
            'supplier_audits', audits=audits))

    @http.route('/my/supplier/audit/<int:audit_id>', type='http', auth='user', website=True)
    def supplier_audit(self, audit_id, **kw):
        audit = self._owned('supplier.audit', audit_id)
        if audit.state == 'cancelled' or not audit.portal_visible:
            raise NotFound()
        return request.render('fp_procurement.portal_supplier_audit', self._supplier_values(
            'supplier_audit', audit=audit, success=kw.get('success')))

    @http.route('/my/supplier/scar/<int:finding_id>', type='http', auth='user', methods=['POST'], website=True)
    def supplier_scar_response(self, finding_id, response=None, **kw):
        finding = request.env['supplier.audit.finding'].sudo().browse(finding_id).exists()
        if (not finding or finding.audit_id.partner_id.commercial_partner_id != self._supplier()
                or not finding.audit_id.portal_visible or finding.scar_state != 'open'):
            raise NotFound()
        text = (response or '').strip()
        if text:
            finding.write({'scar_response': text, 'scar_state': 'submitted'})
            finding.audit_id.message_post(
                body=_('Supplier response received for finding: %s') % finding.name)
            self._notify_staff(
                finding.audit_id,
                _('SCAR response from %s') % finding.audit_id.partner_id.display_name,
                _('%(supplier)s answered the corrective action request: %(finding)s') % {
                    'supplier': finding.audit_id.partner_id.display_name, 'finding': finding.name},
            )
        return request.redirect('/my/supplier/audit/%s?success=%s' % (finding.audit_id.id, 1 if text else ''))
