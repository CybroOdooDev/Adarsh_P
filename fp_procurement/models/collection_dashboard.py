from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models

PERIODS = ('today', '7', '30', '90')


class FpCollectionDashboard(models.AbstractModel):
    """Data of the Farmers and Collection dashboard.

    Everything is read with the user's own rights, so a clerk sees the centres they work at;
    the movement section is for supervisors and the payment section for managers.
    Every tile, chart and row carries the window action that opens its records.
    """

    _name = 'fp.collection.dashboard'
    _description = 'Farmers and Collection Dashboard'

    # ------------------------------------------------------------------ helpers
    @api.model
    def _dates(self, period):
        today = fields.Date.context_today(self)
        days = 1 if period == 'today' else int(period)
        return today - timedelta(days=days - 1), today

    @api.model
    def _datetime_bounds(self, date_from, date_to):
        """UTC bounds of the user's days, for datetime fields."""
        tz = pytz.timezone(self.env.context.get('tz') or self.env.user.tz or 'UTC')

        def to_utc(day):
            return fields.Datetime.to_string(
                tz.localize(datetime.combine(day, time.min)).astimezone(pytz.utc).replace(tzinfo=None))
        return to_utc(date_from), to_utc(date_to + timedelta(days=1))

    @api.model
    def _action(self, name, model, domain, views=('list', 'form'), context=None):
        return {
            'type': 'ir.actions.act_window', 'name': name, 'res_model': model,
            'views': [[False, view] for view in views], 'domain': domain, 'context': context or {},
            'target': 'current',
        }

    @api.model
    def _tile(self, key, name, value, action, unit='', sub='', status='ok', digits=0):
        return {'key': key, 'name': name, 'value': round(value or 0.0, digits), 'unit': unit, 'sub': sub,
                'status': status, 'action': action, 'digits': digits}

    @api.model
    def _chart(self, key, name, chart_type, labels, datasets, action=None, unit='', horizontal=False, wide=False):
        return {'key': key, 'name': name, 'type': chart_type, 'labels': labels, 'datasets': datasets,
                'action': action, 'unit': unit, 'horizontal': horizontal, 'wide': wide}

    @api.model
    def _model(self, model):
        # stock figures are read as superuser: clerks have no Inventory rights, the dashboard filters
        # their loads and stock to their own centres instead
        return self.env[model].sudo() if model.startswith('stock.') else self.env[model]

    @api.model
    def _group(self, model, domain, groupby, aggregate, order=None, limit=None):
        rows = self._model(model)._read_group(domain, groupby=[groupby], aggregates=[aggregate], order=order,
                                              limit=limit)
        return [(group, value or 0.0) for group, value in rows]

    @api.model
    def _sum(self, model, domain, field):
        return self._model(model)._read_group(domain, aggregates=[f'{field}:sum'])[0][0] or 0.0

    @api.model
    def _load_domain(self, centre, product):
        """Centre loads (Centre Dispatch transfers) of a centre (sent or received) and product.

        Clerks only see the loads of their own centres.
        """
        dom = [('fp_collection_role', '=', 'dispatch')]
        if product:
            dom.append(('fp_product_id', '=', product.id))
        if centre:
            dom += ['|', ('fp_centre_id', '=', centre.id), ('fp_dest_centre_id', '=', centre.id)]
        if not self.env.user.has_group('fp_procurement.group_collection_supervisor'):
            uid = self.env.uid
            dom += ['|', ('fp_centre_id.user_ids', 'in', uid), ('fp_dest_centre_id.user_ids', 'in', uid)]
        return dom

    @api.model
    def _stock_action(self, name, domain):
        return {
            'type': 'ir.actions.act_window', 'name': name, 'res_model': 'stock.quant',
            'views': [[False, 'list']], 'domain': domain, 'target': 'current',
            'context': {'search_default_locationgroup': 1, 'create': False},
        }

    @api.model
    def _new_dispatch_action(self, centre):
        """Form of a new Centre Dispatch transfer, from the given centre if any."""
        Stock = self.env['fp.collection.stock']
        warehouse = (centre.warehouse_id if centre else None) or self.env['fp.collection.centre'].search(
            [('warehouse_id', '!=', False)], limit=1).warehouse_id
        context = {'default_fp_destination_type': 'plant'}
        if warehouse:
            context['default_picking_type_id'] = Stock._picking_type(warehouse, 'dispatch').id
        if centre:
            context.update(default_fp_centre_id=centre.id,
                           default_location_id=Stock._centre_location(centre).id)
        return {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'views': [[False, 'form']],
                'target': 'current', 'context': context}

    @api.model
    def _label(self, record):
        return record.display_name if record else _('None')

    @api.model
    def _trend(self, current, previous):
        """Change against the previous period in %, or None when there is nothing to compare with."""
        if not previous:
            return None
        return round((current - previous) / abs(previous) * 100.0, 1)

    @api.model
    def _buckets(self, date_from, date_to, count):
        """Split the days into at most ``count`` consecutive buckets: [(start, end, label)]."""
        days = (date_to - date_from).days + 1
        count = max(1, min(count, days))
        buckets, start = [], date_from
        for index in range(count):
            size = days // count + (1 if index < days % count else 0)
            end = start + timedelta(days=size - 1)
            buckets.append((start, end, start.strftime('%d %b')))
            start = end + timedelta(days=1)
        return buckets

    @api.model
    def _daily(self, domain, date_from, date_to):
        """{day: (quantity, amount)} of the deliveries in ``domain`` between the two days."""
        rows = self.env['fp.farmer.collection']._read_group(
            domain + [('collection_date', '>=', fields.Date.to_string(date_from)),
                      ('collection_date', '<=', fields.Date.to_string(date_to))],
            groupby=['collection_date:day'], aggregates=['quantity:sum', 'amount:sum'])
        return {fields.Date.to_date(day): (qty or 0.0, amount or 0.0) for day, qty, amount in rows}

    @api.model
    def _bucket_sums(self, daily, buckets):
        result = []
        for start, end, label in buckets:
            qty = amount = 0.0
            day = start
            while day <= end:
                q, a = daily.get(day, (0.0, 0.0))
                qty, amount = qty + q, amount + a
                day += timedelta(days=1)
            result.append((label, qty, amount))
        return result

    # ------------------------------------------------------------------ data
    @api.model
    def get_data(self, period='7', centre_id=False, product_id=False, date_from=False, date_to=False):
        """Everything the dashboard shows. ``date_from`` and ``date_to`` (both) replace the period."""
        custom = bool(date_from and date_to)
        period = 'custom' if custom else (str(period) if str(period) in PERIODS else '7')
        user = self.env.user
        is_supervisor = user.has_group('fp_procurement.group_collection_supervisor')
        is_manager = user.has_group('fp_procurement.group_collection_manager')
        centre = self.env['fp.collection.centre'].browse(int(centre_id)) if centre_id else None
        product = self.env['product.product'].browse(int(product_id)) if product_id else None
        if custom:
            date_from, date_to = sorted((fields.Date.to_date(date_from), fields.Date.to_date(date_to)))
        else:
            date_from, date_to = self._dates(period)
        dt_from, dt_to = self._datetime_bounds(date_from, date_to)
        currency = self.env.company.currency_id

        centre_dom = [('centre_id', '=', centre.id)] if centre else []
        product_dom = [('product_id', '=', product.id)] if product else []
        day_from, day_to = fields.Date.to_string(date_from), fields.Date.to_string(date_to)
        period_dom = [('collection_date', '>=', day_from), ('collection_date', '<=', day_to)]
        col_dom = [('state', 'in', ('confirmed', 'settled'))] + period_dom + centre_dom + product_dom
        Collection = self.env['fp.farmer.collection']

        products = self.env['product.product'].search([('fp_farmer_collectable', '=', True)])
        uom = product.uom_id if product else (products.uom_id if len(products.uom_id) == 1 else None)
        unit = uom.name if uom else ''

        sections = []

        # ---------------------------------------------------------- collection
        qty = self._sum('fp.farmer.collection', col_dom, 'quantity')
        amount = self._sum('fp.farmer.collection', col_dom, 'amount')
        deliveries = Collection.search_count(col_dom)
        farmers = len(Collection._read_group(col_dom, groupby=['farmer_id']))
        active_farmers = self.env['res.partner'].search_count(
            [('is_farmer', '=', True), ('farmer_state', '=', 'active')]
            + ([('collection_centre_id', '=', centre.id)] if centre else []))
        rejected_dom = [('state', '=', 'rejected')] + period_dom + centre_dom + product_dom
        rejected = Collection.search_count(rejected_dom)
        rejected_pct = rejected / (rejected + deliveries) * 100.0 if (rejected + deliveries) else 0.0
        shifts_on = self.env['fp.collection.shift']._shift_collection_enabled()
        open_sheet_dom = [('state', '=', 'open')] + centre_dom + product_dom
        open_sheets = self.env['fp.collection.shift.sheet'].search_count(open_sheet_dom)
        late_sheets = self.env['fp.collection.shift.sheet'].search_count(
            open_sheet_dom + [('collection_date', '<', day_to)])
        pending_dom = [('location_id.fp_collection_centre_id', '!=', False)] + product_dom \
            + ([('location_id.fp_collection_centre_id', '=', centre.id)] if centre else [])
        if not is_supervisor:
            pending_dom.append(('location_id.fp_collection_centre_id.user_ids', 'in', user.id))
        pending_qty = self._sum('stock.quant', pending_dom, 'quantity')
        tiles = [
            self._tile('collected_qty', _('Collected'), qty,
                       self._action(_('Collections'), 'fp.farmer.collection', col_dom), unit,
                       _('%s deliveries', deliveries), digits=1),
            self._tile('collected_value', _('Purchase Value'), amount,
                       self._action(_('Collections'), 'fp.farmer.collection', col_dom), currency.symbol,
                       _('Average rate %(rate)s %(symbol)s', rate=round(amount / qty, 2) if qty else 0,
                         symbol=currency.symbol), digits=2),
            self._tile('farmers', _('Farmers Delivered'), farmers,
                       self._action(_('Farmers'), 'res.partner',
                                    [('id', 'in', Collection._read_group(col_dom, aggregates=['farmer_id:array_agg'])
                                      [0][0] or [])]),
                       sub=_('of %s active farmers', active_farmers)),
            self._tile('rejected', _('Rejected Deliveries'), rejected,
                       self._action(_('Rejected Deliveries'), 'fp.farmer.collection', rejected_dom),
                       sub=_('%.1f %% of deliveries', rejected_pct),
                       status='danger' if rejected_pct > 10 else 'warn' if rejected_pct > 5 else 'ok'),
        ]
        if shifts_on:
            tiles.append(self._tile(
                'open_sheets', _('Open Shift Sheets'), open_sheets,
                self._action(_('Open Shift Sheets'), 'fp.collection.shift.sheet', open_sheet_dom),
                sub=_('%s from earlier days', late_sheets) if late_sheets else _('all from today'),
                status='warn' if late_sheets else 'ok'))
        tiles += [
            self._tile('pending_dispatch', _('Waiting for Dispatch'), pending_qty,
                       self._stock_action(_('Waiting for Dispatch'), pending_dom), unit,
                       _('in stock at the centres'), digits=1),
        ]

        daily = dict(self._group('fp.farmer.collection', col_dom, 'collection_date:day', 'quantity:sum',
                                 order='collection_date:day asc'))
        daily_amount = dict(self._group('fp.farmer.collection', col_dom, 'collection_date:day', 'amount:sum',
                                        order='collection_date:day asc'))
        days, day = [], date_from
        while day <= date_to:
            days.append(day)
            day += timedelta(days=1)
        by_centre = self._group('fp.farmer.collection', col_dom, 'centre_id', 'quantity:sum',
                                order='quantity:sum desc', limit=12)
        by_shift = self._group('fp.farmer.collection', col_dom, 'shift_id', 'quantity:sum')
        top_farmers = self._group('fp.farmer.collection', col_dom, 'farmer_id', 'quantity:sum',
                                  order='quantity:sum desc', limit=10)
        by_state = self._group('fp.farmer.collection', period_dom + centre_dom + product_dom
                               + [('state', '!=', 'cancelled')], 'state', '__count')
        states = dict(Collection._fields['state']._description_selection(self.env))
        charts = [
            self._chart('daily', _('Daily Collection'), 'bar' if len(days) <= 31 else 'line',
                        [d.strftime('%d %b') for d in days],
                        [{'label': _('Quantity'), 'data': [round(daily.get(d, 0.0), 2) for d in days]},
                         {'label': _('Average Rate'), 'type': 'line', 'yAxisID': 'y1',
                          'data': [round(daily_amount.get(d, 0.0) / daily[d], 2) if daily.get(d) else None
                                   for d in days]}],
                        self._action(_('Collections'), 'fp.farmer.collection', col_dom,
                                     ('graph', 'pivot', 'list', 'form')),
                        unit, wide=True),
            self._chart('by_centre', _('Collection by Centre'), 'bar', [self._label(c) for c, _v in by_centre],
                        [{'label': _('Quantity'), 'data': [round(v, 2) for _c, v in by_centre]}],
                        self._action(_('Collections'), 'fp.farmer.collection', col_dom, ('pivot', 'list', 'form'),
                                     {'pivot_row_groupby': ['centre_id']}), unit),
        ]
        if shifts_on:
            charts.append(self._chart(
                'by_shift', _('Collection by Shift'), 'doughnut', [self._label(s) for s, _v in by_shift],
                [{'label': _('Quantity'), 'data': [round(v, 2) for _s, v in by_shift]}],
                self._action(_('Collections'), 'fp.farmer.collection', col_dom, ('pivot', 'list', 'form'),
                             {'pivot_row_groupby': ['shift_id']}), unit))
        charts += [
            self._chart('top_farmers', _('Top 10 Farmers'), 'bar', [self._label(f) for f, _v in top_farmers],
                        [{'label': _('Quantity'), 'data': [round(v, 2) for _f, v in top_farmers]}],
                        self._action(_('Collections'), 'fp.farmer.collection', col_dom, ('pivot', 'list', 'form'),
                                     {'pivot_row_groupby': ['farmer_id']}), unit, horizontal=True),
            self._chart('by_state', _('Deliveries by Status'), 'doughnut',
                        [states.get(s, s) for s, _v in by_state],
                        [{'label': _('Deliveries'), 'data': [v for _s, v in by_state]}],
                        self._action(_('Deliveries'), 'fp.farmer.collection',
                                     period_dom + centre_dom + product_dom, ('list', 'form'))),
        ]
        sections.append({'key': 'collection', 'name': _('Collection'), 'tiles': tiles, 'charts': charts})

        # ---------------------------------------------------------- movement and stock
        if is_supervisor:
            load_dom = self._load_domain(centre, product)
            Picking = self.env['stock.picking']
            transit_dom = load_dom + [('fp_load_state', '=', 'dispatched')]
            in_transit = Picking.search(transit_dom, order='fp_dispatch_date asc')
            late_limit = fields.Datetime.now() - timedelta(days=1)
            late = in_transit.filtered(lambda d: d.fp_dispatch_date and d.fp_dispatch_date < late_limit)
            received_dom = load_dom + [('fp_load_state', '=', 'received'), ('fp_received_date', '>=', dt_from),
                                       ('fp_received_date', '<', dt_to)]
            dispatched_qty = self._sum('stock.picking', received_dom, 'fp_dispatched_qty')
            received_qty = self._sum('stock.picking', received_dom, 'fp_received_qty')
            shrink_qty = self._sum('stock.picking', received_dom, 'fp_shrinkage_qty')
            shrink_pct = shrink_qty / dispatched_qty * 100.0 if dispatched_qty else 0.0
            tolerance = float(self.env['ir.config_parameter'].sudo().get_param(
                'fp_procurement.collection_shrinkage_tolerance', 0.5) or 0.5)
            over_dom = received_dom + [('fp_over_tolerance', '=', True)]
            over = Picking.search_count(over_dom)

            stock_dom = [('location_id.fp_collection_centre_id', '!=', False)] + product_dom
            if centre:
                stock_dom.append(('location_id.fp_collection_centre_id', '=', centre.id))
            centre_stock = self._sum('stock.quant', stock_dom, 'quantity')
            transit_stock_dom = [('location_id.fp_centre_role', '=', 'transit')] + product_dom
            transit_stock = self._sum('stock.quant', transit_stock_dom, 'quantity')
            stock_action = self._stock_action(_('Stock at Centres'), stock_dom)
            tiles = [
                self._tile('in_transit', _('Loads in Transit'), len(in_transit),
                           self._action(_('Loads in Transit'), 'stock.picking', transit_dom),
                           sub=_('%(qty)s %(unit)s on the road, %(late)s over 1 day', unit=unit, late=len(late),
                                 qty=round(sum(in_transit.mapped('fp_dispatched_qty')), 1)),
                           status='warn' if late else 'ok'),
                self._tile('received', _('Received'), received_qty,
                           self._action(_('Received Loads'), 'stock.picking', received_dom), unit,
                           _('of %(qty)s dispatched', qty=round(dispatched_qty, 1)), digits=1),
                self._tile('shrinkage', _('Transit Shrinkage'), shrink_pct,
                           self._action(_('Received Loads'), 'stock.picking', received_dom), '%',
                           _('%(qty)s %(unit)s, tolerance %(tol)s %%', qty=round(shrink_qty, 1), unit=unit,
                             tol=tolerance),
                           status='danger' if shrink_pct > 2 * tolerance else 'warn' if shrink_pct > tolerance
                           else 'ok', digits=2),
                self._tile('over_tolerance', _('Loads over Tolerance'), over,
                           self._action(_('Loads over Tolerance'), 'stock.picking', over_dom),
                           sub=_('shrinkage NCRs opened'), status='danger' if over else 'ok'),
                self._tile('centre_stock', _('Stock at Centres'), centre_stock, stock_action, unit,
                           _('%(qty)s %(unit)s in Centre Transit', qty=round(transit_stock, 1), unit=unit),
                           digits=1),
            ]

            sent = dict(self._group('stock.picking', received_dom, 'fp_centre_id', 'fp_dispatched_qty:sum'))
            got = dict(self._group('stock.picking', received_dom, 'fp_centre_id', 'fp_received_qty:sum'))
            lost = dict(self._group('stock.picking', received_dom, 'fp_centre_id', 'fp_shrinkage_qty:sum'))
            disp_centres = sorted(sent, key=lambda c: -sent[c])[:12]
            stock_rows = self._group('stock.quant', stock_dom, 'location_id', 'quantity:sum',
                                     order='quantity:sum desc', limit=12)
            transit_stock_rows = self._group('stock.quant', transit_stock_dom, 'location_id', 'quantity:sum')
            period_loads = load_dom + [('fp_dispatch_date', '>=', dt_from), ('fp_dispatch_date', '<', dt_to),
                                       ('fp_load_state', '!=', 'cancelled')]
            by_dstate = self._group('stock.picking', period_loads, 'fp_load_state', '__count')
            dstates = dict(Picking._fields['fp_load_state']._description_selection(self.env))
            charts = [
                self._chart('dispatch_vs_receipt', _('Dispatched vs Received by Centre'), 'bar',
                            [self._label(c) for c in disp_centres],
                            [{'label': _('Dispatched'), 'data': [round(sent[c], 2) for c in disp_centres]},
                             {'label': _('Received'), 'data': [round(got.get(c, 0.0), 2) for c in disp_centres]}],
                            self._action(_('Received Loads'), 'stock.picking', received_dom), unit),
                self._chart('shrinkage_by_centre', _('Shrinkage % by Centre'), 'bar',
                            [self._label(c) for c in disp_centres],
                            [{'label': _('Shrinkage %'),
                              'data': [round(lost.get(c, 0.0) / sent[c] * 100.0, 2) if sent[c] else 0.0
                                       for c in disp_centres]}],
                            self._action(_('Received Loads'), 'stock.picking', received_dom), '%'),
                self._chart('stock_by_location', _('Stock by Centre'), 'bar',
                            [loc.fp_collection_centre_id.name or loc.name for loc, _v in stock_rows]
                            + [loc.name for loc, _v in transit_stock_rows],
                            [{'label': _('On Hand'), 'data': [round(v, 2) for _l, v in stock_rows]
                              + [round(v, 2) for _l, v in transit_stock_rows]}],
                            stock_action, unit, horizontal=True),
                self._chart('dispatch_status', _('Loads by Status'), 'doughnut',
                            [dstates.get(s, s) for s, _v in by_dstate],
                            [{'label': _('Loads'), 'data': [v for _s, v in by_dstate]}],
                            self._action(_('Centre Loads'), 'stock.picking', period_loads)),
            ]
            sections.append({'key': 'movement', 'name': _('Loads, Transit and Stock'), 'tiles': tiles,
                             'charts': charts})

        # ---------------------------------------------------------- settlement and payment
        if is_manager:
            Move = self.env['account.move']
            bill_dom = [('move_type', '=', 'in_invoice'), ('state', '=', 'posted'),
                        ('partner_id.is_farmer', '=', True),
                        ('payment_state', 'in', ('not_paid', 'partial'))]
            if centre:
                bill_dom.append(('partner_id.collection_centre_id', '=', centre.id))
            unpaid = self._sum('account.move', bill_dom, 'amount_residual_signed')
            unpaid_count = Move.search_count(bill_dom)
            unbilled_dom = [('state', 'in', ('confirmed',)), ('settlement_id', '=', False)] + centre_dom + product_dom
            unbilled = self._sum('fp.farmer.collection', unbilled_dom, 'amount')
            Settlement = self.env['fp.farmer.settlement']
            to_bill_dom = [('state', '=', 'computed')]
            Run = self.env['fp.farmer.payment.run']
            run_dom = [('state', '=', 'approved')]
            run_amount = self._sum('fp.farmer.payment.run', run_dom, 'amount_total')
            open_deduction_dom = [('state', '=', 'approved')] + (
                [('farmer_id.collection_centre_id', '=', centre.id)] if centre else [])
            deductions = self._sum('fp.farmer.deduction', open_deduction_dom, 'balance')
            tiles = [
                self._tile('unpaid_bills', _('Unpaid Farmer Bills'), abs(unpaid),
                           self._action(_('Unpaid Farmer Bills'), 'account.move', bill_dom), currency.symbol,
                           _('%s bills', unpaid_count), status='warn' if unpaid_count else 'ok', digits=2),
                self._tile('unsettled', _('Not Yet Settled'), unbilled,
                           self._action(_('Collections not Settled'), 'fp.farmer.collection', unbilled_dom),
                           currency.symbol, _('confirmed deliveries without a settlement'), digits=2),
                self._tile('to_bill', _('Settlements to Bill'), Settlement.search_count(to_bill_dom),
                           self._action(_('Settlements to Bill'), 'fp.farmer.settlement', to_bill_dom),
                           sub=_('computed, bills not created')),
                self._tile('runs_to_pay', _('Payment Runs to Pay'), Run.search_count(run_dom),
                           self._action(_('Payment Runs to Pay'), 'fp.farmer.payment.run', run_dom),
                           sub=_('%(amount)s %(symbol)s approved', amount=round(run_amount, 2),
                                 symbol=currency.symbol)),
                self._tile('deductions', _('Open Deductions'), deductions,
                           self._action(_('Open Deductions'), 'fp.farmer.deduction', open_deduction_dom),
                           currency.symbol, _('advances and loans still to recover'), digits=2),
            ]
            pay_status = self._group('fp.farmer.settlement', [('state', '=', 'billed')], 'payment_status',
                                     'net_amount:sum')
            pstates = dict(Settlement._fields['payment_status']._description_selection(self.env))
            unpaid_by_centre = self._group('account.move', bill_dom, 'partner_id.collection_centre_id',
                                           'amount_residual:sum', order='amount_residual:sum desc', limit=12)
            charts = [
                self._chart('settlement_payment', _('Billed Settlements by Payment Status'), 'doughnut',
                            [pstates.get(s, s or _('None')) for s, _v in pay_status],
                            [{'label': _('Net Payable'), 'data': [round(v, 2) for _s, v in pay_status]}],
                            self._action(_('Settlements'), 'fp.farmer.settlement', [('state', '=', 'billed')]),
                            currency.symbol),
                self._chart('unpaid_by_centre', _('Unpaid Farmer Bills by Centre'), 'bar',
                            [self._label(c) for c, _v in unpaid_by_centre],
                            [{'label': _('Still Due'), 'data': [round(v, 2) for _c, v in unpaid_by_centre]}],
                            self._action(_('Unpaid Farmer Bills'), 'account.move', bill_dom), currency.symbol),
            ]
            sections.append({'key': 'payment', 'name': _('Settlement and Payment'), 'tiles': tiles,
                             'charts': charts})

        hero = self._hero(date_from, date_to, centre, product, unit, currency, is_supervisor, is_manager)
        loads, load_counts = self._loads(dt_from, dt_to, centre, product)
        centres = self.env['fp.collection.centre'].search(
            [] if is_supervisor else [('user_ids', 'in', user.id)])
        return {
            'hero': hero,
            'loads': loads,
            'load_counts': load_counts,
            'transit': self._transit(centre, product),
            'alerts': self._alerts(centre, product),
            'top_farmers': self._top_farmers(col_dom, farmers, active_farmers, unit),
            'range_label': self._range_label(date_from, date_to),
            'stats': [tile for section in sections for tile in section['tiles']],
            'currency': {'symbol': currency.symbol, 'position': currency.position},
            'can_create_sheet': (self.env['fp.collection.shift']._shift_collection_enabled()
                                 and self.env['fp.collection.shift.sheet'].has_access('create')),
            'can_open_loads': self.env['stock.picking'].has_access('read'),
            'period': period,
            'periods': [{'key': key, 'label': _('Today') if key == 'today' else _('%s days', key)}
                        for key in PERIODS],
            'date_from': fields.Date.to_string(date_from), 'date_to': fields.Date.to_string(date_to),
            'centres': [{'id': c.id, 'name': c.display_name} for c in centres],
            'products': [{'id': p.id, 'name': p.display_name} for p in products],
            'centre_id': centre.id if centre else False,
            'product_id': product.id if product else False,
            'sections': sections,
        }

    # ------------------------------------------------------------------ hero cards
    @api.model
    def _hero(self, date_from, date_to, centre, product, unit, currency, is_supervisor, is_manager):
        base_dom = [('state', 'in', ('confirmed', 'settled'))] \
            + ([('centre_id', '=', centre.id)] if centre else []) \
            + ([('product_id', '=', product.id)] if product else [])
        days = (date_to - date_from).days + 1
        prev_to = date_from - timedelta(days=1)
        prev_from = prev_to - timedelta(days=days - 1)
        bar_buckets = self._buckets(date_to - timedelta(days=6), date_to, 7) if days < 7 \
            else self._buckets(date_from, date_to, 7)
        point_buckets = self._buckets(date_from, date_to, 12)
        first = min(prev_from, bar_buckets[0][0])
        daily = self._daily(base_dom, first, date_to)

        def total(start, end):
            qty = amount = 0.0
            day = start
            while day <= end:
                q, a = daily.get(day, (0.0, 0.0))
                qty, amount = qty + q, amount + a
                day += timedelta(days=1)
            return qty, amount
        qty, amount = total(date_from, date_to)
        prev_qty, prev_amount = total(prev_from, prev_to)
        rate = amount / qty if qty else 0.0
        prev_rate = prev_amount / prev_qty if prev_qty else 0.0
        period_dom = base_dom + [('collection_date', '>=', fields.Date.to_string(date_from)),
                                 ('collection_date', '<=', fields.Date.to_string(date_to))]
        Collection = self.env['fp.farmer.collection']
        deliveries = Collection.search_count(period_dom)
        farmers = len(Collection._read_group(period_dom, groupby=['farmer_id']))
        collections = self._action(_('Collections'), 'fp.farmer.collection', period_dom,
                                   ('list', 'pivot', 'graph', 'form'))
        hero = {
            'collected': {
                'value': round(qty, 2), 'unit': unit, 'trend': self._trend(qty, prev_qty),
                'sub': _('%(deliveries)s deliveries from %(farmers)s farmers', deliveries=deliveries,
                         farmers=farmers),
                'action': collections,
            },
            'amount': {
                'value': round(amount, 2), 'trend': self._trend(amount, prev_amount),
                'bars': [{'label': label, 'value': round(a, 2), 'qty': round(q, 2)}
                         for label, q, a in self._bucket_sums(daily, bar_buckets)],
                'action': collections,
            },
            'rate': {
                'value': round(rate, 2), 'unit': unit, 'trend': self._trend(rate, prev_rate),
                'points': [{'label': label, 'value': round(a / q, 2) if q else None}
                           for label, q, a in self._bucket_sums(daily, point_buckets)],
                'action': collections,
            },
        }
        new_dispatch = self._new_dispatch_action(centre)
        if is_manager:
            hero['payout'] = self._hero_payout(centre, currency, date_from, date_to, amount)
        elif is_supervisor:
            hero['payout'] = self._hero_stock(centre, product, unit, new_dispatch)
        else:
            hero['payout'] = self._hero_waiting(centre, product, unit, new_dispatch)
        return hero

    @api.model
    def _payment_modes(self, payments):
        """{payment id: mode}: the mode of its payment-run line, else bank or cash from its journal."""
        lines = self.env['fp.farmer.payment.run.line'].sudo().search([('payment_id', 'in', payments.ids)])
        by_run = {line.payment_id.id: line.payment_mode for line in lines}
        return {p.id: by_run.get(p.id) or ('cash' if p.journal_id.type == 'cash' else 'bank') for p in payments}

    @api.model
    def _hero_payout(self, centre, currency, date_from, date_to, purchased):
        """Farmer payments: bought, paid and still due, split by how farmers were (or will be) paid."""
        Move = self.env['account.move']
        Payment = self.env['account.payment']
        partner_dom = [('partner_id.is_farmer', '=', True)]
        if centre:
            partner_dom.append(('partner_id.collection_centre_id', '=', centre.id))
        bill_dom = [('move_type', '=', 'in_invoice'), ('state', '=', 'posted'),
                    ('payment_state', 'in', ('not_paid', 'partial'))] + partner_dom
        draft_dom = [('move_type', '=', 'in_invoice'), ('state', '=', 'draft')] + partner_dom
        pay_dom = [('payment_type', '=', 'outbound'), ('state', 'in', ('paid', 'reconciled'))] + partner_dom
        period_pay_dom = pay_dom + [('date', '>=', fields.Date.to_string(date_from)),
                                    ('date', '<=', fields.Date.to_string(date_to))]

        due_by_mode = dict(Move._read_group(
            bill_dom, groupby=['partner_id.farmer_payment_mode'], aggregates=['amount_residual:sum']))
        paid = Payment.search(period_pay_dom)
        modes = self._payment_modes(paid)
        icons = {'bank': 'account_balance', 'cash': 'payments', 'mobile': 'smartphone'}
        parts = []
        for key, name in self.env['res.partner']._fields['farmer_payment_mode']._description_selection(self.env):
            mode_payments = paid.filtered(lambda p, k=key: modes[p.id] == k)
            paid_amount = sum(mode_payments.mapped('amount'))
            due = due_by_mode.get(key, 0.0) or 0.0
            parts.append({
                'key': key, 'name': name, 'icon': icons.get(key, 'payments'),
                'amount': round(paid_amount, 2), 'count': len(mode_payments), 'due': round(due, 2),
                'active': bool(paid_amount or due),
                'action': self._action(_('Payments to Farmers: %s', name), 'account.payment',
                                       [('id', 'in', mode_payments.ids)]),
                'due_action': self._action(_('Unpaid Farmer Bills: %s', name), 'account.move',
                                           bill_dom + [('partner_id.farmer_payment_mode', '=', key)]),
            })

        # the last payment (any date), with the bills it paid
        latest = Payment.search(pay_dom, order='date desc, id desc', limit=1)
        latest_modes = self._payment_modes(latest)
        mode_names = dict(self.env['res.partner']._fields['farmer_payment_mode']._description_selection(self.env))
        recent = []
        for pay in latest:
            bills = pay.reconciled_bill_ids
            recent.append({
                'id': pay.id, 'farmer': pay.partner_id.name, 'date': fields.Date.to_string(pay.date),
                'amount': round(pay.amount, 2), 'reference': pay.name,
                'bills': ', '.join(b.name for b in bills if b.name) or pay.memo or '',
                'mode': latest_modes[pay.id], 'mode_name': mode_names.get(latest_modes[pay.id], ''),
                'action': {'type': 'ir.actions.act_window', 'res_model': 'account.move', 'res_id': bills[0].id,
                           'views': [[False, 'form']], 'target': 'current'} if len(bills) == 1 else
                          {'type': 'ir.actions.act_window', 'res_model': 'account.payment', 'res_id': pay.id,
                           'views': [[False, 'form']], 'target': 'current'},
            })

        due_total = round(sum(p['due'] for p in parts), 2)
        return {
            'kind': 'payout', 'title': _('Unpaid to Farmers'),
            'value': due_total, 'unit': currency.symbol,
            'count': Move.search_count(bill_dom),
            'purchased': round(purchased, 2),
            'paid': round(sum(p['amount'] for p in parts), 2), 'paid_count': len(paid),
            'draft_count': Move.search_count(draft_dom),
            'draft_action': self._action(_('Draft Farmer Bills'), 'account.move', draft_dom),
            'paid_action': self._action(_('Payments to Farmers'), 'account.payment', period_pay_dom),
            'parts': parts,
            'last': recent[0] if recent else False,
            'all_payments_action': self._action(_('Payments to Farmers'), 'account.payment', pay_dom),
            'action': self._action(_('Unpaid Farmer Bills'), 'account.move', bill_dom),
            'button': _('Pay Farmers'),
            'button_action': {'type': 'ir.actions.act_window', 'res_model': 'fp.farmer.payment.run',
                              'views': [[False, 'form']], 'target': 'current'},
        }

    @api.model
    def _hero_stock(self, centre, product, unit, new_dispatch):
        """Stock at the centres and in transit (supervisors)."""
        product_dom = [('product_id', '=', product.id)] if product else []
        centre_dom = [('location_id.fp_collection_centre_id', '!=', False)] + product_dom
        if centre:
            centre_dom.append(('location_id.fp_collection_centre_id', '=', centre.id))
        transit_dom = [('location_id.fp_centre_role', '=', 'transit')] + product_dom
        at_centres = self._sum('stock.quant', centre_dom, 'quantity')
        in_transit = self._sum('stock.quant', transit_dom, 'quantity')
        to_receive = self.env['stock.picking'].search_count(
            self._load_domain(centre, product) + [('fp_load_state', '=', 'dispatched')])
        stock_action = self._stock_action(_('Stock at Centres'), centre_dom)
        return {
            'kind': 'stock', 'title': _('Stock at Centres'), 'value': round(at_centres, 2), 'unit': unit,
            'count': 0,
            'parts': [
                {'key': 'centres', 'name': _('At centres'), 'icon': 'storefront', 'amount': round(at_centres, 2),
                 'active': bool(at_centres), 'action': stock_action},
                {'key': 'transit', 'name': _('In transit'), 'icon': 'local_shipping', 'amount': round(in_transit, 2),
                 'active': bool(in_transit), 'action': self._stock_action(_('Centre Transit'), transit_dom)},
                {'key': 'waiting', 'name': _('Loads to receive'), 'icon': 'inventory_2', 'amount': to_receive,
                 'active': bool(to_receive),
                 'action': self._action(_('Loads in Transit'), 'stock.picking', self._load_domain(centre, product)
                                        + [('fp_load_state', '=', 'dispatched')])},
            ],
            'action': stock_action,
            'button': _('New Dispatch'),
            'button_action': new_dispatch,
        }

    @api.model
    def _hero_waiting(self, centre, product, unit, new_dispatch):
        """Stock waiting for dispatch at the clerk's centres."""
        waiting_dom = [('location_id.fp_collection_centre_id.user_ids', 'in', self.env.uid)] \
            + ([('product_id', '=', product.id)] if product else []) \
            + ([('location_id.fp_collection_centre_id', '=', centre.id)] if centre else [])
        rows = self._group('stock.quant', waiting_dom, 'location_id', 'quantity:sum',
                           order='quantity:sum desc', limit=3)
        return {
            'kind': 'dispatch', 'title': _('Waiting for Dispatch'),
            'value': round(self._sum('stock.quant', waiting_dom, 'quantity'), 2), 'unit': unit, 'count': 0,
            'parts': [{
                'key': str(loc.id), 'name': loc.fp_collection_centre_id.name or loc.name, 'icon': 'storefront',
                'amount': round(qty, 2), 'active': bool(qty), 'action': False,
            } for loc, qty in rows],
            'action': False,
            'button': False,
            'button_action': False,
        }

    # ------------------------------------------------------------------ loads panel
    @api.model
    def _loads(self, dt_from, dt_to, centre, product, limit=60):
        """Draft and in-transit loads, and those received in the period, as the loads panel shows them."""
        Picking = self.env['stock.picking'].sudo()
        dom = self._load_domain(centre, product)
        open_loads = Picking.search(dom + [('fp_load_state', 'in', ('dispatched', 'draft'))],
                                    order='fp_dispatch_date asc, id')
        received = Picking.search(dom + [('fp_load_state', '=', 'received'), ('fp_received_date', '>=', dt_from),
                                         ('fp_received_date', '<', dt_to)], order='fp_received_date desc, id desc')
        ordered = open_loads.filtered(lambda d: d.fp_load_state == 'dispatched') \
            | open_loads.filtered(lambda d: d.fp_load_state == 'draft') | received
        report = self.env.ref('fp_procurement.action_report_collection_dispatch', raise_if_not_found=False)
        states = dict(Picking._fields['fp_load_state']._description_selection(self.env))
        now = fields.Datetime.now()
        late_limit = now - timedelta(days=1)
        loads = []
        for load in ordered[:limit]:
            state = load.fp_load_state
            if state == 'dispatched' and load.fp_dispatch_date:
                days = (now - load.fp_dispatch_date).total_seconds() / 86400.0
            elif state == 'received' and load.fp_dispatch_date and load.fp_received_date:
                days = (load.fp_received_date - load.fp_dispatch_date).total_seconds() / 86400.0
            else:
                days = 0.0
            dispatched = load.fp_dispatched_qty
            moment = load.fp_received_date if state == 'received' else load.fp_dispatch_date
            loads.append({
                'id': load.id, 'name': load.name, 'state': state, 'state_label': states.get(state),
                # what "Dispatch / Receive / View load" opens: the arrival while it is to be received
                'open_id': load.fp_arrival_picking_id.id if state == 'dispatched' else load.id,
                'from': load.fp_centre_id.display_name, 'from_code': load.fp_centre_id.code or '',
                'to': load._fp_destination_name() or '',
                'to_label': _('Collection centre') if load.fp_destination_type == 'centre' else _('Plant'),
                'vehicle': load.fp_vehicle_number or '',
                'date': fields.Datetime.to_string(fields.Datetime.context_timestamp(self, moment))[:16]
                if moment else '',
                'days': round(days, 1),
                'late': bool(state == 'dispatched' and load.fp_dispatch_date and load.fp_dispatch_date < late_limit),
                'unit': load.fp_uom_id.name or '',
                'loaded': round(dispatched, 2), 'dispatched': round(dispatched, 2),
                'shrinkage': round(load.fp_shrinkage_qty, 2), 'shrinkage_pct': round(load.fp_shrinkage_percent, 2),
                'over_tolerance': load.fp_over_tolerance,
                'value': round(dispatched * load.fp_average_rate, 2),
                'report_id': report.id if report else False,
                **self._load_route(load, dispatched),
            })
        counts = {
            'draft': len(open_loads.filtered(lambda d: d.fp_load_state == 'draft')),
            'dispatched': len(open_loads.filtered(lambda d: d.fp_load_state == 'dispatched')),
            'received': len(received),
        }
        return loads, counts

    # ------------------------------------------------------------------ route, alerts
    @api.model
    def _short_code(self, code, name):
        """CC-N01 -> N01: the part after the last dash, as on the load card."""
        code = (code or '').strip()
        return code.rsplit('-', 1)[-1] if code else (name or '?')[:3].upper()

    @api.model
    def _day_label(self, value):
        if not value:
            return ''
        if isinstance(value, datetime):
            value = fields.Datetime.context_timestamp(self, value)
        return value.strftime('%d %b')

    @api.model
    def _load_route(self, load, dispatched):
        """From / to, stages and progress of a load, for the load card and its steps."""
        if load.fp_destination_type == 'centre':
            dest = load.fp_dest_centre_id
            to_name, to_code, phone = dest.name or '', dest.code or '', dest.phone or ''
            to_type = dict(dest._fields['centre_type']._description_selection(self.env)).get(dest.centre_type, '')
        else:
            warehouse = load.fp_dest_warehouse_id
            to_name, to_code = warehouse.name or '', warehouse.code or ''
            phone = warehouse.partner_id.phone or load.company_id.phone or ''
            to_type = _('Plant')
        state = load.fp_load_state
        received = load.fp_received_qty if state == 'received' else 0.0
        stage = {'draft': 1, 'dispatched': 2, 'received': 3}.get(state, 0)
        return {
            'product': load.fp_product_id.name or '',
            'from_name': load.fp_centre_id.name or '',
            'from_short': self._short_code(load.fp_centre_id.code, load.fp_centre_id.name),
            'to_name': to_name, 'to_code': to_code, 'to_short': self._short_code(to_code, to_name),
            'to_type': to_type, 'phone': phone, 'to_kind': load.fp_destination_type,
            'received': round(received, 2),
            'received_pct': round(received / dispatched * 100.0) if received and dispatched else 0,
            'progress': {0: 0, 1: 0, 2: 50, 3: 100}[stage],
            'steps': [
                {'key': 'draft', 'label': _('Draft created'), 'value': self._day_label(load.create_date),
                 'done': stage >= 1},
                {'key': 'loaded', 'label': _('Loaded'), 'qty': round(dispatched, 2), 'done': stage >= 1},
                {'key': 'dispatched', 'label': _('Dispatched'), 'qty': round(dispatched, 2) if stage >= 2 else None,
                 'value': self._day_label(load.fp_dispatch_date) if stage >= 2 else '', 'done': stage >= 2},
                {'key': 'received', 'label': _('Received'), 'qty': round(received, 2) if stage >= 3 else None,
                 'value': self._day_label(load.fp_received_date) if stage >= 3 else '', 'done': stage >= 3},
            ],
            'stage': stage,
        }

    @api.model
    def _transit(self, centre, product):
        """Loads received, volume received against dispatched and shrinkage, for this week, this month and
        all time."""
        load_filters = self._load_domain(centre, product)
        today = fields.Date.context_today(self)
        result = {}
        for key, label, days in (('week', _('This week'), 7), ('month', _('This month'), 30),
                                 ('all', _('All time'), 0)):
            load_dom = []
            if days:
                dt_from, dt_to = self._datetime_bounds(today - timedelta(days=days - 1), today)
                load_dom = [('fp_received_date', '>=', dt_from), ('fp_received_date', '<', dt_to)]
            received_dom = load_filters + load_dom + [('fp_load_state', '=', 'received')]
            over_dom = received_dom + [('fp_over_tolerance', '=', True)]
            Picking = self.env['stock.picking'].sudo()
            loads = Picking.search_count(received_dom)
            over = Picking.search_count(over_dom)
            dispatched = self._sum('stock.picking', received_dom, 'fp_dispatched_qty')
            received = self._sum('stock.picking', received_dom, 'fp_received_qty')
            shrinkage = self._sum('stock.picking', received_dom, 'fp_shrinkage_qty')
            result[key] = {
                'label': label, 'loads': loads, 'over': over,
                'dispatched': round(dispatched, 2), 'received': round(received, 2),
                'received_pct': round(received / dispatched * 100.0) if dispatched else 0,
                'shrinkage_qty': round(shrinkage, 2),
                'shrinkage_pct': round(shrinkage / dispatched * 100.0, 2) if dispatched else 0.0,
                'actions': {
                    'received': self._action(_('Received Loads'), 'stock.picking', received_dom),
                    'over': self._action(_('Loads over Tolerance'), 'stock.picking', over_dom),
                },
            }
        return result

    @api.model
    def _alerts(self, centre, product):
        """Loads needing attention: on the road for more than a day, or received over the shrinkage tolerance."""
        late_limit = fields.Datetime.to_string(fields.Datetime.now() - timedelta(days=1))
        alert_dom = self._load_domain(centre, product) + [
            '|', '&', ('fp_load_state', '=', 'dispatched'), ('fp_dispatch_date', '<', late_limit),
            '&', ('fp_over_tolerance', '=', True), ('fp_ncr_id.state', '!=', 'closed')]
        return {
            'count': self.env['stock.picking'].sudo().search_count(alert_dom),
            'action': self._action(_('Loads Needing Attention'), 'stock.picking', alert_dom),
        }

    @api.model
    def _range_label(self, date_from, date_to):
        if date_from == date_to:
            return date_to.strftime('%d %b %Y').lstrip('0')
        if date_from.year != date_to.year:
            return f"{date_from.strftime('%d %b %Y').lstrip('0')} – {date_to.strftime('%d %b %Y').lstrip('0')}"
        if date_from.month == date_to.month:
            return f"{date_from.day} – {date_to.day} {date_to.strftime('%b %Y')}"
        return f"{date_from.day} {date_from.strftime('%b')} – {date_to.day} {date_to.strftime('%b %Y')}"

    @api.model
    def _top_farmers(self, col_dom, delivered, active, unit, limit=7):
        """Farmers who delivered most in the period, for the "Top farmers" card."""
        Collection = self.env['fp.farmer.collection']
        rows = Collection._read_group(col_dom, ['farmer_id'], ['quantity:sum', 'amount:sum', '__count'],
                                      order='quantity:sum desc', limit=limit)
        total = self._sum('fp.farmer.collection', col_dom, 'quantity')
        farmers = []
        for farmer, qty, amount, count in rows:
            if not farmer:
                continue
            farmers.append({
                'id': farmer.id,
                'name': farmer.name,
                'code': farmer.farmer_code or '',
                'centre': farmer.collection_centre_id.name or '',
                'village': farmer.farmer_village or '',
                'qty': round(qty, 2),
                'amount': round(amount, 2),
                'deliveries': count,
                'rate': round(amount / qty, 2) if qty else 0.0,
                'share': round(qty / total * 100.0, 1) if total else 0.0,
                'action': self._action(_('Collections of %s', farmer.name), 'fp.farmer.collection',
                                       col_dom + [('farmer_id', '=', farmer.id)]),
            })
        return {
            'farmers': farmers,
            'unit': unit,
            'delivered': delivered,
            'active': active,
            'delivered_pct': round(delivered / active * 100.0) if active else 0,
            'action': self._action(_('Farmers'), 'res.partner',
                                   [('is_farmer', '=', True), ('farmer_state', '=', 'active')]),
        }
