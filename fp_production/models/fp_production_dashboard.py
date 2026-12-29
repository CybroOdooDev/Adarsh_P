# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models

PERIODS = ('today', '7', '30', '90')
# Rows shown in the lists of the dashboard.
RUNNING_LIMIT = 6
TOP_LIMIT = 5
FLOOR_LIMIT = 12
# A confirmed order counts as late once its planned start is this far behind (a new order is planned for now).
LATE_START_HOURS = 1


class FpProductionDashboard(models.AbstractModel):
    """Data of the Production dashboard: what every work center does now, where the manufacturing orders stand,
    and the OEE, yield, waste, downtime, parameter readings and QC checks of the period.

    Everything is read with the user's own rights; a block whose records the user cannot read is left out.
    Every figure carries the window action that opens its records.
    """

    _name = 'fp.production.dashboard'
    _description = 'Production Dashboard'

    # ------------------------------------------------------------------ helpers
    @api.model
    def _can(self, model, operation='read'):
        return model in self.env and self.env[model].has_access(operation)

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
    def _action(self, name, model, domain, views=('list', 'form'), context=None, res_id=False):
        action = {
            'type': 'ir.actions.act_window', 'name': name, 'res_model': model,
            'views': [[False, view] for view in views], 'domain': domain, 'context': context or {},
            'target': 'current',
        }
        if res_id:
            action['res_id'] = res_id
        return action

    @api.model
    def _trend(self, value, previous):
        """Change in percent against the previous period; None when there is nothing to compare with."""
        return round((value - previous) / previous * 100, 1) if previous else None

    @api.model
    def _chart_buckets(self, period, date_to):
        """[(start, end)] of the chart: the last 7 days day by day for the short periods, else the period
        cut in at most 7 equal parts."""
        if period in ('today', '7'):
            return [(date_to - timedelta(days=n), date_to - timedelta(days=n)) for n in range(6, -1, -1)]
        days = int(period)
        size = -(-days // 7)
        buckets, start = [], date_to - timedelta(days=days - 1)
        while start <= date_to:
            end = min(start + timedelta(days=size - 1), date_to)
            buckets.append((start, end))
            start = end + timedelta(days=1)
        return buckets

    # ------------------------------------------------------------------ data
    @api.model
    def get_data(self, period='7', plant_id=False, line_id=False):
        """Everything the dashboard shows, for the period and the optional plant and line."""
        # days are the user's days, for the date bounds and for the groups by day
        self = self.with_context(tz=self.env.context.get('tz') or self.env.user.tz or 'UTC')
        period = str(period) if str(period) in PERIODS else '7'
        Order = self.env['mrp.production']
        if not Order.has_access('read'):
            return {'no_access': True}
        date_from, date_to = self._dates(period)
        dt_from, dt_to = self._datetime_bounds(date_from, date_to)
        days = (date_to - date_from).days + 1
        prev_from, prev_to = self._datetime_bounds(date_from - timedelta(days=days), date_from - timedelta(days=1))
        now = fields.Datetime.now()

        plants = self.env['stock.warehouse'].sudo().search([('company_id', 'in', self.env.companies.ids)])
        plant = plants.browse(int(plant_id)) & plants if plant_id else plants.browse()
        Workcenter = self.env['mrp.workcenter']
        lines = Workcenter.search([('plant_id', '=', plant.id)] if plant else []) \
            if self._can('mrp.workcenter') else Workcenter
        line = lines.browse(int(line_id)) & lines if line_id else lines.browse()

        # the same plant and work center filter on each model
        order_dom, stage_dom, reading_dom, check_dom = [], [], [], [('fp_production_id', '!=', False)]
        if plant:
            order_dom.append(('fp_plant_id', '=', plant.id))
            stage_dom.append(('plant_id', '=', plant.id))
            reading_dom.append(('stage_id.plant_id', '=', plant.id))
            check_dom.append(('fp_production_id.fp_plant_id', '=', plant.id))
        if line:
            # an order without a work center of its own runs on the ones of its stages
            order_dom += ['|', ('fp_workcenter_id', '=', line.id), ('fp_stage_ids.workcenter_id', '=', line.id)]
            stage_dom.append(('workcenter_id', '=', line.id))
            reading_dom.append(('stage_id.workcenter_id', '=', line.id))
            check_dom += ['|', ('fp_production_id.fp_workcenter_id', '=', line.id),
                          ('fp_production_id.fp_stage_ids.workcenter_id', '=', line.id)]

        def order_action(name, domain):
            return self._action(name, 'mrp.production', order_dom + domain)

        data = {
            'period': period,
            'periods': [
                {'key': 'today', 'label': self.env._("Today")},
                {'key': '7', 'label': self.env._("Last 7 days")},
                {'key': '30', 'label': self.env._("Last 30 days")},
                {'key': '90', 'label': self.env._("Last 90 days")},
            ],
            'date_from': fields.Date.to_string(date_from),
            'date_to': fields.Date.to_string(date_to),
            'user_name': (self.env.user.name or '').split(' ')[0],
            'plants': [{'id': p.id, 'name': p.name} for p in plants],
            'lines': [{'id': ln.id, 'name': ln.display_name} for ln in lines],
            'plant_id': plant.id or False,
            'line_id': line.id or False,
        }
        data['quick'] = self._quick_actions()
        data['now'] = self._now_cards(Order, order_dom, order_action)
        data['kpis'] = self._kpis(Order, order_dom, stage_dom, reading_dom, check_dom, dt_from, dt_to,
                                  prev_from, prev_to)
        data['kpis'].update(self._performance(stage_dom, order_dom, period, date_to, dt_from, dt_to,
                                              prev_from, prev_to))
        data['currency'] = {'symbol': self.env.company.currency_id.symbol,
                            'position': self.env.company.currency_id.position}
        data['chart'] = self._chart(Order, order_dom, period, date_to, order_action)
        data['top'] = self._top_products(Order, order_dom, dt_from, dt_to, order_action)
        data['running'] = self._running(Order, order_dom, order_action)
        data['lines_running'] = self._lines_running(line or lines)
        data['floor'] = self._floor(line or lines)
        data['attention'] = self._attention(Order, order_dom, stage_dom, reading_dom, check_dom, dt_from, dt_to,
                                            now, order_action)
        return data

    @api.model
    def _quick_actions(self):
        quick = []
        if self._can('mrp.production', 'create'):
            quick.append({'key': 'new', 'label': self.env._("New order"),
                          'action': self._action(self.env._("Manufacturing Order"), 'mrp.production', [],
                                                 views=('form',))})
        quick += [
            {'key': 'orders', 'label': self.env._("Manufacturing orders"),
             'action': 'fp_production.fp_mrp_production_action'},
            {'key': 'stages', 'label': self.env._("Process stages"),
             'action': 'fp_production.fp_process_stage_action'},
        ]
        return quick

    @api.model
    def _now_cards(self, Order, order_dom, order_action):
        """Where the orders stand right now, whatever the period."""
        counts = dict(Order._read_group(order_dom, groupby=['fp_state'], aggregates=['__count']))
        hold_dom = [('fp_on_hold', '=', True), ('state', '!=', 'cancel')]
        cards = [
            ('draft', self.env._("Draft"), False),
            ('confirmed', self.env._("Ready to start"), False),
            ('in_progress', self.env._("In progress"), False),
            ('qc', self.env._("Quality check"), False),
        ]
        result = [{
            'key': key, 'label': label, 'value': counts.get(key, 0), 'alert': alert,
            'action': order_action(label, [('fp_state', '=', key)]),
        } for key, label, alert in cards]
        held = Order.search_count(order_dom + hold_dom)
        result.append({
            'key': 'hold', 'label': self.env._("Batches on hold"), 'value': held, 'alert': bool(held),
            'action': order_action(self.env._("Batches on hold"), hold_dom),
        })
        return result

    @api.model
    def _kpis(self, Order, order_dom, stage_dom, reading_dom, check_dom, dt_from, dt_to, prev_from, prev_to):
        def produced_dom(start, end):
            return [('state', '=', 'done'), ('date_finished', '>=', start), ('date_finished', '<', end)]

        # orders produced, and their quantity when they share one unit of measure
        dom = order_dom + produced_dom(dt_from, dt_to)
        groups = Order._read_group(dom, groupby=['product_uom_id'], aggregates=['__count', 'product_qty:sum'])
        produced = sum(count for _uom, count, _qty in groups)
        previous = Order.search_count(order_dom + produced_dom(prev_from, prev_to))
        kpis = {'produced': {
            'value': produced, 'trend': self._trend(produced, previous),
            'qty': groups[0][2] if len(groups) == 1 else False,
            'uom': groups[0][0].name if len(groups) == 1 else False,
            'action': self._action(self.env._("Orders produced"), 'mrp.production', dom),
        }}

        # process stages completed, and how many kept their expected duration
        dom = stage_dom + [('state', '=', 'done'), ('date_end', '>=', dt_from), ('date_end', '<', dt_to)]
        stages = self.env['fp.process.stage'].search(dom)
        timed = stages.filtered(lambda s: s.expected_duration > 0)
        on_time = len(timed.filtered(lambda s: s.duration <= s.expected_duration))
        kpis['stages'] = {
            'value': len(stages), 'timed': len(timed), 'on_time': on_time,
            'avg_minutes': round(sum(stages.mapped('duration')) / len(stages), 1) if stages else 0.0,
            'on_time_pct': round(on_time / len(timed) * 100) if timed else None,
            'action': self._action(self.env._("Stages completed"), 'fp.process.stage', dom),
        }

        # parameter readings confirmed, and the ones outside their limits
        dom = reading_dom + [('state', '=', 'confirmed'), ('date', '>=', dt_from), ('date', '<', dt_to)]
        by_result = dict(self.env['fp.process.reading']._read_group(dom, groupby=['result'],
                                                                    aggregates=['__count']))
        readings = sum(by_result.values())
        deviations = by_result.get('deviation', 0)
        kpis['readings'] = {
            'value': readings, 'deviations': deviations,
            'in_limit_pct': round((readings - deviations) / readings * 100, 1) if readings else None,
            'action': self._action(self.env._("Parameter readings"), 'fp.process.reading', dom),
        }

        # in-process and finished-goods checks of the orders
        kpis['qc'] = False
        if self._can('fp.quality.check'):
            dom = check_dom + [('state', 'in', ('pass', 'fail')), ('date_done', '>=', dt_from),
                               ('date_done', '<', dt_to)]
            by_state = dict(self.env['fp.quality.check']._read_group(dom, groupby=['state'],
                                                                     aggregates=['__count']))
            passed, failed = by_state.get('pass', 0), by_state.get('fail', 0)
            kpis['qc'] = {
                'passed': passed, 'failed': failed, 'total': passed + failed,
                'pass_pct': round(passed / (passed + failed) * 100, 1) if passed + failed else None,
                'action': self._action(self.env._("QC checks validated"), 'fp.quality.check', dom),
            }
        return kpis

    @api.model
    def _performance(self, stage_dom, order_dom, period, date_to, dt_from, dt_to, prev_from, prev_to):
        """OEE, yield, waste and downtime. The averages are the ones of the OEE and Yield and Loss reports: over
        the completed stages with an output."""
        Stage = self.env['fp.process.stage']
        buckets = self._chart_buckets(period, date_to)
        b_from, b_to = self._datetime_bounds(buckets[0][0], buckets[-1][1])

        def ended(start, end):
            return stage_dom + [('state', '=', 'done'), ('date_end', '>=', start), ('date_end', '<', end)]
        measured = [('output_qty', '>', 0)]
        dom = ended(dt_from, dt_to) + measured
        count, oee, availability, performance, quality, yield_pct = Stage._read_group(dom, aggregates=[
            '__count', 'oee_pct:avg', 'availability_pct:avg', 'performance_pct:avg', 'quality_pct:avg',
            'yield_pct:avg'])[0]

        def pct(value):
            return round(value or 0.0, 1) if count else None
        minutes, stops = Stage._read_group(
            ended(dt_from, dt_to), aggregates=['downtime_minutes:sum', 'stop_count:sum'])[0]
        by_day = Stage._read_group(ended(b_from, b_to), ['date_end:day'], ['downtime_minutes:sum'])
        yield_by_day = Stage._read_group(ended(b_from, b_to) + measured, ['date_end:day'],
                                         ['yield_pct:sum', '__count'])
        yields = [(self._bucket_sum(yield_by_day, 1, bucket), self._bucket_sum(yield_by_day, 2, bucket))
                  for bucket in buckets]
        result = {
            'oee': {
                'value': pct(oee), 'availability': pct(availability), 'performance': pct(performance),
                'quality': pct(quality), 'count': count,
                'action': self._action(self.env._("Stages behind the OEE"), 'fp.process.stage', dom),
            },
            'yield': {
                'value': pct(yield_pct), 'count': count,
                'spark': [round(total / number, 1) if number else 0 for total, number in yields],
                'action': self._action(self.env._("Yield of the stages"), 'fp.process.stage', dom),
            },
            'downtime': {
                'minutes': round(minutes or 0.0), 'stops': stops or 0,
                'spark': [round(self._bucket_sum(by_day, 1, bucket)) for bucket in buckets],
                'action': self._action(self.env._("Stages that were stopped"), 'fp.process.stage',
                                       ended(dt_from, dt_to) + [('stop_count', '>', 0)]),
            },
            'waste': False,
        }
        if self._can('fp.production.waste'):
            Waste = self.env['fp.production.waste']
            waste_dom = [('order_id', 'any', order_dom)] if order_dom else []

            def recorded(start, end):
                return waste_dom + [('date', '>=', start), ('date', '<', end)]

            def cost(start, end):
                return sum(company.currency_id._convert(amount, self.env.company.currency_id, company, date_to)
                           for company, amount in Waste._read_group(
                               recorded(start, end), ['company_id'], ['total_cost:sum']))
            value, before = cost(dt_from, dt_to), cost(prev_from, prev_to)
            result['waste'] = {
                'cost': value, 'trend': self._trend(value, before) if before > 0 else None,
                'count': Waste.search_count(recorded(dt_from, dt_to)),
                'spark': [round(cost(*self._datetime_bounds(*bucket)), 2) for bucket in buckets],
                'action': self._action(self.env._("Waste"), 'fp.production.waste', recorded(dt_from, dt_to)),
            }
        return result

    @api.model
    def _bucket_sum(self, groups, index, bucket):
        """Sum of one aggregate of groups by day over the days of the bucket."""
        return sum(group[index] or 0 for group in groups
                   if bucket[0] <= fields.Date.to_date(group[0]) <= bucket[1])

    @api.model
    def _chart(self, Order, order_dom, period, date_to, order_action):
        """Orders started and produced per bucket of days; the last bucket holds today."""
        bars = []
        for start, end in self._chart_buckets(period, date_to):
            b_from, b_to = self._datetime_bounds(start, end)
            dom = [('state', '=', 'done'), ('date_finished', '>=', b_from), ('date_finished', '<', b_to)]
            started = [('state', 'in', ('progress', 'to_close', 'done')), ('date_start', '>=', b_from),
                       ('date_start', '<', b_to)]
            bars.append({
                'start': fields.Date.to_string(start), 'end': fields.Date.to_string(end),
                'value': Order.search_count(order_dom + dom),
                'compare': Order.search_count(order_dom + started),
                'today': start <= date_to <= end,
                'action': order_action(self.env._("Orders produced"), dom),
            })
        return {
            'bars': bars, 'total': sum(entry['value'] for entry in bars),
            'started': sum(entry['compare'] for entry in bars), 'daily': period in ('today', '7'),
        }

    @api.model
    def _top_products(self, Order, order_dom, dt_from, dt_to, order_action):
        dom = [('state', '=', 'done'), ('date_finished', '>=', dt_from), ('date_finished', '<', dt_to)]
        groups = Order._read_group(order_dom + dom, groupby=['product_id', 'product_uom_id'],
                                   aggregates=['product_qty:sum', '__count'])
        groups.sort(key=lambda g: g[2], reverse=True)
        return [{
            'id': f'{product.id}-{uom.id}', 'name': product.display_name, 'qty': qty, 'uom': uom.name,
            'count': count,
            'action': order_action(product.display_name, dom + [('product_id', '=', product.id)]),
        } for product, uom, qty, count in groups[:TOP_LIMIT]]

    @api.model
    def _running(self, Order, order_dom, order_action):
        """Orders on the floor: a stage has started, or the batch waits for its finished-goods check."""
        dom = [('fp_state', 'in', ('in_progress', 'qc'))]
        orders = Order.search(order_dom + dom, order='date_start desc, id desc', limit=RUNNING_LIMIT)
        shifts = dict(Order._fields['fp_shift']._description_selection(self.env))
        rows = []
        for order in orders:
            stages = order.fp_stage_ids
            done = len(stages.filtered(lambda s: s.state == 'done'))
            if order.fp_on_hold:
                status = ('hold', self.env._("On hold"))
            elif order.fp_state == 'qc':
                status = ('qc', self.env._("Quality check"))
            else:
                status = ('progress', self.env._("In progress"))
            rows.append({
                'id': order.id, 'name': order.name, 'product': order.product_id.display_name,
                'batch': order.fp_lot_id.name or order.fp_batch_number or '',
                'line': (order.fp_workcenter_id or order.fp_current_stage_id.workcenter_id).display_name or '',
                'shift': shifts.get(order.fp_shift, ''),
                'stage': order.fp_current_stage_id.name or '',
                'stages_done': done, 'stages_total': len(stages),
                'stages': [{'id': s.id, 'name': s.name, 'state': s.state}
                           for s in stages.sorted(lambda s: (s.sequence, s.id))],
                'pct': round(done / len(stages) * 100) if stages else (100 if order.fp_state == 'qc' else 0),
                'status': status[0], 'status_label': status[1],
            })
        return {
            'rows': rows, 'total': Order.search_count(order_dom + dom),
            'action': order_action(self.env._("Orders on the floor"), dom),
        }

    @api.model
    def _lines_running(self, lines):
        """How many work centers run a stage now; False when there is no work center."""
        if not lines:
            return False
        dom = [('state', '=', 'in_progress'), ('workcenter_id', 'in', lines.ids)]
        busy = len(self.env['fp.process.stage']._read_group(dom, groupby=['workcenter_id']))
        return {
            'busy': busy, 'total': len(lines), 'pct': round(busy / len(lines) * 100),
            'action': self._action(self.env._("Stages running now"), 'fp.process.stage', dom),
        }

    @api.model
    def _floor(self, lines):
        """What each work center does now: the stage it runs, or the order that comes next on it."""
        Stage = self.env['fp.process.stage']
        now = fields.Datetime.now()
        current, coming = {}, {}
        for stage in Stage.search([('state', '=', 'in_progress'), ('workcenter_id', 'in', lines.ids)],
                                  order='date_start desc'):
            current.setdefault(stage.workcenter_id.id, stage)
        waiting = Stage.search([('state', '=', 'pending'), ('workcenter_id', 'in', lines.ids),
                                ('order_id.fp_state', '=', 'confirmed')])
        for stage in waiting.sorted(lambda s: (s.order_id.date_start or now, s.order_id.id, s.sequence)):
            coming.setdefault(stage.workcenter_id.id, stage)
        labels = {'stopped': self.env._("Stopped"), 'hold': self.env._("On hold"),
                  'running': self.env._("Running"), 'idle': self.env._("Free")}
        rank = {'stopped': 0, 'hold': 1, 'running': 2, 'idle': 3}
        tiles = []
        for line in lines:
            stage, following = current.get(line.id), coming.get(line.id)
            shown = stage or following
            # sudo: the time logs belong to Manufacturing, an operator need not read them
            status = 'idle' if not stage else 'stopped' if stage.sudo().is_stopped \
                else 'hold' if stage.order_id.fp_on_hold else 'running'
            minutes = (now - stage.date_start).total_seconds() / 60 if stage and stage.date_start else 0
            expected = stage.expected_duration if stage else 0
            tiles.append({
                'id': line.id, 'name': line.name, 'area': line.area_id.name or '',
                'status': status, 'status_label': labels[status],
                'product': shown.order_id.product_id.display_name if shown else '',
                'order': shown.order_id.name if shown else '',
                'stage': stage.name if stage else '',
                'minutes': round(minutes), 'expected': round(expected),
                'pct': min(round(minutes / expected * 100), 100) if expected else 0,
                'over': bool(expected and minutes > expected),
                'action': self._action(shown.order_id.name, 'mrp.production', [], views=('form',),
                                       res_id=shown.order_id.id) if shown else False,
            })
        tiles.sort(key=lambda tile: (rank[tile['status']], not tile['order'], tile['name']))
        return tiles[:FLOOR_LIMIT]

    @api.model
    def _attention(self, Order, order_dom, stage_dom, reading_dom, check_dom, dt_from, dt_to, now, order_action):
        """Items that wait for someone. A line with a count above zero is shown as an alert."""
        Stage, Reading = self.env['fp.process.stage'], self.env['fp.process.reading']
        items = []

        dom = reading_dom + [('result', '=', 'deviation'), ('state', '=', 'confirmed'), ('date', '>=', dt_from),
                             ('date', '<', dt_to)]
        items.append({'key': 'deviations', 'label': self.env._("Deviations in the period"),
                      'hint': self.env._("Readings outside their limits: the batch is held"),
                      'value': Reading.search_count(dom),
                      'action': self._action(self.env._("Deviations"), 'fp.process.reading', dom)})

        if self._can('fp.quality.check'):
            dom = check_dom + [('state', 'in', ('draft', 'in_progress'))]
            items.append({'key': 'checks', 'label': self.env._("QC checks to do"),
                          'hint': self.env._("In-process and finished-goods checks to validate"),
                          'value': self.env['fp.quality.check'].search_count(dom),
                          'action': self._action(self.env._("QC checks to do"), 'fp.quality.check', dom)})

        dom = reading_dom + [('state', '=', 'draft')]
        items.append({'key': 'draft_readings', 'label': self.env._("Readings to confirm"),
                      'hint': self.env._("Entered but not confirmed yet"),
                      'value': Reading.search_count(dom),
                      'action': self._action(self.env._("Readings to confirm"), 'fp.process.reading', dom)})

        over = Stage.search(stage_dom + [('state', '=', 'in_progress'), ('expected_duration', '>', 0)]).filtered(
            lambda s: s.date_start and (now - s.date_start).total_seconds() / 60 > s.expected_duration)
        items.append({'key': 'overrun', 'label': self.env._("Stages over their expected time"),
                      'hint': self.env._("Running longer than the recipe expects"),
                      'value': len(over),
                      'action': self._action(self.env._("Stages over their expected time"), 'fp.process.stage',
                                             [('id', 'in', over.ids)])})

        dom = [('fp_state', '=', 'confirmed'),
               ('date_start', '<', fields.Datetime.to_string(now - timedelta(hours=LATE_START_HOURS)))]
        items.append({'key': 'late', 'label': self.env._("Orders late to start"),
                      'hint': self.env._("Confirmed, planned start passed more than an hour ago"),
                      'value': Order.search_count(order_dom + dom),
                      'action': order_action(self.env._("Orders late to start"), dom)})
        for item in items:
            item['alert'] = bool(item['value'])
        return items
