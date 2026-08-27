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

    # En instalación hay trabajos pequeños cuya comisión sale ridícula: un
    # porcentaje sobre una base baja puede dar unos pocos miles de pesos por
    # desplazar a un técnico. Este mínimo garantiza un suelo por comercial.
    minimum_amount = fields.Monetary(
        string="Comisión mínima",
        currency_field="currency_id",
        help="Suelo por comercial, no por factura: si a alguien le sale menos "
        "de esta cantidad, cobra esta cantidad. En los conceptos que se "
        "reparten entre el equipo se aplica DESPUÉS del reparto, así que cada "
        "uno alcanza el mínimo.\n\nDéjelo en cero para no aplicar ninguno.",
    )
