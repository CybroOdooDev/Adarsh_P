# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_round, format_date
from odoo.tools.misc import formatLang

WEEK = timedelta(days=7)
LOOK_BACK = 8 * WEEK  # what an older week missed is no longer carried over
OPEN_ORDER = ('draft', 'confirmed', 'progress', 'to_close')


def _monday(day):
    return day - timedelta(days=day.weekday())


def _total(lots):
    return sum(quantity for _removal, _expiry, quantity in lots)


def _is_good(lot, day, days_left):
    """A lot (removal day, expiry day, quantity) can be used on a day when it is not taken out of the stock yet and
    still has the days left that are asked. A lot without its expiry date only counts when none are asked."""
    removal, expiry, _quantity = lot
    return removal > day and (expiry - timedelta(days=days_left) >= day if expiry else not days_left)


def _minutes(steps, qty):
    """{work center: minutes} to make the quantity, the way Odoo works out the time of its work orders."""
    result = defaultdict(float)
    if qty > 0:
        for workcenter, capacity, fixed, cycle in steps:
            result[workcenter] += fixed + cycle * float_round(
                qty / capacity, precision_digits=0, rounding_method='UP')
    return result


def _fitting_qty(steps, batch, qty, room):
    """How much of the quantity fits in the free minutes {work center: minutes}, in whole batches."""
    batches = int(float_round(qty / batch, precision_digits=0, rounding_method='UP'))
    return min(qty, batch * bisect_left(range(1, batches + 1), True, key=lambda number: any(
        minutes > room[workcenter] + 0.01
        for workcenter, minutes in _minutes(steps, min(number * batch, qty)).items())))


