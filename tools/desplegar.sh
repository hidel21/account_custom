#!/usr/bin/env bash
#
# Despliegue de los módulos propios en producción.
#
#   ./desplegar.sh              # los dos módulos, sobre MyIntelli
#   ./desplegar.sh account_custom
#   ./desplegar.sh --dry-run    # solo dice qué haría
#
# La base es MyIntelli salvo que se indique otra con ODOO_DB=… El odoo.conf de
# este servidor no declara db_name, por eso va escrita en el script; en la
# pantalla se dice siempre de dónde salió, para que no pase desapercibida.
# Las credenciales se leen del propio conf y de ~/.pgpass.
#
# Qué hace, en orden: comprueba el terreno, copia la base y el filestore, trae
# el código, para el servicio, actualiza, y arranca. Si la actualización falla
# devuelve el código al punto anterior y vuelve a arrancar, para no dejar
# producción parada mientras se investiga.
#
# Todo el cuerpo va dentro de main() a propósito: bash lee los scripts a
# trozos, y este se actualiza a sí mismo al hacer «git pull» del repo donde
# vive. Sin la función, cambiar de tamaño a media ejecución le hace saltar a
# una línea equivocada.

set -euo pipefail

CONF="${ODOO_CONF:-/opt/odoo18/config/odoo18.conf}"
PYTHON="${ODOO_PYTHON:-/opt/odoo18/18.0/venv/bin/python3}"
ODOO_BIN="${ODOO_BIN:-/opt/odoo18/18.0/odoo/odoo-bin}"
ADDONS="${ODOO_ADDONS:-/opt/odoo18/18.0/extra-addons}"
BACKUPS="${ODOO_BACKUPS:-/opt/odoo18/backups}"
SERVICIO="${ODOO_SERVICE:-odoo18}"
USUARIO="${ODOO_USER:-ubuntu}"
MODULOS_POR_DEFECTO=(account_custom custom_payroll)

# La base de producción de esta instalación. Va aquí y no adivinada porque el
# odoo.conf del servidor no declara db_name. Se sobreescribe con ODOO_DB, que
# es lo que hay que hacer en cualquier otra máquina.
DB_POR_DEFECTO="${ODOO_DB_DEFAULT:-MyIntelli}"

# %b y no %s: los mensajes llevan saltos de línea propios y con %s salen
# escritos como «\n» en medio del texto.
rojo()  { printf '\033[31m%b\033[0m\n' "$*"; }
verde() { printf '\033[32m%b\033[0m\n' "$*"; }
gris()  { printf '\033[90m%b\033[0m\n' "$*"; }
titulo(){ printf '\n\033[1m── %s ─────────────────────────────\033[0m\n' "$*"; }
morir() { rojo "✗ $*"; exit 1; }

# Lee una clave del odoo.conf. Nunca se escriben aquí la base ni las
# credenciales: se toman de donde ya están, que es la única copia que no puede
# quedarse desactualizada.
conf() {
    # El tr -d '\r' no es adorno: si el fichero se guardó alguna vez desde
    # Windows, cada valor arrastra un retorno de carro. Ese carácter devuelve
    # el cursor al principio de la línea —los mensajes salen pisados unos sobre
    # otros— y viaja dentro del puerto y del host, así que psql falla con un
    # «no puedo conectar» que no explica nada.
    sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$CONF" \
        | head -1 | tr -d '\r' | sed 's/[[:space:]]*$//'
}

