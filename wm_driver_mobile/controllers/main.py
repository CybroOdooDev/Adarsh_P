"""Endpoints of the Flutter driver application.

Nothing here replaces a workflow: every state change is made by calling the
same model methods as the office screens. Stop status updates keep using the
existing ``/driver/api/stop/<id>/status`` of ``wm_driver_app``.

The only extra permissions given to a driver, always limited to their own
route or stop, are: record the truck check, start their route, collect the
customer's signature, and update the bins at their stop.
"""
from datetime import datetime, time, timedelta

import pytz

from odoo import Command, fields, http
from odoo.exceptions import AccessDenied, AccessError, UserError
from odoo.http import request

from odoo.addons.wm_base.controllers.portal import WmSignaturePortal

KEY_SCOPE = 'rpc'
KEY_PREFIX = 'Driver mobile'
KEY_DAYS = 90
CONTAINER_ACTIONS = ('deliver', 'pickup', 'damaged', 'needs_cleaning')


def _api(route, auth='bearer', **kw):
    return http.route(route, type='jsonrpc', auth=auth, methods=['POST'], cors='*', csrf=False,
                      **({'bearer_scope': KEY_SCOPE} if auth == 'bearer' else {}), **kw)


def _is_driver(user):
    return (user.has_group('wm_base.group_wm_driver') or user.has_group('wm_base.group_wm_ops_manager')
            or user.has_group('base.group_system'))


