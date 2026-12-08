import logging
import re

from odoo import models, fields, api

_logger = logging.getLogger(__name__)

MESES_ES = {
    1: 'Enero', 2: 'Febrero', 3: 'Marzo', 4: 'Abril', 5: 'Mayo', 6: 'Junio',
    7: 'Julio', 8: 'Agosto', 9: 'Septiembre', 10: 'Octubre', 11: 'Noviembre', 12: 'Diciembre',
}


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    is_government_client = fields.Boolean(
        string='Cliente Proyectos Gobierno',
        compute='_compute_is_government_client',
        store=True,
        help="True cuando el cliente de esta cotización tiene 'Tipo de cliente' = "
             "'Proyectos Gobierno' en su ficha de contacto. Controla la visibilidad "
             "de los formatos de Propuesta comercial Gobierno y Excel Cotización Gobierno.",
    )

    @api.depends('partner_id.custom_customer_type')
    def _compute_is_government_client(self):
        for order in self:
            order.is_government_client = order.partner_id.custom_customer_type in (
                'proyectos_gobierno', 'proyectos_gobierno_sin_licitacion',
            )

    # ------------------------------------------------------------------
    # Helpers de nombre de archivo / contenido para los reportes Gobierno
    # ------------------------------------------------------------------
    def _gobierno_mes_label(self):
        """Regresa 'Julio 2026' usando la fecha de la cotización (o la fecha actual)."""
        self.ensure_one()
        date_ref = self.date_order.date() if self.date_order else fields.Date.context_today(self)
        return f"{MESES_ES.get(date_ref.month, '')} {date_ref.year}"

    def _gobierno_pdf_filename(self):
        """'Propuesta comercial S00011 CRM Julio 2026'"""
        self.ensure_one()
        return f"Propuesta comercial {self.name} CRM {self._gobierno_mes_label()}"

    def _gobierno_xlsx_filename(self):
        """'Excel - Cotización S00011 Julio 2026'"""
        self.ensure_one()
        return f"Excel - Cotización {self.name} {self._gobierno_mes_label()}"

    def _gobierno_destinatario(self):
        """Datos del destinatario (cliente de la cotización) para el encabezado de la carta."""
        self.ensure_one()
        partner = self.partner_id
        ciudad_estado = ', '.join(filter(None, [partner.city, partner.state_id.name]))
        return {
            'name': partner.name or '',
            'function': partner.function or '',
            'ciudad_estado': ciudad_estado,
        }

    def _gobierno_firma(self):
        """Datos de firma: el vendedor (user_id) asignado a la cotización."""
        self.ensure_one()
        salesperson = self.user_id
        partner = salesperson.partner_id
        return {
            'name': salesperson.name or '',
            'function': partner.function or '',
            'phone': partner.phone or '',
            'email': salesperson.email or partner.email or '',
        }

    def _gobierno_min_lumens(self):
        """Busca '= NNN,NNN Lumen' en las descripciones de línea y regresa el menor
        valor encontrado (el mínimo garantizado entre todas las opciones
        ofrecidas). Solo toma el número que sigue al '=' para no confundirlo
        con la relación 'Lumen/Watt' que también aparece en la descripción.
        Regresa None si ninguna descripción trae ese dato."""
        self.ensure_one()
        lumens_found = []
        for line in self.order_line.filtered(lambda l: not l.display_type):
            matches = re.findall(r'=\s*([\d,]+)\s*Lumen', line.name or '', re.IGNORECASE)
            for match in matches:
                try:
                    lumens_found.append(int(match.replace(',', '')))
                except ValueError:
                    continue
        return min(lumens_found) if lumens_found else None

    def action_download_gobierno_xlsx(self):
        """Botón 'Excel - Cotización Gobierno': descarga el xlsx vía controller."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_url',
            'url': f'/gobierno_reports/xlsx/cotizacion/{self.id}',
            'target': 'self',
        }

    def action_download_gobierno_pdf(self):
        """Botón 'Propuesta comercial Gobierno': descarga el PDF (contenido + membretado)."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_url',
            'url': f'/gobierno_reports/pdf/propuesta/{self.id}',
            'target': 'self',
        }