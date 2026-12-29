# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import _, api, fields, models

PERIODS = ('today', '7', '30', '90')


class FpProcurementDashboard(models.AbstractModel):
    """Data of the Procurement dashboard: purchasing, gate and weighbridge, receipts and supplier control.

    Farmers and collection have their own dashboard and are left out here (farmer partners are excluded
    from every supplier figure). Each section is read with the user's own rights and is left out when the
    user cannot read its records, so a gate guard sees the gate and a buyer sees the purchase orders.
    Every figure carries the window action that opens its records.
    """

    _name = 'fp.procurement.dashboard'
    _inherit = 'fp.collection.dashboard'
    _description = 'Procurement Dashboard'

    # ------------------------------------------------------------------ helpers
    @api.model
    def _can(self, model):
        return model in self.env and self.env[model].has_access('read')

    @api.model
    def _supplier_dom(self, field='partner_id'):
        """Suppliers only: farmers are on the Farmers and Collection dashboard."""
        return [(f'{field}.is_farmer', '=', False)] if 'is_farmer' in self.env['res.partner']._fields else []

    @api.model
    def _count(self, model, domain):
        return self.env[model].search_count(domain) if self._can(model) else 0

    @api.model
    def _po_buckets(self, domain, date_from, date_to, dt_field='date_approve'):
        """[(label, count, amount)] of the purchase orders in ``domain`` per bucket of days."""
        result = []
        for start, end, label in self._buckets(date_from, date_to, 7):
            b_from, b_to = self._datetime_bounds(start, end)
            rows = self.env['purchase.order']._read_group(
                domain + [(dt_field, '>=', b_from), (dt_field, '<', b_to)], aggregates=['__count', 'amount_total:sum'])
            count, amount = rows[0] if rows else (0, 0.0)
            result.append({'label': label, 'qty': count or 0, 'value': amount or 0.0})
        return result

    @api.model
    def _flow_chart(self, confirmed, pick_base, can_pick, date_from, date_to, po_action, pick_action):
        """Value ordered (confirmed orders) against value received (validated receipts) per bucket of days."""
        can_move = can_pick and self.env['stock.move'].has_access('read')
        bars, total_ordered, total_received = [], 0.0, 0.0
        for start, end, label in self._buckets(date_from, date_to, 7):
            b_from, b_to = self._datetime_bounds(start, end)
            ord_dom = confirmed + [('date_approve', '>=', b_from), ('date_approve', '<', b_to)]
            ordered = self.env['purchase.order']._read_group(ord_dom, aggregates=['amount_total:sum'])[0][0] or 0.0
            received = 0.0
            rec_dom = pick_base + [('state', '=', 'done'), ('date_done', '>=', b_from), ('date_done', '<', b_to)]
            if can_move:
                moves = self.env['stock.picking'].search(rec_dom).move_ids.filtered(
                    lambda m: m.state == 'done' and m.purchase_line_id)
                for move in moves:
                    line = move.purchase_line_id
                    line_uom = line.product_uom_id if 'product_uom_id' in line._fields else line.product_uom
                    qty = move.product_uom._compute_quantity(move.quantity, line_uom) \
                        if move.product_uom != line_uom else move.quantity
                    received += qty * line.price_unit
            total_ordered += ordered
            total_received += received
            bars.append({
                'label': label, 'ordered': ordered, 'received': received,
                'ordered_action': po_action(_('Ordered %s', label), ord_dom),
                'received_action': pick_action(_('Received %s', label), rec_dom) if can_pick else False,
            })
        return {
            'bars': bars, 'ordered': total_ordered, 'received': total_received,
            'received_pct': round(total_received / total_ordered * 100) if total_ordered else 0,
            'max': max([b['ordered'] for b in bars] + [b['received'] for b in bars] + [0.0]),
        }

    # ------------------------------------------------------------------ data
    @api.model
    def get_data(self, period='30', partner_id=False, plant_id=False, date_from=False, date_to=False):
        """Everything the dashboard shows. ``date_from`` and ``date_to`` (both) replace the period."""
        custom = bool(date_from and date_to)
        period = 'custom' if custom else (str(period) if str(period) in PERIODS else '30')
        if custom:
            date_from, date_to = sorted((fields.Date.to_date(date_from), fields.Date.to_date(date_to)))
        else:
            date_from, date_to = self._dates(period)
        dt_from, dt_to = self._datetime_bounds(date_from, date_to)
        days = (date_to - date_from).days + 1
        prev_from, prev_to = self._datetime_bounds(date_from - timedelta(days=days), date_from - timedelta(days=1))
        today = fields.Date.context_today(self)
        now = fields.Datetime.now()
        currency = self.env.company.currency_id
        partner = self.env['res.partner'].browse(int(partner_id)) if partner_id else None
        plant = self.env['stock.warehouse'].browse(int(plant_id)) if plant_id else None
        partner_dom = [('partner_id', '=', partner.id)] if partner else []

        data = {
            'period': period,
            'date_from': fields.Date.to_string(date_from),
            'date_to': fields.Date.to_string(date_to),
            'range_label': self._fpd_range_label(period, date_from, date_to),
            'periods': [{'key': key, 'label': label} for key, label in self._period_labels()],
            'currency': {'symbol': currency.symbol, 'position': currency.position},
            'plants': [{'id': w.id, 'name': w.name} for w in self.env['stock.warehouse'].search([])],
            'can_purchase': self._can('purchase.order'),
            'can_gate': self.env.company.fp_gate_entry_enabled and self._can('gate.entry'),
            'can_suppliers': self._can('vendor.approval') or self._can('supplier.certificate'),
        }
        data['purchase'] = self._purchase_data(data, partner_dom, plant, date_from, date_to, dt_from, dt_to,
                                               prev_from, prev_to, now)
        data['gate'] = self._gate_data(partner_dom, dt_from, dt_to, today)
        data['control'] = self._control_data(partner_dom, today)
        data['top'] = self._top_suppliers(plant, dt_from, dt_to)
        data['suppliers'] = data['top'].pop('choices')
        alerts = [item for item in data['control']['items'] if item['alert'] and item['value']]
        data['alerts'] = {
            'count': sum(item['value'] for item in alerts) + data['purchase']['late']['count'],
            'action': alerts[0]['action'] if alerts else data['purchase']['late']['action'],
        }
        return data

    @api.model
    def _period_labels(self):
        return [('today', _('Today')), ('7', _('Last 7 days')), ('30', _('Last 30 days')), ('90', _('Last 90 days'))]

    @api.model
    def _fpd_range_label(self, period, date_from, date_to):
        labels = dict(self._period_labels())
        if period in labels:
            return labels[period]
        return '%s – %s' % (date_from.strftime('%d %b'), date_to.strftime('%d %b %Y'))

    # ---------------------------------------------------------- purchasing
    @api.model
    def _purchase_data(self, data, partner_dom, plant, date_from, date_to, dt_from, dt_to, prev_from, prev_to, now):
        empty = {'orders': [], 'counts': {}, 'late': {'count': 0, 'action': False}}
        if not data['can_purchase']:
            return {**empty, 'hero': None, 'receipts': None}
        PO = self.env['purchase.order']
        base = self._supplier_dom() + partner_dom
        if plant:
            base.append(('picking_type_id.warehouse_id', '=', plant.id))
        confirmed = base + [('state', '=', 'purchase')]
        period_dom = confirmed + [('date_approve', '>=', dt_from), ('date_approve', '<', dt_to)]
        rows = PO._read_group(period_dom, aggregates=['__count', 'amount_total:sum'])
        count, amount = rows[0] if rows else (0, 0.0)
        prev = PO._read_group(confirmed + [('date_approve', '>=', prev_from), ('date_approve', '<', prev_to)],
                              aggregates=['amount_total:sum'])[0][0] or 0.0
        suppliers = len(PO._read_group(period_dom, groupby=['partner_id']))
        bars = self._po_buckets(confirmed, date_from, date_to)

        rfq_dom = base + [('state', 'in', ('draft', 'sent'))]
        approve_dom = base + [('state', '=', 'to approve')]
        rfq = PO._read_group(rfq_dom, aggregates=['__count', 'amount_total:sum'])[0]
        approve = PO._read_group(approve_dom, aggregates=['__count', 'amount_total:sum'])[0]

        # receipts of confirmed orders
        Picking = self.env['stock.picking']
        pick_base = [('purchase_id', '!=', False), ('picking_type_code', '=', 'incoming')] + \
            [(f'purchase_id.{leaf[0]}', leaf[1], leaf[2]) for leaf in base]
        open_dom = pick_base + [('state', 'not in', ('done', 'cancel'))]
        late_dom = open_dom + [('scheduled_date', '<', now)]
        done_dom = pick_base + [('state', '=', 'done'), ('date_done', '>=', dt_from), ('date_done', '<', dt_to)]
        can_pick = self._can('stock.picking')
        received = Picking.search_count(done_dom) if can_pick else 0
        on_time = Picking.search_count(done_dom + [('date_deadline', '!=', False)]) if can_pick else 0
        on_time_ok = 0
        if can_pick and on_time:
            on_time_ok = len(Picking.search(done_dom + [('date_deadline', '!=', False)]).filtered(
                lambda p: p.date_done <= p.date_deadline))
        open_count = Picking.search_count(open_dom) if can_pick else 0
        late_count = Picking.search_count(late_dom) if can_pick else 0

        def po_action(name, domain, context=None):
            return self._action(name, 'purchase.order', domain, ('list', 'form'), context)

        def pick_action(name, domain):
            return self._action(name, 'stock.picking', domain, ('list', 'form'))

        chart = self._flow_chart(confirmed, pick_base, can_pick, date_from, date_to, po_action, pick_action)

        # order list (tabs)
        orders, counts = [], {}
        tabs = (
            ('rfq', rfq_dom, 'date_order desc'),
            ('approve', approve_dom, 'date_order desc'),
            ('confirmed', period_dom, 'date_approve desc'),
            ('late', base + [('state', '=', 'purchase'), ('receipt_status', 'in', ('pending', 'partial')),
                             ('date_planned', '<', now)], 'date_planned asc'),
        )
        state_labels = dict(PO._fields['state']._description_selection(self.env))
        receipt_labels = dict(PO._fields['receipt_status']._description_selection(self.env))
        for key, domain, order in tabs:
            counts[key] = PO.search_count(domain)
            for po in PO.search(domain, order=order, limit=12):
                late = bool(po.state == 'purchase' and po.receipt_status in ('pending', 'partial')
                            and po.date_planned and po.date_planned < now)
                orders.append({
                    'key': f'{key}-{po.id}', 'tab': key, 'id': po.id, 'name': po.name,
                    'partner': po.partner_id.display_name, 'amount': po.amount_total,
                    'date': fields.Date.to_string(fields.Datetime.context_timestamp(self, po.date_order).date())
                    if po.date_order else False,
                    'planned': fields.Date.to_string(fields.Datetime.context_timestamp(self, po.date_planned).date())
                    if po.date_planned else False,
                    'state': po.state, 'state_label': state_labels.get(po.state, po.state),
                    'receipt': receipt_labels.get(po.receipt_status, '') if po.state == 'purchase' else '',
                    'late': late,
                })

        return {
            'hero': {
                'chart': chart,
                'ordered': {
                    'value': amount or 0.0, 'count': count or 0, 'suppliers': suppliers,
                    'trend': self._trend(amount or 0.0, prev), 'bars': bars,
                    'action': po_action(_('Purchase orders confirmed'), period_dom),
                },
                'pipeline': {
                    'rfq_count': rfq[0] or 0, 'rfq_amount': rfq[1] or 0.0,
                    'approve_count': approve[0] or 0, 'approve_amount': approve[1] or 0.0,
                    'action': po_action(_('Requests for quotation'), base + [('state', 'in', ('draft', 'sent', 'to approve'))]),
                },
            },
            'receipts': {
                'open': open_count, 'late': late_count, 'received': received,
                'on_time_pct': round(on_time_ok / on_time * 100) if on_time else None,
                'on_time_ok': on_time_ok, 'on_time_total': on_time,
                'open_action': pick_action(_('Receipts to receive'), open_dom),
                'late_action': pick_action(_('Late receipts'), late_dom),
                'received_action': pick_action(_('Receipts received'), done_dom),
            },
            'late': {'count': late_count, 'action': pick_action(_('Late receipts'), late_dom)},
            'orders': orders,
            'counts': counts,
            'tab_actions': {key: po_action(_('Purchase orders'), domain) for key, domain, __ in tabs},
        }

    # ---------------------------------------------------------- gate and weighbridge
    @api.model
    def _gate_data(self, partner_dom, dt_from, dt_to, today):
        if not self.env.company.fp_gate_entry_enabled or not self._can('gate.entry'):
            return None
        Gate = self.env['gate.entry']
        base = self._supplier_dom() + partner_dom
        period = base + [('entry_datetime', '>=', dt_from), ('entry_datetime', '<', dt_to)]
        inside_dom = base + [('state', 'in', ('entered', 'weighing'))]
        expected_dom = base + [('state', '=', 'expected')]
        hold_dom = base + [('on_hold', '=', True), ('state', 'not in', ('exited', 'cancelled', 'refused'))]
        refused_dom = period + [('state', '=', 'refused')]
        state_labels = dict(Gate._fields['state']._description_selection(self.env))
        vehicles = []
        for entry in Gate.search(inside_dom + [], order='entry_datetime asc', limit=8):
            minutes = int((fields.Datetime.now() - entry.entry_datetime).total_seconds() // 60) \
                if entry.entry_datetime else 0
            vehicles.append({
                'id': entry.id, 'name': entry.display_name, 'partner': entry.partner_id.display_name or '',
                'vehicle': entry.vehicle_number if 'vehicle_number' in entry._fields else '',
                'state': entry.state, 'state_label': state_labels.get(entry.state, entry.state),
                'minutes': minutes, 'on_hold': entry.on_hold,
                'action': {'type': 'ir.actions.act_window', 'res_model': 'gate.entry', 'res_id': entry.id,
                           'views': [[False, 'form']], 'target': 'current'},
            })
        weigh = {'net': 0.0, 'tickets': 0, 'open': 0, 'reweighs': 0, 'action': False, 'open_action': False}
        if self._can('weighbridge.ticket'):
            Ticket = self.env['weighbridge.ticket']
            t_base = self._supplier_dom() + partner_dom
            done = t_base + [('state', '=', 'done'), ('tare_weight_datetime', '>=', dt_from),
                             ('tare_weight_datetime', '<', dt_to)]
            rows = Ticket._read_group(done, aggregates=['__count', 'net_weight:sum', 'reweigh_count:sum'])[0]
            open_dom = t_base + [('state', 'in', ('draft', 'weighed'))]
            weigh = {
                'net': rows[1] or 0.0, 'tickets': rows[0] or 0, 'reweighs': rows[2] or 0,
                'open': Ticket.search_count(open_dom),
                'action': self._action(_('Weighbridge tickets'), 'weighbridge.ticket', done),
                'open_action': self._action(_('Tickets to finish'), 'weighbridge.ticket', open_dom),
            }
        return {
            'arrived': Gate.search_count(period),
            'inside': Gate.search_count(inside_dom),
            'expected': Gate.search_count(expected_dom),
            'on_hold': Gate.search_count(hold_dom),
            'refused': Gate.search_count(refused_dom),
            'vehicles': vehicles,
            'weigh': weigh,
            'actions': {
                'arrived': self._action(_('Gate entries'), 'gate.entry', period),
                'inside': self._action(_('Vehicles inside'), 'gate.entry', inside_dom),
                'expected': self._action(_('Expected vehicles'), 'gate.entry', expected_dom),
                'on_hold': self._action(_('Gate entries on hold'), 'gate.entry', hold_dom),
                'refused': self._action(_('Refused at the gate'), 'gate.entry', refused_dom),
                'new': {'type': 'ir.actions.act_window', 'res_model': 'gate.entry', 'views': [[False, 'form']],
                        'target': 'current'},
            },
        }

    # ---------------------------------------------------------- supplier control
    @api.model
    def _control_data(self, partner_dom, today):
        soon = fields.Date.to_string(today + timedelta(days=30))
        today_s = fields.Date.to_string(today)
        sup = self._supplier_dom()
        items = []

        def add(key, name, model, domain, alert=False, sub=''):
            if not self._can(model):
                return
            items.append({'key': key, 'name': name, 'value': self.env[model].search_count(domain), 'alert': alert,
                          'sub': sub, 'action': self._action(name, model, domain)})

        add('approvals', _('Approvals to decide'), 'vendor.approval',
            sup + partner_dom + [('state', '=', 'submitted')], alert=True, sub=_('submitted'))
        add('approval_expiring', _('Approvals expiring'), 'vendor.approval',
            sup + partner_dom + [('state', '=', 'approved'), ('valid_until', '!=', False),
                                 ('valid_until', '<=', soon)], alert=True, sub=_('within 30 days'))
        add('cert_expired', _('Certificates expired'), 'supplier.certificate',
            sup + partner_dom + [('state', '=', 'expired')], alert=True, sub=_('renew or block'))
        add('cert_expiring', _('Certificates expiring'), 'supplier.certificate',
            sup + partner_dom + [('state', '=', 'expiring')], sub=_('soon'))
        add('cert_review', _('Certificates to review'), 'supplier.certificate',
            sup + partner_dom + [('review_state', '=', 'pending')], sub=_('sent by suppliers'))
        add('audits_due', _('Audits planned'), 'supplier.audit',
            sup + partner_dom + [('state', '=', 'planned'), ('planned_date', '<=', soon)], sub=_('next 30 days'))
        add('audits_overdue', _('Audits overdue'), 'supplier.audit',
            sup + partner_dom + [('state', 'in', ('planned', 'in_progress')), ('planned_date', '<', today_s)],
            alert=True, sub=_('past the planned date'))
        add('scars', _('Open SCARs'), 'supplier.audit.finding',
            sup + partner_dom + [('scar_state', 'in', ('open', 'submitted'))], alert=True,
            sub=_('corrective actions'))
        add('risk_high', _('High-risk suppliers'), 'res.partner',
            [('supplier_rank', '>', 0), ('supplier_risk_level', '=', 'high')]
            + ([('is_farmer', '=', False)] if 'is_farmer' in self.env['res.partner']._fields else [])
            + ([('id', '=', int(partner_dom[0][2]))] if partner_dom else []), alert=True, sub=_('risk assessment'))
        add('gradings_rejected', _('Gradings rejected'), 'intake.grading',
            sup + partner_dom + [('state', '=', 'rejected')], sub=_('intake quality'))

        Partner = self.env['res.partner']
        vendors = [('supplier_rank', '>', 0)] + \
            ([('is_farmer', '=', False)] if 'is_farmer' in Partner._fields else [])
        approved = Partner.search_count(vendors + [('vendor_approved', '=', True)])
        total = Partner.search_count(vendors)
        return {
            'items': items,
            'approved': approved, 'vendors': total,
            'approved_pct': round(approved / total * 100) if total else 0,
            'approved_action': self._action(_('Approved suppliers'), 'res.partner',
                                            vendors + [('vendor_approved', '=', True)], ('list', 'form')),
            'vendors_action': self._action(_('Suppliers'), 'res.partner', vendors, ('list', 'form')),
        }

    # ---------------------------------------------------------- top suppliers
    @api.model
    def _top_suppliers(self, plant, dt_from, dt_to):
        Partner = self.env['res.partner']
        vendors = [('supplier_rank', '>', 0)] + \
            ([('is_farmer', '=', False)] if 'is_farmer' in Partner._fields else [])
        choices = [{'id': p.id, 'name': p.display_name}
                   for p in Partner.search(vendors + [('parent_id', '=', False)], order='name', limit=200)]
        result = {'suppliers': [], 'choices': choices, 'action': False, 'count': 0, 'all_action': False}
        if not self._can('purchase.order'):
            return result
        PO = self.env['purchase.order']
        dom = self._supplier_dom() + [('state', '=', 'purchase'), ('date_approve', '>=', dt_from),
                                      ('date_approve', '<', dt_to)]
        if plant:
            dom.append(('picking_type_id.warehouse_id', '=', plant.id))
        rows = PO._read_group(dom, groupby=['partner_id'], aggregates=['amount_total:sum', '__count'],
                              order='amount_total:sum desc', limit=10)
        total = PO._read_group(dom, aggregates=['amount_total:sum'])[0][0] or 0.0
        grade_labels = dict(Partner._fields['supplier_grade']._description_selection(self.env)) \
            if 'supplier_grade' in Partner._fields else {}
        risk_labels = dict(Partner._fields['supplier_risk_level']._description_selection(self.env)) \
            if 'supplier_risk_level' in Partner._fields else {}
        for partner, amount, count in rows:
            result['suppliers'].append({
                'id': partner.id, 'name': partner.display_name, 'amount': amount or 0.0, 'orders': count,
                'share': round((amount or 0.0) / total * 100, 1) if total else 0.0,
                'city': partner.city or '',
                'grade': grade_labels.get(partner.supplier_grade, '') if grade_labels else '',
                'score': partner.supplier_score if 'supplier_score' in partner._fields else 0.0,
                'risk': partner.supplier_risk_level if risk_labels else False,
                'risk_label': risk_labels.get(partner.supplier_risk_level, '') if risk_labels else '',
                'approved': partner.vendor_approved if 'vendor_approved' in partner._fields else False,
                'action': self._action(_('Purchase orders of %s', partner.display_name), 'purchase.order',
                                       dom + [('partner_id', '=', partner.id)]),
            })
        result['action'] = self._action(_('Suppliers'), 'res.partner', vendors, ('list', 'form'))
        result['count'] = len(PO._read_group(dom, groupby=['partner_id']))
        result['all_action'] = self._action(_('Purchases by supplier'), 'purchase.order', dom, ('list', 'form'),
                                            {'group_by': ['partner_id']})
        return result
