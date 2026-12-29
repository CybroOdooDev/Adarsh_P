# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError


def _float_to_time(value):
    hours = int(value) % 24
    minutes = int(round((value - int(value)) * 60))
    if minutes == 60:
        hours, minutes = (hours + 1) % 24, 0
    return time(hours, minutes)


class FpWorkShift(models.Model):
    _name = 'fp.work.shift'
    _description = 'Work Shift'
    _order = 'sequence, start_time, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    start_time = fields.Float(required=True, help="Time the shift starts, in the plant's time zone.")
    end_time = fields.Float(required=True, help="Time the shift ends. Earlier than the start for a night shift.")
    net_hours = fields.Float(
        string='Hours',
        compute='_compute_net_hours',
        store=True,
        help="Total shift duration calculated automatically from start and end times.",
    )
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company',
        index=True,
        default=lambda self: self.env.company,
        help="Leave empty to use the shift in every company.",
    )

    @api.constrains('start_time', 'end_time')
    def _check_times(self):
        for shift in self:
            if not (0 <= shift.start_time < 24 and 0 <= shift.end_time < 24):
                raise UserError(self.env._("Shift times must be between 00:00 and 23:59."))

    @api.depends('start_time', 'end_time')
    def _compute_net_hours(self):
        for shift in self:
            if shift.end_time > shift.start_time:
                shift.net_hours = round(shift.end_time - shift.start_time, 2)
            elif shift.end_time < shift.start_time:
                shift.net_hours = round((24.0 - shift.start_time) + shift.end_time, 2)
            else:
                shift.net_hours = 0.0

    def _fp_start_datetime(self, day, tz):
        """Start of the shift on ``day`` as a naive UTC datetime."""
        self.ensure_one()
        local = tz.localize(datetime.combine(day, _float_to_time(self.start_time)))
        return local.astimezone(pytz.utc).replace(tzinfo=None)

    def _fp_shift_window(self, day, tz=None):
        """Return (start_utc_naive, end_utc_naive) for this shift on ``day``."""
        self.ensure_one()
        tz = tz or pytz.timezone(self.env.user.tz or 'UTC')
        start_dt = self._fp_start_datetime(day, tz)
        end_dt = start_dt + timedelta(hours=self.net_hours)
        return start_dt, end_dt

    @api.model
    def _fp_current(self, now=None, tz=None):
        """The shift running at ``now`` (UTC) and the local date it started on."""
        tz = tz or pytz.timezone(self.env.user.tz or 'UTC')
        now = now or fields.Datetime.now()
        local = pytz.utc.localize(now).astimezone(tz)
        hour = local.hour + local.minute / 60.0
        shifts = self.search(['|', ('company_id', '=', False), ('company_id', '=', self.env.company.id)])
        for shift in shifts:
            if shift.start_time <= shift.end_time:
                if shift.start_time <= hour < shift.end_time:
                    return shift, local.date()
            elif hour >= shift.start_time:
                return shift, local.date()
            elif hour < shift.end_time:
                return shift, local.date() - timedelta(days=1)
        return self.browse(), local.date()