main() {
    local dry_run=0 modulos=()
    for arg in "$@"; do
        case "$arg" in
            --dry-run|-n) dry_run=1 ;;
            -h|--help) sed -n '2,20p' "$0" | sed 's/^# \?//'; exit 0 ;;
            -*) morir "opción desconocida: $arg" ;;
            *)  modulos+=("$arg") ;;
        esac
    done
    [ ${#modulos[@]} -eq 0 ] && modulos=("${MODULOS_POR_DEFECTO[@]}")

    # ---------------------------------------------------------------- terreno
    titulo "Comprobaciones previas"

    [ -r "$CONF" ] || morir "no encuentro la configuración en $CONF"

    local db user host port datadir
    # El conf de producción no siempre declara db_name —el nuestro no lo hace—,
    # y esa es justo la variable con la que no se puede improvisar: apuntar a
    # la base equivocada es irreversible. O está escrita, o se pasa a mano.
    db="${ODOO_DB:-$(conf db_name)}"
    local db_origen="ODOO_DB"
    [ -n "${ODOO_DB:-}" ] || db_origen="db_name del odoo.conf"
    if [ -z "$db" ]; then
        db="$DB_POR_DEFECTO"
        db_origen="valor por defecto del script"
    fi
    user=$(conf db_user)
    host=$(conf db_host); port=$(conf db_port); datadir=$(conf data_dir)
    [ -n "$db" ] || morir "no sé sobre qué base trabajar: indique ODOO_DB=…"
    host="${host:-localhost}"; port="${port:-5432}"
    datadir="${datadir:-/opt/odoo18/data}"

    echo "  base de datos : $db  ($user@$host:$port)"
    gris "                  según $db_origen"
    echo "  módulos       : ${modulos[*]}"

    local crons; crons=$(conf max_cron_threads)
    if [ "${crons:-1}" = "0" ]; then
        rojo "  ⚠ max_cron_threads = 0: ninguna acción planificada se ejecutará"
    fi

    # Una caída de SSH a media actualización deja el servicio parado y el
    # trabajo a medias. Ya pasó una vez. Con --dry-run no se exige: no hay nada
    # que dejar a medias, y obligar a abrir una sesión para una consulta de
    # solo lectura invita a saltarse el aviso cuando sí importa.
    if [ "$dry_run" -eq 0 ] && [ -z "${TMUX:-}" ] && [ -z "${STY:-}" ] \
       && [ "${FORZAR_SIN_TMUX:-0}" != "1" ]; then
        rojo "✗ No estás dentro de tmux."
        echo "     tmux new -A -s deploy     # entra o la crea, y relance aquí"
        echo "     (o FORZAR_SIN_TMUX=1 $0 ... si sabes lo que haces)"
        exit 1
    fi

    for m in "${modulos[@]}"; do
        [ -d "$ADDONS/$m/.git" ] || morir "$ADDONS/$m no es un repositorio git"
        local propietario; propietario=$(stat -c %U "$ADDONS/$m/.git")
        [ "$propietario" = "$USUARIO" ] || rojo "  ⚠ $m pertenece a $propietario, no a $USUARIO"
    done

    # -w es esencial: sin él psql pide la contraseña por teclado y el script
    # se queda colgado indefinidamente en lugar de fallar y decir por qué.
    PGCONNECT_TIMEOUT=10 psql -w -h "$host" -p "$port" -U "$user" -d "$db" \
        -Atc 'select 1' >/dev/null 2>&1 || morir \
        "no puedo conectar a $db en $host:$port como $user.
     Añada la línea a ~/.pgpass y déjelo en chmod 600:
       $host:$port:$db:$user:LA_CONTRASEÑA"
    verde "  ✓ conexión a la base, repositorios y tmux"

    # ------------------------------------------------------------ qué cambia
    titulo "Qué va a cambiar"

    local hay_cambios=0
    declare -A ANTERIOR
    for m in "${modulos[@]}"; do
        cd "$ADDONS/$m"
        git fetch -q origin
        ANTERIOR[$m]=$(git rev-parse HEAD)
        local pendientes; pendientes=$(git rev-list --count HEAD..origin/main)
        local v_nueva v_bd
        v_nueva=$(git show origin/main:__manifest__.py \
                  | grep -m1 -oP "['\"]version['\"]\s*:\s*['\"]\K[^'\"]+" || echo '?')
        # La versión que cuenta no es la del fichero sino la que Odoo tiene
        # registrada: si alguien ya trajo el código pero no llegó a actualizar
        # —o el proceso murió a medias— el git está al día y el módulo no.
        v_bd=$(PGCONNECT_TIMEOUT=10 psql -w -h "$host" -p "$port" -U "$user" -d "$db" -Atc \
               "select latest_version from ir_module_module where name='$m'" 2>/dev/null || true)
        v_bd="${v_bd:-no instalado}"

        if [ "$pendientes" -eq 0 ] && [ "$v_bd" = "$v_nueva" ]; then
            gris "  $m  $v_bd  ya está al día"
        else
            local motivo=""
            if [ "$pendientes" -gt 0 ]; then
                local plural="commits"; [ "$pendientes" -eq 1 ] && plural="commit"
                motivo="$pendientes $plural por traer"
            fi
            if [ "$v_bd" != "$v_nueva" ]; then
                [ -n "$motivo" ] && motivo="$motivo; "
                motivo="${motivo}instalada $v_bd"
            fi
            echo "  $m  → $v_nueva  ($motivo)"
            [ "$pendientes" -gt 0 ] && \
                git log --oneline --no-decorate HEAD..origin/main | sed 's/^/      /'
            hay_cambios=1
        fi
    done

    if [ "$hay_cambios" -eq 0 ]; then
        verde "\nNada que desplegar."; exit 0
    fi
    if [ "$dry_run" -eq 1 ]; then
        gris "\n--dry-run: no se ha tocado nada."; exit 0
    fi

    printf '\n¿Continuar? [s/N] '; read -r respuesta
    [[ "$respuesta" =~ ^[sSyY]$ ]] || { gris "Cancelado."; exit 0; }

    # --------------------------------------------------------------- respaldo
    titulo "Copia de seguridad"

    mkdir -p "$BACKUPS"
    local sello dump
    sello=$(date +%Y%m%d_%H%M%S)
    dump="$BACKUPS/pre_deploy_${sello}.dump"
    pg_dump -w -Fc -h "$host" -p "$port" -U "$user" "$db" > "$dump"

    local tam; tam=$(stat -c %s "$dump")
    [ "$tam" -gt 1000000 ] || morir "el dump pesa $tam bytes: algo falló. No sigo."
    echo "  base      $(du -h "$dump" | cut -f1)  $dump"

    if [ -d "$datadir/filestore/$db" ]; then
        local tar="$BACKUPS/filestore_${sello}.tar.gz"
        tar -czf "$tar" -C "$datadir/filestore" "$db" 2>/dev/null \
            || sudo tar -czf "$tar" -C "$datadir/filestore" "$db"
        echo "  filestore $(du -h "$tar" | cut -f1)  $tar"
    else
        rojo "  ⚠ no encuentro el filestore en $datadir/filestore/$db"
    fi
    verde "  ✓ respaldo hecho"

    # ----------------------------------------------------------------- código
    titulo "Traer el código"

    for m in "${modulos[@]}"; do
        cd "$ADDONS/$m"
        git reset --hard -q origin/main
        local v; v=$(grep -m1 -oP "['\"]version['\"]\s*:\s*['\"]\K[^'\"]+" __manifest__.py)
        echo "  $m  $(git rev-parse --short HEAD)  $v"
    done
    verde "  ✓ código actualizado"

    # ------------------------------------------------------------ actualizar
    titulo "Actualizar los módulos"

    local log="/tmp/despliegue_${sello}.log"
    local lista; lista=$(IFS=,; echo "${modulos[*]}")

    sudo service "$SERVICIO" stop
    gris "  servicio parado · actualizando $lista …"

    set +e
    sudo -u "$USUARIO" "$PYTHON" "$ODOO_BIN" -c "$CONF" -d "$db" \
        -u "$lista" --stop-after-init --logfile= > "$log" 2>&1
    local salida=$?
    set -e

    local errores; errores=$(grep -icE 'ERROR|CRITICAL|Traceback' "$log" || true)

    if [ "$salida" -ne 0 ] || [ "$errores" -ne 0 ]; then
        rojo "\n✗ La actualización falló (salida $salida, $errores errores)."
        grep -iE 'ERROR|CRITICAL|Traceback' "$log" | head -8 | sed 's/^/    /'
        rojo "\nDevolviendo el código al punto anterior…"
        for m in "${modulos[@]}"; do
            cd "$ADDONS/$m"
            git reset --hard -q "${ANTERIOR[$m]}"
            echo "  $m → $(git rev-parse --short HEAD)"
        done
        sudo service "$SERVICIO" start
        rojo "\nServicio arrancado con el código anterior. El log está en $log"
        rojo "La base NO se ha restaurado: si quedó tocada, use $dump"
        exit 1
    fi

    grep -q 'Modules loaded' "$log" || morir "el log no dice «Modules loaded»; revise $log"
    verde "  ✓ sin errores · $log"

    # -------------------------------------------------------------- arrancar
    titulo "Arrancar y comprobar"

    sudo service "$SERVICIO" start
    for _ in $(seq 1 20); do
        ss -lntp 2>/dev/null | grep -q python && break
        sleep 1
    done
    sudo service "$SERVICIO" status --no-pager | head -3

    echo
    psql -w -h "$host" -p "$port" -U "$user" -d "$db" -c \
        "select name, state, latest_version from ir_module_module
          where name in ($(printf "'%s'," "${modulos[@]}" | sed 's/,$//')) order by name;"

    verde "\n✓ Despliegue terminado."
    gris  "  respaldo: $dump"
    gris  "  log:      $log"
}

main "$@"
