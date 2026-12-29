# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

VISIT_APPROVER_GROUPS = ('fp_safety.group_fp_food_safety', 'fp_base.group_fp_manager')
VISIT_LOCKED_STATES = ('checked_out', 'completed', 'rejected', 'access_denied', 'cancelled')
CONTRACTOR_TYPES = ('contractor', 'maintenance')
# What the approver agreed to: changing it after approval needs a new approval.
VISIT_APPROVAL_FIELDS = {'visit_type', 'visitor_name', 'host_id', 'plant_id', 'visit_date', 'area_ids'}
VISIT_APPROVED_STATES = ('approved', 'checked_in', 'incident_reported')
# Set only by their workflow action, which checks who confirms and what must be done first.
VISIT_ACTION_ONLY_FIELDS = {
    'induction_completed', 'work_completed_confirmed', 'work_completed_by', 'work_completed_date'}
# Area hygiene flag -> visit hygiene acknowledgement it requires.
AREA_HYGIENE_FIELDS = {
    'hygiene_communicated_required': 'hygiene_communicated',
    'handwashing_required': 'handwashing_ack',
    'personal_hygiene_required': 'personal_hygiene_declared',
    'illness_risk_required': 'illness_risk_cleared',
    'jewellery_restricted_required': 'jewellery_restricted_ack',
    'food_safety_instructions_required': 'food_safety_instructions_ack',
    'allergen_awareness_required': 'allergen_awareness_ack',
}
# Area PPE flag -> visit PPE confirmation it requires.
AREA_PPE_FIELDS = {
    'ppe_hairnet_required': 'ppe_hairnet',
    'ppe_coat_required': 'ppe_coat',
    'ppe_footwear_required': 'ppe_footwear',
    'ppe_gloves_required': 'ppe_gloves',
}


class FpProductionArea(models.Model):
    """Extend Production Area with visitor site access, PPE, and escort rules."""

    _inherit = 'fp.production.area'

    area_type = fields.Selection(
        [('production', 'Production / Processing'), ('high_care', 'High-Care / RTE'),
         ('warehouse', 'Warehouse / Cold Store'), ('maintenance', 'Maintenance / Workshop'),
         ('utility', 'Utilities / Boiler / Water'), ('office', 'Office / Reception'),
         ('other', 'Other')],
        string='Area type', required=True, default='production',
        help="Hygiene and operational classification of this area.")
    restricted = fields.Boolean(
        string='Restricted food area', default=True,
        help="Requires mandatory hygiene acknowledgement and safety induction before check-in.")
    escort_required = fields.Boolean(
        string='Escort required', default=True,
        help="Visitors entering this area must be escorted by an internal host.")
    hygiene_communicated_required = fields.Boolean(
        string='Hygiene instructions communicated', default=True,
        help="Site hygiene rules must be communicated to visitors before entering this area.")
    handwashing_required = fields.Boolean(
        string='Handwashing requirements acknowledged', default=True,
        help="Visitors must acknowledge handwashing rules before entering this area.")
    personal_hygiene_required = fields.Boolean(
        string='Personal hygiene declaration confirmed', default=True,
        help="Visitors must confirm personal hygiene compliance before entering this area.")
    illness_risk_required = fields.Boolean(
        string='No illness / contamination risk declared', default=True,
        help="Visitors must confirm they have no illness or contamination risk before entering.")
    jewellery_restricted_required = fields.Boolean(
        string='Jewellery & personal-item restrictions acknowledged', default=True,
        help="Visitors must acknowledge jewellery and personal-item restrictions before entering.")
    food_safety_instructions_required = fields.Boolean(
        string='Food safety & contamination prevention acknowledged', default=True,
        help="Visitors must acknowledge food safety and foreign-body prevention rules before entering.")
    allergen_awareness_required = fields.Boolean(
        string='Allergen & cross-contamination awareness acknowledged', default=False,
        help="Visitors must acknowledge allergen control rules before entering this area.")
    ppe_hairnet_required = fields.Boolean(
        string='Hairnet / beard snood required', default=True,
        help="Visitors must wear a hairnet/beard snood before entering this area.")
    ppe_coat_required = fields.Boolean(
        string='Protective coat required', default=True,
        help="Visitors must wear a clean protective coat or coveralls before entering.")
    ppe_footwear_required = fields.Boolean(
        string='Dedicated footwear required', default=True,
        help="Visitors must wear dedicated or safety footwear before entering.")
    ppe_gloves_required = fields.Boolean(
        string='Gloves required',
        help="Visitors must wear disposable or protective gloves before entering.")
    required_ppe = fields.Char(
        string='Other PPE / notes', default='Hairnet, clean coat, safety footwear',
        help="Summary of any additional PPE or entry requirements for this area.")


