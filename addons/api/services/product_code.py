"""Código de producto frente a TOTVS.

TOTVS identifica el producto por el CRMCode (custom_CRM_product_code), que
devuelve la Conexión 40 (alta). Antes de esa alta el producto solo tiene SKU
(default_code), así que se usa como respaldo.
"""


def totvs_product_code(product):
    """CRMCode del producto (product.product o product.template); si aún
    no tiene alta en TOTVS, su SKU."""
    if not product:
        return ''
    template = product.product_tmpl_id if product._name == 'product.product' else product
    return template.custom_CRM_product_code or product.default_code or ''


def find_product_by_code(model, code):
    """Busca por CRMCode y, si no hay coincidencia, por SKU. El CRMCode va
    primero para que un SKU igual al CRMCode de otro producto no gane."""
    code = (code or '').strip()
    if not code:
        return model.browse()
    return (
        model.search([('custom_CRM_product_code', '=', code)], limit=1)
        or model.search([('default_code', '=', code)], limit=1)
    )
