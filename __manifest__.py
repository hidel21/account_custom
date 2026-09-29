{
    "name": "Account Custom - Intelli Next",
    "summary": "Desarrollos contables personalizados de Intelli Next",
    "description": """
Desarrollos contables a medida de Intelli Next
==============================================

Módulo contenedor de las personalizaciones contables de Intelli Next. Todo se
implementa por herencia: no se modifica ningún otro módulo custom.

Contenido actual — desglose de comisiones
-----------------------------------------

El módulo ``intelli_commision`` calcula la comisión recorriendo las reglas de
cada producto, pero solo persiste el importe final sumado: la base sobre la que
se calculó, el porcentaje aplicado y la regla que originó cada importe se
descartan. Eso obligaba a llevar el detalle en una hoja de cálculo aparte.

Aquí se añade:

* ``invoice.commission.detail`` — una fila por (empleado × línea de factura ×
  regla), con concepto, base, método, porcentaje e importe. Es el desglose que
  antes se llevaba en Excel.
* Concepto normalizado en ``commission.parameter``, separado del nombre libre
  donde hoy conviven concepto y tarifa.
* Base de la comisión y porcentaje efectivo en la línea de comisión, visibles en
  el Reporte de Comisiones.
* Periodo (mes y año) que se liquida, para las comisiones de licenciamiento.
* Cliente final en la factura, para los integradores: el periodo y la
  facturación se cuentan por el cliente al que se le presta el servicio, no
  por el que paga la factura.
* Comisión mínima por concepto, aplicada sobre el total a repartir.
""",
    "author": "Hidelberg Martinez",
    "website": "https://intelli-next.com",
    "category": "Accounting/Accounting",
    "version": "18.0.4.1.0",
    "license": "LGPL-3",
    "depends": [
        "account",
        "intelli_commision",
        # El proveedor de tasas del BCV extiende su desplegable de proveedores.
        "currency_rate_live",
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
        "wizard/commission_maintenance_wizard_views.xml",
        "views/res_company_views.xml",
        "views/commission_parameter_views.xml",
        "views/product_template_views.xml",
        "views/invoice_commission_detail_views.xml",
        "views/invoice_commission_line_views.xml",
        "views/res_partner_views.xml",
        "views/account_move_views.xml",
        "views/account_move_search_views.xml",
        "views/account_move_line_views.xml",
        "report/report_invoice.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": True,
    "auto_install": False,
}
