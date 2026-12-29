# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpEmOrganism(models.Model):
    _name = 'fp.em.organism'
    _description = 'Environmental Monitoring Parameter'
    _order = 'name'

    name = fields.Char('Organism / Test', required=True, translate=True)
    unit = fields.Char(default='CFU', help="CFU/cm2, CFU/plate, CFU/ml, RLU, presence/absence...")
    test_method = fields.Char(help="Reference method, e.g. ISO 18593, ISO 11290-1.")
    incubation = fields.Char(
        'Incubation Conditions', help="Incubation temperature and time as text, e.g. 30 C / 72 h. Information only.")
    incubation_hours = fields.Float(
        'Incubation Hours', digits=(16, 1),
        help="Hours the sample must incubate before this test can be read. Leave 0 when there is no incubation "
             "(for example an ATP reading). Used to work out the time a result is due.")
    is_pathogen = fields.Boolean(
        'Pathogen', help="Pathogens are reported as absent (0) or detected. A detection above "
                         "the action limit is treated as critical and puts the area on hold.")
    default_alert_limit = fields.Float('Default Alert Limit', digits=(16, 2))
    default_action_limit = fields.Float('Default Action Limit', digits=(16, 2))
    active = fields.Boolean(default=True)
