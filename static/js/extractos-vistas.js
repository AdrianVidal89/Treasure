/* Cambiar entre Cómo vamos, Movimientos y Análisis sin recargar. Se abre en
   Cómo vamos; dentro de la misma visita recuerda dónde estabas, para no perder
   el sitio al recargar. Un enlace manda (#analisis o el id de un bloque). */
(function () {
    var botones = document.querySelectorAll('.ext-vista-btn');
    var vistas = document.querySelectorAll('.ext-vista');
    if (!botones.length) return;
    function mostrar(nombre, guardar) {
        botones.forEach(function (b) { b.setAttribute('aria-selected', b.dataset.vista === nombre ? 'true' : 'false'); });
        vistas.forEach(function (v) { v.hidden = v.dataset.vista !== nombre; });
        if (guardar) { try { sessionStorage.setItem('treasure_ext_vista', nombre); } catch (e) {} }
        var barra = document.querySelector('.ext-bar');
        if (barra) barra.classList.toggle('solo-periodo', nombre === 'como');
        if (nombre === 'analisis') window.dispatchEvent(new Event('resize'));
    }
    botones.forEach(function (b) {
        b.addEventListener('click', function () { mostrar(b.dataset.vista, true); });
    });
    var hay = function (n) { return !!document.querySelector('.ext-vista-btn[data-vista="' + n + '"]'); };
    var inicial = hay('como') ? 'como' : 'movimientos';
    try {
        var ultima = sessionStorage.getItem('treasure_ext_vista');
        if (ultima && hay(ultima)) inicial = ultima;
    } catch (e) {}
    var h = location.hash.slice(1);
    if (/^[a-z]+$/.test(h) && hay(h)) inicial = h;
    else if (h) {
        var dest = document.getElementById(h);
        var caja = dest && dest.closest('.ext-vista');
        if (caja) inicial = caja.dataset.vista;
    }
    mostrar(inicial, false);
})();

/* «⋯» de cada fila: abre y cierra sus acciones (para el dedo). */
document.addEventListener('click', function (e) {
    var b = e.target.closest('.ext-mas');
    if (!b) return;
    var fila = b.closest('.ext-mov');
    var abierta = fila.classList.toggle('abierta');
    b.setAttribute('aria-expanded', abierta ? 'true' : 'false');
});
