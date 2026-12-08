import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

_SELLER_GOAL_FIELDS = frozenset({
    'custom_opportunity_goal_monthly',
    'custom_billing_goal_monthly',
})


class SellersPartner(models.Model):
    """
    Campos Extras
    """
    _inherit = 'res.partner'

    custom_is_seller = fields.Boolean(
        string='Es vendedor',
        default=False,
        help='Marca este contacto como vendedor. '
             'Activa conn-47 y lo hace aparecer en el campo "Vendedor lista completa".',
    )

    custom_seller = fields.Many2one(
        comodel_name='res.partner',
        string='Vendedor lista completa',
        domain=[('custom_is_seller', '=', True)],
        help='Vendedor lista completa',
        ondelete='set null',
        required=False
    )

    custom_customer_blocked = fields.Boolean(
        string='Cliente bloqueado',
        default=False,
    )

    custom_opportunity_goal_monthly = fields.Integer(
        string='Objetivo de oportunidades/mes',
    )
    custom_billing_goal_monthly = fields.Float(
        string='Objetivo de facturación/mes',
        digits=(16, 2),
    )

    @api.model_create_multi
    def create(self, vals_list):
        partners = super().create(vals_list)

        if self.env.context.get('skip_conn_47_seller_sync'):
            return partners

        for partner in partners:
            if partner._is_conn_47_seller_candidate():
                partner._call_conn_47_seller_alta()

        return partners

    def write(self, vals):
        skip_seller_sync = self.env.context.get('skip_conn_47_seller_sync')
        seller_state_before = {}
        if not skip_seller_sync:
            seller_state_before = {
                partner.id: partner._is_conn_47_seller_candidate()
                for partner in self
            }

        # Si el propio "write" intenta DESBLOQUEAR, se permite.
        is_unblocking = (
            'custom_customer_blocked' in vals
            and not vals.get('custom_customer_blocked')
        )

        if not is_unblocking and not skip_seller_sync:
            for partner in self:
                if partner.custom_customer_blocked:
                    raise UserError(
                        "Este contacto está bloqueado y no puede editarse. "
                        "Desactiva 'Cliente bloqueado' en la pestaña TOTVS para poder modificarlo."
                    )

        res = super().write(vals)

        # Las metas del vendedor solo viven en Odoo: no se envían a TOTVS.
        if skip_seller_sync or set(vals) <= _SELLER_GOAL_FIELDS:
            return res

        for partner in self:
            if partner._is_conn_47_seller_candidate():
                if seller_state_before.get(partner.id) and partner.custom_seller_code:
                    partner._call_conn_47_seller_update()
                else:
                    # Un contacto normal que recibe la etiqueta Vendedor, o
                    # uno que ya era vendedor pero nunca completó el alta
                    # (sin custom_seller_code/id_totvs todavía, ej. porque
                    # ese primer alta falló) necesita alta, no modificación:
                    # sin custom_seller_code no hay A3_COD que enviar.
                    partner._call_conn_47_seller_alta()

        return res

    def _is_conn_47_seller_candidate(self):
        """
        Conexión 47 (Catálogo de vendedores) solo debe dispararse para
        contactos que son vendedores. Un res.partner puede ser cliente,
        proveedor, usuario, empleado o vendedor a la vez; sin este filtro
        se mandaba TODO contacto creado/editado en Odoo al catálogo de
        vendedores de TOTVS.
        """
        self.ensure_one()
        try:
            from odoo.addons.api.services import outbound_sync
        except ImportError:
            return False
        return outbound_sync.is_seller_partner(self)

    def action_custom_conn_47_manual(self):
        """Engranaje > "Conexión de alta de vendedor manualmente": reintenta
        la Conexión 47 cuando el alta del vendedor falló por el middleware.
        Las acciones del engranaje no se pueden ocultar por registro en
        Odoo 19, por eso se valida aquí que sea vendedor ("Es vendedor") y
        que todavía no tenga código de TOTVS. Solo administradores de
        Ajustes o Admin. Comercial."""
        user = self.env.user
        if not (user.has_group('base.group_system') or user.custom_role == 'admin_comercial'):
            raise UserError(_('Solo un administrador puede reintentar el alta del vendedor en TOTVS.'))
        not_sellers = self.filtered(lambda partner: not partner.custom_is_seller)
        if not_sellers:
            raise UserError(_(
                'Solo se puede dar de alta a contactos con "Es vendedor" activo: %(partners)s'
            ) % {'partners': ', '.join(not_sellers.mapped('display_name'))})
        with_code = self.filtered('custom_seller_code')
        if with_code:
            raise UserError(_(
                'Estos vendedores ya tienen código de TOTVS, no se vuelven a dar de alta: %(partners)s'
            ) % {'partners': ', '.join(
                '%s (%s)' % (partner.display_name, partner.custom_seller_code) for partner in with_code
            )})

        self._call_conn_47_seller_alta()
        done = self.filtered('custom_seller_code')
        failed = self - done
        message = '\n'.join(
            ([_('Dados de alta en TOTVS: %s') % ', '.join(
                '%s → %s' % (partner.display_name, partner.custom_seller_code) for partner in done
            )] if done else [])
            + ([_('Falló el alta (ver chatter del contacto): %s') % ', '.join(
                failed.mapped('display_name')
            )] if failed else [])
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Conexión 47: alta de vendedor'),
                'message': message,
                'type': 'danger' if failed else 'success',
                'sticky': bool(failed),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_custom_conn_47_update_manual(self):
        """Engranaje > "Conexión de modificación de vendedor manualmente":
        manda la modificación del vendedor (Conexión 47) como si se hubiera
        modificado el contacto. Solo vendedores con código de TOTVS. Solo
        administradores de Ajustes o Admin. Comercial."""
        user = self.env.user
        if not (user.has_group('base.group_system') or user.custom_role == 'admin_comercial'):
            raise UserError(_('Solo un administrador puede reenviar la modificación del vendedor a TOTVS.'))
        not_sellers = self.filtered(lambda partner: not partner.custom_is_seller)
        if not_sellers:
            raise UserError(_(
                'Solo se puede enviar la modificación de contactos con "Es vendedor" activo: %(partners)s'
            ) % {'partners': ', '.join(not_sellers.mapped('display_name'))})
        without_code = self.filtered(lambda partner: not partner.custom_seller_code)
        if without_code:
            raise UserError(_(
                'Estos vendedores todavía no tienen código de TOTVS: usa "Conexión '
                'de alta de vendedor manualmente": %(partners)s'
            ) % {'partners': ', '.join(without_code.mapped('display_name'))})

        results = self._call_conn_47_seller_update() or {}
        done, failed = [], []
        for partner in self:
            result = results.get(partner.id) or {'success': False}
            if result.get('success'):
                done.append(partner.display_name)
            else:
                failed.append('%s: %s' % (partner.display_name, result.get('detail') or _('sin detalle')))
        message = '\n'.join(
            ([_('Modificación enviada a TOTVS: %s') % ', '.join(done)] if done else [])
            + ([_('Falló la modificación (ver chatter del contacto): %s') % '; '.join(failed)] if failed else [])
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Conexión 47: modificación de vendedor'),
                'message': message,
                'type': 'danger' if failed else 'success',
                'sticky': bool(failed),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def _call_conn_47_seller_alta(self):
        try:
            from odoo.addons.api.services import erp_client, outbound_sync
        except ImportError as exc:
            _logger.warning(
                'conn_47_seller_alta: no se pudo importar erp_client/outbound_sync: %s',
                exc,
            )
            return

        for partner in self:
            try:
                payload = outbound_sync.serialize_seller_alta(partner)

                result = erp_client.call_erp(
                    'conn_47_seller_alta',
                    payload,
                    record=partner,
                )

                if result.get('success') and result.get('data'):
                    outbound_sync.apply_seller_result(
                        partner.with_context(skip_conn_47_seller_sync=True),
                        result['data'],
                    )
                elif not result.get('success'):
                    _logger.warning(
                        'conn_47_seller_alta: ERP rechazó el contacto %s: %s',
                        partner.id,
                        result.get('error'),
                    )

            except Exception as exc:
                _logger.warning(
                    'conn_47_seller_alta: error en contacto %s: %s',
                    partner.id,
                    exc,
                )

    def _call_conn_47_seller_update(self):
        try:
            from odoo.addons.api.services import erp_client, outbound_sync
        except ImportError as exc:
            _logger.warning(
                'conn_47_seller_update: no se pudo importar '
                'erp_client/outbound_sync: %s',
                exc,
            )
            return {}

        results = {}
        for partner in self:
            try:
                payload = outbound_sync.serialize_seller_update(partner)
                seller_code = payload.get('A3_COD')

                if not seller_code:
                    _logger.warning(
                        'conn_47_seller_update: contacto %s sin '
                        'custom_seller_code (id_totvs del alta) para '
                        'A3_COD; no se envía a TOTVS',
                        partner.id,
                    )
                    results[partner.id] = {'success': False, 'detail': _('sin código de TOTVS')}
                    continue

                result = erp_client.call_erp(
                    'conn_47_seller_update',
                    payload,
                    record=partner,
                )
                results[partner.id] = {
                    'success': bool(result.get('success')),
                    'detail': result.get('error') or result.get('message') or '',
                }

            except Exception as exc:
                _logger.warning(
                    'conn_47_seller_update: error en contacto %s: %s',
                    partner.id,
                    exc,
                )
                results[partner.id] = {'success': False, 'detail': str(exc)}
        return results
