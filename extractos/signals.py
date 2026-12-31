from django.db.models import Q
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_delete
from django.dispatch import receiver

from .models import Etiqueta, MovimientoBancario


@receiver(pre_delete, sender=MovimientoBancario)
def borrar_reembolsos_en_efectivo(sender, instance, **kwargs):
    """Al borrar un gasto se van con él los reembolsos en efectivo apuntados a mano.

    Solo existían para describir ese gasto: sin él, los 30 € que te dio Juan en
    mano se quedarían sueltos como un ingreso que nunca fue. Los que vienen del
    banco —un Bizum— sí se quedan: son un apunte real, y vuelven a contar como
    lo que diga su categoría.
    """
    MovimientoBancario.objects.filter(reembolsa=instance, manual=True).delete()


def sincronizar_aparte(hogar_id):
    """Pone `aparte` en los movimientos con una etiqueta que va aparte, y en las
    partes de los cobros que la llevan."""
    con_etiqueta = MovimientoBancario.objects.filter(
        hogar_id=hogar_id, etiquetas__aparte=True).values('pk')
    van = Q(pk__in=con_etiqueta) | Q(dividido_de__in=con_etiqueta)
    del_hogar = MovimientoBancario.objects.filter(hogar_id=hogar_id)
    del_hogar.filter(van, aparte=False).update(aparte=True)
    del_hogar.filter(aparte=True).exclude(van).update(aparte=False)


@receiver(m2m_changed, sender=MovimientoBancario.etiquetas.through)
def al_etiquetar(sender, instance, action, **kwargs):
    if action in ('post_add', 'post_remove', 'post_clear'):
        sincronizar_aparte(instance.hogar_id)


@receiver([post_save, post_delete], sender=Etiqueta)
def al_cambiar_etiqueta(sender, instance, created=False, **kwargs):
    if not created:   # recién creada no la lleva nadie
        sincronizar_aparte(instance.hogar_id)
