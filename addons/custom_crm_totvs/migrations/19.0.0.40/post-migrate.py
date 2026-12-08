import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

_STANDARD_INDUSTRY_NAMES = {
    'base.res_partner_industry_C': 'MANUFACTURA',
    'base.res_partner_industry_D': 'ENERGIA',
    'base.res_partner_industry_F': 'CONSTRUCCION',
    'base.res_partner_industry_G': 'RETAIL',
    'base.res_partner_industry_H': 'LOGISTICA',
    'base.res_partner_industry_J': 'TECNOLOGIA',
    'base.res_partner_industry_L': 'DESARROLLO INMOBILIARIO',
    'base.res_partner_industry_O': 'GOBIERNO',
    'base.res_partner_industry_P': 'EDUCACION',
    'base.res_partner_industry_Q': 'SALUD',
    'base.res_partner_industry_R': 'ENTRETENIMIENTO',
    'base.res_partner_industry_S': 'SERVICIOS',
}


def migrate(cr, version):
    """Las industrias estándar equivalentes a un Giro Comercial del Excel
    toman el nombre tal como viene ahí. El nombre es traducible: se escribe
    en cada idioma activo para que no siga mostrándose la traducción de Odoo."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = env['res.lang'].search([]).mapped('code')
    for xmlid, name in _STANDARD_INDUSTRY_NAMES.items():
        industry = env.ref(xmlid, raise_if_not_found=False)
        if not industry:
            _logger.warning('Industria estándar no encontrada: %s', xmlid)
            continue
        for lang in {'en_US', *langs}:
            industry.with_context(lang=lang).name = name
