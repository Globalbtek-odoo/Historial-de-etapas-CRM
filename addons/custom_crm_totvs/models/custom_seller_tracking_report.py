import calendar
import logging
from datetime import date, datetime, time, timedelta

import pytz

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

MONTH_NAMES = [
    'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio',
    'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre',
]

# Renglones del reporte (mismo formato que el Excel de CRM, sesión del
# 13/10/2026), con las etapas reales de CRM > Configuración > Etapas:
#
# - Nuevos ('new'): Prospectos y Leads. Leads = oportunidades que llegaron por
#   primera vez a "Lead" o a una etapa posterior; una creada directo en una
#   etapa avanzada (ej. "Cotización a cliente") cuenta con su fecha de creación
#   (CRM, 20/11/2026). Prospectos = oportunidades creadas en la semana que no
#   llegaron a Lead esa misma semana: si en una semana fue prospecto y lead,
#   solo cuenta como Lead (retro CRM, 20/11/2026). Lead ($) = Venta esperada
#   (actual) de esos mismos leads, en la semana en que cuentan en Leads.
# - Saldo ('stock'): Pipeline y Cotizaciones. Cada oportunidad está
#   en un solo renglón según su etapa y, al avanzar, resta en el que deja y
#   suma en el nuevo (ej. Cotización → Ganado: Cotizaciones −$). "Arranque" es
#   el saldo al iniciar el mes (= "Acum" del mes anterior) y "Acum" el saldo al
#   cierre.
# - Flujo ('flow'): Orden de venta, Proyección y Facturación, sin Arranque: lo
#   del mes. Una proyección que se pierde o regresa de etapa resta; la que se
#   convierte en venta no (aparece en Orden de venta).
#
# "Perdido" y las oportunidades archivadas no están en ningún renglón: al
# perderse, salen del saldo. Etapas nuevas que no estén aquí tampoco cuentan
# (se registra un warning en el log si falta alguna de estas).
ROW_STAGES = {
    'prospects': ['Prospecto'],
    'leads': ['Lead', 'Oportunidad no validada', 'En revisión de crédito', 'Oportunidad validada'],
    'pipeline': ['Proyecto registrado', 'Cotización con proveedor', 'Alta de SKU'],
    'quotes': ['Cotización a cliente', 'En aprobación', 'Cotización enviada', 'Recotización'],
    'projection': ['Alta de cliente y contrato', 'Confirmación de pedido de venta', 'Cierre de venta'],
}

# (grupo, clave, etiqueta, es_monto, tipo, campo de meta)
ROW_DEFINITIONS = [
    ('GESTIÓN', 'prospects', 'Prospectos', False, 'new', 'custom_opportunity_goal_monthly'),
    ('GESTIÓN', 'leads', 'Leads', False, 'new', 'custom_opportunity_goal_monthly'),
    ('GESTIÓN', 'leads_amount', 'Lead ($)', True, 'new', 'custom_billing_goal_monthly'),
    ('DESARROLLO', 'pipeline', 'Pipeline ($)', True, 'stock', 'custom_billing_goal_monthly'),
    ('DESARROLLO', 'quotes', 'Cotizaciones ($)', True, 'stock', 'custom_billing_goal_monthly'),
    # La meta de facturación se mide contra Facturación, ya no contra la venta
    # (retro CRM, 20/11/2026).
    ('RESULTADO', 'sales', 'Orden de venta ($)', True, 'flow', False),
    ('RESULTADO', 'projection', 'Proyección ($)', True, 'flow', 'custom_billing_goal_monthly'),
    ('RESULTADO', 'invoicing', 'Facturación ($)', True, 'flow', 'custom_billing_goal_monthly'),
]

# Renglón de etapa -> renglón de monto donde suma.
AMOUNT_ROWS = {
    'pipeline': 'pipeline',
    'quotes': 'quotes',
    'projection': 'projection',
}

