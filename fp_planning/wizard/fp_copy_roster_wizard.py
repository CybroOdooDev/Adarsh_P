# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


def _monday_of(day):
    return day - timedelta(days=day.weekday())


class FpCopyRosterWizard(models.TransientModel):
    _name = 'fp.copy.roster.wizard'
    _description = 'Copy Previous Week Roster'

    source_week_start = fields.Date(
        string='Copy From (Week Start)',
        required=True,
        default=lambda self: _monday_of(fields.Date.context_today(self)),
    )
    target_week_start = fields.Date(
        string='Copy To (Week Start)',
        required=True,
        default=lambda self: _monday_of(fields.Date.context_today(self)) + timedelta(days=7),
    )
    overwrite_existing = fields.Boolean(
        string='Replace Existing Target Shifts',
        default=False,
        help="If checked, existing roster entries in the target week are removed before copying.",
    )
    company_id = fields.Many2one(
        'res.company',
        required=True,
        default=lambda self: self.env.company,
    )

    @api.constrains('source_week_start', 'target_week_start')
    def _check_weeks(self):
        for wiz in self:
            if wiz.source_week_start == wiz.target_week_start:
                raise ValidationError(self.env._("Source week and target week must be different."))

    def action_copy_roster(self):
        self.ensure_one()
        Roster = self.env['fp.shift.roster']
        src_start = self.source_week_start
        src_end = src_start + timedelta(days=6)
        tgt_start = self.target_week_start
        tgt_end = tgt_start + timedelta(days=6)
        offset = tgt_start - src_start

        sources = Roster.search([
            ('company_id', '=', self.company_id.id),
            ('date', '>=', src_start),
            ('date', '<=', src_end),
        ])
        if not sources:
            raise UserError(self.env._(
                "No roster entries found between %(start)s and %(end)s.",
                start=src_start,
                end=src_end,
            ))

        if self.overwrite_existing:
            Roster.search([
                ('company_id', '=', self.company_id.id),
                ('date', '>=', tgt_start),
                ('date', '<=', tgt_end),
            ]).unlink()

        created = 0
        skipped = 0
        for rec in sources:
            new_date = rec.date + offset
            exists = Roster.search_count([
                ('employee_id', '=', rec.employee_id.id),
                ('date', '=', new_date),
                ('shift_id', '=', rec.shift_id.id),
                ('company_id', '=', self.company_id.id),
            ])
            if exists:
                skipped += 1
                continue
            new_state = 'leave' if rec.state == 'leave' else 'draft'
            Roster.create({
                'employee_id': rec.employee_id.id,
                'date': new_date,
                'shift_id': rec.shift_id.id,
                'role_id': rec.role_id.id,
                'state': new_state,
                'leave_reason': rec.leave_reason if new_state == 'leave' else False,
                'company_id': rec.company_id.id,
                'note': rec.note,
            })
            created += 1

        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Shift Planning (%(start)s to %(end)s)', start=tgt_start, end=tgt_end),
            'res_model': 'fp.shift.roster',
            'view_mode': 'calendar,list,form,pivot',
            'domain': [
                ('company_id', '=', self.company_id.id),
                ('date', '>=', tgt_start),
                ('date', '<=', tgt_end),
            ],
            'context': {
                'default_date': tgt_start,
            },
        }

