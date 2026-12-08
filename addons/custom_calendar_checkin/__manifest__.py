{
    'name': 'Custom Calendar Check-in / Check-out',
    'version': '19.0.1.1',
    'author': 'Globalbtek',
    'category': 'Custom',
    'depends': ['base', 'calendar', 'crm', 'appointment', 'custom_crm_totvs'],
    'data': [
        'security/ir.model.access.csv',
        'wizard/evidence_wizard_views.xml',
        'views/calendar_event_views.xml',
        'views/appointment_type_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'custom_calendar_checkin/static/src/js/calendar_checkin.js',
        ],
    },
    'installable': True,
    'license': 'GPL-3',
}