# Monto de cada renglón (retro CRM, 23/11/2026): Lead ($) y Proyección usan la
# "Venta esperada" que el vendedor captura en la oportunidad; DESARROLLO usa el
# subtotal (sin IVA) de las cotizaciones ligadas a la oportunidad (pueden ser
# varias) que estaban abiertas en cada fecha: una cotización suma desde que se
# crea y sale el día en que se confirma (desde ahí cuenta en Orden de venta).
# Mientras la oportunidad no tiene ninguna cotización (lo normal en las etapas
# de Pipeline) se usa su Venta esperada, para que el renglón no quede vacío.
# Las canceladas no cuentan.
QUOTE_AMOUNT_ROWS = {'pipeline', 'quotes'}

# Modelo de los registros detrás de cada celda (clic en la celda); el resto
# de los renglones son oportunidades (crm.lead).
RECORD_MODELS = {'sales': 'sale.order', 'invoicing': 'account.move'}

_QUOTES_SQL = """
    SELECT id FROM sale_order
     WHERE opportunity_id = ANY(%(lead_ids)s) AND state IN ('draft', 'sent', 'sale')
"""

# Oportunidades del vendedor (activas y perdidas). Vendedor efectivo:
# "Vendedor lista completa" (custom_seller) y, si está vacío, el contacto del
# usuario Vendedor estándar (user_id).
_LEADS_SQL = """
    SELECT l.id, l.stage_id, l.active, COALESCE(l.expected_revenue, 0.0) AS revenue,
           l.create_date, COALESCE(l.custom_seller, u.partner_id) AS seller_id
      FROM crm_lead l
      LEFT JOIN res_users u ON u.id = l.user_id
     WHERE COALESCE(l.custom_seller, u.partner_id) = ANY(%(seller_ids)s)
       AND (l.company_id IS NULL OR l.company_id = ANY(%(company_ids)s))
       AND l.create_date < %(until)s
"""

# Historial estándar de Odoo (seguimiento) de etapa, activo (perdida /
# restaurada) y Venta esperada: con él se reconstruye en qué renglón estaba
# cada oportunidad, y con qué monto, en cualquier fecha pasada.
_TRACKING_SQL = """
    SELECT m.res_id AS lead_id, m.date, m.id AS message_id, f.name AS field,
           tv.old_value_integer, tv.new_value_integer,
           tv.old_value_float, tv.new_value_float
      FROM mail_tracking_value tv
      JOIN mail_message m ON m.id = tv.mail_message_id
      JOIN ir_model_fields f ON f.id = tv.field_id
     WHERE m.model = 'crm.lead'
       AND tv.field_id = ANY(%(field_ids)s)
       AND m.res_id = ANY(%(lead_ids)s)
       AND m.date < %(until)s
     ORDER BY m.res_id, m.date, m.id, tv.id
"""


