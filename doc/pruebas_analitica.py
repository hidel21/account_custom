"""Pruebas de la asignación de cuenta analítica en bloque.

Recorre los escenarios que de verdad se dan al usar la acción «Asignar
analítica a las líneas», y comprueba tanto lo que debe funcionar como lo que
debe fallar. No deja rastro: cada escenario corre dentro de su propio punto de
retorno y se deshace al terminar, y al final se deshace la transacción entera.

Se ejecuta con la consola de Odoo, que ya trae ``env``:

    cd ~/odoo18
    ./venv/bin/python 18.0/odoo-bin shell -c odoo.conf -d OV18_INTELLIDM \\
        --no-http --log-level=warn < custom_addons/account_custom/doc/pruebas_analitica.py

En el servidor, la misma orden con sus rutas y añadiendo ``sudo -u odoo``.
"""

import time

# ─────────────────────────────── utilidades ───────────────────────────────

RESULTADOS = []


def comprobar(nombre, condicion, detalle=''):
    RESULTADOS.append((nombre, bool(condicion)))
    print('  %s %s%s' % ('[ok]  ' if condicion else '[FALLA]',
                         nombre, '  →  %s' % detalle if detalle else ''))


def titulo(texto):
    print('\n' + texto)
    print('-' * len(texto))


class Escenario:
    """Aísla un escenario: lo que escriba dentro se deshace al salir."""

    def __init__(self, env, nombre):
        self.env = env
        self.nombre = nombre

    def __enter__(self):
        titulo(self.nombre)
        self.env.cr.execute('SAVEPOINT escenario')
        return self

    def __exit__(self, *args):
        self.env.cr.execute('ROLLBACK TO SAVEPOINT escenario')
        self.env.invalidate_all()
        return False


def asignar(env, lineas, cuentas, planes):
    """Escribe lo mismo que manda el widget en edición múltiple.

    La clave lleva un id de cuenta por plan y ``__update__`` dice qué planes se
    reemplazan; los que no están en la lista se conservan. El volcado posterior
    imita el fin de la petición HTTP: el core lee la distribución anterior con
    SQL directo, así que sin volcar leería un valor viejo.
    """
    clave = ','.join(str(c.id) for c in cuentas) if cuentas else ''
    valores = {'__update__': [p._column_name() for p in planes]}
    if clave:
        valores[clave] = 100.0
    lineas.write({'analytic_distribution': valores})
    env.flush_all()


def distribuciones(lineas):
    return set(str(l.analytic_distribution) for l in lineas)


def cuentas_de(linea):
    """Ids de cuenta analítica de una línea, leídos de las claves del JSON.

    Hay que partir la clave por comas y quedarse con los números. Comparar
    buscando el id como texto dentro del diccionario no vale: el «1» de una
    cuenta aparece también dentro del «100.0» del porcentaje, y la prueba
    daría por bueno cualquier resultado.
    """
    ids = set()
    for clave in (linea.analytic_distribution or {}):
        if clave == '__update__':
            continue
        ids.update(int(p) for p in str(clave).split(',') if p.isdigit())
    return ids


def todas_tienen(lineas, presentes=(), ausentes=()):
    esperados = {c.id for c in presentes}
    prohibidos = {c.id for c in ausentes}
    return all(
        esperados <= cuentas_de(l) and not (prohibidos & cuentas_de(l))
        for l in lineas)


# ─────────────────────────────── preparación ──────────────────────────────

Move = env['account.move']
MoveLine = env['account.move.line']
Analytic = env['account.analytic.account']
AnalyticLine = env['account.analytic.line']
Plan = env['account.analytic.plan']

plan_proyecto, otros_planes = Plan._get_all_plans()
plan_depto = otros_planes[:1]

cuentas_proyecto = Analytic.search(
    [('root_plan_id', '=', plan_proyecto.id), ('company_id', '=', False)], limit=2)
cuenta_depto = Analytic.search([('root_plan_id', '=', plan_depto.id)], limit=1)

print('=' * 72)
print('PRUEBAS DE ASIGNACIÓN DE ANALÍTICA')
print('=' * 72)
print('plan de proyecto : %s (columna %s), %s cuenta(s) sin compañía'
      % (plan_proyecto.display_name, plan_proyecto._column_name(),
         len(cuentas_proyecto)))
print('plan de depto    : %s (columna %s), cuenta «%s» de compañía %s'
      % (plan_depto.display_name, plan_depto._column_name(),
         cuenta_depto.display_name, cuenta_depto.company_id.display_name or 'ninguna'))

if len(cuentas_proyecto) < 2 or not cuenta_depto:
    print('\nFaltan cuentas analíticas para probar: se necesitan dos de proyecto '
          'sin compañía y una de departamento.')
    raise SystemExit

