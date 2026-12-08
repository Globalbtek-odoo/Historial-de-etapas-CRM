"""Fase 2 de roles (matriz de accesos CRM CRM 07/10/2026): qué acciones y
campos permite cada rol personalizado (res.users.custom_role).

Exentos (conservan todo como antes): usuarios sin rol y el superusuario
(crons, integraciones con sudo). La API de TOTVS entra con un usuario sin
rol, así que tampoco se ve afectada. Un administrador de Ajustes CON rol sí
queda restringido por su rol (si no, probar con usuarios administradores
hace parecer que los permisos no funcionan).

Los campos bloqueados solo se vuelven de solo lectura en pantalla (get_view):
muchos de ellos los escriben integraciones (Conexión 15/24, etc.) dentro de
acciones de un usuario con rol, y bloquearlos en write() rompería esos
flujos. Las acciones críticas sí se validan también en el servidor.
"""
from lxml import etree

from odoo import _, api, models
from odoo.exceptions import UserError

ADMIN = 'admin_comercial'
VENDEDOR = 'vendedor'
GERENTE = 'gerente'
DIRECCION = 'direccion'

ROLE_PERMISSIONS = {
    'partner_totvs_edit': {ADMIN},
    'seller_create': {ADMIN},
    'executive_change_request': {GERENTE, DIRECCION},
    'executive_change_approve': {GERENTE, DIRECCION},
    'lead_approval_request': {VENDEDOR, GERENTE, DIRECCION},
    'lead_approval_approve': {DIRECCION},
    'lead_convert': {VENDEDOR, GERENTE, DIRECCION},
    # Admin. Comercial agregado a petición de CRM (la matriz del 06/10 lo
    # tenía como "Ver").
    'lead_stage_move': {ADMIN, VENDEDOR, GERENTE, DIRECCION},
    # Admin. Comercial agregado a petición de CRM el 23/10/2026 (la matriz
    # del 06/10 lo tenía como "Ver"): sin esto no podían confirmar ventas.
    'salesperson_edit': {ADMIN, GERENTE, DIRECCION},
    'geolocation_report': {GERENTE, DIRECCION},
    # Gerente Comercial agregado a petición de CRM el 12/11/2026: no podían
    # dar de alta productos nuevos desde la cotización.
    'product_create': {ADMIN, VENDEDOR, GERENTE},
    'product_edit': {ADMIN, VENDEDOR},
    'sale_margin_approve': {GERENTE, DIRECCION},
    # Matriz de accesos, fila 27 (Forma de pago, política de pago y uso de
    # CFDI): Admin. Comercial y Vendedor editan.
    'sale_payment_edit': {ADMIN, VENDEDOR},
    'sale_po_edit': {ADMIN},
    # El Vendedor solo ve sus propios pedidos (reglas de custom_roles_security.xml).
    # Gerente Comercial agregado a petición de CRM el 30/10/2026: sin esto no
    # veían el botón Confirmar. Dirección agregada a petición de CRM el
    # 09/11/2026 (S00111).
    'sale_confirm': {ADMIN, VENDEDOR, GERENTE, DIRECCION},
    'sale_confirmed_edit': {ADMIN},
    'sale_cancel': {ADMIN, GERENTE, DIRECCION},
    # Solo Admin. Comercial y Dirección dan de alta y modifican proyectos
    # (cada alta/modificación va a TOTVS, Conexión 42/43); los vendedores
    # solo eligen uno existente en la oportunidad/venta (CRM, 25/11/2026).
    'project_manage': {ADMIN, DIRECCION},
}

PERMISSION_LABELS = {
    'executive_change_request': 'solicitar cambio de ejecutivo',
    'executive_change_approve': 'aprobar o rechazar cambios de ejecutivo',
    'seller_create': 'dar de alta vendedores',
    'lead_approval_request': 'solicitar la aprobación de un cliente en lista negra',
    'lead_approval_approve': 'aprobar o rechazar clientes en lista negra',
    'lead_convert': 'convertir leads a oportunidad',
    'lead_stage_move': 'cambiar la etapa de leads y oportunidades',
    'salesperson_edit': 'cambiar el Vendedor o el Equipo de ventas',
    'product_create': 'dar de alta productos',
    'sale_margin_approve': 'aprobar cotizaciones con margen menor al estándar',
    'sale_confirm': 'confirmar pedidos de venta',
    'sale_confirmed_edit': 'modificar pedidos de venta ya confirmados',
    'sale_cancel': 'cancelar pedidos de venta',
    'project_manage': 'dar de alta ni modificar proyectos (solo Admin. Comercial y Dirección)',
}

