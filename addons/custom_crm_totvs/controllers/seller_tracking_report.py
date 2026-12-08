import io

import xlsxwriter

from odoo import http
from odoo.http import request, content_disposition


class SellerTrackingReportController(http.Controller):

    @http.route('/custom_crm_totvs/seller_tracking/xlsx', type='http', auth='user', methods=['GET', 'POST'], csrf=False)
    def download_seller_tracking_xlsx(self, year=None, month=None, seller_ids=None, view_type='weekly',
                                      months_count=1, **kwargs):
        seller_ids = [int(seller_id) for seller_id in (seller_ids or '').split(',') if seller_id.strip().isdigit()]
        data = request.env['custom.seller.tracking.report'].get_report_data(
            year, month, seller_ids, view_type, months_count)

        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})
        sheet = workbook.add_worksheet('Seguimiento')

        base = {'border': 1, 'valign': 'vcenter'}
        header = workbook.add_format({**base, 'bold': True, 'bg_color': '#000000', 'font_color': '#FFFFFF', 'align': 'center', 'text_wrap': True})
        month_header = workbook.add_format({**base, 'bold': True, 'bg_color': '#D9D9D9', 'align': 'center'})
        sub_header = workbook.add_format({**base, 'bold': True, 'bg_color': '#F2F2F2', 'align': 'center', 'text_wrap': True})
        group = workbook.add_format({**base, 'bg_color': '#E7E6E6', 'align': 'center', 'bold': True})
        text = workbook.add_format({**base, 'bold': True})
        count = workbook.add_format({**base, 'num_format': '#,##0;[Red]-#,##0;-'})
        money = workbook.add_format({**base, 'num_format': '$#,##0.00;[Red]($#,##0.00);"-"'})
        count_bold = workbook.add_format({**base, 'bold': True, 'bg_color': '#F2F2F2', 'num_format': '#,##0;[Red]-#,##0;-'})
        money_bold = workbook.add_format({**base, 'bold': True, 'bg_color': '#F2F2F2', 'num_format': '$#,##0.00;[Red]($#,##0.00);"-"'})
        blank = workbook.add_format({**base, 'bg_color': '#F2F2F2'})
        pct = workbook.add_format({**base, 'num_format': '0%', 'align': 'center'})
        na = workbook.add_format({**base, 'align': 'center'})
        title = workbook.add_format({'bold': True, 'font_size': 16, 'font_color': '#1F3864'})

        total_cols = 2 + sum(len(block['periods']) + 2 for block in data['blocks']) + 3
        sheet.set_column(0, 0, 14)
        sheet.set_column(1, 1, 18)
        sheet.set_column(2, total_cols - 1, 15)
        sheet.write(0, 0, 'Seguimiento de vendedores — %s' % data['title_label'], title)

        row = 2
        for seller in data['sellers']:
            sheet.merge_range(row, 0, row + 1, 0, seller['name'], header)
            sheet.merge_range(row, 1, row + 1, 1, 'KPI', header)
            col = 2
            for block in data['blocks']:
                width = len(block['periods']) + 2
                sheet.merge_range(row, col, row, col + width - 1, block['label'], month_header)
                sheet.write(row + 1, col, data['start_label'], sub_header)
                for offset, period in enumerate(block['periods'], start=1):
                    label = period['label'] if not period['range'] else '%s (%s)' % (period['label'], period['range'])
                    sheet.write(row + 1, col + offset, label, sub_header)
                sheet.write(row + 1, col + width - 1, data['accumulated_label'], sub_header)
                col += width
            for offset, label in enumerate([data['achieved_label'], data['goal_label'], '% Cumplimiento']):
                sheet.merge_range(row, col + offset, row + 1, col + offset, label, header)
            row += 2
            for kpi_group in seller['groups']:
                group_rows = len(kpi_group['rows'])
                if group_rows > 1:
                    sheet.merge_range(row, 0, row + group_rows - 1, 0, kpi_group['name'], group)
                else:
                    sheet.write(row, 0, kpi_group['name'], group)
                for kpi in kpi_group['rows']:
                    value_format = money if kpi['is_money'] else count
                    bold_format = money_bold if kpi['is_money'] else count_bold
                    sheet.write(row, 1, kpi['kpi'], text)
                    col = 2
                    for row_block in kpi['blocks']:
                        if row_block['start'] is None:
                            sheet.write_blank(row, col, None, blank)
                        else:
                            sheet.write_number(row, col, row_block['start'], bold_format)
                        for offset, value in enumerate(row_block['periods'], start=1):
                            sheet.write_number(row, col + offset, value or 0.0, value_format)
                        sheet.write_number(row, col + len(row_block['periods']) + 1, row_block['acc'] or 0.0, bold_format)
                        col += len(row_block['periods']) + 2
                    sheet.write_number(row, col, kpi['achieved'] or 0.0, value_format)
                    if kpi['goal'] is None:
                        sheet.write(row, col + 1, 'n/a', na)
                        sheet.write(row, col + 2, 'n/a', na)
                    else:
                        sheet.write_number(row, col + 1, kpi['goal'], value_format)
                        sheet.write_number(row, col + 2, (kpi['pct'] or 0.0) / 100.0, pct)
                    row += 1
            row += 2

        workbook.close()
        content = output.getvalue()
        if data['view_type'] == 'monthly':
            filename = 'Seguimiento_vendedores_%s.xlsx' % data['year']
        else:
            filename = 'Seguimiento_vendedores_%s-%02d.xlsx' % (data['year'], data['month'])
        return request.make_response(content, headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', content_disposition(filename)),
            ('Content-Length', len(content)),
        ])
