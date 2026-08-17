# account_custom — Desarrollos contables de Intelli Next

Módulo contenedor de las personalizaciones contables. **Todo se implementa por
herencia**: no se modifica ningún fichero de `intelli_commision` ni de ningún otro
módulo custom.

> El nombre técnico es `account_custom`, no `account-custom`: Odoo exige que el
> nombre del módulo sea un identificador Python válido y los guiones no lo son.

## Contenido: desglose de comisiones por concepto

### El problema

`intelli_commision` calcula la comisión recorriendo las reglas de cada producto
(`product.commission.line`), pero **solo persiste el importe final sumado**. La
base sobre la que se calculó, el porcentaje aplicado y la regla que originó cada
importe se descartan en `_update_commission_lines`. Por eso la pestaña Comisiones
mostraba una sola cifra sin explicar de dónde salía, y el detalle se llevaba en
una hoja de cálculo aparte.

### Lo que añade

| Elemento | Qué aporta |
|---|---|
| `invoice.commission.detail` | Una fila por (empleado × línea de factura × regla): concepto, base, método, %, importe |
| `commission.parameter.concept` | Concepto normalizado, separado del nombre libre donde hoy conviven concepto y tarifa |
| `invoice.commission.line.commission_base` | La base total sobre la que se calcula, en el Reporte de Comisiones |
| `invoice.commission.line.effective_percentage` | Comisión ÷ base, para auditar de un vistazo |
| `invoice.commission.line.concept_summary` | Conceptos de la línea, filtrable y agrupable |
| `period_month` / `period_year` | Periodo que se liquida, para licenciamiento. Se rellena a mano en la factura |
| Menú *Comisiones por Concepto* | Lista plana equivalente a la hoja de cálculo, exportable |

### Dónde se ve

- **Factura → pestaña Comisiones**: arriba, los campos de periodo; en la lista de
  empleados, las columnas Concepto / Base / % Efectivo; debajo, la sección
  **Desglose por concepto** con la tabla plana.
- **Empleados → Informes → Comisiones por Concepto**: el reporte que sustituye al
  Excel.
- **Empleados → Informes → Reporte de Comisiones**: columnas nuevas de base,
  porcentaje efectivo, concepto y periodo.
- **Nómina → Configuración → Commission Parameters**: el concepto de cada
  parámetro.

## Cómo captura el detalle sin tocar el módulo original

`compute_commision_invoice` siembra una lista mutable en el contexto;
`_distribute_commission` **llama a `super()` para todo el cálculo monetario** y
solo anota en esa lista qué base y qué porcentaje se usaron;
`_update_commission_lines` regenera el desglose después de que el original haya
escrito los importes.

No se puede usar un atributo de instancia sobre el recordset porque `BaseModel`
declara `__slots__ = ['env', '_ids', '_prefetch_ids']`. El contexto sí propaga a
todas las llamadas anidadas, que se hacen sobre el mismo `self`.

**Consecuencia importante:** los importes de comisión los sigue calculando
íntegramente `intelli_commision`. Este módulo no altera ni un céntimo.

## Clasificación de los parámetros

Los 17 parámetros existentes los creó la usuaria desde la interfaz, así que no
tienen XML ID y no se pueden referenciar desde un fichero de datos. El
`post_init_hook` los clasifica por palabra clave sobre el nombre. Es idempotente:
solo toca los que aún no tienen concepto, de modo que una reinstalación no pisa
correcciones manuales.

Resultado de la instalación: 17 de 17 clasificados, ninguno como «Otro».

| Concepto | Parámetros |
|---|---|
| `licenciamiento` | 4 |
| `hardware` | 5 |
| `instalacion` | 2 |
| `soporte` | 2 |
| `desarrollo` | 2 |
| `licitaciones` | 2 |
| `renting` | 0 — concepto creado, sin tarifas configuradas todavía |

## ⚠️ Antes de recalcular comisiones antiguas

Las **534 líneas de comisión existentes no tienen desglose**: los datos nunca se
guardaron y no son reconstruibles. Solo lo tendrá lo que se recalcule.

Pero **recalcular una factura antigua puede cambiar su importe**, y no por culpa
de este módulo. El cálculo original aplica siempre las tarifas *actuales* de los
productos. Verificado sobre FV2430 (factura de 2026-05-12): al recalcular hoy, la
comisión de una empleada pasa de 56.429 a 56.970 (+541), porque las reglas de sus
productos se modificaron el 2026-07-30, después de la factura. Los dos recálculos
seguidos dan idéntico resultado, así que el cálculo es determinista: lo que
cambió son las tarifas.

**Recomendación:** recalcular solo facturas cuyas comisiones aún no se hayan
pagado, o comparar el importe antes y después. El módulo original ya oculta el
botón *Compute* cuando el estado es «Pagada», pero **no** cuando es «Calculada» y
ya está enganchada a una nómina.

## Verificación realizada

Instalación limpia sobre `OV18_INTELLIDM` (193 módulos), sin errores ni warnings.
Pruebas sobre FV2430 (11 líneas de comisión, 18 filas de desglose), con rollback:

- El desglose se genera y **cuadra**: la suma de las filas iguala el importe de
  cada línea de comisión, sin descuadres.
- **base × % = importe** en todas las filas de porcentaje.
- El reparto entre empleados (`employee_divisible`) divide base e importe con el
  mismo criterio, de modo que la aritmética sigue cuadrando por empleado.
- Recalcular **no duplica** el desglose (se regenera entero).
- El periodo escrito en la factura se propaga a las líneas y al desglose.
- Las 534 líneas históricas siguen intactas.
- Las 7 vistas renderizan y los 6 campos nuevos aparecen en el formulario de
  factura.

## Pendiente

- **Tarifas de renting**: el concepto está creado, pero no hay
  `product.commission.line` con porcentajes de renting. Hay que darlas de alta en
  la pestaña Comisiones de cada producto.
- **Parámetros duplicados**: conviven «Hardware Utilidad 0-20M» y «Hardware
  Utilidad 0-20M 6%», y tres variantes de «Licenciamiento Software Año 1». Ahora
  se pueden archivar con el campo *Activo* sin romper el histórico, pero hay que
  decidir cuál se queda.
