{
    'name': 'FP Procurement',
    'version': '20.0.1.0.0',
    'category': 'Inventory/Purchase',
    'summary': 'Register vehicle gate entries, weighbridge tickets, and link to purchase orders and stock receipts',
    'description': """
FP Procurement (Gate Entry & Weighbridge Management)
====================================================
Manage vehicles arriving at and leaving the premises, record weighments on a weighbridge,
and link both to Purchase Orders and Stock Receipts.
    """,
    'author': 'Cybrosys Techno Solutions',
    'website': 'https://www.cybrosys.com',
    'license': 'LGPL-3',
    'depends': [
        'base',
        'mail',
        'purchase',
        'stock',
    ],
    'data': [
        'security/gate_weighbridge_security.xml',
        'security/ir.access.csv',
        'data/ir_sequence_data.xml',
        'wizard/gate_reason_wizard_views.xml',
        'wizard/arrival_signature_wizard_views.xml',
        'views/gate_entry_views.xml',
        'views/weighbridge_ticket_views.xml',
        'views/vehicle_inspection_views.xml',
        'views/stock_picking_views.xml',
        'views/purchase_order_views.xml',
        'views/vendor_approval_views.xml',
        'views/intake_grading_views.xml',
        'views/gate_weighbridge_menus.xml',
        'report/gate_weighbridge_reports.xml',
        'report/gate_pass_template.xml',
        'report/weighbridge_ticket_template.xml',
        'report/vendor_approval_certificate_template.xml',
    ],
    'demo': [
        'data/gate_weighbridge_demo.xml',
    ],
    'installable': True,
    'application': True,
    'auto_install': False,
}
