from odoo import fields, models


class CustomTesGroup(models.Model):
    """Agrupador TES recibido desde la conexión 13 de TOTVS."""
    _name = 'custom.tes.group'
    _description = 'Grupo TES (Tipo Entrada/Salida)'
    _rec_name = 'custom_tes_description'
    _order = 'custom_movement_type, custom_tes_code'

    custom_tes_code = fields.Char(
        string='Código TES',
        required=True,
        index=True,
        help='Código F4_COD de tres caracteres recibido desde TOTVS.',
    )

    custom_tes_description = fields.Char(
        string='Descripción TES',
        help='Descripción F4_DESC recibida desde TOTVS.',
    )

    custom_movement_type = fields.Selection(
        selection=[
            ('entrada', 'Entrada'),
            ('salida', 'Salida'),
            ('ambos', 'Ambos'),
        ],
        string='Tipo de movimiento',
        default='ambos',
        index=True,
        help='Valor TIPO recibido desde TOTVS: ENTRADA o SALIDA.',
    )

    custom_active = fields.Boolean(
        string='Activo',
        default=True,
        help='Si está desmarcado, el grupo se considera dado de baja '
             '(no se elimina, solo se deja de usar).',
    )

    custom_tax_line_ids = fields.One2many(
        comodel_name='custom.tes.tax.line',
        inverse_name='custom_tes_group_id',
        string='Líneas de impuestos',
        help='Impuestos asociados a este grupo TES.',
    )

    custom_tax_line_count = fields.Integer(
        string='Cantidad de impuestos',
        compute='_compute_custom_tax_line_count',
    )

    _custom_tes_type_code_unique = models.Constraint(
        'unique(custom_movement_type, custom_tes_code)',
        'Ya existe un grupo TES con el mismo tipo de movimiento y código.',
    )

    def _compute_custom_tax_line_count(self):
        for record in self:
            record.custom_tax_line_count = len(record.custom_tax_line_ids)