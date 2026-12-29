# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)


class FpAlert(models.AbstractModel):
    """One entry point for every alert of the suite: CCP deviation, lot on
    hold, certificate or calibration expiry, near-expiry, recall started."""

    _name = 'fp.alert'
    _description = 'Food Processing Alert'

    @api.model
    def _recipients(self, event, plant=None):
        users = self.env['res.users']
        for rule in event.rule_ids.filtered('active'):
            users |= self.env['res.users'].sudo().search([('all_group_ids', 'in', rule.group_id.ids)])
        if plant:
            users = users.filtered(lambda user: user.fp_all_plants or plant in user.fp_plant_ids)
        if not event.critical:
            users = users.filtered(lambda user: event not in user.fp_muted_event_ids)
        return users

    @api.model
    def notify(self, event_code, record, plant=None, subject=None, body=None):
        """Send an alert to the users holding the roles configured for the event.

        :return: the users alerted
        """
        event = self.env['fp.alert.event'].sudo().search([('code', '=', event_code)], limit=1)
        if not event:
            _logger.warning("Unknown alert event %s", event_code)
            return self.env['res.users']
        users = self._recipients(event, plant or getattr(record, 'plant_id', None) or None)
        if not users or not record:
            return users
        subject = subject or event.name
        body = body or self.env._("%(event)s: %(record)s", event=event.name, record=record.display_name)
        channels = set(event.rule_ids.filtered('active').mapped('channel'))
        thread = hasattr(record, 'message_notify')
        if thread and channels & {'message', 'both'}:
            record.sudo().message_notify(
                partner_ids=users.partner_id.ids, subject=subject, body=body, subtype_xmlid='mail.mt_note',
            )
        if hasattr(record, 'activity_schedule') and channels & {'activity', 'both'}:
            for user in users:
                record.sudo().activity_schedule(
                    'mail.mail_activity_data_todo', summary=subject, note=body, user_id=user.id,
                )
        return users