ROLE_LABELS = {
    ADMIN: 'Admin. Comercial',
    VENDEDOR: 'Vendedor',
    GERENTE: 'Gerente Comercial',
    DIRECCION: 'Dirección',
}


def role_can(env, permission):
    if env.su:
        return True
    user = env.user
    if not user.custom_role:
        return True
    return user.custom_role in ROLE_PERMISSIONS[permission]


def check_role(env, permission):
    if not role_can(env, permission):
        raise UserError(_(
            'Tu rol (%(role)s) no permite %(action)s.'
        ) % {
            'role': ROLE_LABELS.get(env.user.custom_role, env.user.custom_role),
            'action': PERMISSION_LABELS.get(permission, permission),
        })


def lock_view(model, result, locked_fields=None, hidden_buttons=None, editable_until_saved=()):
    """Pone readonly en todas las apariciones (de primer nivel) de los campos
    y oculta los botones cuyo permiso no tiene el usuario. Los campos de los
    permisos en editable_until_saved se pueden capturar mientras estén vacíos
    o el registro no se haya guardado; ya guardados con valor, se bloquean."""
    def denied(mapping):
        return [
            name
            for permission, names in (mapping or {}).items()
            if not role_can(model.env, permission)
            for name in names
        ]

    fields_to_lock = denied(locked_fields)
    fields_until_saved = set(denied({
        permission: names
        for permission, names in (locked_fields or {}).items()
        if permission in editable_until_saved
    }))
    buttons_to_hide = denied(hidden_buttons)
    if not fields_to_lock and not buttons_to_hide:
        return result
    arch = etree.fromstring(result['arch'])
    for name in fields_to_lock:
        for node in arch.xpath("//field[@name=$name][not(ancestor::field)]", name=name):
            if name not in fields_until_saved:
                node.set('readonly', 'True')
                continue
            readonly = f'bool(id) and bool({name})'
            previous = (node.get('readonly') or '').strip()
            node.set('readonly', f'({previous}) or ({readonly})' if previous else readonly)
    for name in buttons_to_hide:
        for node in arch.xpath("//button[@name=$name][not(ancestor::field)]", name=name):
            node.set('invisible', 'True')
    result['arch'] = etree.tostring(arch, encoding='unicode')
    return result


def salesperson_changed(records, vals):
    """El Vendedor/Equipo cambia si ya tenía valor y se pone otro. Asignar
    uno a un registro que no tenía (p. ej. al convertir un lead sin
    vendedor) no cuenta como cambio."""
    return any(
        record[name] and record[name].id != (vals[name] or False)
        for name in ('user_id', 'team_id', 'custom_seller')
        if name in vals
        for record in records
    )


class ResPartnerRolePermissions(models.Model):
    _inherit = 'res.partner'

    _custom_role_locked_fields = {
        # Tipo de cliente, Relación del cliente y Grupo empresarial los
        # captura cualquier rol (secciones "Vendedor" y "Perfil comercial").
        'partner_totvs_edit': [
            'custom_credit_line_amount', 'custom_credit_status',
            'custom_blacklist_status', 'custom_blacklist_reason',
            'custom_branch_id',
        ],
        'executive_change_request': ['custom_request_executive_change', 'custom_proposed_executive_id'],
        'seller_create': ['custom_is_seller'],
        # El cliente se reasigna con "Solicitar cambio de ejecutivo".
        'salesperson_edit': ['custom_seller', 'user_id', 'team_id'],
    }

    _custom_role_hidden_buttons = {
        'executive_change_approve': ['action_approve_executive_change', 'action_reject_executive_change'],
    }

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        result = super().get_view(view_id, view_type, **options)
        return lock_view(self, result, self._custom_role_locked_fields, self._custom_role_hidden_buttons)

    @api.model_create_multi
    def create(self, vals_list):
        if any(vals.get('custom_is_seller') for vals in vals_list):
            check_role(self.env, 'seller_create')
        # El Vendedor no puede elegir "Vendedor lista completa" (campo de solo
        # lectura): el cliente que da de alta queda asignado a él.
        user = self.env.user
        if not self.env.su and user.custom_role == VENDEDOR and user.partner_id.custom_is_seller:
            for vals in vals_list:
                if not vals.get('parent_id') and not vals.get('custom_seller'):
                    vals['custom_seller'] = user.partner_id.id
        return super().create(vals_list)

    def write(self, vals):
        if salesperson_changed(self, vals):
            check_role(self.env, 'salesperson_edit')
        if vals.get('custom_request_executive_change'):
            check_role(self.env, 'executive_change_request')
        if 'custom_is_seller' in vals and any(p.custom_is_seller != bool(vals['custom_is_seller']) for p in self):
            check_role(self.env, 'seller_create')
        return super().write(vals)

    def action_approve_executive_change(self):
        check_role(self.env, 'executive_change_approve')
        new_sellers = {partner.id: partner.custom_proposed_executive_id.partner_id for partner in self}
        result = super().action_approve_executive_change()
        # La aprobación asigna el Vendedor estándar (user_id); la visibilidad
        # "Solo propios" usa "Vendedor lista completa", así que se reasigna
        # también para que el nuevo vendedor vea al cliente.
        for partner in self:
            seller = new_sellers.get(partner.id)
            if seller and seller.custom_is_seller and partner.custom_seller != seller:
                partner.with_context(skip_executive_change_trigger=True).write({'custom_seller': seller.id})
        return result

    def action_reject_executive_change(self):
        check_role(self.env, 'executive_change_approve')
        return super().action_reject_executive_change()


