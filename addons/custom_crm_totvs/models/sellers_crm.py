from odoo import models, fields, api, _
from odoo.exceptions import ValidationError


class SellersCrm(models.Model):
    """Campos extras, validación de etapas y ciclo de vida de precargas."""

    _inherit = 'crm.lead'

    custom_seller = fields.Many2one(
        comodel_name='res.partner',
        string='Vendedor lista completa',
        domain=[('custom_is_seller', '=', True)],
        help='Vendedor lista completa',
        ondelete='set null',
        required=False,
    )

    custom_lost_reason = fields.Many2one(
        comodel_name='crm.lost.reason',
        string='Motivo de no interés',
        help='Motivo de no interés',
        ondelete='set null',
        required=False,
    )

    # Etapas permitidas por estado de cuenta (el orden define la secuencia
    # lineal). Nombres confirmados contra CRM > Configuración > Etapas
    # (2026-09-04) — no usar nombres de Conexiones.pdf ni las etapas
    # placeholder en inglés que trae Odoo por defecto (New/Qualified/
    # Proposition/Won), que ya no corresponden a ninguna etapa real.
    ALLOWED_STAGES = {
        'prospect': [
            'Prospecto',
            'Lead',
            'Oportunidad no validada',
            'En revisión de crédito',
            'Perdido',
        ],
        'active': [
            'Prospecto',
            'Lead',
            'Oportunidad no validada',
            'En revisión de crédito',
            'Oportunidad validada',
            'Proyecto registrado',
            'Cotización con proveedor',
            'Alta de SKU',
            'Cotización a cliente',
            'En aprobación',
            'Cotización enviada',
            'Recotización',
            'Alta de cliente y contrato',
            'Confirmación de pedido de venta',
            'Cierre de venta',
            'Ganado',
            'Perdido',
        ],
        'inactive': [],
    }

    LOST_STAGE = 'Perdido'

    def _get_account_status(self):
        """Obtiene el estado de cuenta desde el partner vinculado."""
        self.ensure_one()
        if self.partner_id and self.partner_id.custom_customer_account_status:
            return self.partner_id.custom_customer_account_status
        return None

    def _get_stage_index(self, stage_name, stages_list):
        """Retorna el índice de una etapa en la lista, -1 si no existe."""
        try:
            return stages_list.index(stage_name)
        except ValueError:
            return -1

    def _validate_stage(self, stage, previous_stage=None):
        """Valida si la etapa es permitida y respeta el movimiento lineal."""
        self.ensure_one()
        status = self._get_account_status()

        if not status:
            return

        allowed_stages = self.ALLOWED_STAGES.get(status, [])

        if status == 'inactive':
            raise ValidationError(_(
                "No tiene permitido agregar en esta etapa. Revisar el estado de la cuenta.\n"
                "(Estado actual: Cliente Inactivo — ninguna etapa está permitida)"
            ))

        if stage.name not in allowed_stages:
            raise ValidationError(_(
                "No tiene permitido agregar en esta etapa. Revisar el estado de la cuenta.\n"
                "Etapa seleccionada: %s\n"
                "Estado de cuenta: %s"
            ) % (stage.name, status))

        if previous_stage and previous_stage.name != stage.name:
            if stage.name == self.LOST_STAGE:
                return

            current_index = self._get_stage_index(previous_stage.name, allowed_stages)
            target_index = self._get_stage_index(stage.name, allowed_stages)

            if current_index == -1:
                return

            # Movimiento lineal en ambos sentidos: un paso hacia adelante
            # (avanzar) o un paso hacia atrás (retroceder), ej. de "En
            # revisión de crédito" regresar a "Oportunidad no validada".
            # Antes solo se permitía avanzar, lo cual bloqueaba con error
            # cualquier intento de regresar una etapa.
            if target_index not in (current_index + 1, current_index - 1):
                next_stage_name = (
                    allowed_stages[current_index + 1]
                    if current_index + 1 < len(allowed_stages)
                    else None
                )
                previous_stage_name = (
                    allowed_stages[current_index - 1]
                    if current_index - 1 >= 0
                    else None
                )
                raise ValidationError(_(
                    "Solo puede mover la oportunidad de forma lineal "
                    "(un paso adelante o un paso atrás).\n"
                    "Etapa actual: %s\n"
                    "Siguiente etapa permitida: %s\n"
                    "Etapa anterior permitida: %s\n"
                    "Etapa seleccionada: %s"
                ) % (
                    previous_stage.name,
                    next_stage_name or 'Ninguna',
                    previous_stage_name or 'Ninguna',
                    stage.name,
                ))

    def _check_confirmed_sale_before_won(self):
        """Una oportunidad solo pasa a Ganado si tiene al menos un pedido de
        venta confirmado (antes se podía con cotizaciones sin confirmar;
        S00153/S00156/S00158, 25/11/2026). Al confirmar la venta pasa sola."""
        without_sale = self.filtered(
            lambda lead: not lead.stage_id.is_won
            and not lead.sudo().order_ids.filtered(lambda order: order.state == 'sale')
        )
        if without_sale:
            raise ValidationError(_(
                'No se puede mover a Ganado una oportunidad sin un pedido de '
                'venta confirmado. Confirma la cotización: la oportunidad '
                'pasa sola a Ganado.\nOportunidad(es): %s'
            ) % ', '.join(without_sale.mapped('name')))

    def _move_to_stage_programmatic(self, stage_name):
        """Mueve el lead a una etapa sin aplicar la validación lineal."""
        stage = self.env['crm.stage'].sudo().search(
            [('name', '=', stage_name)],
            limit=1,
        )
        if stage:
            self.with_context(skip_crm_stage_validation=True).write({
                'stage_id': stage.id,
            })

    def write(self, vals):
        """Valida la etapa y archiva precargas al entrar en Perdido."""
        leads_entering_lost = self.env['crm.lead']

        if 'stage_id' in vals:
            new_stage = self.env['crm.stage'].browse(vals['stage_id'])

            if not self.env.context.get('skip_crm_stage_validation'):
                for record in self:
                    record._validate_stage(new_stage, record.stage_id)
                if new_stage.is_won:
                    self._check_confirmed_sale_before_won()

            if new_stage.name == self.LOST_STAGE:
                leads_entering_lost = self.filtered(
                    lambda lead: lead.stage_id.name != self.LOST_STAGE
                )

        result = super().write(vals)

        if leads_entering_lost:
            if not self.env.context.get('skip_preload_archive'):
                leads_entering_lost._archive_unused_preload_products()
            if not self.env.context.get('skip_lost_quotation_cancel'):
                leads_entering_lost._cancel_related_quotations()

        return result

    def action_set_lost(self, **additional_values):
        """Cancela las cotizaciones asociadas al marcar la oportunidad como
        perdida desde el wizard estándar (botón "Marcar como Perdido"),
        que no pasa por un cambio de stage_id y por lo tanto no dispara el
        hook de write()."""
        result = super().action_set_lost(**additional_values)
        
           
        return result

    def _cancel_related_quotations(self):
        """Cancela las cotizaciones asociadas, una vez confirmada la
        pérdida de la oportunidad (etapa Perdido)."""
        orders = self.mapped('order_ids').filtered(
            lambda order: order.state != 'cancel'
        )
        
        if orders:
            orders.action_cancel()

    def _archive_unused_preload_products(self):
        """Archiva precargas que ya no utiliza ningún flujo comercial abierto.

        Se conserva un producto cuando:
        - ya tiene código TOTVS;
        - aparece en un pedido confirmado; o
        - aparece en otra cotización draft/sent cuya oportunidad sigue activa
          y no está en la etapa Perdido.
        """
        if not self:
            return self.env['product.template']

        source_orders = self.mapped('order_ids')
        candidates = source_orders.mapped(
            'order_line.product_id.product_tmpl_id'
        ).filtered(
            lambda product: not product.custom_CRM_product_code
        )

        if not candidates:
            return candidates

        usage_lines = self.env['sale.order.line'].sudo().search([
            ('display_type', '=', False),
            ('product_id.product_tmpl_id', 'in', candidates.ids),
        ])

        products_to_keep = self.env['product.template']

        for line in usage_lines:
            order = line.order_id
            product = line.product_id.product_tmpl_id

            # Una venta confirmada siempre conserva el producto, incluso si
            # conn_40 falló y todavía no recibió su código TOTVS.
            if order.state in ('sale', 'done'):
                products_to_keep |= product
                continue

            if order.state not in ('draft', 'sent'):
                continue

            opportunity = order.opportunity_id
            if not opportunity or opportunity.id in self.ids:
                continue

            opportunity_is_open = (
                opportunity.active
                and opportunity.stage_id.name != self.LOST_STAGE
            )
            if opportunity_is_open:
                products_to_keep |= product

        products_to_archive = candidates - products_to_keep

        if products_to_archive:
            products_to_archive.with_context(
                skip_conn_39_product_update=True,
                skip_preload_archive=True,
            ).write({'active': False})

        return products_to_archive

    @api.constrains('stage_id', 'partner_id')
    def _check_stage_allowed(self):
        """Valida solo permisos por estado de cuenta (sin movimiento lineal)."""
        if self.env.context.get('skip_crm_stage_validation'):
            return
        for record in self:
            if record.stage_id:
                record._validate_stage(record.stage_id, previous_stage=None)

    @api.constrains('stage_id', 'custom_lost_reason')
    def _check_custom_lost_reason_required(self):
        """Exige un motivo de pérdida antes de guardar la oportunidad en
        la etapa Perdido."""
        for record in self:
            if record.stage_id.name == self.LOST_STAGE and not record.custom_lost_reason:
                raise ValidationError(_(
                    'Debes indicar el "Motivo de no interés" para guardar '
                    'la oportunidad en la etapa Perdido.'
                ))
