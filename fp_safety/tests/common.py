# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.addons.fp_base.tests.common import FpCommon


class FpSafetyCommon(FpCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.safety_user = cls.env['res.users'].create({
            'name': 'Safety', 'login': 'fp_safety_admin', 'email': 'safety@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_safety.group_fp_food_safety').id])],
        })
        cls.temperature = cls.env.ref('fp_base.qc_temperature')
        cls.hazard = cls.env.ref('fp_safety.hazard_salmonella')
        cls.ccp = cls.env.ref('fp_safety.ccp_cooking_core')
        cls.food = cls.env['product.template'].create({'name': 'Cooked chicken', 'fp_is_food': True})

    def _make_line(self, name='Line 1', area='Mixing', plant=None):
        """A work center in a production area of a plant (the area is made when missing)."""
        plant = plant or self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        Area = self.env['fp.production.area']
        area_rec = Area.search([('plant_id', '=', plant.id), ('name', '=', area)], limit=1) \
            or Area.create({'name': area, 'plant_id': plant.id})
        return self.env['mrp.workcenter'].create({'name': name, 'area_id': area_rec.id, 'plant_id': plant.id})

    def _make_plan(self, **extra):
        values = {
            'name': 'Cooked chicken plan',
            'product_tmpl_ids': [(6, 0, self.food.ids)],
            'step_ids': [(0, 0, {
                'name': 'Cooking',
                'hazard_line_ids': [(0, 0, {
                    'hazard_id': self.hazard.id, 'severity': '5', 'likelihood': '4',
                })],
            })],
        }
        values.update(extra)
        return self.env['fp.haccp.plan'].create(values)

    def _add_ccp(self, plan, **extra):
        step = plan.step_ids[0]
        values = {
            'step_id': step.id, 'ccp_id': self.ccp.id,
            'hazard_line_ids': [(6, 0, step.hazard_line_ids.ids)],
        }
        values.update(extra)
        return self.env['fp.haccp.plan.ccp'].create(values)
