# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from . import models
from . import wizard


def _post_init_hook(env):
    """If fp_planning is already installed, keep Work Shifts only under Planning."""
    if env['ir.module.module'].sudo().search_count([
        ('name', '=', 'fp_planning'),
        ('state', '=', 'installed'),
    ]):
        menu = env.ref('fp_safety.menu_fp_work_shifts', raise_if_not_found=False)
        if menu:
            menu.active = False
