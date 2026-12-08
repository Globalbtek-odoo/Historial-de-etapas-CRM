import logging

_logger = logging.getLogger(__name__)


def post_init_hook(env):

    company = env['res.company'].browse(1)

    env['res.lang']._activate_lang('es_MX')
    internal_users = env['res.users'].search([('share', '=', False)])
    internal_users.mapped('partner_id').write({'lang': 'es_MX'})
    company.partner_id.lang = 'es_MX'

    mexico = env.ref('base.mx', raise_if_not_found=False)
    mxn = env.ref('base.MXN', raise_if_not_found=False)

    has_moves = env['account.move.line'].search([], limit=1)

    vals = {}
    if mexico and not company.country_id:
        vals['country_id'] = mexico.id
    if mxn and company.currency_id.name != 'MXN' and not has_moves:
        vals['currency_id'] = mxn.id
    if vals:
        company.write(vals)
    elif mxn and company.currency_id.name != 'MXN':
        _logger.warning(
            'No se pudo cambiar la moneda a MXN porque ya existen asientos contables.'
        )

    _logger.info('Localización mexicana configurada para la empresa: %s', company.name)
