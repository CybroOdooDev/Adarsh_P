# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.


def migrate(cr, version):
    """Lines of a calculated criterion become Calculated, so they are refreshed automatically."""
    cr.execute("""
        UPDATE supplier_scorecard_line AS line
           SET source = 'auto'
          FROM supplier_scorecard_criterion AS crit
         WHERE line.criterion_id = crit.id
           AND crit.provider_code IS NOT NULL
    """)
