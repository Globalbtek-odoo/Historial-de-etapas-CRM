from odoo import api, models, fields
from odoo.fields import Command

CUSTOM_ROLE_GROUPS = {
    'admin_comercial': 'custom_crm_totvs.group_role_admin_comercial',
    'vendedor': 'custom_crm_totvs.group_role_vendedor',
    'gerente': 'custom_crm_totvs.group_role_gerente',
    'direccion': 'custom_crm_totvs.group_role_direccion',
}


class ResUsersCustom(models.Model):
    _inherit = 'res.users'

    # El rol solo elige el grupo de seguridad; los permisos se aplican por
    # grupo (security/custom_roles_security.xml).
    custom_role = fields.Selection([
        ('admin_comercial', 'Admin. Comercial'),
        ('vendedor', 'Vendedor'),
        ('gerente', 'Gerente Comercial'),
        ('direccion', 'Dirección'),
    ], string='Rol personalizado', compute='_compute_custom_role', inverse='_inverse_custom_role')

    @api.depends('group_ids')
    def _compute_custom_role(self):
        groups = {role: self.env.ref(xmlid, raise_if_not_found=False) for role, xmlid in CUSTOM_ROLE_GROUPS.items()}
        for user in self:
            user.custom_role = next(
                (role for role, group in groups.items() if group and group in user.group_ids),
                False,
            )

    def _inverse_custom_role(self):
        groups = {role: self.env.ref(xmlid) for role, xmlid in CUSTOM_ROLE_GROUPS.items()}
        # El Vendedor debe quedar en "Ventas: solo mis documentos"; si
        # conservara "Todos los documentos" o "Administrador", las reglas de
        # Odoo le dejarían ver todo.
        sales_see_all = (
            self.env.ref('sales_team.group_sale_manager')
            | self.env.ref('sales_team.group_sale_salesman_all_leads')
        )
        for user in self:
            commands = [
                Command.unlink(group.id)
                for role, group in groups.items()
                if role != user.custom_role
            ]
            if user.custom_role:
                commands.append(Command.link(groups[user.custom_role].id))
                if user.custom_role == 'vendedor':
                    commands += [Command.unlink(group.id) for group in sales_see_all]
            user.group_ids = commands

    custom_salesperson_code = fields.Char(string='Código vendedor TOTVS')
    custom_salesperson_employee_code = fields.Char(string='Código empleado vendedor')
    custom_default_assignment_rule = fields.Char(string='Regla default de asignación')
    custom_portfolio_zone = fields.Char(string='Zona de portafolio')
    custom_can_reassign_customers = fields.Boolean(string='Puede reasignar clientes')
    custom_reassignment_approval_required = fields.Boolean(string='Reasignación requiere aprobación')
    custom_interaction_metrics_enabled = fields.Boolean(string='Métricas de interacción habilitadas')
    custom_outlook_integration_enabled = fields.Boolean(string='Integración Outlook habilitada')
    custom_calendar_integration_enabled = fields.Boolean(string='Integración calendario habilitada')
    custom_teams_integration_enabled = fields.Boolean(string='Integración Teams habilitada')
    custom_salesperson_status = fields.Selection([
        ('active', 'Activo'),
        ('inactive', 'Inactivo'),
        ('suspended', 'Suspendido'),
    ], string='Estatus vendedor')