compania = cuenta_depto.company_id or env.company
facturas = Move.search([('move_type', '=', 'in_invoice'), ('state', '=', 'posted'),
                        ('company_id', '=', compania.id)], limit=3)
lineas_base = MoveLine.search([('move_id', 'in', facturas.ids),
                               ('display_type', '=', 'product')])
print('facturas de prueba: %s  (%s líneas de producto)'
      % (', '.join(facturas.mapped('name')), len(lineas_base)))

# ───────────────────────────── 1. la instalación ──────────────────────────

with Escenario(env, '1. La acción y la vista están bien montadas'):
    accion = env.ref('account_custom.action_assign_analytic_on_move_lines')
    vista = env.ref('account_custom.view_move_line_tree_analytic_assign')
    comprobar('sale en el menú Acciones de las facturas',
              accion.binding_model_id.model == 'account.move'
              and accion.binding_view_types == 'list')
    comprobar('abre la lista de apuntes', accion.res_model == 'account.move.line')
    comprobar('el límite de página sube de 80', accion.limit and accion.limit > 80,
              'límite %s' % accion.limit)
    comprobar('la vista es derivada, no modifica la del core',
              vista.mode == 'primary' and vista.inherit_id.model == 'account.move.line')

    from lxml import etree
    arch = etree.fromstring(MoveLine.get_view(vista.id, 'list')['arch'])
    comprobar('la lista permite edición múltiple', arch.get('multi_edit') == '1')
    campo = [n for n in arch.iter('field')
             if n.get('name') == 'analytic_distribution']
    comprobar('la columna analítica se ve de entrada',
              campo and campo[0].get('optional') == 'show')
    comprobar('el widget lleva la opción de edición múltiple',
              campo and "'multi_edit': true" in (campo[0].get('options') or ''))

# ───────────────────────────── 2. el filtro ───────────────────────────────

with Escenario(env, '2. El filtro solo trae líneas imputables'):
    todas = MoveLine.search([('move_id', 'in', facturas.ids)])
    producto = todas.filtered(lambda l: l.display_type == 'product')
    comprobar('excluye impuestos, cartera, secciones y notas',
              len(producto) < len(todas),
              '%s de %s apuntes' % (len(producto), len(todas)))
    comprobar('ninguna línea sin producto entra',
              all(l.display_type == 'product' for l in producto))

# ───────────────────────── 3. asignar por primera vez ─────────────────────

with Escenario(env, '3. Asignar un proyecto a líneas vacías'):
    asignar(env, lineas_base, cuentas_proyecto[0], [plan_proyecto])
    esperado = {"{'%s': 100.0}" % cuentas_proyecto[0].id}
    comprobar('la distribución queda al 100 % en la cuenta elegida',
              distribuciones(lineas_base) == esperado, str(distribuciones(lineas_base)))
    apuntes = AnalyticLine.search([('move_line_id', 'in', lineas_base.ids)])
    comprobar('se crea un apunte analítico por línea',
              len(apuntes) == len(lineas_base),
              '%s apuntes / %s líneas' % (len(apuntes), len(lineas_base)))
    comprobar('el importe del apunte es el contrario del saldo contable',
              all(abs(a.amount + a.move_line_id.balance) < 0.01 for a in apuntes))
    comprobar('no queda la clave de control guardada',
              not any('__update__' in (l.analytic_distribution or {})
                      for l in lineas_base))

# ──────────────────── 4. añadir un plan sin perder el otro ────────────────

with Escenario(env, '4. Añadir el departamento conservando el proyecto'):
    asignar(env, lineas_base, cuentas_proyecto[0], [plan_proyecto])
    asignar(env, lineas_base, cuenta_depto, [plan_depto])
    conserva = todas_tienen(lineas_base,
                            presentes=[cuentas_proyecto[0], cuenta_depto])
    comprobar('conviven los dos planes en la misma línea', conserva,
              str(distribuciones(lineas_base)))
    apuntes = AnalyticLine.search([('move_line_id', 'in', lineas_base.ids)])
    comprobar('sigue habiendo un solo apunte por línea, con los dos planes',
              len(apuntes) == len(lineas_base)
              and all(a.account_id and a[plan_depto._column_name()]
                      for a in apuntes))

with Escenario(env, '5. Cambiar solo el proyecto deja el departamento en su sitio'):
    asignar(env, lineas_base, cuentas_proyecto[0], [plan_proyecto])
    asignar(env, lineas_base, cuenta_depto, [plan_depto])
    asignar(env, lineas_base, cuentas_proyecto[1], [plan_proyecto])
    comprobar('el proyecto cambió y el departamento se mantuvo',
              todas_tienen(lineas_base,
                           presentes=[cuentas_proyecto[1], cuenta_depto],
                           ausentes=[cuentas_proyecto[0]]),
              str(distribuciones(lineas_base)))

