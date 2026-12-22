"""Leer con cuidado lo que llega en la URL.

Un año o una dirección de vuelta los puede escribir cualquiera a mano: aquí se
convierten en algo con lo que el resto del código puede trabajar sin romperse.
"""

import datetime

from django.utils.http import url_has_allowed_host_and_scheme

# Fuera de este rango no hay finanzas que enseñar, y un año como 99999 revienta
# al construir fechas con él.
ANIO_MIN, ANIO_MAX = 1970, 2150


def anio_valido(valor, defecto=None):
    """El año escrito en la URL, o `defecto` (el actual) si no es un año."""
    if defecto is None:
        defecto = datetime.date.today().year
    try:
        anio = int(valor)
    except (TypeError, ValueError):
        return defecto
    return anio if ANIO_MIN <= anio <= ANIO_MAX else defecto


def destino_seguro(request, destino, defecto):
    """`destino` solo si es una página de esta misma aplicación.

    Sin esto, un formulario manipulado podría mandar al usuario, recién salido
    de una pantalla de confianza, a cualquier otra web."""
    if destino and url_has_allowed_host_and_scheme(
        destino, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        return destino
    return str(defecto)
