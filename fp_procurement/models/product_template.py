import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

SPECIES = [
    ('cattle', 'Cattle'),
    ('buffalo', 'Buffalo'),
    ('sheep', 'Sheep'),
    ('goat', 'Goat'),
    ('pig', 'Pig'),
    ('poultry', 'Poultry'),
    ('other', 'Other'),
]
# Words in a product name that tell the species (the first match counts)
SPECIES_WORDS = {
    'buffalo': 'buffalo', 'goat': 'goat', 'chevon': 'goat', 'sheep|lamb|mutton|ewe|ram': 'sheep',
    'pig|pork|hog|swine': 'pig', 'chicken|broiler|poultry|duck|turkey|hen|quail': 'poultry',
    'cow|cattle|beef|bull|ox|calf|veal|heifer': 'cattle',
}

# Domain of the products a farmer can deliver at a collection centre
COLLECTABLE_DOMAIN = "[('fp_farmer_collectable', '=', True)]"


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    fp_farmer_collectable = fields.Boolean(
        string='Collected from Farmers', index=True,
        help='Raw material bought from farmers at collection centres (milk, paddy, fruit, ...). Only these '
             'products can be collected, entered on a shift sheet or dispatched. Farmers are paid the product '
             'Cost per unit, or the shift price when shift-wise pricing is on.',
    )
    fp_is_animal = fields.Boolean(
        string='Live Animal', index=True,
        help='A live animal (cattle, sheep, poultry, ...). Only a purchase of such a product goes through the '
             'animal intake (lairage, health check) and the carcass intake (carcass inspection).',
    )
    fp_is_meat = fields.Boolean(
        string='Meat', index=True,
        help='Meat or a carcass (beef carcass, buffalo carcass, ...). It goes through the carcass inspection only. '
             'A live animal product goes through both the animal health check and the carcass inspection.',
    )
    fp_species = fields.Selection(
        SPECIES, string='Species', compute='_compute_fp_species', store=True, readonly=False,
        help='The kind of animal. The animal intake and the carcass take it from the product, and a carcass of an own '
             'animal is stocked as the carcass product of its species.')
    # Settings of the current company: the options above are shown only while their feature is on
    fp_livestock_enabled = fields.Boolean(compute='_compute_fp_meat_features')
    fp_carcass_enabled = fields.Boolean(compute='_compute_fp_meat_features')
    fp_shift_pricing = fields.Boolean(
        string='Shift-wise Pricing', tracking=True,
        help='Pay farmers a different price per shift (for example less for evening milk). A shift without a '
             'price here is paid the product Cost.',
    )
    fp_shift_price_ids = fields.One2many(
        'fp.product.shift.price', 'product_tmpl_id', string='Shift Prices', copy=True,
    )

    @api.depends('fp_is_animal', 'fp_is_meat')
    def _compute_fp_species(self):
        """Proposed from the name of the product; it can be changed."""
        for product in self:
            if not (product.fp_is_animal or product.fp_is_meat):
                product.fp_species = False
            elif not product.fp_species:
                name = (product.name or '').lower()
                product.fp_species = next((species for words, species in SPECIES_WORDS.items()
                                           if re.search(r'\b(%s)s?\b' % words, name)), False)

    @api.onchange('name')
    def _onchange_name_fp_species(self):
        if not self.fp_species:
            self._compute_fp_species()

    @api.depends_context('company')
    def _compute_fp_meat_features(self):
        company = self.env.company
        self.fp_livestock_enabled = company.fp_livestock_enabled
        self.fp_carcass_enabled = company.fp_carcass_enabled

    @api.constrains('fp_is_animal', 'fp_is_meat')
    def _check_animal_meat_features(self):
        """A product is a live animal or meat, not both, and each needs its feature switched on in the settings
        (live animal: livestock intake, which brings carcass intake; meat: carcass intake)."""
        if self.env.context.get('install_mode'):
            return
        company = self.env.company
        for product in self:
            if product.fp_is_animal and product.fp_is_meat:
                raise ValidationError(_('%s is either a live animal or meat, not both. A live animal already '
                                        'goes through the carcass inspection too.', product.display_name))
            if product.fp_is_animal and not company.fp_livestock_enabled:
                raise ValidationError(_('Switch on Livestock intake in the settings to use live animal products.'))
            if product.fp_is_meat and not company.fp_carcass_enabled:
                raise ValidationError(_('Switch on Carcass intake in the settings to use meat products.'))

    @api.onchange('fp_is_meat')
    def _onchange_fp_is_meat(self):
        """Every carcass becomes a lot of its product."""
        if self.fp_is_meat:
            self.is_storable = True
            self.tracking = 'lot'
            kg = self.env.ref('uom.product_uom_kgm')
            if not self._origin.id and not self.uom_id._has_common_reference(kg):
                self.uom_id = kg  # carcasses are weighed: the accepted weight is what is received and stocked

    @api.onchange('fp_is_animal', 'fp_is_meat')
    def _onchange_fp_meat_is_food(self):
        """Live animals and meat are food: their New Lot Status then decides whether a lot starts Released or in
        Quarantine. The carcass and health checks do not change that."""
        if self.fp_is_animal or self.fp_is_meat:
            self.fp_is_food = True

    @api.onchange('fp_farmer_collectable')
    def _onchange_fp_farmer_collectable(self):
        if self.fp_farmer_collectable:
            self.purchase_ok = True


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def _fp_collection_price(self, shift=False, company=False):
        """Price per unit paid to farmers for this product in ``shift``.

        With shift-based collection on and shift-wise pricing on the product, the price of the shift;
        otherwise (or when the shift has no price) the product Cost.
        """
        self.ensure_one()
        product = self.with_company(company) if company else self
        tmpl = product.product_tmpl_id
        if shift and tmpl.fp_shift_pricing and self.env['fp.collection.shift']._shift_collection_enabled():
            line = tmpl.fp_shift_price_ids.filtered(lambda l: l.shift_id == shift)[:1]
            if line:
                return line.price
        return product.standard_price

    def write(self, vals):
        """Keep a price history: a change of the Cost of a collected product is posted on the product."""
        old = {}
        if 'standard_price' in vals:
            old = {p.id: p.standard_price for p in self if p.fp_farmer_collectable}
        res = super().write(vals)
        for product in self.filtered(lambda p: p.id in old and p.standard_price != old[p.id]):
            product.product_tmpl_id.message_post(body=_(
                'Farmer collection price (Cost) of %(product)s: %(old)s → %(new)s',
                product=product.display_name, old=old[product.id], new=product.standard_price,
            ))
        return res


