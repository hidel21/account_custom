# Estados de una comisión, con el recorrido que sigue de principio a fin.
#
# Tres de los valores técnicos —draft, calculated y paid— ya existían en
# ``intelli_commision`` y los usa su integración con nómina, así que no se
# tocan: solo cambia cómo se leen. Los otros dos se añaden aquí.
#
# Quién mueve cada estado importa: los que dependen de una fecha los pone solo
# el módulo ``custom_payroll`` a partir de hechos registrados (cuándo pagó el
# cliente, cuándo se liquidó al comercial, cuándo se cerró el lote). Los otros
# dos se marcan a mano.
#
# «Fuera de Corte» se retiró el 29-09-2026 por acuerdo de Recursos Humanos,
# Yeny y Xilean. Nunca sumó al comercial: era un aviso de color que obligaba a
# devolver la comisión a «Por Liquidar» a mano para poder pagarla. Lo que
# pretendía resolver —una factura de abril cobrada en septiembre— lo resuelve
# ya el propio circuito: la comisión entra en la nómina del mes en que se
# cobra, sin necesidad de apartarla antes.
COMMISSION_STATES = [
    ('draft', 'Borrador'),
    ('calculated', 'Por Cobrar'),
    ('client_paid', 'Por Liquidar'),
    ('paid', 'Liquidada'),
    ('closed', 'Cerrada'),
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
  Marcarla a mano antes de que el cliente pague autoriza su pago por \
adelantado: la comisión entra en la nómina igual.
* Cerrada: el lote de nómina en el que se liquidó ya está cerrado.
* En Mora: el cliente lleva meses sin pagar la factura y la comisión queda \
en espera."""
