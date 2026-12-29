# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpConfigPack(models.TransientModel):
    """Applies the standard Odoo configuration a food plant needs. Only what
    the installed apps allow is changed; the rest is listed in the report."""

    _name = 'fp.config.pack'
    _description = 'Standard Configuration Pack'

    state = fields.Selection([('draft', 'Draft'), ('done', 'Done')], default='draft')
    report = fields.Text(readonly=True)

    def action_open(self):
        wizard = self.create({})
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': wizard.id,
            'view_mode': 'form', 'target': 'new',
        }

    def _module_installed(self, name):
        return bool(self.env['ir.module.module'].sudo().search_count([('name', '=', name), ('state', '=', 'installed')]))

    def action_apply(self):
        self.ensure_one()
        lines = []
        Settings = self.env['res.config.settings']
        wanted = {
            'group_stock_production_lot': "Lots and serial numbers",
            'group_stock_multi_locations': "Storage locations (quarantine location)",
            'group_stock_adv_location': "Multi-step routes",
            'group_lot_on_delivery_slip': "Lots on delivery slip",
            'group_expiry_date_on_delivery_slip': "Expiry dates on delivery slip",
        }
        values = {name: True for name in wanted if name in Settings._fields}
        if values:
            Settings.create(values).execute()
        for name, label in wanted.items():
            lines.append("%s: %s" % (label, self.env._("switched on") if name in values else self.env._("not available")))

        fefo = self.env.ref('product_expiry.removal_fefo', raise_if_not_found=False)
        if fefo:
            categories = self.env['product.category'].search([('fp_is_food', '=', True)])
            categories.removal_strategy_id = fefo
            lines.append(self.env._("FEFO removal set on %s food categories.", len(categories)))

        for company in self.env['res.company'].search([]):
            company._fp_get_blocked_location()
        lines.append(self.env._("Blocked (quarantine) location ready for every company."))

        later = {
            'stock_landed_costs': self.env._("Landed cost (freight, duty split by weight or value)"),
            'purchase': self.env._("PO approval limit, vendor pricelists, 3-way match"),
            'sale': self.env._("Customer credit limit, pricelists"),
            'hr_attendance': self.env._("Attendance kiosk"),
            'hr_holidays': self.env._("Time off and overtime"),
            'maintenance': self.env._("Maintenance"),
        }
        for module, label in later.items():
            if self._module_installed(module):
                lines.append(self.env._("%s: app installed; configure it in its own settings.", label))
            else:
                lines.append(self.env._("%s: install the %s app first.", label, module))
        self.write({'state': 'done', 'report': '\n'.join(lines)})
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
            'view_mode': 'form', 'target': 'new',
        }
