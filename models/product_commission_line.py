from odoo import fields, models


class ProductCommissionLine(models.Model):
    _inherit = "product.commission.line"

    # El módulo original solo sabe calcular sobre el subtotal de la línea
    # ("Base") o sobre el subtotal menos el coste del producto ("Utilidad
    # Producto"). Esta tercera opción usa el margen real del proyecto: lo
    # cobrado menos lo invertido, tal y como queda en la cuenta analítica.
    application_method = fields.Selection(
        selection_add=[("margin", "Margen del Proyecto")],
        ondelete={"margin": "set default"},
    )
