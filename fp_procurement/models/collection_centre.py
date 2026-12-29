from odoo import api, fields, models
from odoo.exceptions import ValidationError


class FpCollectionShift(models.Model):
    """A collection window at a centre, for example Morning or Evening."""

    _name = 'fp.collection.shift'
    _description = 'Collection Shift'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    start_hour = fields.Float(string='Starts at', help='Hour of the day, for example 5.5 for 05:30.')
    end_hour = fields.Float(string='Ends at')
    active = fields.Boolean(default=True)

    _code_uniq = models.Constraint('unique(code)', 'The shift code must be unique.')

    @api.constrains('start_hour', 'end_hour')
    def _check_hours(self):
        for shift in self:
            for hour in (shift.start_hour, shift.end_hour):
                if hour < 0 or hour > 24:
                    raise ValidationError(self.env._('Shift hours must be between 0 and 24.'))

    @api.model
    def _shift_collection_enabled(self):
        """True when Settings > Food Processing > Shift-based collection is on."""
        return self.env['res.groups']._is_feature_enabled('fp_procurement.group_fp_collection_shift')

    @api.model
    def _current_shift(self):
        """Shift running now by the clock; between shifts the next one today, else the first one."""
        now = fields.Datetime.context_timestamp(self, fields.Datetime.now())
        hour = now.hour + now.minute / 60.0
        shifts = self.search([])
        current = shifts.filtered(lambda s: s.start_hour <= hour < s.end_hour)
        if current:
            return current[:1]
        upcoming = shifts.filtered(lambda s: s.start_hour > hour).sorted('start_hour')
        return upcoming[:1] or shifts[:1]


class FpCollectionCentre(models.Model):
    """A place where farmers bring produce: a village point, an agent or a chilling centre.

    Each centre has its own stock location (under *Collection Centres*): farmer collections
    enter it, dispatches take stock out of it, and transfers from other centres arrive in it.
    It ships by default to one plant (warehouse); clerks listed on it record its collections.
    """

    _name = 'fp.collection.centre'
    _description = 'Collection Centre'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'name'
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    code = fields.Char(required=True, tracking=True, copy=False)
    centre_type = fields.Selection(
        [('own', 'Company Centre'), ('agent', 'Agent / Sub-centre'), ('chilling', 'Chilling Centre')],
        string='Type', default='own', required=True, tracking=True,
    )
    warehouse_id = fields.Many2one(
        'stock.warehouse', string='Ships to Plant', required=True, check_company=True, tracking=True,
        help='Default plant of the loads dispatched from this centre. Its operation types are used for the '
             'centre\'s stock transfers.',
    )
    location_id = fields.Many2one(
        'stock.location', string='Stock Location', readonly=True, copy=False, check_company=True,
        help='Stock location of the centre, created with the centre.',
    )
    stock_qty = fields.Float(
        string='On Hand', compute='_compute_stock_qty', digits='Product Unit',
        help='Quantity in stock at the centre (all products, in their own units).',
    )
    manager_id = fields.Many2one('res.users', string='In-charge', tracking=True)
    user_ids = fields.Many2many(
        'res.users', 'fp_collection_centre_user_rel', 'centre_id', 'user_id', string='Clerks',
        help='Collection Clerks who may record collections at this centre.',
    )
    agent_partner_id = fields.Many2one(
        'res.partner', string='Agent', help='Agent running the centre, for agent centres.',
    )
    has_chilling = fields.Boolean(string='Chilling / Cold Storage')
    capacity = fields.Float(string='Daily Capacity', help='Quantity the centre can handle per day.')
    capacity_uom_id = fields.Many2one('uom.uom', string='Capacity Unit')
    street = fields.Char()
    village = fields.Char()
    city = fields.Char()
    state_id = fields.Many2one('res.country.state', string='State')
    country_id = fields.Many2one('res.country', string='Country')
    latitude = fields.Float(digits=(10, 7))
    longitude = fields.Float(digits=(10, 7))
    phone = fields.Char()
    shift_ids = fields.Many2many('fp.collection.shift', string='Shifts')
    note = fields.Html()
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    farmer_ids = fields.One2many('res.partner', 'collection_centre_id', string='Farmers')
    farmer_count = fields.Integer(compute='_compute_counts')
    collection_count = fields.Integer(compute='_compute_counts')
    pending_dispatch_qty = fields.Float(
        string='Waiting for Dispatch', compute='_compute_counts',
        help='Quantity in stock at the centre: farmer deliveries and loads received from other centres that '
             'have not left with a Centre Dispatch yet.',
    )

    _code_company_uniq = models.Constraint(
        'unique(code, company_id)', 'The centre code must be unique per company.',
    )

    def _compute_counts(self):
        Collection = self.env['fp.farmer.collection']
        for centre in self:
            centre.farmer_count = len(centre.farmer_ids)
            centre.collection_count = Collection.search_count([('centre_id', '=', centre.id)])
            centre.pending_dispatch_qty = sum(self.env['stock.quant'].sudo().search(
                [('location_id', 'child_of', centre.location_id.id)]).mapped('quantity')) \
                if centre.location_id else 0.0

    def _compute_stock_qty(self):
        Quant = self.env['stock.quant'].sudo()
        for centre in self:
            centre.stock_qty = sum(Quant.search([('location_id', 'child_of', centre.location_id.id)]).mapped(
                'quantity')) if centre.location_id else 0.0

    @api.model_create_multi
    def create(self, vals_list):
        centres = super().create(vals_list)
        Stock = self.env['fp.collection.stock']
        for centre in centres:
            Stock._centre_location(centre)
        for warehouse in centres.warehouse_id:
            Stock._picking_type(warehouse, 'dispatch')
            Stock._picking_type(warehouse, 'arrival')
        return centres

    def write(self, vals):
        result = super().write(vals)
        if vals.keys() & {'code', 'name', 'active'}:
            for centre in self.filtered('location_id'):
                centre.location_id.sudo().write({'name': centre.code or centre.name, 'active': centre.active})
        if vals.get('warehouse_id'):
            Stock = self.env['fp.collection.stock']
            for warehouse in self.warehouse_id:
                Stock._picking_type(warehouse, 'dispatch')
                Stock._picking_type(warehouse, 'arrival')
        return result

    def action_view_stock(self):
        self.ensure_one()
        location = self.env['fp.collection.stock']._centre_location(self)
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Stock at %s', self.display_name),
            'res_model': 'stock.quant',
            'view_mode': 'list',
            'domain': [('location_id', 'child_of', location.id)],
            'context': {'search_default_productgroup': 1, 'create': False},
        }

    @api.depends('code', 'name')
    def _compute_display_name(self):
        for centre in self:
            centre.display_name = f'[{centre.code}] {centre.name}' if centre.code else centre.name

    def action_view_farmers(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_farmer')
        action['domain'] = [('collection_centre_id', '=', self.id)]
        action['context'] = {'default_collection_centre_id': self.id, 'default_is_farmer': True}
        return action

    def action_view_collections(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_procurement.action_fp_farmer_collection')
        action['domain'] = [('centre_id', '=', self.id)]
        action['context'] = {'default_centre_id': self.id}
        return action
