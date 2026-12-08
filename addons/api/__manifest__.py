{
    'name': 'Verus – API REST',
    'version': '19.0.1.0.0',
    'author': 'Globalbtek',
    'category': 'Hidden',
    'summary': 'API REST para conectar con Odoo',
    'depends': ['account'],
    'installable': True,
    'application': False,
    'license': 'GPL-3',
    # Antes no estaba registrado aquí, así que hooks.post_init_hook() (que
    # activa 'es_MX' en res.lang) nunca corría — la única vía real era el
    # build-hook de Odoo.sh (build-hooks/post-install.sh), que no se ejecuta
    # en todos los entornos. Solo corre en instalación fresca del addon; en
    # bases ya instaladas, sale_order_custom.py
    # (_ensure_notification_lang_active) activa 'es_MX' en tiempo de
    # ejecución antes de enviar las notificaciones.
    'post_init_hook': 'post_init_hook',
}
