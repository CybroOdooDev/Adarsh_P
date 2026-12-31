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
"""Layouts Cards and Contrast were replaced: Cards by Workspace (the same
floating frame, with more to it), Contrast by Classic."""

RENAMED = {"cards": "workspace", "contrast": "classic"}


def migrate(cr, version):
    for old, new in RENAMED.items():
        cr.execute(
            "UPDATE ir_config_parameter SET value = %s WHERE key = %s AND value = %s",
            (new, "advanced_backend_theme.theme_layout", old),
        )