class CustomSellerTrackingReport(models.AbstractModel):
    _name = 'custom.seller.tracking.report'
    _description = 'Reporte de seguimiento de vendedores'

    @api.model
    def _get_tz(self):
        return self.env.user.tz or self.env.context.get('tz') or 'America/Mexico_City'

    @api.model
    def _get_row_by_stage(self):
        """stage_id -> clave de renglón; las etapas ganadas se marcan 'won'."""
        Stage = self.env['crm.stage'].sudo()
        row_by_stage = {}
        for row_key, names in ROW_STAGES.items():
            stages = Stage.search([('name', 'in', names)])
            missing = set(names) - set(stages.mapped('name'))
            if missing:
                _logger.warning(
                    "Seguimiento de vendedores: no existen las etapas CRM %s; "
                    "el renglón '%s' no las cuenta.", sorted(missing), row_key,
                )
            for stage in stages:
                row_by_stage[stage.id] = row_key
        for stage in Stage.search([('is_won', '=', True)]):
            row_by_stage[stage.id] = 'won'
        return row_by_stage

    @api.model
    def _get_lead_events(self, sellers, until):
        """Por oportunidad: estado inicial (al crearse) y cambios posteriores.

        Devuelve [(lead, initial_state, [(fecha_local, state), ...])] donde
        state = (stage_id, active, revenue). Los cambios del mismo mensaje
        (ej. ganar: etapa y monto a la vez) se aplican juntos."""
        if not sellers:
            return []
        Lead = self.env['crm.lead']
        Lead.flush_model()
        tz = pytz.timezone(self._get_tz())
        utc_until = tz.localize(datetime.combine(until, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        self.env.cr.execute(_LEADS_SQL, {
            'seller_ids': sellers.ids,
            'company_ids': self.env.companies.ids,
            'until': utc_until,
        })
        leads = self.env.cr.dictfetchall()
        if not leads:
            return []

        field_ids = {
            self.env['ir.model.fields']._get('crm.lead', name).id: name
            for name in ('stage_id', 'active', 'expected_revenue')
        }
        self.env.cr.execute(_TRACKING_SQL, {
            'field_ids': list(field_ids),
            'lead_ids': [lead['id'] for lead in leads],
            'until': utc_until,
        })
        changes_by_lead = {}
        for change in self.env.cr.dictfetchall():
            changes_by_lead.setdefault(change['lead_id'], []).append(change)

        def local_day(value):
            return pytz.utc.localize(value).astimezone(tz).date()

        def values(change, prefix):
            if change['field'] == 'expected_revenue':
                return change['%s_value_float' % prefix] or 0.0
            if change['field'] == 'active':
                return bool(change['%s_value_integer' % prefix])
            return change['%s_value_integer' % prefix] or False

        result = []
        for lead in leads:
            changes = changes_by_lead.get(lead['id'], [])
            current = {'stage_id': lead['stage_id'], 'active': lead['active'], 'expected_revenue': lead['revenue']}
            state = dict(current)
            for name in current:
                first = next((change for change in changes if change['field'] == name), None)
                if first:
                    state[name] = values(first, 'old')
            initial = (state['stage_id'], state['active'], state['expected_revenue'])
            events = []
            index = 0
            while index < len(changes):
                message_id = changes[index]['message_id']
                day = local_day(changes[index]['date'])
                while index < len(changes) and changes[index]['message_id'] == message_id:
                    state[changes[index]['field']] = values(changes[index], 'new')
                    index += 1
                events.append((day, (state['stage_id'], state['active'], state['expected_revenue'])))
            result.append((lead, local_day(lead['create_date']), initial, events))
        return result

    @api.model
    def _get_lead_quotes(self, lead_ids):
        """{lead_id: [(creada_el, confirmada_el o None, subtotal), ...]} de
        sus cotizaciones no canceladas, en moneda de la compañía y con fechas
        en la zona del usuario."""
        if not lead_ids:
            return {}
        self.env['sale.order'].flush_model()
        self.env.cr.execute(_QUOTES_SQL, {'lead_ids': list(lead_ids)})
        orders = self.env['sale.order'].sudo().browse([row[0] for row in self.env.cr.fetchall()])
        tz = pytz.timezone(self._get_tz())
        company_currency = self.env.company.currency_id

        def local_day(value):
            return pytz.utc.localize(value).astimezone(tz).date()

        quotes = {}
        for order in orders:
            amount = order.amount_untaxed or 0.0
            if order.currency_id and order.currency_id != company_currency:
                amount = order.currency_id._convert(
                    amount, company_currency, order.company_id,
                    (order.date_order or fields.Datetime.now()).date(),
                )
            confirmed_on = local_day(order.date_order) if order.state == 'sale' and order.date_order else None
            quotes.setdefault(order.opportunity_id.id, []).append(
                (local_day(order.create_date), confirmed_on, amount))
        return quotes

    @api.model
    def _quote_amount_on(self, quotes, revenue, day):
        """Monto de DESARROLLO de una oportunidad al cierre de `day`."""
        existing = [quote for quote in quotes if quote[0] <= day]
        if not existing:
            return revenue
        return sum(amount for _created_on, confirmed_on, amount in existing
                   if confirmed_on is None or confirmed_on > day)

    @api.model
    def _get_sales(self, sellers, date_from, date_to):
        """Órdenes confirmadas por vendedor, en moneda de la compañía, con la
        fecha de confirmación (date_order) convertida a la zona del usuario."""
        if not sellers:
            return []
        tz = pytz.timezone(self._get_tz())
        utc_from = tz.localize(datetime.combine(date_from, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        utc_to = tz.localize(datetime.combine(date_to + timedelta(days=1), time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        orders = self.env['sale.order'].search([
            ('state', '=', 'sale'),
            '|',
            ('custom_seller', 'in', sellers.ids),
            '&',
            ('custom_seller', '=', False),
            ('user_id.partner_id', 'in', sellers.ids),
            ('company_id', 'in', self.env.companies.ids),
            ('date_order', '>=', utc_from),
            ('date_order', '<', utc_to),
        ])
        company_currency = self.env.company.currency_id
        sales = []
        for order in orders:
            local_day = pytz.utc.localize(order.date_order).astimezone(tz).date()
            amount = order.currency_id._convert(
                order.amount_untaxed or 0.0,
                company_currency,
                order.company_id,
                local_day,
            ) if order.currency_id else (order.amount_untaxed or 0.0)
            sales.append({
                'id': order.id,
                'seller_id': (order.custom_seller or order.user_id.partner_id).id,
                'entered_on': local_day,
                'amount': amount,
            })
        return sales

    @api.model
    def _get_invoices(self, sellers, date_from, date_to):
        """Facturas de cliente publicadas (menos notas de crédito) por fecha de
        factura, sin IVA y en moneda de la compañía. Vendedor, en este orden:
        el de la orden de venta ligada (por sus líneas o por el Origen de la
        factura), el "Vendedor lista completa" del cliente y, al final, el
        contacto del Vendedor de la factura. Las facturas que llegan de TOTVS
        sin pedido ligado traen como Vendedor al usuario de la API, por eso el
        cliente va antes."""
        if not sellers:
            return []
        moves = self.env['account.move'].sudo().search([
            ('move_type', 'in', ('out_invoice', 'out_refund')),
            ('state', '=', 'posted'),
            ('custom_cfdi_cancelled', '=', False),
            ('company_id', 'in', self.env.companies.ids),
            ('invoice_date', '>=', date_from),
            ('invoice_date', '<=', date_to),
        ])
        origins = [origin for origin in moves.mapped('invoice_origin') if origin]
        orders_by_name = {
            order.name: order
            for order in self.env['sale.order'].sudo().search([('name', 'in', origins)])
        } if origins else {}
        seller_ids = set(sellers.ids)
        invoices = []
        for move in moves:
            order = move.line_ids.sale_line_ids.order_id[:1] or orders_by_name.get(move.invoice_origin)
            seller = (
                (order and (order.custom_seller or order.user_id.partner_id))
                or move.commercial_partner_id.custom_seller
                or move.partner_id.custom_seller
                or move.invoice_user_id.partner_id
            )
            if seller.id not in seller_ids:
                continue
            invoices.append({
                'id': move.id,
                'seller_id': seller.id,
                'entered_on': move.invoice_date,
                'amount': move.amount_untaxed_signed or 0.0,
            })
        return invoices

    @api.model
    def _get_blocks(self, year, month, view_type, months_count):
        """Bloques de columnas: en la vista semanal un bloque por mes (el mes
        elegido y los anteriores, como el Excel con Octubre y Noviembre) con
        semanas S1..S5; en la vista mensual un bloque con los 12 meses."""
        if view_type == 'monthly':
            periods = [{
                'label': MONTH_NAMES[number - 1],
                'range': '',
                'date_from': date(year, number, 1),
                'date_to': date(year, number, calendar.monthrange(year, number)[1]),
            } for number in range(1, 13)]
            return [{'label': str(year), 'periods': periods}]

        blocks = []
        for offset in range(months_count - 1, -1, -1):
            block_year, block_month = year, month - offset
            while block_month < 1:
                block_month += 12
                block_year -= 1
            first_day = date(block_year, block_month, 1)
            last_day = date(block_year, block_month, calendar.monthrange(block_year, block_month)[1])
            periods = []
            week_begin = first_day
            while week_begin <= last_day:
                week_end = min(week_begin + timedelta(days=6 - week_begin.weekday()), last_day)
                periods.append({
                    'label': 'S%s' % (len(periods) + 1),
                    'range': '%s–%s' % (week_begin.day, week_end.day),
                    'date_from': week_begin,
                    'date_to': week_end,
                })
                week_begin = week_end + timedelta(days=1)
            blocks.append({'label': '%s %s' % (MONTH_NAMES[block_month - 1], block_year), 'periods': periods})
        return blocks

    @api.model
    def get_report_data(self, year=None, month=None, seller_ids=None, view_type='weekly', months_count=1):
        today = fields.Date.context_today(self)
        year = int(year or today.year)
        month = int(month or today.month)
        months_count = max(1, min(int(months_count or 1), 3))
        if not 1 <= month <= 12:
            raise UserError(_("Mes inválido: %s", month))
        if view_type not in ('weekly', 'monthly'):
            raise UserError(_("Tipo de vista inválido: %s", view_type))
        is_monthly = view_type == 'monthly'
        # Las metas del vendedor son mensuales; en la vista anual se escalan a 12 meses.
        goal_factor = 12 if is_monthly else 1

        blocks = self._get_blocks(year, month, view_type, months_count)
        all_periods = [period for block in blocks for period in block['periods']]
        date_from = all_periods[0]['date_from']
        date_to = all_periods[-1]['date_to']

        seller_domain = [('custom_is_seller', '=', True)]
        # El rol Vendedor solo ve sus propios números (fase 2 de roles).
        user = self.env.user
        if user.custom_role == 'vendedor':
            seller_domain.append(('id', '=', user.partner_id.id))
        if seller_ids:
            seller_domain.append(('id', 'in', [int(seller_id) for seller_id in seller_ids]))
        sellers = self.env['res.partner'].search(seller_domain, order='name')
        row_by_stage = self._get_row_by_stage()
        kind_by_row = {row[1]: row[4] for row in ROW_DEFINITIONS}

        def contributions(state, day, quotes):
            """(renglón de la etapa, montos en los renglones de saldo/flujo)."""
            stage_id, active, revenue = state
            row = row_by_stage.get(stage_id) if active else None
            amount_row = AMOUNT_ROWS.get(row)
            if not amount_row:
                return row, {}
            if amount_row in QUOTE_AMOUNT_ROWS:
                amount = self._quote_amount_on(quotes, revenue, day)
            else:
                amount = revenue
            return row, {amount_row: amount or 0.0}

        def week_of(day):
            """Semana lunes–domingo dentro del mes (= columnas S1..Sn)."""
            return (day.year, day.month, day - timedelta(days=day.weekday()))

        def add_new(seller_id, row_key, day, record_id, value=1.0):
            index = period_index(day) if date_from <= day <= date_to else None
            if index is not None:
                bucket(moves, (seller_id, row_key))[index] += value
                bucket(entries, (seller_id, row_key))[index] += value
                id_bucket(move_ids, (seller_id, row_key))[index].add(record_id)
                id_bucket(entry_ids, (seller_id, row_key))[index].add(record_id)

        period_count = len(all_periods)
        # moves[(seller, row)] = movimiento por periodo; opening = saldo previo
        # al primer periodo; entries = altas (sin salidas) por periodo, para la meta.
        moves, opening, entries = {}, {}, {}
        # Registros que forman cada celda (clic en la celda = esos registros):
        # move_ids/entry_ids por periodo; balance_ids[(seller, row)][i] = las
        # oportunidades en el saldo al cierre del día balance_days[i].
        move_ids, entry_ids, balance_ids = {}, {}, {}
        balance_days = [date_from - timedelta(days=1)] + [block['periods'][-1]['date_to'] for block in blocks]

        def bucket(store, key):
            return store.setdefault(key, [0.0] * period_count)

        def id_bucket(store, key, size=None):
            return store.setdefault(key, [set() for _index in range(size or period_count)])

        def period_index(day):
            for index, period in enumerate(all_periods):
                if period['date_from'] <= day <= period['date_to']:
                    return index
            return None

        lead_events = self._get_lead_events(sellers, date_to + timedelta(days=1))
        lead_quotes = self._get_lead_quotes([lead['id'] for lead, *_rest in lead_events])
        for lead, created_on, initial, events in lead_events:
            seller_id = lead['seller_id']
            quotes = lead_quotes.get(lead['id'], [])
            # Cambios de etapa/monto y, además, los días en que se crea o se
            # confirma una cotización (cambian el monto de DESARROLLO).
            quote_days = {day for quote in quotes for day in quote[:2] if day and day > created_on}
            changes = sorted(
                [(day, 0, state) for day, state in events] + [(day, 1, None) for day in quote_days],
                key=lambda change: change[:2],
            )
            timeline = [(created_on, initial)]
            for day, _kind, state in changes:
                timeline.append((day, state or timeline[-1][1]))
            # Nuevos: Lead la primera vez que está en Lead o más adelante
            # (incluso al crearse); Prospecto al crearse, salvo que llegue a
            # Lead en esa misma semana.
            reached_lead = next((
                day for day, state in timeline
                if row_by_stage.get(state[0]) not in (None, 'prospects')
            ), None)
            if reached_lead:
                add_new(seller_id, 'leads', reached_lead, lead['id'])
                add_new(seller_id, 'leads_amount', reached_lead, lead['id'], lead['revenue'])
            if not reached_lead or week_of(reached_lead) != week_of(created_on):
                add_new(seller_id, 'prospects', created_on, lead['id'])
            old_values = {}
            for day, new_state in timeline:
                new_row, new_values = contributions(new_state, day, quotes)
                for row in set(old_values) | set(new_values):
                    delta = new_values.get(row, 0.0) - old_values.get(row, 0.0)
                    if not delta:
                        continue
                    # La proyección que se convierte en venta no resta: la
                    # venta aparece en su renglón.
                    if kind_by_row[row] == 'flow' and delta < 0 and new_row == 'won':
                        continue
                    if day < date_from:
                        if kind_by_row[row] == 'stock':
                            opening[(seller_id, row)] = opening.get((seller_id, row), 0.0) + delta
                        continue
                    index = period_index(day)
                    if index is None:
                        continue
                    bucket(moves, (seller_id, row))[index] += delta
                    id_bucket(move_ids, (seller_id, row))[index].add(lead['id'])
                    if row in new_values and row not in old_values:
                        bucket(entries, (seller_id, row))[index] += new_values[row]
                        id_bucket(entry_ids, (seller_id, row))[index].add(lead['id'])
                old_values = new_values
            # Saldo (Pipeline/Cotizaciones) de esta oportunidad al inicio y al
            # cierre de cada mes: para Arranque y Acum.
            for balance_index, balance_day in enumerate(balance_days):
                state = next((state for day, state in reversed(timeline) if day <= balance_day), None)
                if state is None:
                    continue
                for row, amount in contributions(state, balance_day, quotes)[1].items():
                    if amount and kind_by_row[row] == 'stock':
                        id_bucket(balance_ids, (seller_id, row), len(balance_days))[balance_index].add(lead['id'])

        for row_key, records in (
            ('sales', self._get_sales(sellers, date_from, date_to)),
            ('invoicing', self._get_invoices(sellers, date_from, date_to)),
        ):
            for record in records:
                index = period_index(record['entered_on'])
                if index is None:
                    continue
                key = (record['seller_id'], row_key)
                bucket(moves, key)[index] += record['amount']
                bucket(entries, key)[index] += record['amount']
                id_bucket(move_ids, key)[index].add(record['id'])
                id_bucket(entry_ids, key)[index].add(record['id'])

        last_block = blocks[-1]
        last_block_start = period_count - len(last_block['periods'])
        seller_data = []
        for seller in sellers:
            groups = []
            for group_name, row_key, label, is_money, kind, goal_field in ROW_DEFINITIONS:
                key = (seller.id, row_key)
                row_moves = moves.get(key, [0.0] * period_count)
                row_move_ids = move_ids.get(key) or [set() for _index in range(period_count)]
                row_balance_ids = balance_ids.get(key) or [set() for _day in balance_days]
                balance = opening.get(key, 0.0)
                row_blocks = []
                offset = 0
                for block_index, block in enumerate(blocks):
                    size = len(block['periods'])
                    block_moves = row_moves[offset:offset + size]
                    block_ids = row_move_ids[offset:offset + size]
                    offset += size
                    if kind == 'stock':
                        start = balance
                        balance = start + sum(block_moves)
                        row_blocks.append({
                            'start': start, 'periods': block_moves, 'acc': balance,
                            'start_ids': sorted(row_balance_ids[block_index]),
                            'period_ids': [sorted(ids) for ids in block_ids],
                            'acc_ids': sorted(row_balance_ids[block_index + 1]),
                        })
                    else:
                        row_blocks.append({
                            'start': None, 'periods': block_moves, 'acc': sum(block_moves),
                            'start_ids': [],
                            'period_ids': [sorted(ids) for ids in block_ids],
                            'acc_ids': sorted(set().union(*block_ids)),
                        })
                # % de cumplimiento del último mes (o del año): altas del periodo
                # contra la meta, igual que antes del cambio a saldos.
                achieved = sum(entries.get(key, [0.0] * period_count)[last_block_start:])
                achieved_ids = set().union(*(entry_ids.get(key) or [set()])[last_block_start:])
                goal = ((seller[goal_field] or 0.0) if goal_field else 0.0) * goal_factor
                row = {
                    'key': row_key,
                    'kpi': label,
                    'is_money': is_money,
                    'kind': kind,
                    'blocks': row_blocks,
                    'model': RECORD_MODELS.get(row_key, 'crm.lead'),
                    'achieved': achieved,
                    'achieved_ids': sorted(achieved_ids),
                    'goal': goal or None,
                    'pct': round(achieved / goal * 100.0, 2) if goal else None,
                }
                if groups and groups[-1]['name'] == group_name:
                    groups[-1]['rows'].append(row)
                else:
                    groups.append({'name': group_name, 'rows': [row]})
            seller_data.append({'id': seller.id, 'name': seller.name or '', 'groups': groups})

        today_index = period_index(today)
        return {
            'year': year,
            'month': month,
            'view_type': view_type,
            'months_count': months_count,
            'title_label': str(year) if is_monthly else ' – '.join(
                [blocks[0]['label']] + ([blocks[-1]['label']] if len(blocks) > 1 else [])),
            'currency_symbol': self.env.company.currency_id.symbol or '$',
            'start_label': _('Arranque'),
            'accumulated_label': _('Acum'),
            'achieved_label': _('Altas del año') if is_monthly else _('Altas del mes'),
            'goal_label': _('Meta Año') if is_monthly else _('Meta Mes'),
            'blocks': [{
                'label': block['label'],
                'periods': [{'label': period['label'], 'range': period['range']} for period in block['periods']],
            } for block in blocks],
            'today_index': today_index,
            'sellers': seller_data,
        }
