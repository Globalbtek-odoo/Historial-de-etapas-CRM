import logging

from odoo import models, fields, api, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ProjectProjectCustom(models.Model):
    _inherit = 'project.project'

    # En "Nombre del Proyecto" (oportunidad y venta) se elige como
    # "00001 - PROYECTO N" y se puede buscar por código o por nombre.
    _rec_names_search = ['name', 'custom_project_code']

    @api.depends('name', 'custom_project_code')
    def _compute_display_name(self):
        super()._compute_display_name()
        for project in self:
            if project.custom_project_code:
                project.display_name = '%s - %s' % (project.custom_project_code, project.name or '')

    # INT-004 — Proyectos
    custom_project_code = fields.Char(string='Código proyecto TOTVS')
    # Conexiones 42/43: AF8_CLIENT y CUSTOM_COST_CENTER.
    custom_customer_id = fields.Many2one(
        comodel_name='res.partner',
        string='Cliente',
        domain="[('custom_customer_code', '!=', False)]",
        tracking=True,
    )
    custom_cost_center = fields.Char(string='Centro de costos', tracking=True)
    custom_project_type = fields.Selection([
        ('03', '03 - MATERIAL + SERVICIOS'),
        ('11', '11 - OPERACION'),
        ('12', '12 - MANTENIMIENTO'),
        ('13', '13 - OPERACIÓN + MANTENIMIENTO'),
    ], string='Tipo proyecto')
    custom_estimated_amount = fields.Float(string='Monto estimado')
    custom_estimated_close_date = fields.Date(string='Fecha estimada de cierre')
    custom_sales_probability = fields.Float(string='Probabilidad de venta (%)')
    custom_progress_percent = fields.Float(string='Porcentaje de avance (%)')
    custom_project_status_by_quote = fields.Selection([
        ('no_quote', 'Sin cotización'),
        ('quoted', 'Cotizado'),
        ('won', 'Ganado'),
        ('lost', 'Perdido'),
    ], string='Estatus por cotización')
    custom_no_movement_days = fields.Integer(string='Días sin movimiento')
    custom_installation_required = fields.Boolean(string='Instalación requerida')
    custom_government_project = fields.Boolean(string='Proyecto gobierno')
    custom_required_documents_status = fields.Selection([
        ('incomplete', 'Incompleto'),
        ('complete', 'Completo'),
        ('validated', 'Validado'),
    ], string='Estatus documentos requeridos')
    custom_technical_documents_status = fields.Selection([
        ('incomplete', 'Incompleto'),
        ('complete', 'Completo'),
        ('validated', 'Validado'),
    ], string='Estatus documentos técnicos')
    custom_forecast_amount = fields.Float(string='Monto pronóstico')
    custom_weighted_forecast_amount = fields.Float(string='Monto pronóstico ponderado')
    custom_customer_satisfaction_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('satisfied', 'Satisfecho'),
        ('unsatisfied', 'Insatisfecho'),
    ], string='Satisfacción cliente')
    custom_incident_reported = fields.Boolean(string='Incidencia reportada')

    @api.model
    def default_get(self, fields_list):
        """Ignora un valor predeterminado guardado con una opción ya
        eliminada de la selección.

        custom_project_type usaba 'standard'/'government'/'special'; alguien
        configuró 'standard' como "valor predeterminado" (ir.default) para
        este campo mientras esa opción todavía existía. Cambiar la lista de
        opciones en Python no limpia ese ir.default, así que sigue
        aplicándose en cada project.project nuevo (incluyendo los que crea
        automáticamente sale_project al confirmar una cotización) y el ORM
        truena con "Wrong value for project.project.custom_project_type"
        antes de que el código de la venta llegue a fijar el valor real.
        """
        defaults = super().default_get(fields_list)
        selection = dict(self._fields['custom_project_type'].selection)
        if defaults.get('custom_project_type') not in selection:
            defaults.pop('custom_project_type', None)
        return defaults

    def copy_data(self, default=None):
        """Mismo problema que default_get, pero disparado por copy() en vez
        de por un ir.default: un proyecto plantilla con un valor de
        custom_project_type guardado antes de que se limitara la selección
        (ej. 'standard') se propaga tal cual al vals_list de la copia —
        sale_project.action_create_from_template llama a
        project.copy(default=...) al confirmar una cotización, y el ORM
        truena en el create() con "Wrong value for
        project.project.custom_project_type" antes de que default_get
        entre en juego."""
        vals_list = super().copy_data(default=default)
        selection = dict(self._fields['custom_project_type'].selection)
        for vals in vals_list:
            if vals.get('custom_project_type') not in selection:
                vals.pop('custom_project_type', None)
        return vals_list

    @api.model_create_multi
    def create(self, vals_list):
        projects = super().create(vals_list)
        # Al confirmar una venta, sale_project crea el proyecto antes de que
        # tenga los datos de la venta; la venta manda el alta después de la
        # de SKU y antes de la del pedido (ver _sync_confirmed_orders_to_totvs).
        if self.env.context.get('skip_conn_42_project_alta'):
            return projects
        for project in projects:
            if not project.custom_project_code:
                project._call_conn_42_project_alta()
        return projects
    def write(self, vals):
        res = super().write(vals)

        if self.env.context.get('totvs_project_sync_applying'):
            return res

      
        for project in self:
            if project.custom_project_code:
                project._call_conn_43_project_update()
        

        return res
    def _call_conn_43_project_update(self):
        try:
            from odoo.addons.api.services import erp_client, outbound_sync
        except ImportError:
            return

        for project in self:
            if not project.custom_project_code:
                continue

            try:
                erp_client.call_erp(
                    'conn_43_project_update',
                    outbound_sync.serialize_project_update(project),
                    record=project,
                )
            except Exception as exc:
                _logger.warning(
                    'conn_43_project_update: error en proyecto %s: %s',
                    project.id,
                    exc,
                )

    def _call_conn_42_project_alta(self, apply_result=True):
        """apply_result=False conserva el custom_project_code que ya trae el
        proyecto (el capturado en la oportunidad/venta) en vez de
        reemplazarlo por el id_totvs de la respuesta."""
        try:
            from odoo.addons.api.services import erp_client, outbound_sync
        except ImportError:
            return {}
        result = {}
        try:
            result = erp_client.call_erp(
                'conn_42_project_alta',
                outbound_sync.serialize_project_alta(self),
                record=self,
            )
            if result.get('success') and apply_result:
                applied = outbound_sync.apply_project_alta_result(
                    self.with_context(totvs_project_sync_applying=True),
                    result.get('data'),
                )
                if not applied:
                    # TOTVS no devolvió id_totvs (ej. mock sin body): usar el
                    # mismo valor que se mandó como AF8_IDODO.
                    self.with_context(totvs_project_sync_applying=True).write({
                        'custom_project_code': str(self.id),
                    })
        except Exception as exc:
            _logger.warning('conn_42_project_alta: error en proyecto %s: %s', self.id, exc)
            result = {'success': False, 'detail': str(exc)}
        return result

    def action_custom_conn_42_manual(self):
        """Engranaje > "Conexión de alta de proyecto manualmente": reintenta
        la Conexión 42 cuando falló al confirmar la venta. Si TOTVS responde
        bien, _call_conn_42_project_alta llena custom_project_code. Las
        acciones del engranaje no se pueden ocultar por registro en Odoo 19,
        por eso se valida aquí que el proyecto no tenga código."""
        from .custom_role_permissions import check_role
        check_role(self.env, 'project_manage')
        with_code = self.filtered('custom_project_code')
        if with_code:
            raise UserError(_(
                'Estos proyectos ya tienen Código proyecto TOTVS, no se '
                'vuelven a dar de alta: %(projects)s'
            ) % {'projects': ', '.join(
                '%s (%s)' % (p.display_name, p.custom_project_code) for p in with_code
            )})
        done, failed = [], []
        for project in self:
            result = project._call_conn_42_project_alta() or {}
            if result.get('success') and project.custom_project_code:
                done.append('%s → %s' % (project.display_name, project.custom_project_code))
            else:
                failed.append('%s: %s' % (
                    project.display_name,
                    result.get('detail') or result.get('error') or _('sin detalle'),
                ))
        message = '\n'.join(
            ([_('Dados de alta en TOTVS: %s') % ', '.join(done)] if done else [])
            + ([_('Falló el alta (ver chatter del proyecto): %s') % '; '.join(failed)] if failed else [])
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Conexión 42: alta de proyecto'),
                'message': message,
                'type': 'danger' if failed else 'success',
                'sticky': bool(failed),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }
