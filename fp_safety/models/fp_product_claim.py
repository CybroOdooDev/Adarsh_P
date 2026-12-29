# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
import contextlib
from contextvars import ContextVar
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

# Set only by the code of this module (never by an RPC context): lets the workflow write the fields
# users cannot write, and lets the system skip a reassessment while a renewal moves the certificate links.
_SYSTEM_WRITE = ContextVar('fp_claim_system_write', default=False)
_SKIP_REASSESS = ContextVar('fp_claim_skip_reassess', default=False)


@contextlib.contextmanager
def claim_system_write():
    token = _SYSTEM_WRITE.set(True)
    try:
        yield
    finally:
        _SYSTEM_WRITE.reset(token)


def claim_system_write_active():
    return _SYSTEM_WRITE.get()


@contextlib.contextmanager
def skip_claim_reassess():
    token = _SKIP_REASSESS.set(True)
    try:
        yield
    finally:
        _SKIP_REASSESS.reset(token)


CLAIM_STATES = [
    ('draft', 'Draft'),
    ('submitted', 'Under review'),
    ('approved', 'Approved'),
    ('suspended', 'Suspended'),
    ('withdrawn', 'Withdrawn'),
]
SUPPORT_STATES = [('supported', 'Supported'), ('at_risk', 'Evidence expiring'), ('unsupported', 'Not supported')]
# Written only by the workflow buttons.
WORKFLOW_FIELDS = {'state', 'submitted_by_id', 'submitted_date', 'approved_by_id', 'approved_date',
                   'next_review_date', 'suspension_reason'}
