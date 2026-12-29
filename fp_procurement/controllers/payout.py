import base64
import io
import zipfile

from werkzeug.exceptions import NotFound

from odoo import http
from odoo.http import content_disposition, request


class FarmerPayoutController(http.Controller):

    @http.route('/fp_procurement/payout_files/<int:run_id>', type='http', auth='user')
    def payout_files(self, run_id, **kwargs):
        """The payout files of a payment run as one download: the CSV itself, or a ZIP of both."""
        run = request.env['fp.farmer.payment.run'].browse(run_id).exists()
        if not run:
            raise NotFound()
        run.check_access('read')
        files = [(name, base64.b64decode(value)) for name, value in ((run.bank_file_name, run.bank_file),
                                                                    (run.mobile_file_name, run.mobile_file)) if name and value]
        if not files:
            raise NotFound()
        if len(files) == 1:
            name, content = files[0]
            return request.make_response(content, headers=[
                ('Content-Type', 'text/csv; charset=utf-8'),
                ('Content-Disposition', content_disposition(name)),
            ])
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, content in files:
                archive.writestr(name, content)
        return request.make_response(buffer.getvalue(), headers=[
            ('Content-Type', 'application/zip'),
            ('Content-Disposition', content_disposition(f"{run.name.replace('/', '_')}_payout_files.zip")),
        ])
