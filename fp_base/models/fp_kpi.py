# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.

from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.safe_eval import safe_eval

PERIODS = (7, 30, 90, 365)

SECTIONS = [
    ('stock', 'Stock and Expiry'),
    ('quality', 'Quality'),
    ('safety', 'Holds and Food Safety'),
    ('production', 'Production'),
    ('procurement', 'Procurement and Suppliers'),
    ('planning', 'Planning and Workforce'),
    ('traceability', 'Traceability and Distribution'),
    ('costing', 'Costing'),
]


class FpKpi(models.Model):
    """Dashboard card definition: a tile (one number) or a chart (one measure
    grouped by a field), shown in a section to a role. The dashboard has no
    module knowledge; every fp module adds its cards as data in this registry."""

    _name = 'fp.kpi'
    _description = 'Dashboard Card'
    _order = 'section, sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    kind = fields.Selection([('tile', 'Tile'), ('chart', 'Chart')], default='tile', required=True)
    section = fields.Selection(SECTIONS, required=True, default='stock')
    res_model = fields.Char(string='Model', required=True)
    domain = fields.Char(default='[]', help="Evaluated each time. May use context_today() and relativedelta.")
    date_field = fields.Char(help="Date field of the model that the period filter applies to. Leave empty to ignore the period.")
    measure = fields.Selection([('count', 'Count'), ('sum', 'Sum'), ('avg', 'Average')], default='count', required=True)
    measure_field = fields.Char(help="Numeric field summed or averaged.")
    unit = fields.Char(help="Shown after the value, for example kg or %.")
    warn_above = fields.Float(help="Tile turns amber when the value reaches this number. 0 = off.")
    danger_above = fields.Float(help="Tile turns red when the value reaches this number. 0 = off.")
    group_by = fields.Char(help="Chart only: field to group by, for example reason_id or create_date:week.")
    chart_type = fields.Selection([('bar', 'Bar'), ('line', 'Line'), ('doughnut', 'Doughnut')], default='bar')
    limit = fields.Integer(default=12, help="Chart only: most groups shown.")
    group_id = fields.Many2one('res.groups', string='Role', help="Only users of this role see the card.")
    action_xmlid = fields.Char(string='Opens action', help="External id of the action opened from the card.")
    value = fields.Float(compute='_compute_value')

    _code_uniq = models.Constraint('unique(code)', "The card code must be unique.")

    @api.constrains('kind', 'group_by')
    def _check_chart_group(self):
        for kpi in self:
            if kpi.kind == 'chart' and not kpi.group_by:
                raise ValidationError(_("A chart needs a field to group by."))

    # ------------------------------------------------------------------
    # evaluation
    # ------------------------------------------------------------------
    def _eval_domain(self, period_days=None):
        self.ensure_one()
        domain = list(safe_eval(self.domain or '[]', {
            'context_today': lambda: fields.Date.context_today(self),
            'relativedelta': relativedelta,
        }))
        if period_days and self.date_field and self.res_model in self.env \
                and self.date_field in self.env[self.res_model]._fields:
            start = fields.Date.context_today(self) - timedelta(days=int(period_days))
            domain.append((self.date_field, '>=', fields.Date.to_string(start)))
        return domain

    def _aggregate_spec(self):
        self.ensure_one()
        model = self.env[self.res_model]
        if self.measure in ('sum', 'avg') and self.measure_field in model._fields:
            return f'{self.measure_field}:{self.measure}'
        return '__count'

    @api.depends('res_model', 'domain', 'measure', 'measure_field')
    def _compute_value(self):
        for kpi in self:
            kpi.value = kpi._fp_value()

    def _fp_value(self, period_days=None):
        self.ensure_one()
        if self.res_model not in self.env:
            return 0.0
        model = self.env[self.res_model]
        domain = self._eval_domain(period_days)
        spec = self._aggregate_spec()
        if spec == '__count':
            return float(model.search_count(domain))
        return float(model._read_group(domain, aggregates=[spec])[0][0] or 0.0)

    def _fp_status(self, value):
        self.ensure_one()
        if self.danger_above and value >= self.danger_above:
            return 'danger'
        if self.warn_above and value >= self.warn_above:
            return 'warn'
        return 'ok'

    def _fp_chart(self, period_days=None):
        """Labels and values of a chart card."""
        self.ensure_one()
        if self.res_model not in self.env:
            return {'labels': [], 'values': []}
        model = self.env[self.res_model]
        field_name = (self.group_by or '').split(':')[0]
        if field_name not in model._fields:
            return {'labels': [], 'values': []}
        field = model._fields[field_name]
        rows = model._read_group(
            self._eval_domain(period_days), groupby=[self.group_by], aggregates=[self._aggregate_spec()],
            order=f'{self.group_by} asc' if field.type in ('date', 'datetime') else '__count desc',
            limit=self.limit or 12,
        )
        selection = dict(field._description_selection(self.env)) if field.type == 'selection' else {}
        labels, values = [], []
        for group, aggregate in rows:
            if field.type == 'selection':
                label = selection.get(group, group)
            elif field.type in ('many2one',):
                label = group.display_name if group else _("None")
            elif field.type in ('date', 'datetime'):
                label = group.strftime('%b %Y' if self.group_by.endswith(':month') else '%d %b') if group else _("None")
            else:
                label = group or _("None")
            labels.append(str(label))
            values.append(round(float(aggregate or 0.0), 2))
        return {'labels': labels, 'values': values}

    # ------------------------------------------------------------------
    # dashboard
    # ------------------------------------------------------------------
    @api.model
    def get_dashboard(self, period_days=30):
        """Sections with the cards visible to the current user, as plain dicts."""
        period_days = int(period_days) if int(period_days or 0) in PERIODS else 30
        user_groups = self.env.user.all_group_ids
        sections = []
        labels = dict(SECTIONS)
        cards = self.search([])
        for key, __ in SECTIONS:
            tiles, charts = [], []
            for kpi in cards.filtered(lambda k, key=key: k.section == key):
                if kpi.group_id and kpi.group_id not in user_groups:
                    continue
                # a card on a model the user cannot read (an area they have no role in) is skipped
                if kpi.res_model not in self.env or not self.env[kpi.res_model].has_access('read'):
                    continue
                base = {'id': kpi.id, 'code': kpi.code, 'name': kpi.name, 'action': True}
                if kpi.kind == 'tile':
                    value = kpi._fp_value(period_days)
                    tiles.append({**base, 'value': value, 'unit': kpi.unit or '', 'status': kpi._fp_status(value),
                                  'period': bool(kpi.date_field)})
                else:
                    charts.append({**base, 'type': kpi.chart_type or 'bar', 'unit': kpi.unit or '',
                                   'period': bool(kpi.date_field), **kpi._fp_chart(period_days)})
            if tiles or charts:
                sections.append({'key': key, 'name': labels[key], 'tiles': tiles, 'charts': charts})
        return {'period_days': period_days, 'periods': list(PERIODS), 'sections': sections}

    @api.model
    def get_tiles(self):
        """Tiles visible to the current user, as plain dicts (flat list)."""
        return [tile for section in self.get_dashboard()['sections'] for tile in section['tiles']]

    def action_open(self, period_days=None):
        self.ensure_one()
        if self.action_xmlid:
            action = self.env['ir.actions.actions']._for_xml_id(self.action_xmlid)
            action['domain'] = self._eval_domain(period_days)
            action['context'] = {}
            return action
        return {
            'type': 'ir.actions.act_window', 'name': self.name, 'res_model': self.res_model,
            'view_mode': 'list,form', 'views': [[False, 'list'], [False, 'form']],
            'target': 'current', 'domain': self._eval_domain(period_days),
        }