with Escenario(env, '6. Quitar un plan no se lleva por delante el otro'):
    asignar(env, lineas_base, cuentas_proyecto[0] | cuenta_depto,
            [plan_proyecto, plan_depto])
    asignar(env, lineas_base, Analytic.browse(), [plan_proyecto])
    comprobar('se fue el proyecto y quedó el departamento',
              todas_tienen(lineas_base, presentes=[cuenta_depto],
                           ausentes=[cuentas_proyecto[0]]),
              str(distribuciones(lineas_base)))

# ─────────────────────── 7. la trampa de no usar __update__ ───────────────

with Escenario(env, '7. Sin la clave de control se reemplaza todo (la trampa)'):
    asignar(env, lineas_base, cuentas_proyecto[0] | cuenta_depto,
            [plan_proyecto, plan_depto])
    lineas_base.write({'analytic_distribution': {str(cuentas_proyecto[1].id): 100.0}})
    env.flush_all()
    comprobar('escribir sin __update__ borra el resto de planes',
              todas_tienen(lineas_base, presentes=[cuentas_proyecto[1]],
                           ausentes=[cuenta_depto]),
              'comportamiento del core, documentado: %s'
              % str(distribuciones(lineas_base)))

# ───────────────────────── 8. compañía incompatible ───────────────────────

with Escenario(env, '8. Cuenta analítica de otra compañía'):
    # El core no lo impide: no hay restricción de compañía al imputar una
    # cuenta analítica a una línea de otra compañía. El apunte analítico se
    # crea con la compañía de la factura, no con la de la cuenta. Esta prueba
    # documenta ese comportamiento para que nadie dé por hecho lo contrario;
    # si se quisiera impedir, tendría que ser una regla propia.
    ajenas = Move.search([('move_type', '=', 'in_invoice'), ('state', '=', 'posted'),
                          ('company_id', '!=', compania.id)], limit=1)
    lineas_ajenas = MoveLine.search([('move_id', 'in', ajenas.ids),
                                     ('display_type', '=', 'product')], limit=2)
    if not lineas_ajenas or not cuenta_depto.company_id:
        comprobar('hay datos para probarlo', False,
                  'no hay facturas de otra compañía o la cuenta no tiene compañía')
    else:
        fallo = ''
        try:
            asignar(env, lineas_ajenas, cuenta_depto, [plan_depto])
        except Exception as err:
            fallo = '%s: %s' % (type(err).__name__, err)
        comprobar('el core lo permite, sin error', not fallo, fallo or 'sin error')
        apuntes = AnalyticLine.search([('move_line_id', 'in', lineas_ajenas.ids)])
        comprobar('el apunte se guarda con la compañía de la factura',
                  apuntes and all(a.company_id == ajenas.company_id for a in apuntes),
                  'cuenta de «%s» sobre factura de «%s»'
                  % (cuenta_depto.company_id.display_name,
                     ajenas.company_id.display_name))
        print('       Nada lo impide, así que conviene decidir si las cuentas de')
        print('       departamento deben ir sin compañía para servir a las 7.')

# ──────────────────────────── 9. borrador ─────────────────────────────────

with Escenario(env, '9. Factura en borrador'):
    borrador = Move.search([('move_type', '=', 'in_invoice'), ('state', '=', 'draft')],
                           limit=1)
    lineas_b = MoveLine.search([('move_id', 'in', borrador.ids),
                                ('display_type', '=', 'product')], limit=2)
    if not lineas_b:
        comprobar('hay una factura en borrador para probar', False, 'no hay ninguna')
    else:
        asignar(env, lineas_b, cuentas_proyecto[0], [plan_proyecto])
        comprobar('la distribución se guarda igual',
                  all(l.analytic_distribution for l in lineas_b))
        comprobar('en borrador no se crean apuntes analíticos todavía',
                  not AnalyticLine.search_count([('move_line_id', 'in', lineas_b.ids)]),
                  'aparecen al contabilizar')

# ────────────────────────── 10. nota de crédito ───────────────────────────

