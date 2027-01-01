from odoo import fields, models, tools


class WmCustomerWasteReport(models.Model):
    _name = 'wm.customer.waste.report'
    _description = 'Customer-Wise Consolidated Waste Report'
    _auto = False
    _order = 'collection_date desc, partner_id'

    partner_id = fields.Many2one('res.partner', string='Customer', readonly=True)
    collection_point_id = fields.Many2one('wm.collection.point', string='Site / Location', readonly=True)
    collection_date = fields.Date(string='Collection Date', readonly=True)
    order_id = fields.Many2one('wm.collection.order', string='Collection Order', readonly=True)
    category_id = fields.Many2one('wm.waste.category', string='Waste Category', readonly=True)
    product_id = fields.Many2one('product.product', string='Waste Material', readonly=True)
    collected_weight = fields.Float(string='Collected Weight (kg)', readonly=True)
    treatment_method = fields.Selection([
        ('recycling', 'Recycling / Material Recovery'),
        ('incineration', 'Incineration (Energy Recovery)'),
        ('landfill', 'Landfill Disposal'),
        ('composting', 'Composting'),
        ('anaerobic_digestion', 'Anaerobic Digestion'),
        ('chemical_treatment', 'Chemical / Thermal Treatment'),
        ('final_destruction', 'Final Destruction'),
    ], string='Treatment / Disposal Method', readonly=True)
    disposal_facility_id = fields.Many2one('wm.disposal.facility', string='Treatment / Disposal Facility', readonly=True)
    certificate_ref = fields.Char(string='Certificate Ref.', readonly=True)
    company_id = fields.Many2one('res.company', string='Company', readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                SELECT
                    l.id AS id,
                    o.partner_id AS partner_id,
                    o.collection_point_id AS collection_point_id,
                    COALESCE(o.actual_end::date, o.actual_start::date, o.create_date::date) AS collection_date,
                    o.id AS order_id,
                    l.category_id AS category_id,
                    l.product_id AS product_id,
                    COALESCE(NULLIF(l.weight, 0), l.estimated_weight, 0.0) AS collected_weight,
                    COALESCE(d.treatment_method, b.treatment_method, 'recycling') AS treatment_method,
                    d.disposal_facility_id AS disposal_facility_id,
                    d.destruction_certificate_ref AS certificate_ref,
                    o.company_id AS company_id
                FROM wm_collection_order_line l
                JOIN wm_collection_order o ON o.id = l.order_id
                LEFT JOIN waste_batch b ON b.collection_order_id = o.id
                LEFT JOIN wm_disposal_order d ON d.waste_batch_id = b.id AND d.state != 'cancelled'
                WHERE o.state IN ('completed', 'signed')
            )
        """)
