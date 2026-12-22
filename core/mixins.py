from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from functools import wraps


class HogarRequiredMixin(LoginRequiredMixin):
    """Verifica que el usuario pertenece a un hogar.

    El permiso se comprueba ANTES de llamar a la vista: hacerlo después
    enseñaba el error cuando el cambio ya estaba guardado."""

    def comprobar_permiso(self, profile):
        if not profile or not profile.hogar:
            raise PermissionDenied("No perteneces a ningún hogar.")

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.comprobar_permiso(getattr(request.user, 'userprofile', None))
        return super().dispatch(request, *args, **kwargs)


class AdminRequiredMixin(HogarRequiredMixin):
    """Verifica que el usuario es admin de su hogar."""

    def comprobar_permiso(self, profile):
        super().comprobar_permiso(profile)
        if not profile.es_admin:
            raise PermissionDenied("Necesitas ser administrador para acceder.")


class ViewerBlockedMixin(HogarRequiredMixin):
    """Bloquea acceso a viewers (solo lectura)."""

    def comprobar_permiso(self, profile):
        super().comprobar_permiso(profile)
        if profile.es_viewer:
            raise PermissionDenied("No tienes permisos para realizar esta acción.")


def hogar_required(view_func):
    """Decorador equivalente a HogarRequiredMixin para vistas de función."""
    @login_required
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        profile = getattr(request.user, 'userprofile', None)
        if not profile or not profile.hogar:
            raise PermissionDenied("No perteneces a ningún hogar.")
        return view_func(request, *args, **kwargs)
    return wrapper