class CrmLeadRolePermissions(models.Model):
    _inherit = 'crm.lead'

    _custom_role_locked_fields = {
        'salesperson_edit': ['user_id', 'team_id', 'custom_seller'],
        'lead_stage_move': ['stage_id'],
    }

    _custom_role_hidden_buttons = {
        'lead_approval_request': ['action_request_lead_approval'],
        'lead_approval_approve': ['action_approve_lead', 'action_reject_lead'],
    }

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        result = super().get_view(view_id, view_type, **options)
        convert_action = self.env.ref('crm.action_crm_lead2opportunity_partner', raise_if_not_found=False)
        hidden_buttons = dict(self._custom_role_hidden_buttons)
        if convert_action:
            hidden_buttons['lead_convert'] = [str(convert_action.id)]
        return lock_view(self, result, self._custom_role_locked_fields, hidden_buttons)

    def write(self, vals):
        if 'stage_id' in vals and not self.env.context.get('skip_crm_stage_validation'):
            if any(lead.stage_id.id != vals['stage_id'] for lead in self):
                check_role(self.env, 'lead_stage_move')
        if salesperson_changed(self, vals):
            check_role(self.env, 'salesperson_edit')
        return super().write(vals)

    def action_request_lead_approval(self):
        check_role(self.env, 'lead_approval_request')
        return super().action_request_lead_approval()

    def action_approve_lead(self):
        check_role(self.env, 'lead_approval_approve')
        return super().action_approve_lead()

    def action_reject_lead(self):
        check_role(self.env, 'lead_approval_approve')
        return super().action_reject_lead()


class CrmLead2OpportunityRolePermissions(models.TransientModel):
    _inherit = 'crm.lead2opportunity.partner'

    def action_apply(self):
        check_role(self.env, 'lead_convert')
        return super().action_apply()


class SaleOrderRolePermissions(models.Model):
    _inherit = 'sale.order'

    _custom_role_locked_fields = {
        'salesperson_edit': ['user_id', 'team_id', 'custom_seller'],
        'sale_payment_edit': [
            'l10n_mx_edi_payment_method_id', 'l10n_mx_edi_payment_policy',
            'l10n_mx_edi_usage',
        ],
        'sale_po_edit': [
            'custom_customer_po_status', 'custom_po_quote_match_status',
            'custom_po_difference_reason',
        ],
    }

    # Forma de pago es obligatoria en el formulario: bloqueada desde el
    # inicio, Dirección/Gerente no podían guardar sus propias cotizaciones
    # (06/11/2026). La matriz solo les impide cambiar lo ya capturado.
    _custom_role_editable_until_saved = {'sale_payment_edit'}

    _custom_role_hidden_buttons = {
        'sale_confirm': ['action_confirm'],
        'sale_cancel': ['action_cancel'],
        'sale_margin_approve': ['action_approve_request', 'action_reject_request'],
    }

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        result = super().get_view(view_id, view_type, **options)
        return lock_view(
            self, result, self._custom_role_locked_fields, self._custom_role_hidden_buttons,
            editable_until_saved=self._custom_role_editable_until_saved,
        )

    def write(self, vals):
        if salesperson_changed(self, vals):
            check_role(self.env, 'salesperson_edit')
        return super().write(vals)

    def _check_custom_role_confirmed_edit(self, meaningful_edit_fields):
        """Llamado desde write() de sale_order_custom con los campos que
        cuentan como modificación real de un pedido ya confirmado. Las
        escrituras automáticas de la propia confirmación (resultado de
        TOTVS, código de proyecto) no cuentan."""
        if meaningful_edit_fields and not self.env.context.get('custom_role_confirming'):
            check_role(self.env, 'sale_confirmed_edit')

    def action_confirm(self):
        check_role(self.env, 'sale_confirm')
        user = self.env.user
        if not self.env.su and user.custom_role == VENDEDOR:
            others = self.filtered(
                lambda order: order.user_id != user and order.custom_seller != user.partner_id
            )
            if others:
                raise UserError(_(
                    'Solo puedes confirmar tus propias ventas. No eres el '
                    'vendedor de: %(orders)s.'
                ) % {'orders': ', '.join(others.mapped('name'))})
        return super(SaleOrderRolePermissions, self.with_context(custom_role_confirming=True)).action_confirm()

    def action_cancel(self):
        check_role(self.env, 'sale_cancel')
        return super().action_cancel()

    def action_approve_request(self):
        check_role(self.env, 'sale_margin_approve')
        return super().action_approve_request()

    def action_reject_request(self):
        check_role(self.env, 'sale_margin_approve')
        return super().action_reject_request()


