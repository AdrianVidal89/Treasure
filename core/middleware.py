"""El rol «Solo lectura» no puede cambiar los datos del hogar.

El rol existía en el selector de usuarios, pero solo lo respetaba el asistente
de IA: cualquiera con ese rol podía borrar un fondo o cambiar un sueldo desde
las pantallas normales. Se comprueba aquí, en un único sitio, para que una
vista nueva quede protegida sin tener que acordarse de ella.
"""

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme

METODOS_LECTURA = {'GET', 'HEAD', 'OPTIONS', 'TRACE'}

# Lo que un usuario de solo lectura sí puede enviar: cosas suyas (sesión,
# perfil, tema, avisos), nunca del hogar.
RUTAS_PROPIAS = {
    'login', 'logout', 'register', 'editar_perfil',
    'api_cambiar_tema', 'api_descartar_notificacion', 'api_descartar_todas',
}
# Hablar con el asistente. Sus propuestas de escritura ya comprueban el rol.
RUTAS_CHAT = {
    'api_crear_conversacion', 'api_mensajes', 'api_cambiar_agente', 'api_rechazar_accion',
}

MENSAJE = 'Tu usuario es de solo lectura: puedes consultarlo todo, pero no cambiar nada.'


def _permitida(ruta):
    if ruta is None:
        return False
    if ruta.namespace == 'asistente_ia':
        return ruta.url_name in RUTAS_CHAT
    return not ruta.namespace and ruta.url_name in RUTAS_PROPIAS


class SoloLecturaMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.method in METODOS_LECTURA or not request.user.is_authenticated:
            return None
        if request.user.is_superuser:
            return None
        profile = getattr(request.user, 'userprofile', None)
        if not profile or not profile.es_viewer or _permitida(request.resolver_match):
            return None

        quiere_json = (
            request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or 'application/json' in request.headers.get('Accept', '')
            or request.content_type == 'application/json'
        )
        if quiere_json:
            return JsonResponse({'ok': False, 'error': MENSAJE}, status=403)
        messages.error(request, MENSAJE)
        volver = request.META.get('HTTP_REFERER', '')
        if url_has_allowed_host_and_scheme(volver, allowed_hosts={request.get_host()}):
            return redirect(volver)
        return redirect('dashboard')