class FpVisit(models.Model):
    """Visitor and contractor registration, hygiene & induction compliance,
    site entry/exit control, contractor work authorization, and incident traceability."""

    _name = 'fp.visit'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin', 'fp.incident.source.mixin']
    _fp_incident_source = 'visit'
    _description = 'Visitor and Contractor Visit'
    _order = 'visit_date desc, id desc'
    _check_company_auto = True
    _fp_audit_state_field = 'state'
    _fp_audit_fields = (
        'visit_type', 'visitor_name', 'organization_name', 'host_id',
        'visit_date', 'area_ids', 'line_id', 'hygiene_compliant', 'induction_completed',
        'badge_number', 'checkin_time', 'checkout_time',
    )

    name = fields.Char(copy=False, readonly=True, default='New', help="Unique visit registration reference.")
    state = fields.Selection(
        [('draft', 'Draft'),
         ('pending_approval', 'Pending Approval'),
         ('approved', 'Approved'),
         ('checked_in', 'Checked In'),
         ('checked_out', 'Checked Out'),
         ('completed', 'Completed'),
         ('rejected', 'Rejected'),
         ('cancelled', 'Cancelled'),
         ('access_denied', 'Access Denied'),
         ('incident_reported', 'Incident Reported')],
        default='draft', required=True, readonly=True, copy=False, tracking=True, index=True,
        help="Current stage of the visit lifecycle.")
    visit_type = fields.Selection(
        [('visitor', 'Visitor'), ('contractor', 'Contractor'), ('supplier', 'Supplier'),
         ('auditor', 'Auditor'), ('maintenance', 'Maintenance Personnel'), ('other', 'Other')],
        string='Visitor type', required=True, default='visitor', tracking=True,
        help="Visitor category; Contractor and Maintenance visits enforce work authorization and completion.")

    # Registration
    visitor_name = fields.Char(
        string='Primary visitor / lead name', required=True, tracking=True,
        help="Full name of the primary visitor or contractor lead.")
    organization_name = fields.Char(
        string='Company / Organization', tracking=True,
        help="External company or organization represented by the visitor.")
    id_document_ref = fields.Char(
        string='ID document reference',
        groups='fp_safety.group_fp_food_safety,fp_base.group_fp_manager,fp_safety.group_fp_visit_reception',
        help="Reference number only (no sensitive document copies stored unnecessarily).")
    is_group_visit = fields.Boolean(
        string='Group visit',
        help="Enable if multiple visitors are arriving together under this registration.")
    visitor_ids = fields.One2many(
        'fp.visit.visitor', 'visit_id', string='Additional visitors', copy=True,
        help="Additional participants in a group visit; each requires hygiene/induction ack and a unique badge.")
    visitor_count = fields.Integer(compute='_compute_visitor_count', help="Total visitors including the lead.")
    purpose = fields.Text(string='Purpose of visit', required=True, help="Reason for visiting the facility.")
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', index='btree_not_null', check_company=True,
        help="Facility/plant to be visited.")
    host_id = fields.Many2one(
        'res.users', string='Internal host', required=True, default=lambda self: self.env.user, tracking=True,
        help="Internal employee responsible for hosting this visitor.")
    department_name = fields.Char(string='Department', help="Internal department being visited.")
    visit_date = fields.Date(
        string='Visit date', required=True, default=fields.Date.context_today, index=True, copy=False,
        help="Scheduled date of the visit; check-in is only allowed on this date.")
    expected_arrival = fields.Datetime(string='Expected arrival', copy=False, help="Planned arrival date and time.")
    expected_departure = fields.Datetime(
        string='Expected departure', copy=False,
        help="Planned departure date and time; used to flag overdue check-outs.")
    area_ids = fields.Many2many(
        'fp.production.area', 'fp_visit_production_area_rel', 'visit_id', 'area_id',
        string='Authorized areas', check_company=True,
        help="Production areas this visitor is authorized to enter.")
    has_restricted_area = fields.Boolean(compute='_compute_area_requirements', store=True)
    escort_required = fields.Boolean(
        string='Escort required', compute='_compute_area_requirements', store=True, readonly=False,
        help="Set from the authorized areas. It can be added for any visit, but not removed when an area "
             "requires an escort.")
    escort_id = fields.Many2one(
        'res.users', string='Escort', tracking=True,
        help="Internal person who accompanies the visitor in areas that require an escort.")

    # Food Safety & Hygiene Compliance
    hygiene_communicated = fields.Boolean(
        string='Hygiene instructions communicated', copy=False,
        help="Site hygiene rules have been explained to the visitor.")
    handwashing_ack = fields.Boolean(
        string='Handwashing requirements acknowledged', copy=False,
        help="Visitor acknowledged mandatory handwashing and sanitizing procedures.")
    ppe_hairnet = fields.Boolean(string='Hairnet / beard snood', help="Hairnet/beard snood issued and worn.")
    ppe_gloves = fields.Boolean(string='Gloves', help="Protective/disposable gloves issued and worn.")
    ppe_footwear = fields.Boolean(string='Dedicated / safety footwear', help="Dedicated/safety footwear worn.")
    ppe_coat = fields.Boolean(string='Protective coat / coveralls', help="Clean protective coat or coveralls worn.")
    ppe_notes = fields.Char(string='Additional PPE requirements', help="Any extra PPE issued or required.")
    personal_hygiene_declared = fields.Boolean(
        string='Personal hygiene declaration confirmed', copy=False,
        help="Visitor confirmed compliance with personal hygiene standards.")
    illness_risk_cleared = fields.Boolean(
        string='No illness / contamination risk declared', copy=False,
        help="Confidential confirmation that the visitor has no foodborne illness symptoms or open wounds.")
    jewellery_restricted_ack = fields.Boolean(
        string='Jewellery & personal-item restrictions acknowledged', copy=False,
        help="Visitor removed prohibited jewellery, watches, and loose items.")
    food_safety_instructions_ack = fields.Boolean(
        string='Food safety & contamination prevention acknowledged', copy=False,
        help="Visitor acknowledged GMP and foreign-body/contamination prevention rules.")
    allergen_awareness_ack = fields.Boolean(
        string='Allergen & cross-contamination awareness acknowledged', copy=False,
        help="Visitor acknowledged site allergen controls and cross-contamination rules.")
    hygiene_compliant = fields.Boolean(
        string='Hygiene compliant', compute='_compute_hygiene_compliant', store=True,
        help="Automatically true once all 6 mandatory hygiene and illness declarations are confirmed.")

    # Safety Induction & Acknowledgement
    induction_completed = fields.Boolean(
        string='Safety induction completed', tracking=True, copy=False,
        help="Confirmed via the Complete Induction button before site entry.")
    induction_date = fields.Datetime(string='Induction date/time', copy=False, help="Date and time of induction.")
    induction_conducted_by = fields.Many2one(
        'res.users', string='Induction conducted by', copy=False,
        help="Staff member who conducted the safety induction.")
    induction_notes = fields.Text(string='Instructions provided', help="Summary of safety/GMP instructions given.")
    visitor_acknowledged = fields.Boolean(
        string='Visitor acknowledgement confirmed', copy=False,
        help="Visitor confirmed understanding of site safety and hygiene induction.")
    acknowledgement_signature = fields.Char(
        string='Signature / Confirmation ref', copy=False,
        help="Typed signature or signed induction form reference.")
    supporting_document_ids = fields.Many2many(
        'ir.attachment', 'fp_visit_document_rel', 'visit_id', 'attachment_id',
        string='Supporting documents', copy=False,
        help="Signed induction sheets, certifications, or supporting attachments.")

    # Access & Entry
    approved_by = fields.Many2one(
        'res.users', string='Approved by', readonly=True, copy=False,
        help="Food Safety Admin or Manager who approved this visit.")
    approved_date = fields.Datetime(
        string='Approved on', readonly=True, copy=False,
        help="Timestamp when the visit was approved.")
    rejection_reason = fields.Text(
        string='Rejection reason', tracking=True, copy=False,
        help="Mandatory reason recorded when rejecting or denying access.")
    badge_number = fields.Char(
        string='Temporary badge ref', copy=False,
        help="Unique temporary visitor badge number issued for this visit.")
    access_restrictions = fields.Text(
        string='Access restrictions',
        help="Specific area limits, allergen zones, or time restrictions.")
    checkin_time = fields.Datetime(string='Check-in time', readonly=True, copy=False, help="Actual entry timestamp.")
    checked_in_by = fields.Many2one(
        'res.users', string='Checked in by', readonly=True, copy=False,
        help="User who checked the visitor in.")

    # Contractor Management
    contractor_company = fields.Char(string='Contractor company', help="Name of the contracting company.")
    work_description = fields.Text(string='Work description', help="Scope of work to be performed on site.")
    line_id = fields.Many2one(
        'mrp.workcenter', string='Production line', check_company=True,
        domain="[('plant_id', '=', plant_id)] if plant_id else []",
        help="Production line where contractor or maintenance work is performed.")
    work_location = fields.Char(
        string='Work location', compute='_compute_work_location', store=True, readonly=False,
        help="Specific equipment, line, or room where work occurs.")
    supervisor_id = fields.Many2one(
        'res.users', string='Internal supervisor',
        help="Internal supervisor responsible for overseeing contractor work.")
    work_authorization_ref = fields.Char(
        string='Work authorization ref',
        help="Work permit or job authorization reference (required at check-in if no maintenance request).")
    permit_ref = fields.Char(string='Permit-to-work ref', help="Hot work, confined space, or LOTO permit.")
    maintenance_request_id = fields.Many2one(
        'maintenance.request', string='Maintenance request', check_company=True,
        help="Linked maintenance request; if it requires hygiene sign-off, sign-off must pass before completion.")
    work_start_date = fields.Datetime(string='Planned work start', copy=False, help="Planned start of contractor work.")
    work_end_date = fields.Datetime(string='Planned work end', copy=False, help="Planned end of contractor work.")
    risk_assessment_attachment_ids = fields.Many2many(
        'ir.attachment', 'fp_visit_risk_attachment_rel', 'visit_id', 'attachment_id',
        string='Risk assessment documents',
        help="Method statements, RAMS, or JSA documents for contractor work.")
    tool_list = fields.Text(
        string='Tools and materials brought on site',
        help="Tools, parts and materials declared at entry. They are counted out again at check-out "
             "(foreign-body control).")
    tools_reconciled = fields.Boolean(
        string='Tools and materials counted out', copy=False,
        help="Confirmed that all declared tools and materials were removed at check-out.")
    work_completed_confirmed = fields.Boolean(
        string='Work completion confirmed', copy=False,
        help="Confirmed by supervisor, host, or Food Safety before closing a contractor visit.")
    work_completed_by = fields.Many2one(
        'res.users', readonly=True, copy=False,
        help="User who confirmed contractor work completion.")
    work_completed_date = fields.Datetime(
        readonly=True, copy=False,
        help="Timestamp when contractor work completion was confirmed.")

    # Exit & Check-Out
    checkout_time = fields.Datetime(string='Check-out time', readonly=True, copy=False, help="Actual exit timestamp.")
    checked_out_by = fields.Many2one(
        'res.users', string='Checked out by', readonly=True, copy=False,
        help="User who checked the visitor out.")
    badge_returned = fields.Boolean(
        string='Badge returned', copy=False,
        help="Must be checked before check-out if a badge was issued.")
    host_checkout_confirmed = fields.Boolean(
        string='Host check-out confirmed', copy=False,
        help="Host/escort confirmation that the visitor exited escorted areas.")
    outstanding_issues = fields.Text(
        string='Outstanding issues / notes', copy=False,
        help="Any follow-up notes or outstanding items recorded at exit.")
    is_overdue_checkout = fields.Boolean(
        string='Overdue check-out', compute='_compute_is_overdue_checkout',
        search='_search_is_overdue_checkout',
        help="True when the visitor is still on site past their expected departure time.")

    # Status & guidance
    check_in_ready = fields.Boolean(compute='_compute_live_readiness')
    live_guidance_message = fields.Text(compute='_compute_live_readiness')
    company_id = fields.Many2one(
        'res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.constrains('expected_arrival', 'expected_departure', 'work_start_date', 'work_end_date')
    def _check_dates(self):
        for visit in self:
            if visit.expected_arrival and visit.expected_departure \
                    and visit.expected_departure <= visit.expected_arrival:
                raise ValidationError(self.env._("Expected departure must be after expected arrival."))
            if visit.work_start_date and visit.work_end_date and visit.work_end_date <= visit.work_start_date:
                raise ValidationError(self.env._("Planned work end must be after planned work start."))

    @api.constrains('escort_required', 'area_ids')
    def _check_escort_required(self):
        for visit in self:
            if not visit.escort_required and any(visit.area_ids.mapped('escort_required')):
                raise ValidationError(self.env._(
                    "An authorized area requires an escort, so the escort requirement cannot be removed."))

    @api.constrains('plant_id', 'area_ids')
    def _check_plant_areas(self):
        for visit in self:
            if not visit.plant_id:
                continue
            wrong = visit.area_ids.filtered(lambda a: a.plant_id and a.plant_id != visit.plant_id)
            if wrong:
                raise ValidationError(self.env._(
                    "Authorized areas %(areas)s do not belong to plant %(plant)s.",
                    areas=', '.join(wrong.mapped('display_name')),
                    plant=visit.plant_id.display_name))

    @api.depends('line_id.name')
    def _compute_work_location(self):
        for visit in self:
            if visit.line_id:
                visit.work_location = visit.line_id.name

    @api.depends('visitor_ids')
    def _compute_visitor_count(self):
        for visit in self:
            visit.visitor_count = 1 + len(visit.visitor_ids)

    @api.depends(
        'state', 'visit_type', 'visit_date', 'has_restricted_area', 'escort_required', 'escort_id',
        'hygiene_compliant', 'hygiene_communicated', 'handwashing_ack', 'personal_hygiene_declared',
        'illness_risk_cleared', 'jewellery_restricted_ack', 'food_safety_instructions_ack',
        'allergen_awareness_ack', 'induction_completed', 'visitor_acknowledged',
        'ppe_hairnet', 'ppe_coat', 'ppe_footwear', 'ppe_gloves', 'area_ids',
        'area_ids.hygiene_communicated_required', 'area_ids.handwashing_required',
        'area_ids.personal_hygiene_required', 'area_ids.illness_risk_required',
        'area_ids.jewellery_restricted_required', 'area_ids.food_safety_instructions_required',
        'area_ids.allergen_awareness_required',
        'area_ids.ppe_hairnet_required', 'area_ids.ppe_coat_required',
        'area_ids.ppe_footwear_required', 'area_ids.ppe_gloves_required',
        'badge_number', 'badge_returned', 'host_checkout_confirmed',
        'work_authorization_ref', 'maintenance_request_id', 'tool_list', 'tools_reconciled',
        'work_completed_confirmed',
        'visitor_ids.hygiene_ack', 'visitor_ids.induction_ack',
        'visitor_ids.badge_number', 'visitor_ids.badge_returned',
    )
    def _compute_live_readiness(self):
        today = fields.Date.context_today(self)
        for visit in self:
            is_contractor = visit.visit_type in CONTRACTOR_TYPES
            if visit.state == 'approved':
                issues = []
                if visit.visit_date != today:
                    issues.append(self.env._(
                        "Check-in is only allowed on the approved visit date (%s).", visit.visit_date))
                missing_hygiene = [
                    visit._fields[vf].string
                    for af, vf in AREA_HYGIENE_FIELDS.items()
                    if any(visit.area_ids.mapped(af)) and not visit[vf]]
                if missing_hygiene:
                    issues.append(self.env._(
                        "Complete required Hygiene & Declarations: %s.", ', '.join(missing_hygiene)))
                elif is_contractor and not visit.hygiene_compliant:
                    issues.append(self.env._(
                        "Complete all 6 Food Safety & Hygiene acknowledgements."))
                missing_ppe = [
                    visit._fields[vf].string
                    for af, vf in AREA_PPE_FIELDS.items()
                    if any(visit.area_ids.mapped(af)) and not visit[vf]]
                if missing_ppe:
                    issues.append(self.env._("Confirm required PPE: %s.", ', '.join(missing_ppe)))
                if visit.has_restricted_area or is_contractor:
                    if not (visit.induction_completed and visit.visitor_acknowledged):
                        issues.append(self.env._(
                            "Confirm Visitor acknowledgement (Safety Induction tab) and click Complete Induction."))
                    pending_grp = visit.visitor_ids.filtered(lambda p: not (p.hygiene_ack and p.induction_ack))
                    if pending_grp:
                        issues.append(self.env._(
                            "Complete hygiene & induction ack for group visitors: %s.",
                            ', '.join(pending_grp.mapped('name'))))
                if visit.has_restricted_area:
                    if not visit.badge_number:
                        issues.append(self.env._("Assign Temporary badge ref (Entry & Exit tab)."))
                    no_badge = visit.visitor_ids.filtered(lambda p: not p.badge_number)
                    if no_badge:
                        issues.append(self.env._(
                            "Assign badge ref for group visitors: %s.", ', '.join(no_badge.mapped('name'))))
                if visit.escort_required and not visit.escort_id:
                    issues.append(self.env._("Assign an Escort."))
                if is_contractor and not (visit.work_authorization_ref or visit.maintenance_request_id):
                    issues.append(self.env._(
                        "Enter Work authorization ref or link a Maintenance request (Contractor Work tab)."))
                visit.check_in_ready = not issues
                visit.live_guidance_message = '\n'.join(issues) if issues else self.env._(
                    "All entry requirements met. Ready to Check In.")
            elif visit.state in ('checked_in', 'incident_reported'):
                issues = []
                if visit.badge_number and not visit.badge_returned:
                    issues.append(self.env._("Confirm Badge returned (Entry & Exit tab)."))
                not_ret = visit.visitor_ids.filtered(lambda p: p.badge_number and not p.badge_returned)
                if not_ret:
                    issues.append(self.env._(
                        "Confirm badge returned for group visitors: %s.", ', '.join(not_ret.mapped('name'))))
                if visit.escort_required and not visit.host_checkout_confirmed:
                    issues.append(self.env._("Confirm Host check-out confirmed (Entry & Exit tab)."))
                if is_contractor and visit.tool_list and not visit.tools_reconciled:
                    issues.append(self.env._(
                        "Confirm Tools and materials counted out (Contractor Work tab)."))
                visit.check_in_ready = False
                visit.live_guidance_message = '\n'.join(issues) if issues else self.env._(
                    "All exit requirements met. Ready to Check Out.")
            elif visit.state == 'checked_out' and is_contractor and not visit.work_completed_confirmed:
                visit.check_in_ready = False
                visit.live_guidance_message = self.env._(
                    "Click Confirm Work Completed before marking this contractor visit completed.")
            else:
                visit.check_in_ready = False
                visit.live_guidance_message = False

    @api.depends('area_ids.restricted', 'area_ids.escort_required')
    def _compute_area_requirements(self):
        for visit in self:
            visit.has_restricted_area = any(visit.area_ids.mapped('restricted'))
            visit.escort_required = any(visit.area_ids.mapped('escort_required'))

    @api.depends(
        'hygiene_communicated', 'handwashing_ack', 'personal_hygiene_declared',
        'illness_risk_cleared', 'jewellery_restricted_ack', 'food_safety_instructions_ack',
        'allergen_awareness_ack', 'area_ids',
        'area_ids.hygiene_communicated_required', 'area_ids.handwashing_required',
        'area_ids.personal_hygiene_required', 'area_ids.illness_risk_required',
        'area_ids.jewellery_restricted_required', 'area_ids.food_safety_instructions_required',
        'area_ids.allergen_awareness_required',
    )
    def _compute_hygiene_compliant(self):
        for visit in self:
            required_fields = [
                vf for af, vf in AREA_HYGIENE_FIELDS.items()
                if any(visit.area_ids.mapped(af))
            ]
            if not required_fields:
                required_fields = [
                    'hygiene_communicated', 'handwashing_ack', 'personal_hygiene_declared',
                    'illness_risk_cleared', 'jewellery_restricted_ack', 'food_safety_instructions_ack',
                ]
            visit.hygiene_compliant = all(visit[vf] for vf in required_fields)

    @api.depends('state', 'expected_departure')
    @api.depends_context('uid')
    def _compute_is_overdue_checkout(self):
        now = fields.Datetime.now()
        for visit in self:
            visit.is_overdue_checkout = bool(
                visit.state in ('checked_in', 'incident_reported')
                and visit.expected_departure
                and visit.expected_departure < now
            )

    def _search_is_overdue_checkout(self, operator, value):
        now = fields.Datetime.now()
        candidates = self.sudo().with_context(active_test=False).search([
            ('state', 'in', ('checked_in', 'incident_reported')),
            ('expected_departure', '!=', False),
        ])
        matching = candidates.filtered(lambda v: v.expected_departure < now)
        values = {value} if isinstance(value, bool) else set(value or ())
        want_true = (operator in ('=', 'in') and True in values) or (
            operator in ('!=', 'not in') and False in values)
        return [('id', 'in' if want_true else 'not in', matching.ids)]

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.visit') or 'New'
            if not self.env.context.get('fp_visit_internal') and any(
                    vals.get(fname) for fname in VISIT_ACTION_ONLY_FIELDS):
                raise UserError(self.env._(
                    "Induction and contractor work completion are confirmed with their buttons, not entered."))
        return super().create(vals_list)

    def write(self, vals):
        allowed_when_locked = {'outstanding_issues', 'supporting_document_ids'}
        if not self.env.context.get('fp_visit_internal'):
            if (set(vals) - allowed_when_locked) and self.filtered(lambda v: v.state in VISIT_LOCKED_STATES):
                raise UserError(self.env._(
                    "A completed, checked-out, cancelled or denied visit record cannot be modified."))
            if set(vals) & VISIT_ACTION_ONLY_FIELDS:
                raise UserError(self.env._(
                    "Induction and contractor work completion are confirmed with their buttons, not edited."))
            if (set(vals) & VISIT_APPROVAL_FIELDS) and self.filtered(lambda v: v.state in VISIT_APPROVED_STATES):
                raise UserError(self.env._(
                    "The visitor, type, host, plant, date and authorized areas were approved. Reset the visit "
                    "to draft and submit it again to change them."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_started(self):
        if self.filtered(lambda v: v.state != 'draft'):
            raise UserError(self.env._("Only a draft visit registration can be deleted."))

    # ----- workflow actions ----------------------------------------------

    def _check_approver(self):
        if not (self.env.su or any(self.env.user.has_group(xmlid) for xmlid in VISIT_APPROVER_GROUPS)):
            raise UserError(self.env._("Only a Food Safety Admin or Food Processing Manager can do this."))

    def _check_registration_complete(self):
        self.ensure_one()
        if self.visit_date < fields.Date.context_today(self):
            raise UserError(self.env._("The visit date %s is in the past.", self.visit_date))
        if not self.area_ids:
            raise UserError(self.env._("Select the areas the visitor is authorized to enter."))
        if self.is_group_visit and not self.visitor_ids:
            raise UserError(self.env._(
                "Add at least one additional visitor for a group visit, or uncheck Group visit."))
        if self.visit_type in CONTRACTOR_TYPES:
            missing = [self._fields[name].string for name in ('work_description', 'supervisor_id') if not self[name]]
            if missing:
                raise UserError(self.env._(
                    "Contractor visits need the scope of work and an internal supervisor. Missing: %s.",
                    ', '.join(missing)))

    def action_submit_approval(self):
        for visit in self:
            if visit.state != 'draft':
                raise UserError(self.env._("Only a draft visit can be submitted for approval."))
            visit._check_registration_complete()
            visit.with_context(fp_visit_internal=True).write({'state': 'pending_approval'})
        return True

    def action_reset_to_draft(self):
        """Withdraw a pending or approved visit to change what was approved."""
        for visit in self:
            if visit.state not in ('pending_approval', 'approved'):
                raise UserError(self.env._("Only a pending or approved visit can be reset to draft."))
            visit.with_context(fp_visit_internal=True).write({
                'state': 'draft', 'approved_by': False, 'approved_date': False})
        return True

    def action_approve(self):
        self._check_approver()
        for visit in self:
            if visit.state != 'pending_approval':
                raise UserError(self.env._("Only a visit pending approval can be approved."))
            visit._check_registration_complete()
            visit.with_context(fp_visit_internal=True).write({
                'state': 'approved',
                'approved_by': self.env.user.id,
                'approved_date': fields.Datetime.now(),
            })
        return True

    def action_reject(self, reason=None):
        self._check_approver()
        for visit in self:
            if visit.state not in ('draft', 'pending_approval', 'approved'):
                raise UserError(self.env._("This visit cannot be rejected in its current state."))
            note = (reason or visit.rejection_reason or '').strip()
            if not note:
                raise UserError(self.env._("Enter a rejection reason first."))
            visit.with_context(fp_visit_internal=True).write({
                'state': 'rejected',
                'rejection_reason': note,
            })
        return True

    def action_cancel(self):
        """The visit does not take place. Once the visitor is in, it ends with the check-out instead."""
        for visit in self:
            if visit.state not in ('draft', 'pending_approval', 'approved'):
                raise UserError(self.env._("This visit cannot be cancelled in its current state."))
            visit.with_context(fp_visit_internal=True).write({'state': 'cancelled'})
        return True

    def action_complete_induction(self):
        for visit in self:
            if visit.state not in ('draft', 'pending_approval', 'approved'):
                raise UserError(self.env._("The induction is completed before the visitor enters the site."))
            if not visit.visitor_acknowledged:
                raise UserError(self.env._("Visitor acknowledgement must be confirmed before completing induction."))
            visit.with_context(fp_visit_internal=True).write({
                'induction_completed': True,
                'induction_date': visit.induction_date or fields.Datetime.now(),
                'induction_conducted_by': visit.induction_conducted_by.id or self.env.user.id,
            })
        return True

    def _check_entry_requirements(self):
        self.ensure_one()
        is_contractor = self.visit_type in ('contractor', 'maintenance')
        missing_hygiene = [
            self._fields[visit_field].string
            for area_field, visit_field in AREA_HYGIENE_FIELDS.items()
            if any(self.area_ids.mapped(area_field)) and not self[visit_field]]
        if missing_hygiene:
            raise UserError(self.env._(
                "Mandatory Hygiene & Declarations must be completed before entry: %s.",
                ', '.join(missing_hygiene)))
        if is_contractor and not self.hygiene_compliant:
            raise UserError(self.env._(
                "Mandatory food safety and hygiene acknowledgements must be completed before entry."))
        missing_ppe = [
            self._fields[visit_field].string
            for area_field, visit_field in AREA_PPE_FIELDS.items()
            if any(self.area_ids.mapped(area_field)) and not self[visit_field]]
        if missing_ppe:
            raise UserError(self.env._(
                "The authorized areas require this protective clothing: %s.", ', '.join(missing_ppe)))
        if self.has_restricted_area or is_contractor:
            if not (self.induction_completed and self.visitor_acknowledged):
                raise UserError(self.env._(
                    "Safety induction and visitor acknowledgement must be completed before entry."))
            pending = self.visitor_ids.filtered(lambda p: not (p.hygiene_ack and p.induction_ack))
            if pending:
                raise UserError(self.env._(
                    "Every person in the group must acknowledge hygiene rules and the induction before entry. "
                    "Pending: %s.", ', '.join(pending.mapped('name'))))
        if self.has_restricted_area:
            if not self.badge_number:
                raise UserError(self.env._("Issue a visitor badge before entry to a restricted food area."))
            no_badge = self.visitor_ids.filtered(lambda p: not p.badge_number)
            if no_badge:
                raise UserError(self.env._(
                    "Issue a badge to every person in the group. Missing: %s.", ', '.join(no_badge.mapped('name'))))
        if self.escort_required and not self.escort_id:
            raise UserError(self.env._("Assign an escort before the visitor enters an escorted area."))
        if is_contractor and not (self.work_authorization_ref or self.maintenance_request_id):
            raise UserError(self.env._(
                "Contractors require a work authorization reference or linked maintenance request before check-in."))

    def action_check_in(self):
        for visit in self:
            if visit.state == 'checked_in':
                raise UserError(self.env._("Visitor %s is already checked in.", visit.name))
            if visit.state != 'approved':
                raise UserError(self.env._("Visit %s must be approved before check-in.", visit.name))
            if visit.visit_date != fields.Date.context_today(self):
                raise UserError(self.env._(
                    "Visit %(name)s is approved for %(date)s, not for today.", name=visit.name, date=visit.visit_date))
            badges = [b for b in [visit.badge_number, *visit.visitor_ids.mapped('badge_number')] if b]
            if len(badges) != len(set(badges)):
                raise UserError(self.env._("Each person in a group visit must have a unique badge reference."))
            if badges:
                clash = self.search([
                    ('id', '!=', visit.id),
                    ('company_id', '=', visit.company_id.id),
                    ('state', 'in', ('checked_in', 'incident_reported')),
                    '|',
                    ('badge_number', 'in', badges),
                    ('visitor_ids.badge_number', 'in', badges),
                ], limit=1)
                if clash:
                    raise UserError(self.env._(
                        "One of the assigned badges is already in use by active visit %s.", clash.name))
            visit._check_entry_requirements()
            visit.with_context(fp_visit_internal=True).write({
                'state': 'checked_in',
                'checkin_time': fields.Datetime.now(),
                'checked_in_by': self.env.user.id,
            })
        return True

    def action_check_out(self):
        for visit in self:
            if visit.state not in ('checked_in', 'incident_reported'):
                raise UserError(self.env._("Only a checked-in visit can be checked out."))
            if visit.badge_number and not visit.badge_returned:
                raise UserError(self.env._("Confirm visitor badge %s has been returned before check-out.", visit.badge_number))
            not_returned = visit.visitor_ids.filtered(lambda p: p.badge_number and not p.badge_returned)
            if not_returned:
                raise UserError(self.env._(
                    "Confirm the badges of the group have been returned. Pending: %s.",
                    ', '.join(not_returned.mapped('name'))))
            if visit.escort_required and not visit.host_checkout_confirmed:
                raise UserError(self.env._(
                    "The host or escort must confirm the visitor has left the escorted areas."))
            if visit.visit_type in CONTRACTOR_TYPES and visit.tool_list and not visit.tools_reconciled:
                raise UserError(self.env._(
                    "Count out the declared tools and materials before the contractor leaves the site."))
            visit.with_context(fp_visit_internal=True).write({
                'state': 'checked_out',
                'checkout_time': fields.Datetime.now(),
                'checked_out_by': self.env.user.id,
            })
        return True

    def action_confirm_work_completed(self):
        for visit in self:
            if visit.visit_type not in CONTRACTOR_TYPES:
                raise UserError(self.env._("Work completion applies to contractor and maintenance visits only."))
            if visit.state not in ('checked_in', 'incident_reported', 'checked_out'):
                raise UserError(self.env._("Work can only be confirmed once the contractor is on site."))
            if visit.work_completed_confirmed:
                raise UserError(self.env._("Work completion of %s is already confirmed.", visit.name))
            if self.env.user not in (visit.supervisor_id | visit.host_id) and not (
                    self.env.su or any(self.env.user.has_group(g) for g in VISIT_APPROVER_GROUPS)):
                raise UserError(self.env._(
                    "Only the internal supervisor, the host or Food Safety can confirm the contractor's work."))
            visit.with_context(fp_visit_internal=True).write({
                'work_completed_confirmed': True,
                'work_completed_by': self.env.user.id,
                'work_completed_date': fields.Datetime.now(),
            })
        return True

    def _fp_incident_values(self):
        values = super()._fp_incident_values()
        area = self.area_ids if len(self.area_ids) == 1 else None
        if self.line_id or area:
            values.update(self.env['fp.incident']._fp_place_values(
                line=self.line_id or None, area=area))
        values.update(
            title=self.env._("Visitor incident on %(visit)s (%(visitor)s)",
                             visit=self.name, visitor=self.visitor_name),
            area=self.work_location or ', '.join(self.area_ids.mapped('name')) or False,
            description=False,
        )
        return values

    def action_raise_incident(self):
        self.ensure_one()
        if not self.checkin_time:
            raise UserError(self.env._(
                "An incident can only be reported for a visit that has checked in (%s).", self.name))
        values = self._fp_incident_values()
        values.update(source_model=self._name, source_res_id=self.id, source_name=self.display_name)
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Report Visitor Incident"),
            'res_model': 'fp.incident',
            'view_mode': 'form',
            'target': 'current',
            'context': {'default_%s' % k: v for k, v in values.items() if v},
        }

    def action_view_maintenance(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Maintenance Request"),
            'res_model': 'maintenance.request',
            'view_mode': 'form',
            'res_id': self.maintenance_request_id.id,
        }

    def action_complete(self):
        for visit in self:
            if visit.state != 'checked_out':
                raise UserError(self.env._("Visit must be checked out before marking completed."))
            if visit.visit_type in CONTRACTOR_TYPES and not visit.work_completed_confirmed:
                raise UserError(self.env._("Confirm contractor work completion before completing the visit."))
            request = visit.maintenance_request_id.sudo()
            if request and request.fp_hygiene_required and request.fp_signoff_state != 'signed' \
                    and self.env.user.has_group('fp_safety.group_fp_safety_hygiene'):
                raise UserError(self.env._(
                    "Maintenance request %s on food-contact equipment has no verified hygiene sign-off yet.",
                    request.display_name))
            visit.with_context(fp_visit_internal=True).write({'state': 'completed'})
        return True


class FpVisitVisitor(models.Model):
    """Individual visitor entry for group visits."""

    _name = 'fp.visit.visitor'
    _description = 'Visit Participant'
    _order = 'visit_id, id'

    visit_id = fields.Many2one('fp.visit', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='visit_id.company_id', store=True, index=True)
    name = fields.Char(string='Visitor name', required=True, help="Full name of the group participant.")
    organization = fields.Char(string='Organization', help="Company or organization of this participant.")
    id_document_ref = fields.Char(
        string='ID document ref',
        groups='fp_safety.group_fp_food_safety,fp_base.group_fp_manager,fp_safety.group_fp_visit_reception',
        help="Reference number only (restricted to Reception, Food Safety, and Managers).")
    badge_number = fields.Char(string='Badge ref', copy=False, help="Unique temporary badge assigned to this participant.")
    badge_returned = fields.Boolean(string='Badge returned', copy=False, help="Badge returned at check-out.")
    hygiene_ack = fields.Boolean(string='Hygiene ack', copy=False, help="Participant acknowledged hygiene rules.")
    induction_ack = fields.Boolean(string='Induction ack', copy=False, help="Participant completed safety induction.")

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('fp_visit_internal'):
            visit_ids = {v.get('visit_id') for v in vals_list if v.get('visit_id')}
            if self.env['fp.visit'].browse(visit_ids).filtered(lambda v: v.state in VISIT_LOCKED_STATES):
                raise UserError(self.env._("Visitors cannot be added to a closed or denied visit."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get('fp_visit_internal') and self.filtered(
                lambda p: p.visit_id.state in VISIT_LOCKED_STATES):
            raise UserError(self.env._("Visitor details of a closed or denied visit cannot be modified."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_locked(self):
        if self.filtered(lambda p: p.visit_id.state in VISIT_LOCKED_STATES):
            raise UserError(self.env._("Visitors of a closed or denied visit cannot be deleted."))
