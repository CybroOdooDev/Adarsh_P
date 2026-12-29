# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError

SEVERITY = [('1', '1 - Negligible'), ('2', '2 - Minor'), ('3', '3 - Moderate'), ('4', '4 - Major'), ('5', '5 - Critical')]
LIKELIHOOD = [('1', '1 - Rare'), ('2', '2 - Unlikely'), ('3', '3 - Possible'), ('4', '4 - Likely'), ('5', '5 - Almost certain')]


class FpHaccpDraftLock(models.AbstractModel):
    """Steps, hazard lines and CCPs of a plan can only change while the plan is a draft."""

    _name = 'fp.haccp.draft.lock'
    _description = 'HACCP Plan Draft Lock'

    def _fp_locked_plans(self):
        return self.plan_id.filtered(lambda plan: plan.state != 'draft')

    def _fp_check_draft(self):
        if self.env.context.get('fp_haccp_force'):
            return
        locked = self._fp_locked_plans()
        if locked:
            raise UserError(self.env._(
                "Plan %s is not a draft. Set it back to draft to change the process steps, hazards or CCPs.",
                locked[0].reference))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._fp_check_draft()
        return records

    def write(self, vals):
        self._fp_check_draft()
        return super().write(vals)

    def unlink(self):
        self._fp_check_draft()
        return super().unlink()