class FpProductionSchedule(models.Model):
    """One week of production. The planner types how much of each product is needed, the rest is worked out:

        To Make = Needed + Carried Over - In Stock - Being Made

    Stock counts only when it has not expired and still has the "Min. Days Left" of the product in that week.
    "Create Orders" makes the draft manufacturing orders. What does not fit on the production line in this week
    is ordered in an earlier week that has room for it."""

    _name = 'fp.production.schedule'
    _description = 'Weekly Production Schedule'
    _order = 'week_start'

    week_start = fields.Date(
        string='Week', required=True, copy=False, index=True, default=lambda self: self._default_week_start(),
        help="Pick any day: the schedule starts on the Monday of its week.")
    week_end = fields.Date(compute='_compute_week')
    is_past = fields.Boolean(compute='_compute_week')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    line_ids = fields.One2many('fp.production.schedule.line', 'schedule_id', string='Products', copy=True)
    production_ids = fields.One2many('mrp.production', 'fp_schedule_id', string='Manufacturing Orders')
    order_count = fields.Integer(string='Orders', compute='_compute_order_count')
    product_count = fields.Integer(string='Product Count', compute='_compute_summary')
    to_make_count = fields.Integer(string='To Order', compute='_compute_summary')
    has_early = fields.Boolean(compute='_compute_summary')
    has_carried = fields.Boolean(compute='_compute_summary')
    has_left_out = fields.Boolean(compute='_compute_summary')
    load = fields.Float(string='Line Load', compute='_compute_summary', help="Load of the busiest production line.")

    _week_uniq = models.Constraint('unique(company_id, week_start)', "This week already has a production schedule.")

    # ------------------------------------------------------------------ week
    def _default_week_start(self):
        """The first week from now on that has no schedule yet."""
        week = self._this_week()
        taken = set(self.search([('company_id', '=', self.env.company.id), ('week_start', '>=', week)])
                    .mapped('week_start'))
        while week in taken:
            week += WEEK
        return week

    def _timezone(self):
        return ZoneInfo((self.company_id or self.env.company).partner_id.tz or self.env.user.tz or 'UTC')

    def _day(self, moment):
        """Day of a database datetime, in the time zone of the company."""
        return moment.replace(tzinfo=timezone.utc).astimezone(self._timezone()).date()

    def _this_week(self):
        return _monday(self._day(fields.Datetime.now()))

    def _period(self, week):
        """Begin and end of a week as database datetimes."""
        return tuple(datetime.combine(day, time.min, self._timezone()).astimezone(timezone.utc).replace(tzinfo=None)
                     for day in (week, week + WEEK))

    @api.depends('week_start', 'company_id')
    def _compute_week(self):
        for schedule in self:
            week = schedule.week_start and _monday(schedule.week_start)
            schedule.week_end = week and week + timedelta(days=6)
            schedule.is_past = bool(week) and week < schedule._this_week()

    @api.depends('week_start')
    @api.depends_context('lang')
    def _compute_display_name(self):
        for schedule in self:
            schedule.display_name = schedule.week_start and self._week_name(_monday(schedule.week_start))

    def _week_name(self, week):
        return self.env._(
            "Week %(number)s (%(start)s - %(end)s)", number=week.isocalendar().week,
            start=format_date(self.env, week, date_format='d MMM'),
            end=format_date(self.env, week + timedelta(days=6), date_format='d MMM'))

    @api.onchange('week_start')
    def _onchange_week_start(self):
        if self.week_start:
            today = self._day(fields.Datetime.now())
            if self.week_start < today:
                self.week_start = self._default_week_start()
                return {
                    'warning': {
                        'title': self.env._("Past Date Selected"),
                        'message': self.env._(
                            "You cannot select a past date. Please select today or a future date."
                        ),
                    }
                }
            self.week_start = _monday(self.week_start)

    @api.constrains('week_start')
    def _check_week_not_past(self):
        for schedule in self:
            if schedule.week_start and _monday(schedule.week_start) < schedule._this_week():
                raise ValidationError(self.env._(
                    "You cannot schedule a past week. Please select the current week or a future week."
                ))

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._with_monday(vals) for vals in vals_list])

    def write(self, vals):
        return super().write(self._with_monday(vals))

    def _with_monday(self, vals):
        day = fields.Date.to_date(vals.get('week_start'))
        return {**vals, 'week_start': _monday(day)} if day else vals

    @api.depends('production_ids')
    def _compute_order_count(self):
        for schedule in self:
            schedule.order_count = len(schedule.production_ids)

    @api.depends('line_ids.to_make_qty', 'line_ids.early_qty', 'line_ids.carried_qty', 'line_ids.left_out_qty',
                 'line_ids.load')
    def _compute_summary(self):
        for schedule in self:
            lines = schedule.line_ids
            schedule.product_count = len(lines)
            schedule.to_make_count = len(lines.filtered(lambda line: line.to_make_qty > 0))
            schedule.has_early = any(line.early_qty > 0 for line in lines)
            schedule.has_carried = any(line.carried_qty > 0 for line in lines)
            schedule.has_left_out = any(line.left_out_qty > 0 for line in lines)
            schedule.load = max(lines.mapped('load'), default=0.0)

    # ------------------------------------------------------------------ quantities
    def _made(self, product, week, quantity=0.0):
        """What is made in the week, as a lot: [removal day, expiry day, quantity]."""
        if not product.use_expiration_date or product.expiration_time <= 0:
            return [date.max, date.max, quantity]
        expiry = max(week, self._day(fields.Datetime.now())) + timedelta(days=product.expiration_time)
        return [expiry - timedelta(days=max(product.removal_time, 0)), expiry, quantity]

    def _quantities(self):
        """{product id: {'carried', 'stock', 'left_out', 'making', 'to_make'}} of this week. The weeks before it are
        gone through one by one: each takes what it needs from the stock that is good enough for it, first expiry
        first, and leaves the rest to the next."""
        self.ensure_one()
        products = self.line_ids.product_id._origin
        target, this_week = _monday(self.week_start), self._this_week()
        today = self._day(fields.Datetime.now())
        company = self.company_id or self.env.company

        # {(product, week): (needed quantity, days it must have left)}
        needs = {(line.product_id.id, line.week_start): (line.need_qty, line.min_days_left)
                 for line in self.env['fp.production.schedule.line'].sudo().search([
                     ('product_id', 'in', products.ids), ('company_id', '=', company.id),
                     ('week_start', '>=', this_week - LOOK_BACK), ('week_start', '<', target),
                     ('schedule_id', 'not in', self._origin.ids)])}
        needs.update({(line.product_id._origin.id, target): (line.need_qty, line.min_days_left)
                      for line in self.line_ids})

        # released lots are stock; lots in quarantine (waiting for their quality check) still have to come
        stock, coming = defaultdict(list), defaultdict(list)
        for product, lot, quantity in self.env['stock.quant'].sudo()._read_group(
                [('product_id', 'in', products.ids), ('company_id', '=', company.id),
                 ('location_id.usage', '=', 'internal')], ['product_id', 'lot_id'], ['quantity:sum']):
            expiry = lot.expiration_date and self._day(lot.expiration_date)
            removal = lot.removal_date and self._day(lot.removal_date) or expiry
            entry = [removal or date.max, expiry or (None if product.use_expiration_date else date.max), quantity]
            status = lot.fp_status if lot and product.fp_is_food else 'released'
            if quantity <= 0 or entry[0] <= today:  # expired: it is only waiting to be scrapped
                continue
            if status == 'released':
                stock[product.id].append(entry)
            elif status == 'quarantine':
                coming[product.id, this_week].append(entry)
        # an order that should have started in an earlier week is still to be made this week
        for order in self.env['mrp.production'].sudo().search([
                ('product_id', 'in', products.ids), ('company_id', '=', company.id), ('state', 'in', OPEN_ORDER)]):
            week = max(_monday(self._day(order.date_start)), this_week)
            coming[order.product_id.id, week].append(self._made(order.product_id, week, order.product_uom_qty))

        # what left the stock, for the weeks that are over and this one
        first = min([week for _product, week in needs] + [this_week])
        gone = {}
        week = first
        while week <= this_week:
            start, stop = self._period(week)
            for product, quantity in self.env['stock.move.line'].sudo()._read_group([
                    ('product_id', 'in', products.ids), ('company_id', '=', company.id), ('state', '=', 'done'),
                    ('location_id.usage', '=', 'internal'),
                    ('location_dest_id.usage', 'in', ('customer', 'production')),
                    ('date', '>=', start), ('date', '<', stop)], ['product_id'], ['quantity_product_uom:sum']):
                gone[product.id, week] = quantity
            week += WEEK

        result = {}
        for product in products:
            lots, owed, week = stock[product.id], 0.0, first
            while week <= target:
                need, days_left = needs.get((product.id, week), (None, product.fp_min_days_left))
                left = gone.get((product.id, week), 0.0)
                asked = (need or 0.0) + owed - left
                if week < this_week:
                    owed = max(asked, 0.0)
                    week += WEEK
                    continue
                day, arriving = max(week, today), coming[product.id, week]
                in_stock = _total(lot for lot in lots if _is_good(lot, day, days_left))
                making = _total(lot for lot in arriving if _is_good(lot, day, days_left))
                missing = product.uom_id.round(max(asked - in_stock - making, 0.0), rounding_method='UP')
                lots = lots + arriving
                if week == target:
                    result[product.id] = {
                        'carried': owed, 'stock': in_stock + left, 'making': making, 'to_make': missing,
                        'left_out': _total(lots) - in_stock - making}
                    break
                if need is not None:  # that week orders what it misses itself
                    lots.append(self._made(product, week, missing))
                for lot in sorted((lot for lot in lots if _is_good(lot, day, days_left)), key=lambda lot: lot[0]):
                    taken = min(lot[2], max(asked, 0.0))
                    lot[2] -= taken
                    asked -= taken
                owed = 0.0 if need is not None else missing
                week += WEEK
        return result

    # ------------------------------------------------------------------ production lines
    def _line_minutes(self, workcenters, week):
        """({work center: minutes it works}, {work center: minutes its open orders take}) in the week. Of this week
        only the time that is left counts."""
        start, stop = self._period(week)
        start = max(start, fields.Datetime.now())
        works, busy = {}, defaultdict(float)
        for workcenter in workcenters:
            calendar, resource = workcenter.resource_calendar_id, workcenter.resource_id
            if start >= stop:
                works[workcenter] = 0.0
            elif not calendar:
                works[workcenter] = (stop - start).total_seconds() / 60
            else:
                intervals = calendar._work_intervals_batch(
                    start.replace(tzinfo=timezone.utc), stop.replace(tzinfo=timezone.utc),
                    resources=resource)[resource.id]
                works[workcenter] = sum((end - begin).total_seconds() / 60 for begin, end, _records in intervals)
        this_week = self._this_week()
        for workorder in self.env['mrp.workorder'].sudo().search([
                ('workcenter_id', 'in', workcenters.ids), ('state', 'not in', ('done', 'cancel')),
                ('production_id.state', 'in', OPEN_ORDER)]):
            planned = workorder.date_start or workorder.production_id.date_start
            if max(_monday(self._day(planned)), this_week) == week:
                busy[workorder.workcenter_id] += max(workorder.duration_expected - workorder.duration, 0.0)
        return works, busy

    def _plan(self):
        """({line: values of its computed fields}, {work center: free minutes}) of this week."""
        self.ensure_one()
        week = _monday(self.week_start)
        lines = self.line_ids.filtered('product_id')
        quantities = self._quantities()
        routes = {line: line._route() for line in lines}
        workcenters = self.env['mrp.workcenter'].union(
            *(step[0] for _bom, _batch, steps in routes.values() for step in steps))
        works, busy = self._line_minutes(workcenters, week)
        room = {workcenter: works[workcenter] - busy[workcenter] for workcenter in workcenters}
        values = {}
        for line in lines:
            bom, batch, steps = routes[line]
            quantity = quantities[line.product_id._origin.id]
            to_make, fits = quantity['to_make'], quantity['to_make']
            if bom and to_make:
                if line._can_start_earlier():
                    fits = _fitting_qty(steps, batch, to_make, room)
                for workcenter, minutes in _minutes(steps, to_make).items():
                    busy[workcenter] += minutes
                for workcenter, minutes in _minutes(steps, fits).items():
                    room[workcenter] -= minutes
            values[line] = {
                'carried_qty': quantity['carried'], 'stock_qty': quantity['stock'],
                'left_out_qty': quantity['left_out'], 'making_qty': quantity['making'],
                'to_make_qty': to_make, 'early_qty': to_make - fits,
                'status': ('no_recipe' if not bom else 'early' if to_make > fits else
                           'to_make' if to_make else 'covered')}
        for line, vals in values.items():  # when the work of all products is known
            loads = {workcenter: busy[workcenter] / works[workcenter] if works[workcenter] else
                     10.0 if busy[workcenter] else 0.0 for workcenter, *_step in routes[line][2]}
            vals['load'] = max(loads.values(), default=0.0)
        return values, room

    # ------------------------------------------------------------------ orders
    def _room(self, week, workcenters):
        """Free minutes of the work centers in an earlier week, after what its own schedule still has to order."""
        works, busy = self._line_minutes(workcenters, week)
        room = {workcenter: works[workcenter] - busy[workcenter] for workcenter in workcenters}
        schedule = self.search([('company_id', '=', self.company_id.id), ('week_start', '=', week)])
        return {**room, **{key: free for key, free in (schedule._plan()[1] if schedule else {}).items() if key in room}}

    def _check_earlier_weeks(self, products):
        for schedule in self.search([('company_id', '=', self.company_id.id), ('week_start', '<', self.week_start),
                                     ('week_start', '>=', self._this_week())]):
            waiting = schedule.line_ids.filtered(
                lambda line: line.product_id in products and line.to_make_qty > 0 and line.status != 'no_recipe')
            if waiting:
                raise UserError(self.env._(
                    "Create the orders of %(week)s first. It still has to make %(products)s, and this week counts "
                    "on that.", week=schedule.display_name,
                    products=', '.join(waiting.product_id.mapped('display_name'))))

    def _prepare_orders(self):
        """([values of the orders], {'skipped', 'early', 'full': [remarks]}) for what is still to make. The part that
        does not fit on the line goes to an earlier week."""
        self.ensure_one()
        self.env.invalidate_all()  # stock and orders may have changed since the numbers were worked out
        if self.is_past:
            raise UserError(self.env._("This week is over. Plan the production in this week or a later one."))
        lines = self.line_ids.filtered(lambda line: line.to_make_qty > 0)
        without_recipe = lines.filtered(lambda line: line.status == 'no_recipe')
        lines -= without_recipe
        remarks = {'skipped': [line._quantity_text(line.to_make_qty) for line in without_recipe],
                   'early': [], 'full': []}
        if not lines:
            raise UserError(self.env._(
                "No order can be created. These products have no active recipe:\n%s",
                '\n'.join(without_recipe.product_id.mapped('display_name'))) if without_recipe else self.env._(
                "Nothing to make: the stock and the open orders cover this week."))
        self._check_earlier_weeks(lines.product_id)
        week, this_week = self.week_start, self._this_week()
        rooms, orders = {}, []
        for line in lines:
            bom, batch, steps = line._route()
            workcenters = self.env['mrp.workcenter'].union(*(step[0] for step in steps))
            early, earlier = line.early_qty, week - WEEK
            while early > 0 and earlier >= this_week and line._lasts_from(earlier):
                room = rooms.setdefault(earlier, {})
                room.update({key: free for key, free in self._room(
                    earlier, workcenters.filtered(lambda workcenter: workcenter not in room)).items()})
                quantity = _fitting_qty(steps, batch, early, room)
                if quantity > 0:
                    orders.append(line._order_vals(bom, steps, earlier, quantity))
                    remarks['early'].append(self.env._(
                        "%(quantity)s in %(week)s", quantity=line._quantity_text(quantity),
                        week=self._week_name(earlier)))
                    for workcenter, minutes in _minutes(steps, quantity).items():
                        room[workcenter] -= minutes
                    early -= quantity
                earlier -= WEEK
            here = line.to_make_qty - line.early_qty + early
            if here > 0:
                orders.append(line._order_vals(bom, steps, week, here))
            if early > 0 or line.load > 1 and not line._can_start_earlier():
                remarks['full'].append(line._quantity_text(early or here))
        return orders, remarks

    def action_create_orders(self):
        """Create the draft manufacturing orders. When something is not as planned, ask first."""
        orders, remarks = self._prepare_orders()
        if not any(remarks.values()):
            return self._create_orders(orders)
        wizard = self.env['fp.schedule.confirm.wizard'].create({
            'schedule_id': self.id, 'order_count': len(orders),
            **{name: '\n'.join(texts) for name, texts in remarks.items()}})
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Check Before Creating Orders"),
            'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
        }

    def _create_orders(self, orders):
        created = self.env['mrp.production'].with_company(self.company_id).create(orders)
        self.env.invalidate_all()
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'message': self.env._("Manufacturing orders created: %s", len(created)), 'type': 'success',
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def action_view_orders(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Orders of %s", self.display_name),
            'res_model': 'mrp.production', 'view_mode': 'list,form', 'domain': [('fp_schedule_id', '=', self.id)],
            'context': {'create': False},
        }


