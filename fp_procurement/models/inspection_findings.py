from odoo import api, models


def _percent(part, whole):
    return round(part / whole * 100.0, 1) if whole else 0.0


class ReportLivestockFindings(models.AbstractModel):
    _name = 'report.fp_procurement.report_livestock_findings'
    _description = 'Animal Intake Findings Report'

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env['livestock.intake'].browse(docids)
        return {
            'doc_ids': docs.ids,
            'doc_model': 'livestock.intake',
            'docs': docs,
            'summaries': {doc.id: self._summary(doc) for doc in docs},
        }

    @api.model
    def _summary(self, intake):
        totals = {'received': 0, 'dead': 0, 'rejected': 0, 'held': 0, 'fit': 0, 'pending': 0}
        for line in intake.line_ids:
            totals['received'] += line.animal_count
            for key, count in line.findings_counts().items():
                totals[key] += count
        carcasses = intake.carcass_ids.filtered(lambda c: c.state != 'cancel')
        weight = sum(carcass._carcass_weight() for carcass in carcasses)
        rejected_weight = sum(carcasses.mapped('rejected_weight'))
        totals.update({
            'dead_percent': _percent(totals['dead'], totals['received']),
            'rejected_percent': _percent(totals['rejected'], totals['received']),
            'carcass_weight': weight,
            'rejected_weight': rejected_weight,
            'accepted_weight': sum(carcasses.mapped('accepted_weight')),
            'rejected_weight_percent': _percent(rejected_weight, weight),
            'carcasses': carcasses,
        })
        return totals


class ReportCarcassFindings(models.AbstractModel):
    _name = 'report.fp_procurement.report_carcass_findings'
    _description = 'Carcass Inspection Findings Report'

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env['carcass.intake'].browse(docids)
        return {
            'doc_ids': docs.ids,
            'doc_model': 'carcass.intake',
            'docs': docs,
            'weights': {doc.id: doc._carcass_weight() for doc in docs},
            'rejected_percent': {
                doc.id: _percent(doc.rejected_weight, doc._carcass_weight()) for doc in docs},
        }
