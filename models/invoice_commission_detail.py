from odoo import fields, models

from .commission_parameter import COMMISSION_CONCEPTS


class InvoiceCommissionDetail(models.Model):
    """Desglose de una línea de comisión: una fila por regla aplicada.

    El cálculo de ``intelli_commision`` acumula todas las reglas de todos los
    productos en un único importe y descarta la base y el porcentaje. Este
    modelo guarda ese detalle mientras se calcula, de modo que se pueda
    responder a "sobre qué base y con qué porcentaje salió esta comisión".

    Granularidad: (línea de comisión × línea de factura × regla de producto).
    Es la misma fila que se llevaba a mano en la hoja de cálculo:
    Concepto | Base | % | Comisión.
    """

    _name = 'invoice.commission.detail'
    _description = 'Detalle de Comisión'
    _order = 'commission_line_id, concept, id'

    commission_line_id = fields.Many2one(
        comodel_name='invoice.commission.line',
        string='Línea de Comisión',
        required=True,
        ondelete='cascade',
        index=True)

    move_line_id = fields.Many2one(
        comodel_name='account.move.line',
        string='Línea de Factura',
        ondelete='set null',
        help="Línea de factura sobre la que se calculó esta parte de la comisión.")

    product_id = fields.Many2one(
        comodel_name='product.product',
        string='Producto',
        related='move_line_id.product_id',
        store=True)

    parameter_id = fields.Many2one(
        comodel_name='commission.parameter',
        string='Parámetro',
        ondelete='restrict',
        index=True)

    concept = fields.Selection(
        selection=COMMISSION_CONCEPTS,
        string='Concepto',
        related='parameter_id.concept',
        store=True,
        index=True)

    application_method = fields.Selection(
        selection=[
            ('base', 'Base'),
            ('utility', 'Utilidad Producto'),
            ('margin', 'Margen del Proyecto'),
        ],
        string='Base de Cálculo',
        help="Sobre qué se calculó. Base es el subtotal de la línea; Utilidad "
             "es el subtotal menos el coste del producto; Margen del Proyecto "
             "es lo cobrado menos la inversión imputada a la cuenta analítica, "
             "y si no hubo inversión equivale a Base.")

    calculation_method = fields.Selection(
        selection=[
            ('percentage', 'Porcentaje'),
            ('fixed', 'Monto Fijo'),
        ],
        string='Método de Cálculo')

    base_amount = fields.Monetary(
        string='Base',
        currency_field='currency_id',
        help="Importe sobre el que se aplicó el porcentaje. Si la comisión se "
             "reparte entre varios empleados, es la parte proporcional que "
             "corresponde a este empleado.")

    percentage = fields.Float(
        string='Porcentaje %',
        digits=(5, 2))

    fixed_amount = fields.Monetary(
        string='Monto Fijo',
        currency_field='currency_id')

    amount = fields.Monetary(
        string='Comisión',
        currency_field='currency_id')

    employee_divisible = fields.Boolean(
        string='Repartida',
        help="La regla reparte la comisión entre todos los empleados del "
             "departamento; base e importe ya vienen divididos.")

    # --- Relacionados almacenados -------------------------------------
    # Se guardan para que el reporte plano pueda agrupar y filtrar sin
    # atravesar dos niveles de relación en cada consulta.

    employee_id = fields.Many2one(
        comodel_name='hr.employee',
        string='Empleado',
        related='commission_line_id.employee_id',
        store=True,
        index=True)

    department_id = fields.Many2one(
        comodel_name='hr.department',
        string='Departamento',
        related='commission_line_id.department_id',
        store=True)

    # El 'cascade' no es cosmético. Sin él Odoo deja el valor por defecto de
    # un relacionado almacenado, que es 'set null', y entonces borrar una
    # factura dispara dos reglas a la vez sobre esta misma fila: la línea de
    # comisión se va en cascada —y el detalle con ella— mientras este campo
    # pide ponerse a nulo. Poner a nulo es una actualización, y al actualizar
    # la fila PostgreSQL revisa de nuevo sus otras claves: para entonces la
    # línea ya no existe y revienta la transacción entera. El resultado era
    # que ninguna factura con comisiones se podía borrar.
    invoice_id = fields.Many2one(
        comodel_name='account.move',
        string='Factura',
        related='commission_line_id.invoice_id',
        store=True,
        ondelete='cascade',
        index=True)

    partner_id = fields.Many2one(
        comodel_name='res.partner',
        string='Cliente',
        related='commission_line_id.partner_id',
        store=True)

    end_customer_id = fields.Many2one(
        comodel_name='res.partner',
        string='Cliente final',
        related='commission_line_id.end_customer_id',
        store=True,
        index=True)

    invoice_date = fields.Date(
        string='Fecha Factura',
        related='commission_line_id.invoice_date',
        store=True)

    payment_date_invoice = fields.Date(
        string='Fecha de Pago',
        related='commission_line_id.payment_date_invoice',
        store=True)

    commission_period_name = fields.Char(
        string='Periodo',
        related='commission_line_id.commission_period_name',
        store=True)

    commission_sequence = fields.Integer(
        string='Secuencia',
        related='commission_line_id.commission_sequence',
        store=True,
        aggregator=None)

    # Sin lista de valores propia: al ser related, Odoo toma la del campo de
    # origen. Repetirla aquí no servía de nada —el propio log avisaba de que la
    # ignoraba— y se quedaba desfasada cada vez que cambiaban los estados.
    state = fields.Selection(
        string='Estado',
        related='commission_line_id.state',
        store=True,
        index=True)

    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Compañía',
        related='commission_line_id.company_id',
        store=True)

    currency_id = fields.Many2one(
        comodel_name='res.currency',
        string='Moneda',
        related='commission_line_id.currency_id')