# What the claim says: changed only on a draft, so an approval always covers what is declared.
CLAIM_CONTENT_FIELDS = {'mark_id', 'source', 'product_tmpl_id', 'claim_text', 'company_id'}
# Certificates and documents can be changed while the claim is drafted or suspended (to restore its support).
EVIDENCE_FIELDS = {'document_type', 'document_ids', 'document_valid_until'}
EVIDENCE_EDIT_STATES = ('draft', 'suspended')
EXPIRING_DAYS = 30
# An approved claim is reviewed again after this period.
REVIEW_MONTHS = 12
# Supporting documents: PDF or Word.
DOCUMENT_EXTENSIONS = ('.pdf', '.doc', '.docx')
DOCUMENT_MIMETYPES = ('application/pdf', 'application/msword',
                      'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
CLAIM_SOURCES = [('manufacturing', 'Manufacturing'), ('supply', 'Supply')]
DOCUMENT_TYPES = [
    ('coa', 'Certificate of Analysis (CoA)'),
    ('certificate', 'Certificate (Organic, Halal...)'),
    ('licence', 'Licence or registration'),
    ('lab_report', 'Lab report'),
    ('declaration', 'Declaration'),
    ('specification', 'Specification'),
    ('other', 'Other'),
]


class FpProductClaim(models.Model):
    """A statement a company makes about one of its products: one of the marks of the product's Food tab
    (Organic, Sugar-free, Gluten-free, Vegan...).

    Manufacturing: a product we make. Supply: a finished product we buy and sell on. Both rest on a supporting
    document (CoA, certificate, licence, lab report...), uploaded as PDF or Word. The claim is submitted, then
    approved by QA or Food Safety; only an approved claim whose document is still valid can be declared on a
    label. When the document expires, the approved claim is suspended automatically."""

    _name = 'fp.product.claim'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Product Claim'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_fields = ('mark_id', 'source', 'product_tmpl_id', 'claim_text', 'user_id')
    _fp_audit_state_field = 'state'

    name = fields.Char(string='Reference', default='New', readonly=True, copy=False)
    source = fields.Selection(
        CLAIM_SOURCES, string='Source', required=True, tracking=True, default=lambda self: self._default_source(),
        help="Manufacturing: a product we make.\nSupply: a finished product we buy and sell on.")
    product_tmpl_id = fields.Many2one(
        'product.template', string='Product', required=True, ondelete='restrict', tracking=True, index=True,
        domain="[('fp_is_food', '=', True), ('fp_is_ingredient', 'in', [False] if source == 'supply' else [False, True])]",
        check_company=True, help="Supply: a finished food product, not an ingredient.")
    product_mark_ids = fields.Many2many(related='product_tmpl_id.fp_dietary_mark_ids', string='Product marks')
    mark_id = fields.Many2one(
        'fp.dietary.mark', string='Type', required=True, ondelete='restrict', tracking=True, index=True,
        domain="[('id', 'in', product_mark_ids)]",
        help="The mark the claim backs, chosen from the dietary and certification marks on the product's Food tab.")
    claim_text = fields.Char(string='Label wording', tracking=True,
                             help="Wording as it appears on the label, e.g. 'Certified organic'.")
    user_id = fields.Many2one('res.users', string='Responsible', default=lambda self: self.env.user, tracking=True)
    state = fields.Selection(CLAIM_STATES, default='draft', required=True, readonly=True, copy=False,
                             tracking=True, index=True)
    document_type = fields.Selection(
        DOCUMENT_TYPES, string='Document type', tracking=True,
        help="What the supporting document is, e.g. the CoA of the batch or the Organic certificate.")
    document_ids = fields.Many2many(
        'ir.attachment', 'fp_claim_attachment_rel', 'claim_id', 'attachment_id', string='Supporting document',
        help="Required: the CoA, certificate, licence, lab report or declaration that supports the claim, "
             "as PDF or Word (.pdf, .doc, .docx).")
    document_valid_until = fields.Date(
        string='Documents valid until', help="Leave empty when the documents do not expire.")
    review_ids = fields.One2many('fp.claim.review', 'claim_id', string='Approval history', readonly=True)
    submitted_by_id = fields.Many2one('res.users', string='Submitted by', readonly=True, copy=False)
    submitted_date = fields.Datetime(string='Submitted on', readonly=True, copy=False)
    approved_by_id = fields.Many2one('res.users', string='Approved by', readonly=True, copy=False)
    approved_date = fields.Datetime(string='Approved on', readonly=True, copy=False)
    next_review_date = fields.Date(string='Next review', readonly=True, copy=False, index=True)
    suspension_reason = fields.Text(readonly=True, copy=False)
    support_state = fields.Selection(SUPPORT_STATES, string='Support', compute='_compute_support',
                                     search='_search_support_state')
    support_issues = fields.Text(string='Support check', compute='_compute_support')
    can_approve = fields.Boolean(compute='_compute_can_approve')
    note = fields.Html()
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.model
    def _default_source(self):
        return 'supply' if self.env.company.fp_business_type == 'distribution' else 'manufacturing'

    def _auto_init(self):
        """Earlier versions: claims made with claim types take the claim type's mark, and the source is
        Manufacturing or Supply."""
        cr = self.env.cr
        cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'fp_product_claim' "
                   "AND column_name = 'source'")
        if cr.fetchone():
            cr.execute("UPDATE fp_product_claim SET source = 'supply' WHERE source = 'distribution'")
        result = super()._auto_init()
        cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'fp_product_claim' "
                   "AND column_name = 'claim_type_id'")
        if cr.fetchone():
            cr.execute("SELECT 1 FROM information_schema.tables WHERE table_name = 'fp_claim_type'")
            if cr.fetchone():
                cr.execute("""UPDATE fp_product_claim c SET mark_id = t.mark_id FROM fp_claim_type t
                               WHERE t.id = c.claim_type_id AND c.mark_id IS NULL AND t.mark_id IS NOT NULL""")
        cr.execute("""UPDATE ir_attachment a SET res_model = 'fp.product.claim', res_id = r.claim_id
                        FROM fp_claim_attachment_rel r
                       WHERE r.attachment_id = a.id AND (a.res_id IS NULL OR a.res_id = 0)""")
        return result

    @api.constrains('document_ids')
    def _check_document_format(self):
        for claim in self:
            wrong = claim.document_ids.filtered(
                lambda a: not (a.name or '').lower().endswith(DOCUMENT_EXTENSIONS)
                and a.mimetype not in DOCUMENT_MIMETYPES)
            if wrong:
                raise ValidationError(self.env._(
                    "The supporting document must be a PDF or Word file (.pdf, .doc, .docx): %s",
                    ', '.join(wrong.mapped('name'))))

    @api.constrains('source', 'product_tmpl_id')
    def _check_supply_finished_product(self):
        for claim in self.filtered(lambda c: c.source == 'supply'):
            if claim.product_tmpl_id.fp_is_ingredient:
                raise ValidationError(self.env._(
                    "%s is an ingredient. A supply claim is for a finished product we buy and sell on.",
                    claim.product_tmpl_id.display_name))

    @api.constrains('product_tmpl_id', 'mark_id', 'state')
    def _check_one_open_claim(self):
        for claim in self.filtered(lambda c: c.state != 'withdrawn'):
            other = self.search_count([
                ('id', '!=', claim.id), ('product_tmpl_id', '=', claim.product_tmpl_id.id),
                ('mark_id', '=', claim.mark_id.id), ('state', '!=', 'withdrawn'),
                ('company_id', '=', claim.company_id.id),
            ])
            if other:
                raise UserError(self.env._(
                    "%(product)s already has a %(claim)s claim. Revise it, or withdraw it before creating a new one.",
                    product=claim.product_tmpl_id.display_name, claim=claim.mark_id.name))

    # ------------------------------------------------------------------
    # Support check
    # ------------------------------------------------------------------
    def _fp_support_problems(self):
        """(blocking problems, warnings) of the claim, as lists of messages."""
        self.ensure_one()
        claim = self.sudo()
        today = fields.Date.context_today(self)
        blocking, warnings = [], []
        until = claim.document_valid_until
        if not claim.document_ids:
            blocking.append(self.env._("Attach the supporting document (PDF or Word), e.g. the CoA, the certificate "
                                       "or the licence."))
        elif until and until < today:
            blocking.append(self.env._("The documents expired on %s: attach current ones.", until))
        elif until and until <= today + timedelta(days=EXPIRING_DAYS):
            warnings.append(self.env._("The documents expire on %s.", until))
        if not claim.document_type:
            blocking.append(self.env._("Select the document type (CoA, certificate, licence...)."))
        return blocking, warnings

    @api.depends('document_ids', 'document_type', 'document_valid_until', 'mark_id', 'product_tmpl_id')
    @api.depends_context('uid')
    def _compute_support(self):
        for claim in self:
            if not claim.mark_id or not claim.product_tmpl_id:
                claim.support_state = 'unsupported'
                claim.support_issues = False
                continue
            blocking, warnings = claim._fp_support_problems()
            claim.support_state = 'unsupported' if blocking else 'at_risk' if warnings else 'supported'
            claim.support_issues = '\n'.join(f"• {message}" for message in blocking + warnings) or False

    def _search_support_state(self, operator, value):
        if operator not in ('=', '!=', 'in', 'not in'):
            raise UserError(self.env._("Unsupported search on Support."))
        wanted = {value} if isinstance(value, str) else set(value or [])
        claims = self.sudo().search([('state', '!=', 'withdrawn')])
        matching = claims.filtered(lambda claim: claim.support_state in wanted)
        return [('id', 'not in' if operator in ('!=', 'not in') else 'in', matching.ids)]

    @api.depends_context('uid')
    def _compute_can_approve(self):
        allowed = self._fp_is_approver()
        for claim in self:
            claim.can_approve = allowed and claim.submitted_by_id != self.env.user

    # ------------------------------------------------------------------
    # ORM
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        if not _SYSTEM_WRITE.get():
            for vals in vals_list:
                forced = {key for key in WORKFLOW_FIELDS & set(vals) if vals[key] and vals[key] != 'draft'}
                if forced:
                    raise UserError(self.env._("A claim starts as a draft. Use the workflow buttons."))
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.product.claim') or 'New'
        claims = super().create(vals_list)
        claims._fp_link_documents()
        claims._fp_check_product_mark()
        return claims

    def _fp_link_documents(self):
        """Link uploaded attachments to the claim so any user who can read the claim can read them."""
        for claim in self:
            unlinked = claim.sudo().document_ids.filtered(lambda a: not a.res_id)
            if unlinked:
                unlinked.write({'res_model': self._name, 'res_id': claim.id})

    def _fp_check_product_mark(self):
        """A claim backs one of the dietary or certification marks on the product's Food tab."""
        if _SYSTEM_WRITE.get():
            return
        for claim in self.sudo():
            mark = claim.mark_id
            if mark and mark not in claim.product_tmpl_id.fp_dietary_mark_ids:
                raise UserError(self.env._(
                    "%(product)s does not carry the %(mark)s mark. Add it on the product's Food tab "
                    "(Dietary and certification marks) before making the claim.",
                    product=claim.product_tmpl_id.display_name, mark=mark.name))

    def write(self, vals):
        if not _SYSTEM_WRITE.get():
            if WORKFLOW_FIELDS & set(vals):
                raise UserError(self.env._("The status of a claim changes only through its workflow buttons."))
            if CLAIM_CONTENT_FIELDS & set(vals) and self.filtered(lambda c: c.state != 'draft'):
                raise UserError(self.env._(
                    "The claim, the product and the wording can be changed only on a draft. Revise the claim first."))
            if EVIDENCE_FIELDS & set(vals) and self.filtered(lambda c: c.state not in EVIDENCE_EDIT_STATES):
                raise UserError(self.env._(
                    "The documents of a claim under review or approved cannot be changed. "
                    "Revise the claim first."))
        result = super().write(vals)
        if 'document_ids' in vals:
            self._fp_link_documents()
        if {'mark_id', 'product_tmpl_id'} & set(vals):
            self._fp_check_product_mark()
        return result

    def unlink(self):
        if self.filtered(lambda c: c.state != 'draft' or c.review_ids):
            raise UserError(self.env._(
                "Only a draft claim that was never submitted can be deleted. Withdraw the claim instead."))
        return super().unlink()

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    @api.model
    def _fp_is_approver(self):
        user = self.env.user
        return user.has_group('fp_base.group_fp_qa_manager') or user.has_group('fp_safety.group_fp_food_safety')

    def _fp_check_approver(self):
        if not self._fp_is_approver():
            raise AccessError(self.env._("Only a QA Manager or a Food Safety Admin can decide on a claim."))

    def _fp_log(self, action, reason=False):
        rows = []
        for claim in self:
            rows.append({
                'claim_id': claim.id, 'action': action, 'user_id': self.env.user.id,
                'reason': reason or False, 'support_note': claim.support_issues or False,
            })
        self.env['fp.claim.review'].sudo().create(rows)

    def _fp_set(self, vals, reason=None):
        with claim_system_write():
            self.with_context(fp_reason=reason or False).write(vals)

    def _fp_raise_blocking(self):
        for claim in self:
            blocking, _warnings = claim._fp_support_problems()
            if blocking:
                raise UserError(self.env._(
                    "%(claim)s cannot go further yet:\n%(problems)s",
                    claim=claim.display_name, problems='\n'.join(f"• {message}" for message in blocking)))

    def action_submit(self):
        for claim in self:
            if claim.state not in ('draft', 'suspended'):
                raise UserError(self.env._("Only a draft or suspended claim can be submitted."))
        self._fp_raise_blocking()
        self._fp_set({'state': 'submitted', 'submitted_by_id': self.env.user.id,
                      'submitted_date': fields.Datetime.now(), 'suspension_reason': False})
        self._fp_log('submit')
        for claim in self:
            self.env['fp.alert'].notify('claim_submitted', claim, body=self.env._(
                "Claim %(claim)s on %(product)s is waiting for review.",
                claim=claim.display_name, product=claim.product_tmpl_id.display_name))
        return True

    def action_approve(self):
        self._fp_check_approver()
        for claim in self:
            if claim.state != 'submitted':
                raise UserError(self.env._("Only a claim under review can be approved."))
            if claim.submitted_by_id == self.env.user:
                raise UserError(self.env._(
                    "You submitted %s. Another QA Manager or Food Safety Admin must approve it.", claim.display_name))
        self._fp_raise_blocking()
        now = fields.Datetime.now()
        today = fields.Date.context_today(self)
        for claim in self:
            claim._fp_set({
                'state': 'approved', 'approved_by_id': self.env.user.id, 'approved_date': now,
                'next_review_date': today + relativedelta(months=REVIEW_MONTHS),
            })
            claim.activity_unlink(['mail.mail_activity_data_todo'])
        self._fp_log('approve')
        self._fp_add_marks()
        return True

    def action_reject(self, reason):
        self._fp_check_approver()
        if self.filtered(lambda c: c.state != 'submitted'):
            raise UserError(self.env._("Only a claim under review can be rejected."))
        self._fp_set({'state': 'draft'}, reason)
        self._fp_log('reject', reason)
        for claim in self:
            claim.activity_unlink(['mail.mail_activity_data_todo'])
            if claim.user_id:
                claim.activity_schedule('mail.mail_activity_data_todo', user_id=claim.user_id.id,
                                        summary=self.env._("Claim rejected"), note=reason)
        return True

    def action_suspend(self, reason):
        """Manual suspension by QA or Food Safety."""
        self._fp_check_approver()
        if self.filtered(lambda c: c.state != 'approved'):
            raise UserError(self.env._("Only an approved claim can be suspended."))
        self._fp_suspend(reason)
        return True

    def _fp_suspend(self, reason, automatic=False):
        self._fp_set({'state': 'suspended', 'suspension_reason': reason}, reason)
        self._fp_log('auto_suspend' if automatic else 'suspend', reason)
        self._fp_remove_marks()
        for claim in self:
            body = self.env._("Claim %(claim)s on %(product)s is suspended and can no longer be declared:\n%(reason)s",
                              claim=claim.display_name, product=claim.product_tmpl_id.display_name, reason=reason)
            self.env['fp.alert'].notify('claim_suspended', claim, body=body)
            if claim.user_id:
                claim.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=claim.user_id.id,
                                               summary=self.env._("Restore or withdraw suspended claim"), note=body)

    def action_withdraw(self, reason):
        self._fp_check_approver()
        if self.filtered(lambda c: c.state == 'withdrawn'):
            raise UserError(self.env._("The claim is already withdrawn."))
        was_approved = self.filtered(lambda c: c.state == 'approved')
        self._fp_set({'state': 'withdrawn'}, reason)
        self._fp_log('withdraw', reason)
        was_approved._fp_remove_marks()
        self.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def action_revise(self, reason):
        """Back to draft to change the claim. An approved claim stops being declarable until it is approved again."""
        if self.filtered(lambda c: c.state not in ('approved', 'suspended')):
            raise UserError(self.env._("Only an approved or suspended claim can be revised."))
        was_approved = self.filtered(lambda c: c.state == 'approved')
        self._fp_set({'state': 'draft'}, reason)
        self._fp_log('revise', reason)
        was_approved._fp_remove_marks()
        return True

    def action_confirm_review(self):
        """Periodic review: QA confirms the claim still holds and the next review is planned."""
        self._fp_check_approver()
        if self.filtered(lambda c: c.state != 'approved'):
            raise UserError(self.env._("Only an approved claim can be reviewed."))
        self._fp_raise_blocking()
        today = fields.Date.context_today(self)
        for claim in self:
            claim._fp_set({'next_review_date': today + relativedelta(months=REVIEW_MONTHS)})
        self._fp_log('review')
        self.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def _fp_open_reason(self, action):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'fp.claim.reason.wizard', 'view_mode': 'form',
            'target': 'new', 'name': dict(self.env['fp.claim.reason.wizard']._fields['action'].selection)[action],
            'context': {'default_action': action, 'default_claim_id': self.id},
        }

    def action_open_reject(self):
        return self._fp_open_reason('reject')

    def action_open_suspend(self):
        return self._fp_open_reason('suspend')

    def action_open_withdraw(self):
        return self._fp_open_reason('withdraw')

    def action_open_revise(self):
        return self._fp_open_reason('revise')

    # ------------------------------------------------------------------
    # Label marks and declaration
    # ------------------------------------------------------------------
    def _fp_add_marks(self):
        for claim in self.filtered('mark_id'):
            product = claim.product_tmpl_id.sudo()
            if claim.mark_id not in product.fp_dietary_mark_ids:
                product.with_context(fp_reason=self.env._("Claim %s approved.", claim.name)).write(
                    {'fp_dietary_mark_ids': [(4, claim.mark_id.id)]})

    def _fp_remove_marks(self):
        for claim in self.filtered('mark_id'):
            product = claim.product_tmpl_id.sudo()
            still_supported = self.sudo().search_count([
                ('id', '!=', claim.id), ('product_tmpl_id', '=', product.id),
                ('mark_id', '=', claim.mark_id.id), ('state', '=', 'approved'),
            ])
            if not still_supported and claim.mark_id in product.fp_dietary_mark_ids:
                product.with_context(fp_reason=self.env._("Claim %s no longer approved.", claim.name)).write(
                    {'fp_dietary_mark_ids': [(3, claim.mark_id.id)]})

    @api.model
    def _fp_label_claims(self, product_tmpl):
        """Claims that may be declared on the label of a product: approved and still supported."""
        claims = self.sudo().search([('product_tmpl_id', '=', product_tmpl.id), ('state', '=', 'approved')])
        return claims.filtered(lambda claim: claim.support_state != 'unsupported')

    # ------------------------------------------------------------------
    # Reassessment
    # ------------------------------------------------------------------
    def _fp_reassess(self):
        """Suspend the approved claims whose evidence no longer supports them."""
        if _SKIP_REASSESS.get():
            return self.browse()
        suspended = self.browse()
        for claim in self.sudo().filtered(lambda c: c.state == 'approved'):
            blocking, _warnings = claim._fp_support_problems()
            if blocking:
                claim._fp_suspend('\n'.join(blocking), automatic=True)
                suspended |= claim
        return suspended

    @api.model
    def _fp_reassess_products(self, product_tmpls):
        if not product_tmpls or _SKIP_REASSESS.get():
            return self.browse()
        claims = self.sudo().search([('product_tmpl_id', 'in', product_tmpls.ids), ('state', '=', 'approved')])
        return claims._fp_reassess()

    @api.model
    def _cron_fp_reassess_claims(self):
        """Daily: suspend approved claims that lost their support (expired certificate, failed result...)
        and remind QA of the claims due for their periodic review."""
        claims = self.sudo().search([('state', '=', 'approved')])
        claims._fp_reassess()
        today = fields.Date.context_today(self)
        due = self.sudo().search([('state', '=', 'approved'), ('next_review_date', '!=', False),
                                  ('next_review_date', '<=', today)])
        for claim in due:
            overdue = (today - claim.next_review_date).days
            if overdue % 7 == 0:
                self.env['fp.alert'].notify('claim_review_due', claim, body=self.env._(
                    "Claim %(claim)s on %(product)s is due for its periodic review (%(date)s).",
                    claim=claim.display_name, product=claim.product_tmpl_id.display_name,
                    date=claim.next_review_date))

    @api.depends('name', 'mark_id', 'product_tmpl_id')
    def _compute_display_name(self):
        for claim in self:
            if claim.mark_id and claim.product_tmpl_id:
                claim.display_name = f"{claim.name} {claim.mark_id.name} – {claim.product_tmpl_id.name}"
            else:
                claim.display_name = claim.name


class FpClaimReview(models.Model):
    """Append-only approval history of a claim."""

    _name = 'fp.claim.review'
    _description = 'Claim Approval History'
    _order = 'date desc, id desc'

    claim_id = fields.Many2one('fp.product.claim', required=True, ondelete='cascade', index=True, readonly=True)
    company_id = fields.Many2one(related='claim_id.company_id', store=True, index=True)
    action = fields.Selection(
        [('submit', 'Submitted'), ('approve', 'Approved'), ('reject', 'Rejected'), ('suspend', 'Suspended'),
         ('auto_suspend', 'Suspended automatically'), ('withdraw', 'Withdrawn'), ('revise', 'Sent back to draft'),
         ('review', 'Periodic review confirmed')], required=True, readonly=True)
    user_id = fields.Many2one('res.users', string='By', required=True, readonly=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True, readonly=True)
    reason = fields.Text(readonly=True)
    support_note = fields.Text(string='Support at that time', readonly=True)

    def write(self, vals):
        raise UserError(self.env._("The approval history cannot be changed."))

    def unlink(self):
        if not self.env.su:
            raise UserError(self.env._("The approval history cannot be deleted."))
        return super().unlink()
