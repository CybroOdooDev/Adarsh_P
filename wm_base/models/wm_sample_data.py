#############################################################################
#
#    Cybrosys Technologies Pvt. Ltd.
#
#    Copyright (C) 2026-TODAY Cybrosys Technologies(<https://www.cybrosys.com>)
#    Author: Cybrosys Techno Solutions (odoo@cybrosys.com)
#
#    You can modify it under the terms of the GNU LESSER
#    GENERAL PUBLIC LICENSE (LGPL v3), Version 3.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU LESSER GENERAL PUBLIC LICENSE (LGPL v3) for more details.
#
#    You should have received a copy of the GNU LESSER GENERAL PUBLIC LICENSE
#    (LGPL v3) along with this program.
#    If not, see <https://www.gnu.org/licenses/>.
#
#############################################################################

from datetime import datetime, time

from odoo import api, fields, models


class WmSampleData(models.AbstractModel):
    """Sample records of a waste operator in Dakar, loaded with the modules.

    Contacts, products and sites are plain records in each module's
    ``data/sample_data.xml``. Orders, stock moves and invoices are created here
    through the normal workflow methods, each module adding its own part.
    """
    _name = 'wm.sample.data'
    _description = 'Waste Management Sample Data'

    @api.model
    def _run_once(self, key):
        """True the first time it is called for ``key`` in this database, unless
        the company already kept real books when the samples were first offered."""
        params = self.env['ir.config_parameter'].sudo()
        if params.get_str('wm_base.sample_data') != 'load':
            return False
        if params.get_bool(f'wm_base.sample_data_{key}'):
            return False
        params.set_bool(f'wm_base.sample_data_{key}', True)
        return True

    def _ref(self, xmlid):
        return self.env.ref(xmlid)

    def _add_xmlid(self, xmlid, record):
        """Give a generated record an XML id, so other modules can find it."""
        module, name = xmlid.split('.')
        self.env['ir.model.data'].sudo().create({
            'module': module, 'name': name, 'model': record._name,
            'res_id': record.id, 'noupdate': True,
        })
        return record

    @api.model
    def _today(self):
        return fields.Date.context_today(self.with_context(tz='Africa/Dakar'))

    def _at(self, day, hour, minute=0):
        """Dakar time; Senegal is on UTC all year round."""
        return datetime.combine(day, time(hour, minute))

    def _set_french_names(self, names):
        if self.env['res.lang']._get_data(code='fr_FR'):
            for xmlid, name in names.items():
                self._ref(xmlid).with_context(lang='fr_FR').name = name
