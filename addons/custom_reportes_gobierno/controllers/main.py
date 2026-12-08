import io
import logging
import os
from copy import copy

from odoo import http, fields
from odoo.http import request, content_disposition

_logger = logging.getLogger(__name__)

# Ruta al PDF de la hoja membretada: controllers/main.py -> subir 1 nivel -> static/pdf/
_MODULE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LETTERHEAD_PDF_PATH = os.path.join(_MODULE_DIR, 'static', 'pdf', 'blank_letterhead.pdf')
LOGO_PNG_PATH = os.path.join(_MODULE_DIR, 'static', 'img', 'header_gobierno.png')
XLSX_TEMPLATE_PATH = os.path.join(_MODULE_DIR, 'static', 'xlsx', 'plantilla_cotizacion_gobierno.xlsx')

try:
    import xlsxwriter
except ImportError:  # pragma: no cover - xlsxwriter viene con el core de Odoo
    xlsxwriter = None

try:
    import openpyxl
except ImportError:  # pragma: no cover - openpyxl viene con el core de Odoo
    openpyxl = None

try:
    from pypdf import PdfReader, PdfWriter
except ImportError:
    try:
        from PyPDF2 import PdfReader, PdfWriter
    except ImportError:  # pragma: no cover
        PdfReader = PdfWriter = None


class GobiernoReportesController(http.Controller):

    @http.route('/gobierno_reports/pdf/propuesta/<int:order_id>', type='http', auth='user')
    def download_propuesta_gobierno_pdf(self, order_id, **kwargs):
        order = request.env['sale.order'].browse(order_id)

        if not order.exists():
            return request.not_found()

        report = request.env.ref(
            'custom_reportes_gobierno.action_report_propuesta_comercial_gobierno'
        )
        content_pdf_bytes, _report_type = report._render_qweb_pdf(
            report.report_name, order.ids
        )

        letterhead_reader = PdfReader(LETTERHEAD_PDF_PATH)
        content_reader = PdfReader(io.BytesIO(content_pdf_bytes))

        writer = PdfWriter()
        letterhead_page_template = letterhead_reader.pages[0]
        for content_page in content_reader.pages:
            new_page = writer.add_blank_page(
                width=letterhead_page_template.mediabox.width,
                height=letterhead_page_template.mediabox.height,
            )
            new_page.merge_page(letterhead_page_template)
            new_page.merge_page(content_page)

        output = io.BytesIO()
        writer.write(output)
        output.seek(0)
        pdf_data = output.read()

        filename = f"{order._gobierno_pdf_filename()}.pdf"

        response_headers = [
            ('Content-Type', 'application/pdf'),
            ('Content-Disposition', content_disposition(filename)),
            ('Content-Length', len(pdf_data)),
        ]
        return request.make_response(pdf_data, headers=response_headers)

    @http.route('/gobierno_reports/xlsx/cotizacion/<int:order_id>', type='http', auth='user')
    def download_cotizacion_gobierno_xlsx(self, order_id, **kwargs):
        order = request.env['sale.order'].browse(order_id)

        if not order.exists():
            return request.not_found()

        destinatario = order._gobierno_destinatario()
        firma = order._gobierno_firma()
        lines = list(order.order_line.filtered(lambda l: not l.display_type))

        wb = openpyxl.load_workbook(XLSX_TEMPLATE_PATH)
        ws = wb['COTIZACION']

        ws['A16'] = destinatario['name']
        ws['A17'] = destinatario['function'] or destinatario['ciudad_estado'] or ''
        ws['J17'] = firma['name']
        ws['J22'] = fields.Date.context_today(order)

        ws['M18'] = None
        ws['M20'] = None

        ws.cell(row=26, column=3, value=0)
        ws.cell(row=26, column=18, value=None)
        ws.cell(row=26, column=19, value=0)
        ws.cell(row=26, column=20, value=0)

        template_rows = [27, 28, 29]
        rows_shift = 0

        if len(lines) < 3:
            rows_to_remove = template_rows[len(lines):]
            for row_num in reversed(rows_to_remove):
                ws.delete_rows(row_num, 1)
            rows_shift = -len(rows_to_remove)
        elif len(lines) > 3:
            extra_rows_needed = len(lines) - 3
            insert_at = template_rows[-1] + 1
            style_source_row = template_rows[-1]
            ws.insert_rows(insert_at, amount=extra_rows_needed)
            for offset in range(extra_rows_needed):
                new_row = insert_at + offset
                ws.row_dimensions[new_row].height = ws.row_dimensions[style_source_row].height
                for col in range(1, 21):
                    src = ws.cell(row=style_source_row, column=col)
                    dst = ws.cell(row=new_row, column=col)
                    dst._style = copy(src._style)
                    if isinstance(src.value, str) and src.value.startswith('='):
                        dst.value = src.value.replace(str(style_source_row), str(new_row))
                ws.merge_cells(start_row=new_row, start_column=5, end_row=new_row, end_column=9)
                template_rows.append(new_row)
            rows_shift = extra_rows_needed

        for index, line in enumerate(lines):
            row_num = template_rows[index]
            ws.cell(row=row_num, column=1, value=index + 1)
            ws.cell(row=row_num, column=2, value='PENDIENTE')
            ws.cell(row=row_num, column=3, value=line.product_uom_qty)
            ws.cell(row=row_num, column=4, value=line.product_uom_id.name or '')
            ws.cell(row=row_num, column=5, value=line.name or '')
            ws.cell(row=row_num, column=10, value=line._custom_price_in_order_currency())
            ws.cell(row=row_num, column=11, value=line.price_subtotal)
            ws.cell(row=row_num, column=14, value=f'=(J{row_num}-M{row_num})/J{row_num}')
            ws.cell(row=row_num, column=18, value=None)
            ws.cell(row=row_num, column=19, value=0)
            ws.cell(row=row_num, column=20, value=0)

        if rows_shift:
            subtotal = sum(line.price_subtotal for line in lines)
            iva = subtotal * 0.16
            total = subtotal + iva
            subtotal_row = 33 + rows_shift
            ws.cell(row=subtotal_row, column=11, value=subtotal)
            ws.cell(row=subtotal_row + 1, column=11, value=iva)
            ws.cell(row=subtotal_row + 2, column=11, value=total)

        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        xlsx_data = output.read()

        filename = f"{order._gobierno_xlsx_filename()}.xlsx"

        headers = [
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', content_disposition(filename)),
            ('Content-Length', len(xlsx_data)),
        ]
        return request.make_response(xlsx_data, headers=headers)