with Escenario(env, '10. Nota de crédito: el importe analítico va en negativo'):
    rectificativa = Move.search([('move_type', '=', 'out_refund'),
                                 ('state', '=', 'posted')], limit=1)
    lineas_r = MoveLine.search([('move_id', 'in', rectificativa.ids),
                                ('display_type', '=', 'product')], limit=1)
    venta = MoveLine.search([('move_id.move_type', '=', 'out_invoice'),
                             ('move_id.state', '=', 'posted'),
                             ('display_type', '=', 'product')], limit=1)
    if not lineas_r or not venta:
        comprobar('hay una nota de crédito para probar', False, 'no hay ninguna')
    else:
        asignar(env, lineas_r | venta, cuentas_proyecto[0], [plan_proyecto])
        ap_r = AnalyticLine.search([('move_line_id', 'in', lineas_r.ids)])
        ap_v = AnalyticLine.search([('move_line_id', 'in', venta.ids)])
        comprobar('la venta suma y la devolución resta',
                  ap_v and ap_r and ap_v[0].amount > 0 > ap_r[0].amount,
                  'venta %+.0f / nota %+.0f' % (ap_v[0].amount if ap_v else 0,
                                                ap_r[0].amount if ap_r else 0))
        comprobar('la devolución se clasifica como venta, no como compra',
                  ap_r[0].category == 'invoice' if ap_r else False,
                  'categoría %s' % (ap_r[0].category if ap_r else '?'))

# ───────────────── 11. idempotencia y efecto en comisiones ────────────────

with Escenario(env, '11. Asignar dos veces lo mismo no duplica nada'):
    asignar(env, lineas_base, cuentas_proyecto[0], [plan_proyecto])
    primera = len(AnalyticLine.search([('move_line_id', 'in', lineas_base.ids)]))
    asignar(env, lineas_base, cuentas_proyecto[0], [plan_proyecto])
    segunda = len(AnalyticLine.search([('move_line_id', 'in', lineas_base.ids)]))
    comprobar('el número de apuntes analíticos no crece',
              primera == segunda == len(lineas_base),
              '%s y luego %s' % (primera, segunda))

with Escenario(env, '12. Efecto sobre el margen del proyecto y las comisiones'):
    # Se busca un proyecto que ya tenga costes imputados y una factura de venta
    # que le pertenezca, para medir cómo cambia su margen al meterle más gasto.
    con_costes = AnalyticLine.search([('amount', '<', 0)]).account_id[:1]
    if not con_costes:
        comprobar('hay un proyecto con costes para medir', False, 'ninguno')
    else:
        venta = MoveLine.search([
            ('distribution_analytic_account_ids', 'in', con_costes.ids),
            ('move_id.move_type', '=', 'out_invoice'),
            ('display_type', '=', 'product')], limit=1)
        if not venta:
            comprobar('el proyecto tiene una venta imputada', False, 'ninguna')
        else:
            factura = venta.move_id
            antes = factura._get_project_margin(venta)
            gasto = MoveLine.search([
                ('move_id.move_type', '=', 'in_invoice'),
                ('move_id.state', '=', 'posted'),
                ('display_type', '=', 'product'),
                ('analytic_distribution', '=', False),
                ('move_id.company_id', '=', factura.company_id.id)], limit=1)
            asignar(env, gasto, con_costes, [plan_proyecto])
            despues = factura._get_project_margin(venta)
            comprobar('imputar más gasto baja la base de comisión',
                      despues < antes,
                      'proyecto «%s»: %.0f → %.0f' % (con_costes.display_name,
                                                      antes, despues))
            print('       Es el efecto esperado y hay que saberlo: al repartir')
            print('       la inversión entre más facturas, la base de las que ya')
            print('       estaban baja. Las comisiones no se recalculan solas.')

# ───────────────────────────── 13. volumen ────────────────────────────────

with Escenario(env, '13. Volumen: una tanda del tamaño de una página'):
    muchas = MoveLine.search([('move_id.move_type', '=', 'in_invoice'),
                              ('move_id.state', '=', 'posted'),
                              ('display_type', '=', 'product'),
                              ('move_id.company_id', '=', compania.id)], limit=500)
    inicio = time.time()
    asignar(env, muchas, cuentas_proyecto[0], [plan_proyecto])
    tardanza = time.time() - inicio
    apuntes = AnalyticLine.search([('move_line_id', 'in', muchas.ids)])
    comprobar('todas las líneas quedan imputadas',
              len(apuntes) == len(muchas),
              '%s líneas en %.1f s (%.0f ms por línea)'
              % (len(muchas), tardanza, tardanza * 1000 / max(len(muchas), 1)))
    comprobar('una página entera cabe en un tiempo razonable', tardanza < 60,
              '%.1f s' % tardanza)

# ──────────────────────────────── resumen ─────────────────────────────────

env.cr.rollback()
env.invalidate_all()

print('\n' + '=' * 72)
fallos = [n for n, ok_ in RESULTADOS if not ok_]
print('RESUMEN: %s comprobaciones, %s correctas, %s con fallo'
      % (len(RESULTADOS), len(RESULTADOS) - len(fallos), len(fallos)))
for nombre in fallos:
    print('  FALLA: %s' % nombre)
print('La transacción se deshizo: la base queda como estaba.')
print('=' * 72)
