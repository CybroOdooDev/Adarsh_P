# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


OLD_CARDS = [
    'portal_entry_supplier_certificates',
    'portal_entry_supplier_questionnaires',
    'portal_entry_supplier_scorecards',
    'portal_entry_supplier_audits',
]


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid in OLD_CARDS:
        record = env.ref('fp_procurement.%s' % xmlid, raise_if_not_found=False)
        if record:
            record.unlink()
