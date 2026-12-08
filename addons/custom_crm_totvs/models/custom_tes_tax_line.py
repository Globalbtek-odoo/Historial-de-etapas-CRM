from odoo import fields, models


TES_TRANSFER_TYPES = [
    ('traslado', 'Traslado'),
    ('retencion', 'Retención'),
    ('no_aplica', 'No aplica'),
]


class AccountTax(models.Model):
    """Identificadores de TOTVS que vuelven idempotente la conexión 13."""
    _inherit = 'account.tax'

    custom_totvs_tax_code = fields.Char(
        string='Código de impuesto TOTVS',
        index=True,
        copy=False,
        help='Valor IMPUESTO recibido desde TOTVS.',
    )

    custom_totvs_tax_description = fields.Char(
        string='Descripción de impuesto TOTVS',
        copy=False,
        help='Valor IMP_DESCRI recibido desde TOTVS.',
    )

    custom_totvs_account_code = fields.Char(
        string='Cuenta contable TOTVS',
        copy=False,
        help='Valor CUENTA recibido desde TOTVS.',
    )

    custom_totvs_transfer_type = fields.Selection(
        selection=TES_TRANSFER_TYPES,
        string='Tratamiento fiscal TOTVS',
        index=True,
        copy=False,
        help='Valor TRASRET recibido desde TOTVS.',
    )

    custom_totvs_sat_tax_code = fields.Char(
        string='Código SAT (TOTVS)',
        index=True,
        copy=False,
        help='Valor IMPUESTOSAT recibido desde TOTVS.',
    )

    _custom_totvs_tax_unique = models.Constraint(
        'unique(company_id, type_tax_use, custom_totvs_tax_code, '
        'custom_totvs_transfer_type, amount)',
        'Ya existe un impuesto TOTVS con el mismo código, tratamiento, '
        'porcentaje, compañía y tipo de uso.',
    )


class CustomTesTaxLine(models.Model):
    """
    Línea de impuesto del grupo TES vinculada a account.tax.
    """
    _name = 'custom.tes.tax.line'
    _description = 'Linea de impuesto del grupo TES (vinculo a account.tax)'
    _rec_name = 'custom_account_tax_id'
    _order = 'custom_tes_group_id, custom_totvs_tax_code, custom_tax_percentage'

    custom_tes_group_id = fields.Many2one(
        comodel_name='custom.tes.group',
        string='Grupo TES',
        required=True,
        ondelete='cascade',
        index=True,
        help='Grupo TES al que pertenece esta linea de impuesto.',
    )

    custom_account_tax_id = fields.Many2one(
        comodel_name='account.tax',
        string='Impuesto (Odoo)',
        required=True,
        ondelete='restrict',
        help='Impuesto nativo de Odoo (account.tax) asociado a este grupo.',
    )

    custom_transfer_type = fields.Selection(
        selection=TES_TRANSFER_TYPES,
        string='Tipo de traslado',
        required=True,
        default='traslado',
        index=True,
        help='Valor TRASRET recibido desde TOTVS.',
    )

    custom_totvs_tax_code = fields.Char(
        string='Código de impuesto TOTVS',
        index=True,
        help='Valor IMPUESTO recibido desde TOTVS.',
    )

    custom_tax_description = fields.Char(
        string='Descripción del impuesto',
        help='Valor IMP_DESCRI recibido desde TOTVS.',
    )

    custom_account_code = fields.Char(
        string='Cuenta contable',
        help='Valor CUENTA recibido desde TOTVS.',
    )

    custom_tax_percentage = fields.Float(
        string='Porcentaje TOTVS',
        digits=(16, 6),
        help='Valor PORCENTAJE recibido desde TOTVS, sin cambiar el signo.',
    )

    custom_sat_tax_code = fields.Char(
        string='Codigo SAT',
        help='Clave del impuesto segun catalogo SAT '
             '(ej. 002 = IVA, 001 = ISR, 003 = IEPS).',
    )

    # Campos relacionados de solo lectura, para referencia rapida
    custom_tax_name = fields.Char(
        related='custom_account_tax_id.name',
        string='Nombre impuesto',
        readonly=True,
        store=False,
    )

    custom_tax_amount = fields.Float(
        related='custom_account_tax_id.amount',
        string='Porcentaje',
        readonly=True,
        store=False,
    )

    _custom_group_tax_unique = models.Constraint(
        'unique(custom_tes_group_id, custom_account_tax_id)',
        'Este impuesto ya esta asociado a este grupo TES.',
    )

    _custom_group_totvs_tax_unique = models.Constraint(
        'unique(custom_tes_group_id, custom_totvs_tax_code, '
        'custom_transfer_type, custom_tax_percentage)',
        'Ya existe esta línea de impuesto TOTVS para el grupo TES.',
    )