# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
"""Limit the procurement dashboard cards to the Gate Guard group on existing databases.

The cards are created in a noupdate data block, so the group set in the data file never reaches
a database that already has them. This sets it directly.
"""
from odoo import SUPERUSER_ID, api

KPI_XMLIDS = (
    'kpi_supplier_cert_expired',
    'kpi_supplier_cert_expiring',
    'kpi_supplier_audits_overdue',
    'kpi_supplier_high_risk',
    'kpi_supplier_portal_pending',
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    group = env.ref('fp_procurement.group_gate_guard', raise_if_not_found=False)
    if not group:
        return
    for xmlid in KPI_XMLIDS:
        kpi = env.ref('fp_procurement.%s' % xmlid, raise_if_not_found=False)
        if kpi and not kpi.group_id:
            kpi.group_id = group