class DriverMobileApi(http.Controller):

    # ------------------------------------------------------------- session
    @_api('/wm_mobile/login', auth='public')
    def login(self, login=None, password=None, totp=None, device=None):
        """Check the password once and hand the phone its own API key."""
        wsgienv = {'interactive': True, 'base_location': request.httprequest.url_root.rstrip('/'),
                   'HTTP_HOST': request.httprequest.environ['HTTP_HOST'],
                   'REMOTE_ADDR': request.httprequest.environ['REMOTE_ADDR']}
        try:
            info = request.env(user=None, su=False)['res.users'].authenticate(
                {'type': 'password', 'login': login or '', 'password': password or ''}, wsgienv)
        except AccessDenied:
            return {'error': 'Wrong username or password.'}
        user = request.env['res.users'].sudo().browse(info['uid'])
        if user._mfa_url():
            if not totp:
                return {'totp_required': True}
            try:
                user.with_user(user).sudo()._check_credentials(
                    {'type': 'totp', 'token': int(str(totp).replace(' ', ''))}, {'interactive': True})
            except (AccessDenied, ValueError):
                return {'error': 'Wrong verification code.'}
        if not _is_driver(user):
            return {'error': 'This account is not a driver account.'}
        expiry = fields.Datetime.now() + timedelta(days=KEY_DAYS - 1)
        keys = request.env['res.users.apikeys'].with_user(user).sudo()
        name = f"{KEY_PREFIX} - {(device or 'phone')[:40]}"
        keys.search([('user_id', '=', user.id), ('name', '=', name)])._remove()
        key = keys._generate(KEY_SCOPE, name, expiry)
        return {'api_key': key, 'name': user.name, 'expires': fields.Datetime.to_string(expiry)}

    @_api('/wm_mobile/logout')
    def logout(self):
        request.env['res.users.apikeys'].sudo().search([
            ('user_id', '=', request.env.uid), ('name', '=like', f'{KEY_PREFIX}%'),
        ])._remove()
        return {'ok': True}

    # ------------------------------------------------------------- helpers
    def _driver(self):
        user = request.env.user
        if not _is_driver(user):
            raise AccessError(request.env._("Driver API access requires driver privileges."))
        return user.partner_id

    def _own_route(self, route_id):
        route = request.env['wm.route'].browse(int(route_id)).exists()
        if not route or route.sudo().driver_id != self._driver():
            raise AccessError(request.env._("This route is not assigned to you."))
        return route

    def _own_order(self, order_id):
        order = request.env['wm.collection.order'].browse(int(order_id)).exists()
        if not order or order.sudo().driver_id != self._driver():
            raise AccessError(request.env._("This stop is not assigned to you."))
        return order

    def _today_range(self):
        user = request.env.user
        zone = pytz.timezone(user.tz or 'UTC')
        today = fields.Date.context_today(user)
        start, end = (zone.localize(datetime.combine(day, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
                      for day in (today, today + timedelta(days=1)))
        return today, start, end

    def _checklist_state(self, vehicle, day, checklist_type):
        if not vehicle:
            return False
        return bool(request.env['wm.vehicle.maintenance.checklist'].sudo().search_count([
            ('vehicle_id', '=', vehicle.id), ('checklist_type', '=', checklist_type),
            ('date', '=', day), ('state', '=', 'checked')]))

    def _signature_request(self, order):
        return request.env['wm.signature.request'].sudo().search(
            [('reference_doc', '=', f'wm.collection.order,{order.id}'), ('state', '!=', 'cancel')])

    def _stop(self, order):
        order = order.sudo()
        point = order.collection_point_id
        logs = order.status_log_ids.sorted(lambda log: (log.timestamp, log.id))
        allowed = order.collection_point_category_ids or request.env['wm.waste.category'].sudo().search([])
        return {
            'order_id': order.id,
            'name': order.name,
            'state': order.state,
            'last_status': logs[-1:].status or None,
            'route_id': order.route_id.id or None,
            'customer': order.partner_id.name or '',
            'phone': order.partner_id.phone or '',
            'site': point.name or '',
            'address': point.contact_address or '',
            'lat': point.latitude,
            'lng': point.longitude,
            'scheduled_start': fields.Datetime.to_string(order.scheduled_start) if order.scheduled_start else None,
            'signed': 'signed' in self._signature_request(order).mapped('state'),
            'lines': [{'category_id': line.category_id.id, 'category_name': line.category_id.name,
                       'estimated_weight': line.estimated_weight, 'weight': line.weight}
                      for line in order.order_line_ids if line.category_id],
            'categories': [{'id': c.id, 'name': c.name} for c in allowed],
            'containers': [{'id': c.id, 'code': c.name, 'type': c.container_type_id.name, 'status': c.status}
                           for c in point.container_ids],
        }

    # ------------------------------------------------------------- the day
    @_api('/wm_mobile/today')
    def today(self):
        driver = self._driver()
        today, start, end = self._today_range()
        orders = request.env['wm.collection.order'].sudo().search([
            ('driver_id', '=', driver.id), ('state', '!=', 'cancelled'),
            ('scheduled_start', '>=', start), ('scheduled_start', '<', end),
        ], order='scheduled_start, id')
        routes = orders.route_id | request.env['wm.route'].sudo().search(
            [('driver_id', '=', driver.id), ('date', '=', today)])
        # stops follow the route's planned sequence, then their time
        positions = {(route.id, line.collection_point_id.id): index
                     for route in routes
                     for index, line in enumerate(route.line_ids.sorted('sequence'))}
        orders = orders.sorted(lambda o: (o.route_id.id or 0,
                                          positions.get((o.route_id.id, o.collection_point_id.id), 999),
                                          o.scheduled_start or datetime.min))
        items = request.env['wm.checklist.item'].sudo().search([])
        params = request.env['ir.config_parameter'].sudo()
        return {
            'driver': driver.name,
            'date': fields.Date.to_string(today),
            'routes': [{
                'id': route.id, 'name': route.name, 'state': route.state,
                'vehicle': route.vehicle_id.display_name or '',
                'pre_trip_done': route.is_inspected,
                'post_trip_done': self._checklist_state(route.vehicle_id, route.date, 'post_trip'),
            } for route in routes],
            'stops': [self._stop(order) for order in orders],
            'checklist_items': [{'id': i.id, 'name': i.name, 'type': i.checklist_type} for i in items],
            'missed_reasons': [{'id': r.id, 'name': r.name}
                               for r in request.env['wm.missed.reason'].sudo().search([])],
            'tile_url': params.get_str('wm_collection.map_tile_url')
            or 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
        }

    # ------------------------------------------------------------- route
    @_api('/wm_mobile/route/<int:route_id>/checklist')
    def checklist(self, route_id, checklist_type=None, answers=None, note=''):
        route = self._own_route(route_id).sudo()
        if checklist_type not in ('pre_trip', 'post_trip') or not route.vehicle_id:
            return {'error': 'This route has no truck, or the check type is unknown.'}
        items = request.env['wm.checklist.item'].sudo().search([('checklist_type', '=', checklist_type)])
        given = {int(a['item_id']): a for a in answers or []}
        if set(items.ids) - set(given):
            return {'error': 'Answer every item of the check.'}
        passed = all(given[item.id].get('passed') for item in items)
        lines = [Command.create({'item_id': item.id, 'is_passed': bool(given[item.id].get('passed')),
                                 'notes': given[item.id].get('note') or False}) for item in items]
        Checklist = request.env['wm.vehicle.maintenance.checklist'].sudo()
        record = Checklist.search([
            ('vehicle_id', '=', route.vehicle_id.id), ('checklist_type', '=', checklist_type),
            ('state', '=', 'tocheck')], limit=1)
        values = {'date': route.date, 'inspector_id': request.env.uid,
                  # a failed item leaves the check open for the office
                  'state': 'checked' if passed else 'tocheck',
                  'line_ids': [Command.clear()] + lines}
        if record:
            record.write(values)
        else:
            record = Checklist.create(dict(
                values, vehicle_id=route.vehicle_id.id, checklist_type=checklist_type,
                name=f"{'PRE' if checklist_type == 'pre_trip' else 'POST'}/{route.name}"))
        if note or not passed:
            record.message_post(body=note or request.env._("The driver reported failed items."),
                                author_id=request.env.user.partner_id.id)
        return {'ok': True, 'passed': passed}

    @_api('/wm_mobile/route/<int:route_id>/start')
    def start_route(self, route_id):
        route = self._own_route(route_id)
        if route.state != 'dispatched':
            return {'error': 'The dispatcher has not dispatched this route yet.'}
        route.sudo().action_start_route()
        return {'ok': True}

    # ------------------------------------------------------------- signature
    @_api('/wm_mobile/stop/<int:order_id>/signature')
    def signature(self, order_id, image=None, signer_name=''):
        """Signs through the module's own signature request and portal logic."""
        order = self._own_order(order_id).sudo()
        if order.state != 'completed':
            return {'error': 'Complete the pickup before asking for the signature.'}
        if not image or not signer_name.strip():
            return {'error': 'Enter the name and draw the signature.'}
        role = request.env.ref('wm_driver_mobile.sig_role_customer').sudo()
        template = request.env.ref('wm_driver_mobile.sig_template_pickup').sudo()
        existing = self._signature_request(order).filtered(lambda r: r.template_id == template)
        if 'signed' in existing.mapped('state'):
            return {'ok': True}
        sign_request = existing[:1] or request.env['wm.signature.request'].sudo().create({
            'template_id': template.id,
            'reference_doc': f'wm.collection.order,{order.id}',
            'company_id': order.company_id.id,
            'signer_ids': [Command.create({'partner_id': order.partner_id.id, 'role_id': role.id})],
        })
        sign_request.state = 'sent'  # signed on the spot, so no e-mail is sent
        result = WmSignaturePortal().signature_submit(
            token=sign_request.signer_ids[:1].access_token,
            filled_fields=[{'item_id': template.item_ids[:1].id, 'value': '', 'signature': image}])
        if not result.get('success'):
            return {'error': result.get('error') or 'The signature was not accepted.'}
        order.message_post(body=request.env._("Signed on the driver's phone by %s.", signer_name.strip()))
        return {'ok': True}

    # ------------------------------------------------------------- bins
    @_api('/wm_mobile/container')
    def container(self, code=None, order_id=None, action=None):
        """Look a bin up by its barcode and optionally record what happened to it."""
        order = self._own_order(order_id).sudo()
        point = order.collection_point_id
        bin_ = request.env['wm.container'].sudo().search(
            [('name', '=', (code or '').strip()), ('company_id', 'in', (False, order.company_id.id))], limit=1)
        if not bin_:
            return {'error': 'No bin has this barcode.'}
        if bin_.collection_point_id and bin_.collection_point_id != point:
            return {'error': f'This bin belongs to another site: {bin_.collection_point_id.name}.'}
        if action:
            if action not in CONTAINER_ACTIONS:
                return {'error': 'Unknown action.'}
            if order.state not in ('dispatched', 'in_progress', 'completed', 'signed'):
                return {'error': 'This stop is not active.'}
            if action == 'deliver':
                bin_.write({'collection_point_id': point.id, 'partner_id': order.partner_id.id,
                            'status': 'deployed', 'deployed_date': fields.Date.context_today(bin_)})
            elif action == 'pickup':
                bin_.write({'collection_point_id': False, 'partner_id': False, 'status': 'in_yard'})
            else:
                bin_.status = action
            bin_.message_post(body=request.env._("%(action)s by the driver app (order %(order)s).",
                                                 action=action, order=order.name),
                              author_id=request.env.user.partner_id.id)
        return {'container': {'id': bin_.id, 'code': bin_.name, 'type': bin_.container_type_id.name,
                              'status': bin_.status, 'site': bin_.collection_point_id.name or 'Yard'}}
