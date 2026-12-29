# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FpShiftHandover(models.Model):
    """Handover log passed from the outgoing shift supervisor to the incoming shift supervisor."""

    _name = 'fp.shift.handover'
    _inherit = ['mail.thread']
    _description = 'Shift Handover Log'
    _order = 'date desc, id desc'
    _check_company_auto = True

    name = fields.Char(string='Title', compute='_compute_name', store=True)
    date = fields.Date(
        required=True,
        default=fields.Date.context_today,
        index=True,
        tracking=True,
    )
    line_id = fields.Many2one(
        'mrp.workcenter',
        string='Production Line',
        required=True,
        index=True,
        tracking=True,
        check_company=True,
    )
    from_shift_id = fields.Many2one(
        'fp.work.shift',
        required=True,
        index=True,
        tracking=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
    )
    to_shift_id = fields.Many2one(
        'fp.work.shift',
        required=True,
        index=True,
        tracking=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
    )
    handed_over_by = fields.Many2one(
        'res.users',
        default=lambda self: self.env.user,
        required=True,
        tracking=True,
    )
    received_by = fields.Many2one(
        'res.users',
        string='Acknowledged By',
        readonly=True,
        tracking=True,
    )
    acknowledged_on = fields.Datetime(
        readonly=True,
        tracking=True,
    )
    production_notes = fields.Text(
        string='Orders / Production Status',
        help="Running, completed, or pending manufacturing orders and stages.",
    )
    issues_notes = fields.Text(
        string='Issues / Machine Notes',
        help="Breakdowns, delays, deviations, or anything needing attention.",
    )
    safety_notes = fields.Text(
        string='Safety / Cleaning Notes',
        help="Sanitation, hygiene checks, holds, or food-safety observations.",
    )
    next_shift_instructions = fields.Text(
        help="Key priorities or tasks for the incoming shift.",
    )
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('submitted', 'Submitted'),
            ('acknowledged', 'Acknowledged'),
        ],
        default='draft',
        required=True,
        index=True,
        tracking=True,
    )
    company_id = fields.Many2one(
        'res.company',
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )

    @api.depends('line_id.name', 'date', 'from_shift_id.name', 'to_shift_id.name')
    def _compute_name(self):
        for rec in self:
            line = rec.line_id.name or 'Line'
            day = rec.date or ''
            frm = rec.from_shift_id.name or ''
            to = rec.to_shift_id.name or ''
            rec.name = f"{line} - {day} ({frm} → {to})"

    @api.constrains('from_shift_id', 'to_shift_id')
    def _check_shifts(self):
        for rec in self:
            if rec.from_shift_id and rec.to_shift_id and rec.from_shift_id == rec.to_shift_id:
                raise ValidationError(self.env._("'From Shift' and 'To Shift' cannot be the same."))

    def action_submit(self):
        for rec in self:
            if rec.state != 'draft':
                continue
            if not any((rec.production_notes, rec.issues_notes, rec.safety_notes, rec.next_shift_instructions)):
                raise UserError(self.env._("Add at least one handover note before submitting."))
            rec.state = 'submitted'
        return True

    def action_acknowledge(self):
        now = fields.Datetime.now()
        for rec in self:
            if rec.state != 'submitted':
                continue
            rec.write({
                'state': 'acknowledged',
                'received_by': self.env.user.id,
                'acknowledged_on': now,
            })
        return True

    def action_reset_draft(self):
        for rec in self:
            if rec.state == 'acknowledged':
                raise UserError(self.env._("Acknowledged handover logs cannot be reset to Draft."))
            rec.state = 'draft'
        return True

