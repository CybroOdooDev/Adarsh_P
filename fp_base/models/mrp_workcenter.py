# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
import logging

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import sql

_logger = logging.getLogger(__name__)


class MrpWorkcenter(models.Model):
    """Odoo work centers are the production lines of the plants: each one sits in a production area of a plant,
    for example Cooker 1 in the Cooking area. Food safety (sanitation, HACCP, detectors...), workforce planning
    and production all refer to the work center."""

    _inherit = 'mrp.workcenter'

    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', index='btree_not_null', check_company=True,
        compute='_compute_plant_id', store=True, readonly=False, precompute=True,
        domain="[('company_id', 'in', (company_id, False))]",
        help="Plant of the production line. Choosing a production area fills it.")
    area_id = fields.Many2one(
        'fp.production.area', string='Production Area', index='btree_not_null', check_company=True,
        domain="[('company_id', 'in', (company_id, False))] + ([('plant_id', '=', plant_id)] if plant_id else [])",
        help="Area of the plant the production line stands in, for example Mixing or Filling.")

    @api.depends('area_id')
    def _compute_plant_id(self):
        for workcenter in self:
            if workcenter.area_id:
                workcenter.plant_id = workcenter.area_id.plant_id
            else:
                workcenter.plant_id = workcenter.plant_id

    @api.onchange('plant_id')
    def _onchange_fp_plant_id(self):
        """Forget the area when it does not belong to the chosen plant."""
        if self.area_id and self.plant_id and self.area_id.plant_id != self.plant_id:
            self.area_id = False

    @api.constrains('plant_id', 'area_id')
    def _check_area_in_plant(self):
        for workcenter in self:
            if workcenter.area_id and workcenter.plant_id and workcenter.area_id.plant_id != workcenter.plant_id:
                raise ValidationError(self.env._(
                    "Production area %(area)s does not belong to plant %(plant)s.",
                    area=workcenter.area_id.display_name, plant=workcenter.plant_id.display_name))

    @api.constrains('name', 'area_id')
    def _check_name_unique_in_area(self):
        """A work center name can be used only once in an area, whatever its capitals or spaces."""
        for workcenter in self.filtered('area_id'):
            name = (workcenter.name or '').strip().lower()
            same = self.with_context(active_test=False).search([
                ('area_id', '=', workcenter.area_id.id), ('id', '!=', workcenter.id)]).filtered(
                lambda other: (other.name or '').strip().lower() == name)
            if same:
                raise ValidationError(self.env._(
                    "Production area %(area)s already has a production line called %(name)s.",
                    area=workcenter.area_id.display_name, name=same[0].name))

    @api.constrains('plant_id', 'active')
    def _check_not_used_elsewhere(self):
        """Hook: modules using work centers refuse moves that would leave their records in another plant."""
        return True

    def init(self):
        """Databases made before work centers replaced the production lines: turn each line of the old
        fp_production_line table into a work center and point every record that used it to the work center.
        Runs on every update of fp_base, but only does something while old lines are left."""
        super().init()
        cr = self.env.cr
        if not sql.table_exists(cr, 'fp_production_line'):
            return
        cr.execute("SELECT id, name, code, plant_id, area_id, company_id, active FROM fp_production_line ORDER BY id")
        lines = cr.dictfetchall()
        if not lines:
            return
        Workcenter = self.sudo().with_context(active_test=False, tracking_disable=True)
        mapping = {}
        for line in lines:
            workcenter = Workcenter.create({
                'name': line['name'], 'code': line['code'], 'plant_id': line['plant_id'], 'area_id': line['area_id'],
                'company_id': line['company_id'], 'active': line['active'],
            })
            mapping[line['id']] = workcenter.id
        cr.execute("CREATE TEMP TABLE fp_line_workcenter_map (line_id int PRIMARY KEY, workcenter_id int) ON COMMIT DROP")
        cr.executemany("INSERT INTO fp_line_workcenter_map VALUES (%s, %s)", list(mapping.items()))
        # every column with a foreign key to the old lines now holds the work center (the key is dropped: the
        # field of each module recreates it towards mrp_workcenter when that module is updated)
        cr.execute("""
            SELECT c.conname, c.conrelid::regclass::text, a.attname
              FROM pg_constraint c
              JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
             WHERE c.contype = 'f' AND c.confrelid = 'fp_production_line'::regclass
        """)
        for constraint, table, column in cr.fetchall():
            cr.execute(f'ALTER TABLE {table} DROP CONSTRAINT "{constraint}"')
            cr.execute(f"""UPDATE {table} t SET "{column}" = m.workcenter_id
                             FROM fp_line_workcenter_map m WHERE t."{column}" = m.line_id""")
            _logger.info("Old production lines migrated: %s rows of %s.%s", cr.rowcount, table, column)
        if sql.table_exists(cr, 'fp_audit_log'):
            cr.execute("""UPDATE fp_audit_log l SET res_model = 'mrp.workcenter', res_id = m.workcenter_id
                            FROM fp_line_workcenter_map m
                           WHERE l.res_model = 'fp.production.line' AND l.res_id = m.line_id""")
        cr.execute("DELETE FROM ir_model_data WHERE model = 'fp.production.line'")
        cr.execute("DELETE FROM fp_production_line")
        _logger.info("Old production lines migrated: %s lines converted to work centers", len(mapping))