class FpHaccpStep(models.Model):
    _name = 'fp.haccp.step'
    _inherit = ['fp.haccp.draft.lock']
    _description = 'HACCP Process Step'
    _order = 'plan_id, sequence, id'
    _check_company_auto = True

    plan_id = fields.Many2one('fp.haccp.plan', string='HACCP plan', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Step', required=True)
    description = fields.Text()
    hazard_line_ids = fields.One2many('fp.haccp.hazard.line', 'step_id', string='Hazard analysis', copy=True)
    plan_ccp_ids = fields.One2many('fp.haccp.plan.ccp', 'step_id', string='Critical control points')
    company_id = fields.Many2one(related='plan_id.company_id', store=True, index=True)
    state = fields.Selection(related='plan_id.state')
    hazard_count = fields.Integer(compute='_compute_counts')
    ccp_count = fields.Integer(compute='_compute_counts')

    @api.depends('hazard_line_ids', 'plan_ccp_ids')
    def _compute_counts(self):
        for step in self:
            step.hazard_count = len(step.hazard_line_ids)
            step.ccp_count = len(step.plan_ccp_ids)

    @api.onchange('plan_ccp_ids')
    def _onchange_plan_ccp_ids(self):
        """Picking a CCP fills the hazard analysis with the hazards set on the CCP."""
        missing = self.plan_ccp_ids.ccp_id.hazard_ids - self.hazard_line_ids.hazard_id
        if missing:
            self.hazard_line_ids = [
                (0, 0, {'hazard_id': hazard.id, 'control_measure': hazard.control_measure})
                for hazard in missing
            ]


class FpHaccpHazardLine(models.Model):
    """Hazard analysis of one step: what can go wrong, how bad and how likely."""

    _name = 'fp.haccp.hazard.line'
    _inherit = ['fp.haccp.draft.lock']
    _description = 'HACCP Hazard Analysis Line'
    _order = 'step_id, id'

    step_id = fields.Many2one('fp.haccp.step', string='Step', required=True, ondelete='cascade', index=True)
    plan_id = fields.Many2one(related='step_id.plan_id', store=True, index=True)
    company_id = fields.Many2one(related='step_id.company_id', store=True, index=True)
    hazard_id = fields.Many2one('fp.hazard', string='Hazard', required=True)
    hazard_type = fields.Selection(related='hazard_id.hazard_type')
    severity = fields.Selection(SEVERITY, required=True, default='3')
    likelihood = fields.Selection(LIKELIHOOD, required=True, default='3')
    risk_score = fields.Integer(compute='_compute_risk', store=True)
    significant = fields.Boolean(compute='_compute_risk', store=True)
    control_measure = fields.Text(help="Prerequisite programme or preventive measure that controls the hazard.")
    plan_ccp_ids = fields.Many2many(
        'fp.haccp.plan.ccp', 'fp_haccp_ccp_hazard_line_rel', 'hazard_line_id', 'plan_ccp_id',
        string='Controlled by CCP', readonly=True,
    )

    @api.depends('severity', 'likelihood', 'plan_id.significance_threshold')
    def _compute_risk(self):
        for line in self:
            score = int(line.severity or 0) * int(line.likelihood or 0)
            line.risk_score = score
            line.significant = score >= (line.plan_id.significance_threshold or 8)

    @api.depends('step_id.name', 'hazard_id.name')
    def _compute_display_name(self):
        """Hazard name with its step, for example "Cooking: Listeria monocytogenes"."""
        for line in self:
            line.display_name = " - ".join(
                part for part in (line.step_id.name, line.hazard_id.name) if part) or self.env._("New hazard")

    @api.onchange('hazard_id')
    def _onchange_hazard_id(self):
        if self.hazard_id and not self.control_measure:
            self.control_measure = self.hazard_id.control_measure


class FpHaccpPlanCcp(models.Model):
    """A critical control point of one plan, at one step. It starts from the CCP
    library entry; the critical limit can be changed for this plan."""

    _name = 'fp.haccp.plan.ccp'
    _inherit = ['fp.haccp.draft.lock', 'fp.ccp.limit.mixin']
    _description = 'HACCP Plan CCP'
    _order = 'plan_id, number, id'
    _check_company_auto = True

    name = fields.Char(compute='_compute_name', store=True)
    number = fields.Integer(readonly=True, copy=False)
    step_id = fields.Many2one('fp.haccp.step', string='Step', required=True, ondelete='cascade', index=True)
    plan_id = fields.Many2one(related='step_id.plan_id', store=True, index=True)
    company_id = fields.Many2one(related='step_id.company_id', store=True, index=True)
    ccp_id = fields.Many2one('fp.ccp', string='CCP', required=True, ondelete='restrict')
    hazard_line_ids = fields.Many2many(
        'fp.haccp.hazard.line', 'fp_haccp_ccp_hazard_line_rel', 'plan_ccp_id', 'hazard_line_id',
        string='Hazards controlled', domain="[('step_id', '=', step_id)]",
    )
    parameter_id = fields.Many2one(
        required=True, compute='_compute_from_ccp', store=True, readonly=False, precompute=True)
    limit_type = fields.Selection(compute='_compute_from_ccp', store=True, readonly=False, precompute=True)
    min_limit = fields.Float(compute='_compute_from_ccp', store=True, readonly=False, precompute=True)
    max_limit = fields.Float(compute='_compute_from_ccp', store=True, readonly=False, precompute=True)
    monitoring_method = fields.Text(compute='_compute_from_ccp', store=True, readonly=False, precompute=True)
    corrective_action = fields.Text(compute='_compute_from_ccp', store=True, readonly=False, precompute=True)
    monitoring_frequency = fields.Char(help="For example every batch, hourly, every 30 minutes.")
    responsible_id = fields.Many2one('res.users', string='Responsible')
    verification = fields.Text(help="How the plan team verifies that monitoring works.")

    @api.depends('ccp_id')
    def _compute_from_ccp(self):
        for rec in self:
            ccp = rec.ccp_id
            rec.parameter_id = ccp.parameter_id
            rec.limit_type = ccp.limit_type or 'max'
            rec.min_limit = ccp.min_limit
            rec.max_limit = ccp.max_limit
            rec.monitoring_method = ccp.monitoring_method
            rec.corrective_action = ccp.corrective_action

    @api.depends('number', 'ccp_id.name')
    def _compute_name(self):
        for rec in self:
            rec.name = "CCP %s: %s" % (rec.number or '', rec.ccp_id.name or '')

    @api.model_create_multi
    def create(self, vals_list):
        next_number = {}
        for vals in vals_list:
            if not vals.get('number') and vals.get('step_id'):
                plan = self.env['fp.haccp.step'].browse(vals['step_id']).plan_id
                if plan.id not in next_number:
                    next_number[plan.id] = max(plan.plan_ccp_ids.mapped('number') or [0])
                next_number[plan.id] += 1
                vals['number'] = next_number[plan.id]
        records = super().create(vals_list)
        # The hazards are chosen on the CCP library entry: picking the CCP adds them to
        # the step's hazard analysis and links them. A CCP whose library entry has no
        # hazard falls back to the significant hazards of its step (all if none).
        for rec in records.filtered(lambda r: not r.hazard_line_ids):
            rec._fp_link_library_hazards()
            if not rec.hazard_line_ids:
                lines = rec.step_id.hazard_line_ids
                rec.hazard_line_ids = lines.filtered('significant') or lines
        return records

    def write(self, vals):
        res = super().write(vals)
        if 'ccp_id' in vals and 'hazard_line_ids' not in vals:
            for rec in self:
                rec._fp_link_library_hazards()
        return res

    def _fp_link_library_hazards(self):
        """Link the CCP to a hazard line of its step for each hazard of its library CCP,
        creating the line (with the hazard's default control measure) when missing."""
        self.ensure_one()
        Line = self.env['fp.haccp.hazard.line']
        lines = self.env['fp.haccp.hazard.line']
        for hazard in self.ccp_id.hazard_ids:
            line = self.step_id.hazard_line_ids.filtered(lambda l: l.hazard_id == hazard)[:1]
            if not line:
                line = Line.create({
                    'step_id': self.step_id.id,
                    'hazard_id': hazard.id,
                    'control_measure': hazard.control_measure,
                })
            lines |= line
        if lines:
            self.hazard_line_ids = [(4, lid) for lid in lines.ids]

    @api.constrains('hazard_line_ids', 'step_id')
    def _check_hazard_lines_step(self):
        for rec in self:
            if rec.hazard_line_ids.step_id - rec.step_id:
                raise UserError(self.env._("A CCP can only control hazards of its own step."))
