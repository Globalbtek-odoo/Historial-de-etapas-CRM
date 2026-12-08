from odoo import http
from odoo.http import request


class SaleApprovalController(http.Controller):

    def _is_approver(self):
        return bool(request.env['custom.approver'].sudo().search_count([
            ('user_id', '=', request.env.uid),
        ]))

    def _is_lead_approver(self):
        return bool(request.env['custom.lead.approver'].sudo().search_count([
            ('user_id', '=', request.env.uid),
        ]))

    @http.route('/sale_order/approve/<int:order_id>', type='http', auth='user')
    def approve_sale_order(self, order_id, **kwargs):
        order = request.env['sale.order'].sudo().browse(order_id)
        if order.exists() and self._is_approver():
            order.action_approve_request()
        return request.redirect('/odoo/sales/%s' % order_id)

    @http.route('/sale_order/reject/<int:order_id>', type='http', auth='user')
    def reject_sale_order(self, order_id, **kwargs):
        order = request.env['sale.order'].sudo().browse(order_id)
        if order.exists() and self._is_approver():
            order.action_reject_request()
        return request.redirect('/odoo/sales/%s' % order_id)

    @http.route('/crm_lead/approve/<int:lead_id>', type='http', auth='user')
    def approve_crm_lead(self, lead_id, **kwargs):
        lead = request.env['crm.lead'].sudo().browse(lead_id)
        if lead.exists() and self._is_lead_approver():
            lead.action_approve_lead()
        return request.redirect('/odoo/leads/%s' % lead_id)

    @http.route('/crm_lead/reject/<int:lead_id>', type='http', auth='user')
    def reject_crm_lead(self, lead_id, **kwargs):
        lead = request.env['crm.lead'].sudo().browse(lead_id)
        if lead.exists() and self._is_lead_approver():
            lead.action_reject_lead()
        return request.redirect('/odoo/leads/%s' % lead_id)