class FpProductionScheduleLine(models.Model):
    _name = 'fp.production.schedule.line'
    _description = 'Weekly Production Schedule Product'
    _order = 'id'

    schedule_id = fields.Many2one('fp.production.schedule', required=True, ondelete='cascade', index=True)
    week_start = fields.Date(related='schedule_id.week_start', store=True, index=True)
    company_id = fields.Many2one(related='schedule_id.company_id', store=True)
    product_id = fields.Many2one(
        'product.product', string='Product', required=True, index=True,
        domain="[('type', '=', 'consu'), ('fp_is_food', '=', True),"
               " '|', ('fp_is_ingredient', '=', False), ('bom_ids', '!=', False)]",
        help="Food products. Ingredients are listed only when they are made here (with a bill of materials).")
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    need_qty = fields.Float(
        string='Needed', digits='Product Unit', help="How much must be ready this week. Type it in.")
    min_days_left = fields.Integer(
        string='Min. Days Left', compute='_compute_min_days_left', store=True, readonly=False, copy=True,
        help="Days the goods must still have before they expire, counted from the start of the week (in the current "
             "week from today). Older stock is left out. It comes from the product and can be changed.")
    carried_qty = fields.Float(
        string='Carried Over', digits='Product Unit', compute='_compute_plan',
        help="Needed in an earlier week, but it did not leave the stock then.")
    stock_qty = fields.Float(
        string='In Stock', digits='Product Unit', compute='_compute_plan',
        help="Released stock that is left for this week and still has enough days before it expires. In the "
             "current week, what already left the stock counts too, because it was part of the need.")
    left_out_qty = fields.Float(
        string='Left Out', digits='Product Unit', compute='_compute_plan',
        help="Stock that does not count for this week: it has fewer days left than asked, it expires before the week "
             "starts, or its lot has no expiry date.")
    making_qty = fields.Float(
        string='Being Made', digits='Product Unit', compute='_compute_plan',
        help="Open manufacturing orders of this week, and batches that wait for their quality check.")
    to_make_qty = fields.Float(
        string='To Make', digits='Product Unit', compute='_compute_plan',
        help="Needed + Carried Over - In Stock - Being Made.")
    early_qty = fields.Float(
        string='Start Earlier', digits='Product Unit', compute='_compute_plan',
        help="Part of To Make that does not fit on the production line this week. Create Orders puts it in an "
             "earlier week that has room.")
    made_qty = fields.Float(
        string='Made', digits='Product Unit', compute='_compute_made_qty',
        help="Finished by the manufacturing orders of this week.")
    workcenter_id = fields.Many2one(
        'mrp.workcenter', string='Production Line', compute='_compute_workcenter_id', store=True, readonly=False,
        copy=True, domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help="Line the new orders run on. It comes from the recipe and can be changed; orders that are already created "
             "keep their line. Empty: each stage runs on the line of the recipe.")
    load = fields.Float(
        string='Line Load', compute='_compute_plan',
        help="How much of the working hours of the line is taken this week, by all its orders and by what is still "
             "to make. Above 100% there is more work than time.")
    status = fields.Selection(
        [('covered', 'Covered'), ('to_make', 'To Make'), ('early', 'Start Earlier'), ('no_recipe', 'No Recipe')],
        compute='_compute_plan')

    _product_uniq = models.Constraint(
        'unique(schedule_id, product_id)', "This product is already in the schedule of the week.")
    _need_positive = models.Constraint('CHECK(need_qty >= 0)', "The needed quantity cannot be negative.")

    @api.constrains('min_days_left', 'product_id')
    def _check_min_days_left(self):
        for line in self:
            line.product_id._fp_check_min_days_left(line.min_days_left)

    @api.depends('product_id')
    def _compute_min_days_left(self):
        for line in self:
            line.min_days_left = line.product_id.fp_min_days_left

    @api.depends('product_id')
    def _compute_workcenter_id(self):
        for line in self:
            lines = line._bom().operation_ids.workcenter_id
            line.workcenter_id = lines if len(lines) == 1 else False

    @api.depends('product_id', 'need_qty', 'min_days_left', 'workcenter_id', 'schedule_id.week_start',
                 'schedule_id.company_id', 'schedule_id.line_ids.product_id', 'schedule_id.line_ids.need_qty',
                 'schedule_id.line_ids.min_days_left', 'schedule_id.line_ids.workcenter_id')
    def _compute_plan(self):
        nothing = {'carried_qty': 0.0, 'stock_qty': 0.0, 'left_out_qty': 0.0, 'making_qty': 0.0,
                   'to_make_qty': 0.0, 'early_qty': 0.0, 'load': 0.0, 'status': False}
        for schedule, lines in self.grouped('schedule_id').items():
            values = schedule._plan()[0] if schedule.week_start and not schedule.is_past else {}
            for line in lines:
                line.update(values.get(line, nothing))

    @api.depends('product_id', 'schedule_id.week_start')
    def _compute_made_qty(self):
        self.made_qty = 0.0
        for schedule, lines in self.grouped('schedule_id').items():
            if not schedule.week_start:
                continue
            start, stop = schedule._period(_monday(schedule.week_start))
            made = defaultdict(float)
            for order in self.env['mrp.production'].sudo().search([
                    ('product_id', 'in', lines.product_id._origin.ids), ('state', '=', 'done'),
                    ('company_id', '=', (schedule.company_id or self.env.company).id),
                    ('date_start', '>=', start), ('date_start', '<', stop)]):
                made[order.product_id.id] += order.product_uom_id._compute_quantity(
                    order.qty_produced, order.product_id.uom_id)
            for line in lines:
                line.made_qty = made[line.product_id._origin.id]

    def _bom(self):
        """Bill of materials of the product; none when it is of a recipe version that is not active. Read as
        superuser: the production line may be in a plant the user does not see."""
        self.ensure_one()
        product = self.product_id._origin
        company = self.company_id or self.schedule_id.company_id or self.env.company
        bom = self.env['mrp.bom'].sudo()._bom_find(product, company_id=company.id, bom_type='normal')[product]
        version = bom.fp_recipe_version_id
        return bom if not version or version.state == 'active' else self.env['mrp.bom'].sudo()

    def _route(self):
        """(bill of materials, quantity of one batch, [(work center, capacity, fixed minutes, minutes per cycle)]),
        quantities in the unit of the product."""
        self.ensure_one()
        product, bom = self.product_id._origin, self._bom()
        if not bom:
            return bom, 1.0, []
        steps = []
        for operation in bom.operation_ids:
            if operation._skip_operation_line(product):
                continue
            workcenter = self.workcenter_id._origin.sudo() or operation.workcenter_id
            capacity, setup, cleanup = workcenter._get_capacity(product, bom.product_uom_id, bom.product_qty or 1)
            steps.append((
                workcenter, bom.product_uom_id._compute_quantity(capacity, product.uom_id), setup + cleanup,
                operation.time_cycle * 100.0 / (workcenter.time_efficiency or 100.0)))
        return bom, bom.product_uom_id._compute_quantity(bom.product_qty or 1, product.uom_id), steps

    def _lasts_from(self, week):
        """What is made in that (earlier) week is still good enough for the week of this line."""
        self.ensure_one()
        schedule = self.schedule_id
        return _is_good(schedule._made(self.product_id, week), _monday(schedule.week_start), self.min_days_left)

    def _can_start_earlier(self):
        week = _monday(self.schedule_id.week_start)
        return week > self.schedule_id._this_week() and self._lasts_from(week - WEEK)

    def _quantity_text(self, quantity):
        self.ensure_one()
        return self.env._("%(quantity)s %(unit)s of %(product)s", product=self.product_id.display_name,
                          quantity=formatLang(self.env, quantity, dp='Product Unit'), unit=self.uom_id.name)

    def _order_vals(self, bom, steps, week, quantity):
        """Values of a draft order that starts with the first working hour of its line in the week."""
        self.ensure_one()
        schedule = self.schedule_id
        start, stop = schedule._period(week)
        start = max(start, fields.Datetime.now())
        if steps and steps[0][0].resource_calendar_id:
            workcenter = steps[0][0]
            opening = workcenter.resource_calendar_id.plan_hours(
                0, start.replace(tzinfo=timezone.utc), compute_leaves=True, resource=workcenter.resource_id)
            if opening and opening.replace(tzinfo=None) < stop:
                start = opening.replace(tzinfo=None, microsecond=0)
        vals = {
            'product_id': self.product_id.id, 'bom_id': bom.id, 'product_uom_id': bom.product_uom_id.id,
            'product_qty': self.uom_id._compute_quantity(quantity, bom.product_uom_id), 'date_start': start,
            'company_id': self.company_id.id, 'origin': schedule.display_name, 'fp_schedule_id': schedule.id,
        }
        line = self.workcenter_id.sudo()
        if line:
            vals.update(fp_workcenter_id=line.id, fp_production_area_id=line.area_id.id)
            if line.plant_id.manu_type_id:  # the order belongs to the plant of its line
                vals['picking_type_id'] = line.plant_id.manu_type_id.id
        return vals


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    fp_min_days_left = fields.Integer(
        string='Minimum Days Left',
        help="Days the product must still have before it expires when it leaves the factory, such as 60 for a "
             "supermarket that refuses anything older. The production schedule leaves out older stock.")

    @api.constrains('fp_min_days_left')
    def _check_fp_min_days_left(self):
        for template in self:
            template._fp_check_min_days_left(template.fp_min_days_left)

    def _fp_check_min_days_left(self, days):
        """Nothing that is made could ever be used if it had to last longer than its shelf life."""
        self.ensure_one()
        life = self.expiration_time if self.use_expiration_date else 0
        if days < 0:
            raise ValidationError(self.env._("The minimum days left cannot be negative."))
        if days and life <= 0:
            raise ValidationError(self.env._(
                "%s has no shelf life. Turn on Expiration Date on the product and set after how many days it expires, "
                "then set the minimum days left.", self.display_name))
        if days and days >= life:
            raise ValidationError(self.env._(
                "%(product)s only lasts %(life)s days, so it cannot have %(days)s days left. Enter less than "
                "%(life)s days.", product=self.display_name, life=life, days=days))


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def _fp_check_min_days_left(self, days):
        for product in self:
            product.product_tmpl_id._fp_check_min_days_left(days)


class MrpProduction(models.Model):
    _inherit = 'mrp.production'

    fp_schedule_id = fields.Many2one(
        'fp.production.schedule', string='Production Schedule', copy=False, readonly=True, index='btree_not_null',
        help="Weekly schedule that created this order.")

    def button_plan(self):
        return super().button_plan()

    def _get_backorder_mo_vals(self):
        return {**super()._get_backorder_mo_vals(), 'fp_schedule_id': self.fp_schedule_id.id}
