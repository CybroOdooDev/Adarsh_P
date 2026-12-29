# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from . import models
from . import wizard


def _post_init_hook(env):
    """Hide fp_safety's duplicate Work Shifts menu if fp_safety is installed."""
    menu = env.ref('fp_safety.menu_fp_work_shifts', raise_if_not_found=False)
    if menu:
        menu.active = False


def _uninstall_hook(env):
    """Restore fp_safety's Work Shifts menu when fp_planning is uninstalled."""
    menu = env.ref('fp_safety.menu_fp_work_shifts', raise_if_not_found=False)
    if menu:
        menu.active = True