class ProductTemplateRolePermissions(models.Model):
    _inherit = 'product.template'

    _custom_role_locked_fields = {
        'product_edit': [
            'list_price', 'standard_price', 'custom_vendor_unit_cost',
            'custom_tes_group_te_id', 'custom_tes_group_ts_id',
        ],
    }
    # TES y costo unitario proveedor son obligatorios: bloqueados desde el
    # inicio, Gerente Comercial no podía guardar un producto nuevo
    # (12/11/2026). La matriz solo impide cambiar lo ya capturado.
    _custom_role_editable_until_saved = {'product_edit'}

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        result = super().get_view(view_id, view_type, **options)
        return lock_view(
            self, result, self._custom_role_locked_fields,
            editable_until_saved=self._custom_role_editable_until_saved,
        )

    @api.model_create_multi
    def create(self, vals_list):
        check_role(self.env, 'product_create')
        return super().create(vals_list)


class ProjectRolePermissions(models.Model):
    _inherit = 'project.project'

    # Datos que viajan a TOTVS (Conexión 42/43). El resto (seguidores,
    # actualizaciones de estado, favoritos, etc.) lo sigue moviendo cualquiera.
    _custom_role_managed_fields = frozenset({
        'name', 'custom_project_code', 'custom_project_type', 'partner_id',
        'description', 'date_start', 'active',
    })

    _custom_role_locked_fields = {
        'project_manage': sorted(_custom_role_managed_fields),
    }

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        result = super().get_view(view_id, view_type, **options)
        result = lock_view(self, result, self._custom_role_locked_fields)
        if view_type in ('form', 'list', 'kanban') and not role_can(self.env, 'project_manage'):
            arch = etree.fromstring(result['arch'])
            arch.set('create', 'false')
            result['arch'] = etree.tostring(arch, encoding='unicode')
        return result

    @api.model_create_multi
    def create(self, vals_list):
        check_role(self.env, 'project_manage')
        return super().create(vals_list)

    def write(self, vals):
        if (
            self._custom_role_managed_fields.intersection(vals)
            and not self.env.context.get('totvs_project_sync_applying')
        ):
            check_role(self.env, 'project_manage')
        return super().write(vals)

    def copy(self, default=None):
        check_role(self.env, 'project_manage')
        return super().copy(default)


class IrUiMenuRolePermissions(models.Model):
    _inherit = 'ir.ui.menu'

    # El caché de _visible_menu_ids es por conjunto de grupos del usuario, y
    # el rol es un grupo: el resultado depende solo de ellos.
    _custom_role_menus = {
        'geolocation_report': ['custom_calendar_checkin.menu_calendar_geo_report'],
    }

    @api.model
    def _visible_menu_ids(self, debug=False):
        menu_ids = super()._visible_menu_ids(debug)
        hidden = set()
        for permission, xmlids in self._custom_role_menus.items():
            if role_can(self.env, permission):
                continue
            for xmlid in xmlids:
                menu = self.env.ref(xmlid, raise_if_not_found=False)
                if menu:
                    hidden.add(menu.id)
        return menu_ids - hidden if hidden else menu_ids
