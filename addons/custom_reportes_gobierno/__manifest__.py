{
    'name': 'Custom - Formatos de Propuesta comercial y Cotización',
    'version': '19.0.1.0.0',
    'summary': 'Formatos de Propuesta comercial y Cotización para clientes',
    'author': 'Globalbtek',
    'category': 'Custom',
    'depends': ['base', 'sale', 'custom_crm_totvs'],
    'data': [
        'report/paperformat.xml',
        'report/propuesta_comercial_gobierno_reports.xml',
        'report/propuesta_comercial_gobierno_templates.xml',
        'views/sale_order_views.xml',
            ],
    'installable': True,
    'application': False,
    'license': 'GPL-3',
}