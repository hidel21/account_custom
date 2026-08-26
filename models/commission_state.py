# Estados de una comisión, con el recorrido que sigue de principio a fin.
#
# Tres de los valores técnicos —draft, calculated y paid— ya existían en
# ``intelli_commision`` y los usa su integración con nómina, así que no se
# tocan: solo cambia cómo se leen. Los otros tres se añaden aquí.
#
# Quién mueve cada estado importa: los que dependen de una fecha los pone solo
# el módulo ``custom_payroll`` a partir de hechos registrados (cuándo pagó el
# cliente, cuándo se liquidó al comercial, cuándo se cerró el lote). Los otros
# tres se marcan a mano.
COMMISSION_STATES = [
    ('draft', 'Borrador'),
    ('calculated', 'Por Cobrar'),
    ('client_paid', 'Por Liquidar'),
    ('paid', 'Liquidada'),
    ('closed', 'Cerrada'),
    ('out_of_cycle', 'Fuera de Corte'),
    ('overdue', 'En Mora'),
]

# Ayuda del campo, con una línea por estado. Es el formato que usa el propio
# Odoo en campos como el estado de la nómina, y sale al pasar el ratón por
# encima de la etiqueta.
COMMISSION_STATE_HELP = """Recorrido de una comisión:
* Borrador: se añadió el empleado, pero todavía no se ha pulsado Compute.
* Por Cobrar: ya está calculada, pero el cliente aún no ha pagado la factura.
* Por Liquidar: el cliente pagó. La comisión ya se puede llevar a nómina.
* Liquidada: se le pagó al comercial. Lo marca la fecha de liquidación.
* Cerrada: el lote de nómina en el que se liquidó ya está cerrado.
* Fuera de Corte: el cliente pagó después del cierre de nómina, así que se \
liquida en la siguiente.
* En Mora: el cliente lleva meses sin pagar la factura y la comisión queda \
en espera."""
