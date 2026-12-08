from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class ResCompanyCustom(models.Model):
    _inherit = 'res.company'

    # Sucursal de CRM (Ajustes > Empresas > pestaña Sucursales). TOTVS la
    # manda como A1_LOJA en los endpoints de clientes.
    custom_branch_code = fields.Char(string='Código Sucursal', copy=False)

    @api.constrains('custom_branch_code')
    def _check_custom_branch_code_unique(self):
        for company in self.filtered('custom_branch_code'):
            duplicate = self.sudo().search([
                ('id', '!=', company.id),
                ('custom_branch_code', '=', company.custom_branch_code),
            ], limit=1)
            if duplicate:
                raise ValidationError(_(
                    'El Código Sucursal "%(code)s" ya lo tiene "%(company)s".'
                ) % {'code': company.custom_branch_code, 'company': duplicate.name})

    @api.model_create_multi
    def create(self, vals_list):
        # Odoo crea almacén y ubicaciones para cada compañía/sucursal nueva;
        # el bloqueo del catálogo de almacenes (stock_custom) no aplica aquí.
        return super(
            ResCompanyCustom, self.with_context(custom_allow_warehouse_catalog_edit=True)
        ).create(vals_list)

    @api.model
    def _custom_get_branch(self, code):
        code = (str(code).strip() if code not in (None, False) else '')
        if not code:
            return self.browse()
        return self.sudo().search([('custom_branch_code', '=', code)], limit=1)
