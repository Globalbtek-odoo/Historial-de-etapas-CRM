"""Código de contacto (cliente/proveedor) frente a TOTVS.

El contacto tiene dos códigos TOTVS: Código cliente (custom_customer_code)
y Código proveedor (custom_vendor_code). Los endpoints de cliente buscan y
responden con el Código cliente; los de proveedor, con el Código proveedor.
La referencia interna (ref) ya no se usa como código: guarda el RFC.

Si el código no está en el campo que le corresponde, se busca en el otro,
porque hay contactos dados de alta antes de esta separación que solo tienen
uno de los dos (ej. un proveedor con su código en Código cliente).
"""

CUSTOMER = 'customer'
VENDOR = 'vendor'

_CODE_FIELDS = {
    CUSTOMER: ('custom_customer_code', 'custom_vendor_code'),
    VENDOR: ('custom_vendor_code', 'custom_customer_code'),
}


def _code_fields(model, kind):
    return [name for name in _CODE_FIELDS[kind] if name in model._fields]


def totvs_code_domain(model, code, kind=CUSTOMER):
    """Dominio que busca el código en cualquiera de los dos campos."""
    field_names = _code_fields(model, kind)
    return ['|'] * (len(field_names) - 1) + [(name, '=', code) for name in field_names]


def find_partner_by_code(model, code, extra_domain=None, kind=CUSTOMER):
    """Busca por código TOTVS campo por campo: primero el que corresponde
    al tipo (cliente/proveedor) y luego el otro."""
    code = (code or '').strip()
    if not code:
        return model.browse()
    for name in _code_fields(model, kind):
        partner = model.search([(name, '=', code)] + (extra_domain or []), limit=1)
        if partner:
            return partner
    return model.browse()


def partner_totvs_code(partner, kind=CUSTOMER):
    """Código TOTVS del contacto (o de su empresa) para las respuestas de
    los endpoints, con el mismo orden de campos que la búsqueda."""
    if not partner:
        return ''
    for record in (partner, partner.commercial_partner_id):
        for name in _code_fields(record, kind):
            if record[name]:
                return record[name]
    return ''
