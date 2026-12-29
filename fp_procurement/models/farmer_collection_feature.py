"""Settings > Food Processing > Farmer collection: the farmer screens are shown only while the company uses them."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Management dashboard cards about farmers and collection centres
FARMER_KPI_CODES = {
    'collection_today_qty', 'collection_rejected_today', 'collection_in_transit', 'collection_over_tolerance',
    'collection_by_centre', 'settlement_to_bill', 'shift_sheets_open', 'farmer_bills_unpaid', 'payment_run_to_pay',
}


class ResCompany(models.Model):
    _inherit = 'res.company'

    fp_farmer_collection_enabled = fields.Boolean(
        string='Farmer Collection', default=True,
        help='The company buys from farmers at collection centres: farmers, collections, centre loads, settlements '
             'and payment runs.')

    def write(self, vals):
        switched = self.env['res.company']
        if 'fp_farmer_collection_enabled' in vals:
            enabled = bool(vals['fp_farmer_collection_enabled'])
            switched = self.filtered(lambda c: c.fp_farmer_collection_enabled != enabled)
            if not enabled:
                for company in switched:
                    company._fp_check_no_open_farmer_records()
        res = super().write(vals)
        if switched:
            # the Centre Dispatch / Arrival and Farmer Collections operation types leave the Inventory overview
            self.env['stock.picking.type'].sudo().with_context(active_test=False).search([
                ('company_id', 'in', switched.ids), ('fp_collection_role', 'in', ('collection', 'dispatch', 'arrival')),
            ]).active = enabled
        return res

    def _fp_check_no_open_farmer_records(self):
        """The farmer screens leave the menus when they are switched off: nothing may be left unfinished there."""
        self.ensure_one()
        env = self.env(su=True)
        names = []
        for model, domain in (
                ('fp.collection.shift.sheet', [('state', '=', 'open')]),
                ('fp.farmer.collection', [('state', 'in', ('draft', 'confirmed'))]),
                ('stock.picking', [('fp_collection_role', 'in', ('dispatch', 'arrival')),
                                   ('state', 'not in', ('done', 'cancel'))]),
                ('fp.farmer.settlement', [('state', 'in', ('draft', 'computed'))]),
                ('fp.farmer.payment.run', [('state', 'in', ('draft', 'approved'))])):
            names += env[model].search([('company_id', '=', self.id)] + domain, limit=11).mapped('name')
        if names:
            raise UserError(_(
                'Farmer collection cannot be switched off for %(company)s while shift sheets, collections, centre '
                'loads, settlements or payment runs are still open: %(names)s%(more)s. Finish or cancel them first.',
                company=self.display_name, names=', '.join(names[:10]), more='...' if len(names) > 10 else ''))

    def _fp_check_farmer_collection_enabled(self):
        if not all(self.sudo().mapped('fp_farmer_collection_enabled')):
            raise UserError(_('Switch on Farmer collection in the settings first.'))


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    fp_farmer_collection_enabled = fields.Boolean(related='company_id.fp_farmer_collection_enabled', readonly=False)


# ---------------------------------------------------------------- no new farmer records while it is off
class FpCollectionShiftSheet(models.Model):
    _inherit = 'fp.collection.shift.sheet'

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.company_id._fp_check_farmer_collection_enabled()
        return records


class FpFarmerCollection(models.Model):
    _inherit = 'fp.farmer.collection'

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.company_id._fp_check_farmer_collection_enabled()
        return records


class FpFarmerDeduction(models.Model):
    _inherit = 'fp.farmer.deduction'

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.company_id._fp_check_farmer_collection_enabled()
        return records


class FpFarmerSettlement(models.Model):
    _inherit = 'fp.farmer.settlement'

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.company_id._fp_check_farmer_collection_enabled()
        return records


class FpFarmerPaymentRun(models.Model):
    _inherit = 'fp.farmer.payment.run'

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.company_id._fp_check_farmer_collection_enabled()
        return records


# ---------------------------------------------------------------- farmer parts of the shared screens
def _hide(env, arch, view_type, *xpaths):
    """Hide the farmer parts of a view while the current company does not collect from farmers."""
    if env.company.fp_farmer_collection_enabled:
        return
    attribute = 'column_invisible' if view_type == 'list' else 'invisible'
    for xpath in xpaths:
        for node in arch.xpath(xpath):
            node.set(attribute, '1')


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        return super()._get_view_cache_key(view_id, view_type, **options) + (
            self.env.company.fp_farmer_collection_enabled,)

    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form':
            _hide(self.env, arch, view_type, "//field[@name='is_farmer']", "//page[@name='farmer']",
                  "//button[starts-with(@name, 'action_farmer_') or starts-with(@name, 'action_view_farmer_')]")
        return arch, view


PRODUCT_NODES = ("//span[@name='farmer_collectable_option']", "//group[@name='fp_farmer_collection']",
                 "//field[@name='fp_shift_price_ids']", "//filter[@name='filter_farmer_collectable']")


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        return super()._get_view_cache_key(view_id, view_type, **options) + (
            self.env.company.fp_farmer_collection_enabled,)

    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        _hide(self.env, arch, view_type, *PRODUCT_NODES)
        return arch, view


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        return super()._get_view_cache_key(view_id, view_type, **options) + (
            self.env.company.fp_farmer_collection_enabled,)

    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        _hide(self.env, arch, view_type, *PRODUCT_NODES)
        return arch, view


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        return super()._get_view_cache_key(view_id, view_type, **options) + (
            self.env.company.fp_farmer_collection_enabled,)

    def _get_view(self, view_id=None, view_type='form', **options):
        """The form needs nothing: its load fields show on centre transfers only."""
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type in ('list', 'search'):
            _hide(self.env, arch, view_type, *(
                f"//*[@name='{name}']" for name in (
                    'fp_centre_id', 'fp_dest_centre_id', 'fp_load_state', 'fp_shrinkage_percent', 'fp_centre_loads',
                    'fp_in_transit', 'fp_over_tolerance', 'fp_group_centre', 'fp_group_load_state')))
        return arch, view


class FpShrinkage(models.Model):
    _inherit = 'fp.shrinkage'

    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        return super()._get_view_cache_key(view_id, view_type, **options) + (
            self.env.company.fp_farmer_collection_enabled,)

    def _get_view(self, view_id=None, view_type='form', **options):
        """Without collection centres a loss is always at the plant."""
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type in ('form', 'list', 'search'):
            _hide(self.env, arch, view_type, "//field[@name='place']", "//field[@name='centre_id']",
                  "//filter[@name='centre' or @name='plant' or @name='group_place' or @name='group_centre']")
        return arch, view


class FpKpi(models.Model):
    _inherit = 'fp.kpi'

    @api.model
    def get_dashboard(self, period_days=30):
        """Leave the farmer cards out while the company does not collect from farmers."""
        dashboard = super().get_dashboard(period_days)
        if not self.env.company.fp_farmer_collection_enabled:
            for section in dashboard['sections']:
                for kind in ('tiles', 'charts'):
                    section[kind] = [card for card in section[kind] if card['code'] not in FARMER_KPI_CODES]
            dashboard['sections'] = [s for s in dashboard['sections'] if s['tiles'] or s['charts']]
        return dashboard
