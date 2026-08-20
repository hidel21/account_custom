# Estados de una comisión, con el recorrido que sigue de principio a fin.
#
# Los tres valores técnicos draft, calculated y paid ya existían en
# ``intelli_commision`` y los usa su integración con nómina, así que no se
# tocan: solo cambia cómo se leen. 'calculated' se muestra como "Por Liquidar"
# porque es justo eso, una comisión ya calculada y pendiente de pagar al
# comercial. Los otros tres se añaden aquí.
COMMISSION_STATES = [
    ('draft', 'Borrador'),
    ('calculated', 'Por Liquidar'),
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
* Por Liquidar: ya está calculada y pendiente de pagarse al comercial.
* Liquidada: se le pagó al comercial en una nómina.
* Cerrada: la nómina en la que se liquidó ya se cerró; no debería tocarse.
* Fuera de Corte: el cliente pagó después del cierre de nómina, así que se \
liquida en la siguiente.
* En Mora: el cliente lleva meses sin pagar la factura y la comisión queda \
en espera."""