class FpProductShiftPrice(models.Model):
    _name = 'fp.product.shift.price'
    _description = 'Farmer Collection Price per Shift'
    _order = 'product_tmpl_id, sequence, id'

    product_tmpl_id = fields.Many2one('product.template', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(related='shift_id.sequence', store=True)
    shift_id = fields.Many2one('fp.collection.shift', string='Shift', required=True, ondelete='restrict')
    price = fields.Monetary(string='Price per Unit', required=True)
    uom_id = fields.Many2one(related='product_tmpl_id.uom_id', string='Unit')
    currency_id = fields.Many2one(related='product_tmpl_id.currency_id')

    _shift_uniq = models.Constraint('unique(product_tmpl_id, shift_id)', 'Each shift can have only one price per product.')

    def _log(self, body):
        for tmpl in self.product_tmpl_id:
            tmpl.message_post(body=body)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line in lines:
            line._log(_('Shift price %(shift)s set to %(price)s', shift=line.shift_id.name, price=line.price))
        return lines

    def write(self, vals):
        old = {line.id: (line.shift_id.name, line.price) for line in self}
        res = super().write(vals)
        for line in self:
            if old[line.id] != (line.shift_id.name, line.price):
                line._log(_('Shift price %(old_shift)s %(old)s → %(shift)s %(price)s', old_shift=old[line.id][0],
                            old=old[line.id][1], shift=line.shift_id.name, price=line.price))
        return res

    def unlink(self):
        for line in self:
            line._log(_('Shift price %(shift)s (%(price)s) removed', shift=line.shift_id.name, price=line.price))
        return super().unlink()
