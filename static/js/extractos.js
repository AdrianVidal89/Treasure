/* El panel de Extractos (templates/extractos/_panel.html). Lo que depende del
   hogar —direcciones y etiquetas— llega en window.EXTRACTOS_CFG. */
var CFG = window.EXTRACTOS_CFG || {};

(function () {
    function getCsrf() {
        var m = document.cookie.match(/csrftoken=([^;]+)/);
        return m ? m[1] : '';
    }
    function euro(v) {
        var texto = Number(v).toLocaleString('es-ES', {useGrouping: 'always', minimumFractionDigits:2, maximumFractionDigits:2}) + ' €';
        return Number(v) > 0 ? '+' + texto : texto;
    }

    /* ---- Donut de categorías ---- */
    var donutData = JSON.parse(document.getElementById('ext-donut-data').textContent);
    var svg = document.getElementById('ext-donut');
    if (svg && donutData.length) {
        var NS = 'http://www.w3.org/2000/svg';
        var cx = 100, cy = 100, r = 74, grosor = 24;
        var ang = -Math.PI / 2;
        var total = donutData.reduce(function(s, d){ return s + d.pct; }, 0) || 100;
        donutData.forEach(function(d) {
            var frac = d.pct / total;
            var a2 = ang + frac * Math.PI * 2;
            var a2c = (frac >= 0.9999) ? ang + Math.PI * 1.9999 : a2;
            var x1 = cx + r * Math.cos(ang), y1 = cy + r * Math.sin(ang);
            var x2 = cx + r * Math.cos(a2c), y2 = cy + r * Math.sin(a2c);
            var large = (a2c - ang) > Math.PI ? 1 : 0;
            var path = document.createElementNS(NS, 'path');
            path.setAttribute('d', 'M' + x1.toFixed(2) + ',' + y1.toFixed(2) +
                ' A' + r + ',' + r + ' 0 ' + large + ' 1 ' + x2.toFixed(2) + ',' + y2.toFixed(2));
            path.setAttribute('fill', 'none');
            path.setAttribute('stroke', d.color);
            path.setAttribute('stroke-width', grosor);
            path.setAttribute('stroke-linecap', 'butt');
            var t = document.createElementNS(NS, 'title');
            t.textContent = d.nombre + ': ' + Math.round(d.importe).toLocaleString('es-ES', {useGrouping: 'always'}) + ' € (' + d.pct + '%)';
            path.appendChild(t);
            svg.appendChild(path);
            ang = a2;
        });
    }

    /* ---- Ritmo del mes ----
       Se dibuja al ancho real del contenedor (y se redibuja al cambiarlo) para
       que el texto de los ejes no se estire con el viewBox. */
    var ritmoEl = document.getElementById('ext-ritmo-data');
    var ritmoSvg = document.getElementById('ext-ritmo');
    if (ritmoEl && ritmoSvg) {
        var R = JSON.parse(ritmoEl.textContent);
        var caja = document.getElementById('ext-ritmo-graf');
        var tip = document.getElementById('ext-ritmo-tip');
        var NSr = 'http://www.w3.org/2000/svg';
        function eur0(v) {
            var n = Math.round(Math.abs(v)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
            return (v < 0 ? '−' : '') + n + ' €';
        }
        function el(tag, attrs, padre) {
            var e = document.createElementNS(NSr, tag);
            for (var k in attrs) e.setAttribute(k, attrs[k]);
            (padre || ritmoSvg).appendChild(e);
            return e;
        }
        function pasoBonito(max) {
            var bruto = max / 4, mag = Math.pow(10, Math.floor(Math.log10(bruto)));
            var n = bruto / mag;
            return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * mag;
        }
        function dibujarRitmo() {
            while (ritmoSvg.firstChild) ritmoSvg.removeChild(ritmoSvg.firstChild);
            var W = caja.clientWidth, H = caja.clientHeight;
            if (!W || !H) return;
            ritmoSvg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
            var m = {t: 10, r: 12, b: 22, l: 48};
            var iw = W - m.l - m.r, ih = H - m.t - m.b;
            var maxV = Math.max(R.tope, Math.max.apply(null, R.real),
                                R.proyeccion ? Math.max.apply(null, R.proyeccion) : 0) * 1.06 || 1;
            var paso = pasoBonito(maxV);
            maxV = Math.ceil(maxV / paso) * paso;
            function x(d) { return m.l + d / R.dias * iw; }
            function y(v) { return m.t + ih - v / maxV * ih; }

            for (var v = 0; v <= maxV + 0.01; v += paso) {
                el('line', {x1: m.l, x2: m.l + iw, y1: y(v), y2: y(v), 'class': 'rejilla'});
                var t = el('text', {x: m.l - 6, y: y(v) + 3.5, 'text-anchor': 'end', 'class': 'eje'});
                t.textContent = v >= 1000 ? (v / 1000).toLocaleString('es-ES', {useGrouping: 'always'}) + 'k' : Math.round(v);
            }
            var marcas = [1, 5, 10, 15, 20, 25, R.dias];
            marcas.forEach(function (d) {
                var t = el('text', {x: x(d), y: H - 6, 'text-anchor': 'middle', 'class': 'eje'});
                t.textContent = d;
            });

            // La brecha entre lo que llevas y lo esperado, tramo a tramo. Donde
            // las líneas se cruzan, el tramo se parte en el cruce.
            for (var d = 0; d < R.real.length - 1; d++) {
                var a = R.real[d] - R.esperado[d], b = R.real[d + 1] - R.esperado[d + 1];
                var trozos = [];
                if ((a >= 0) === (b >= 0)) trozos.push([d, d + 1, a + b > 0]);
                else {
                    var c = d + a / (a - b);
                    trozos.push([d, c, a > 0], [c, d + 1, b > 0]);
                }
                trozos.forEach(function (tr) {
                    if (Math.abs(R.real[d] - R.esperado[d]) < 0.5 && Math.abs(R.real[d + 1] - R.esperado[d + 1]) < 0.5) return;
                    function interp(serie, u) {
                        var i = Math.floor(u), f = u - i;
                        return i >= serie.length - 1 ? serie[serie.length - 1] : serie[i] + (serie[i + 1] - serie[i]) * f;
                    }
                    var p = [[tr[0], interp(R.real, tr[0])], [tr[1], interp(R.real, tr[1])],
                             [tr[1], interp(R.esperado, tr[1])], [tr[0], interp(R.esperado, tr[0])]];
                    el('polygon', {
                        points: p.map(function (q) { return x(q[0]).toFixed(1) + ',' + y(q[1]).toFixed(1); }).join(' '),
                        'class': 'hueco ' + (tr[2] ? 'mal' : 'bien'),
                    });
                });
            }

            el('line', {x1: m.l, x2: m.l + iw, y1: y(R.tope), y2: y(R.tope), 'class': 'tope'});
            var tl = el('text', {x: m.l + 4, y: y(R.tope) - 5, 'class': 'tope-lbl'});
            tl.textContent = 'presupuesto ' + eur0(R.tope);

            function linea(serie, desde, cls) {
                el('path', {
                    d: serie.map(function (v, i) {
                        return (i ? 'L' : 'M') + x(desde + i).toFixed(1) + ',' + y(v).toFixed(1);
                    }).join(' '),
                    'class': cls,
                });
            }
            linea(R.esperado, 0, 'esperado');
            if (R.proyeccion) linea(R.proyeccion, R.hoy, 'proy');
            linea(R.real, 0, 'real');
            if (R.en_curso) {
                el('line', {x1: x(R.hoy), x2: x(R.hoy), y1: m.t, y2: m.t + ih, 'class': 'hoy'});
                el('circle', {cx: x(R.hoy), cy: y(R.real[R.hoy]), r: 4.5, 'class': 'punto'});
            }

            // Cursor y tooltip: el día bajo el dedo, con lo que llevabas y lo
            // que tocaba ese día.
            var cursor = el('line', {y1: m.t, y2: m.t + ih, 'class': 'cursor', visibility: 'hidden'});
            var ptR = el('circle', {r: 4, 'class': 'cursor-pt', visibility: 'hidden', style: 'fill:var(--text-color)'});
            var ptE = el('circle', {r: 3.5, 'class': 'cursor-pt', visibility: 'hidden', style: 'fill:var(--muted)'});
            var capa = el('rect', {x: m.l, y: 0, width: iw, height: H, fill: 'transparent'});
            function mover(ev) {
                var caj = ritmoSvg.getBoundingClientRect();
                var px = (ev.touches ? ev.touches[0].clientX : ev.clientX) - caj.left;
                var d = Math.max(1, Math.min(R.dias, Math.round((px - m.l) / iw * R.dias)));
                var cx = x(d);
                cursor.setAttribute('x1', cx); cursor.setAttribute('x2', cx);
                cursor.setAttribute('visibility', 'visible');
                ptE.setAttribute('cx', cx); ptE.setAttribute('cy', y(R.esperado[d]));
                ptE.setAttribute('visibility', 'visible');
                var html = '<b>Día ' + d + '</b>';
                if (d < R.real.length) {
                    var dif = R.real[d] - R.esperado[d];
                    ptR.setAttribute('cx', cx); ptR.setAttribute('cy', y(R.real[d]));
                    ptR.setAttribute('visibility', 'visible');
                    html += '<br>llevas <b>' + eur0(R.real[d]) + '</b>' +
                            '<br>tocaba <b>' + eur0(R.esperado[d]) + '</b>' +
                            '<br>' + (Math.abs(dif) < 1 ? 'justo en el ritmo' :
                                      (dif > 0 ? eur0(dif) + ' por encima' : eur0(-dif) + ' por debajo'));
                } else {
                    ptR.setAttribute('visibility', 'hidden');
                    html += '<br>tocaría <b>' + eur0(R.esperado[d]) + '</b>';
                    if (R.proyeccion) html += '<br>al ritmo de siempre <b>' + eur0(R.proyeccion[d - R.hoy]) + '</b>';
                }
                tip.innerHTML = html;
                tip.hidden = false;
                var izq = cx + 12;
                if (izq + tip.offsetWidth > W) izq = cx - 12 - tip.offsetWidth;
                tip.style.left = izq + 'px';
            }
            function salir() {
                [cursor, ptR, ptE].forEach(function (e) { e.setAttribute('visibility', 'hidden'); });
                tip.hidden = true;
            }
            capa.addEventListener('mousemove', mover);
            capa.addEventListener('touchstart', mover, {passive: true});
            capa.addEventListener('touchmove', mover, {passive: true});
            capa.addEventListener('mouseleave', salir);
            capa.addEventListener('touchend', salir);
        }
        dibujarRitmo();
        if (window.ResizeObserver) new ResizeObserver(dibujarRitmo).observe(caja);
    }

    /* ---- Barras ingresos vs gastos ---- */
    var kpiEl = document.getElementById('ext-kpi-data');
    var ing = Math.abs(parseFloat(kpiEl ? kpiEl.dataset.ing : '0') || 0);
    var gas = Math.abs(parseFloat(kpiEl ? kpiEl.dataset.gas : '0') || 0);
    var maxIG = Math.max(ing, gas, 1);
    var bIng = document.getElementById('barra-ingresos');
    var bGas = document.getElementById('barra-gastos');
    if (bIng) setTimeout(function(){ bIng.style.width = (ing / maxIG * 100) + '%'; }, 60);
    if (bGas) setTimeout(function(){ bGas.style.width = (gas / maxIG * 100) + '%'; }, 60);

    /* ---- Edición en línea ---- */
    var URL_ACT = "/extractos/movimiento/__ID__/actualizar/";
    var URL_DEL = "/extractos/movimiento/__ID__/eliminar/";

    /* Un mismo movimiento puede estar pintado DOS veces a la vez: en el listado
       y dentro del modal de su categoría. Todo lo que toca una fila tiene que
       tocar las dos, o el modal y la lista se contradicen en pantalla. */
    function filasDe(movId) {
        return Array.prototype.slice.call(
            document.querySelectorAll('.ext-mov[data-mov-id="' + movId + '"]'));
    }
    function filaDe(movId) {
        return filasDe(movId)[0];
    }
    function destacar(movId) {
        filasDe(movId).forEach(function(fila) {
            fila.classList.add('ext-guardada');
            setTimeout(function(){ fila.classList.remove('ext-guardada'); }, 900);
        });
    }

    function guardar(movId, campo, valor, onOk) {
        var body = new URLSearchParams();
        body.set(campo, valor);
        fetch(URL_ACT.replace('__ID__', movId), {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function(r){ return r.json(); }).then(function(data){
            if (!data.ok) return;
            destacar(movId);
            if (onOk) onOk(data);
        }).catch(function(){});
    }

    /* ---- Aprender del comercio ----
       Aplicar y recordar son dos decisiones distintas y se preguntan por
       separado: primero hasta dónde llega el cambio (solo este, el mes que se
       está revisando o todo el histórico) y, una vez aplicado, si además debe
       quedarse como regla para las próximas importaciones. */
    var URL_APRENDER = CFG.URL_APRENDER;

    function quitarAviso() {
        var previo = document.querySelector('.ext-sugerencia');
        if (previo) previo.remove();
    }

    function plural(n, singular, plural_) {
        return n + ' ' + (n === 1 ? singular : plural_);
    }

    function pedir(datos) {
        var body = new URLSearchParams();
        Object.keys(datos).forEach(function(k){ body.set(k, datos[k]); });
        return fetch(URL_APRENDER, {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function(r){ return r.json(); });
    }

    function mostrarSugerencia(fila, sug) {
        quitarAviso();
        var aviso = document.createElement('div');
        aviso.className = 'ext-sugerencia';

        var texto = document.createElement('span');
        texto.className = 'ext-sugerencia-texto';
        texto.textContent = 'Hay ' + plural(sug.n_similares, 'movimiento más', 'movimientos más') +
            ' de «' + sug.patron + '»' +
            (sug.n_ya_clasificados ? ' (' + sug.n_ya_clasificados + ' con otra categoría)' : '') +
            '. ¿Aplicar «' + sug.categoria + '» también a ellos?';

        var acciones = document.createElement('span');
        acciones.className = 'ext-sugerencia-btns';

        function boton(clase, etiqueta, titulo) {
            var b = document.createElement('button');
            b.type = 'button';
            b.className = 'btn ' + clase + ' btn-sm';
            b.textContent = etiqueta;
            if (titulo) b.title = titulo;
            acciones.appendChild(b);
            return b;
        }

        /* Segundo paso: ya se ha aplicado, ahora se pregunta si se recuerda. */
        function preguntarRegla(aplicados) {
            acciones.innerHTML = '';
            texto.textContent = 'Listo: ' + plural(aplicados, 'movimiento', 'movimientos') +
                ' de «' + sug.patron + '» ' + (aplicados === 1 ? 'es' : 'son') + ' ahora «' + sug.categoria +
                '». ¿Quieres que se clasifique siempre así, también en lo que importes a partir de ahora?';

            var si = boton('btn-primary', 'Sí, recordarlo');
            var no = boton('btn-ghost', 'No, solo esta vez');

            si.addEventListener('click', function() {
                si.disabled = true;
                pedir({
                    patron: sug.patron, categoria_id: sug.categoria_id, accion: 'solo_regla'
                }).then(function(data) {
                    if (!data.ok) { si.disabled = false; return; }
                    texto.textContent = 'Hecho: «' + sug.patron + '» será «' + sug.categoria + '» a partir de ahora. Recargando…';
                    acciones.remove();
                    setTimeout(function(){ window.location.reload(); }, 800);
                }).catch(function(){ si.disabled = false; });
            });
            no.addEventListener('click', function(){ window.location.reload(); });
        }

        function aplicar(boton_, ambito) {
            boton_.disabled = true;
            var datos = {
                patron: sug.patron, categoria_id: sug.categoria_id,
                incluir_categorizados: '1', ambito: ambito, recordar: '0'
            };
            if (ambito === 'mes') { datos.anio = sug.anio; datos.mes = sug.mes; }
            pedir(datos).then(function(data) {
                if (!data.ok) { boton_.disabled = false; return; }
                if (sug.ya_hay_regla) {
                    texto.textContent = data.aplicados + ' movimiento(s) categorizados como «' + data.categoria + '». Recargando…';
                    acciones.remove();
                    setTimeout(function(){ window.location.reload(); }, 800);
                } else {
                    preguntarRegla(data.aplicados);
                }
            }).catch(function(){ boton_.disabled = false; });
        }

        if (sug.n_mes) {
            var soloMes = boton('btn-secondary', 'Solo ' + sug.etiqueta_mes + ' (' + sug.n_mes + ')',
                                'Cambia únicamente los de ese mes.');
            soloMes.addEventListener('click', function(){ aplicar(soloMes, 'mes'); });
        }
        var todos = boton('btn-primary', 'Todos (' + sug.n_similares + ')', 'Cambia todo el histórico de este comercio.');
        todos.addEventListener('click', function(){ aplicar(todos, 'todos'); });
        var nunca = boton('btn-ghost', 'Solo este');
        nunca.addEventListener('click', quitarAviso);

        aviso.appendChild(texto);
        aviso.appendChild(acciones);
        fila.parentNode.insertBefore(aviso, fila.nextSibling);
    }

    /* Todos los gestos de una fila van DELEGADOS en el documento, no atados a
       cada elemento al cargar: las filas también se pintan dentro del modal
       después, y con `querySelectorAll` al arrancar aquellas nacían muertas. */
    document.addEventListener('change', function(e) {
        var sel = e.target.closest('.ext-cat-select');
        if (!sel) return;
        quitarAviso();
        var movId = sel.dataset.movId;
        var fila = sel.closest('.ext-mov');

        if (sel.value === '__repartir__') {
            /* Se vuelve a dejar como estaba: la categoría de verdad la deciden
               las partes, y si se cierra el diálogo sin guardar nada tiene que
               quedar lo que había. */
            sel.value = sel.dataset.valor || '';
            var lanzador = fila && fila.querySelector('.ext-dividir');
            if (lanzador) abrirDividir(lanzador);
            return;
        }

        guardar(movId, 'categoria_id', sel.value, function(data) {
            sincronizarCampo(movId, 'ext-cat-select', sel.value, textoDe(sel));
            if (data.sugerencia && fila) mostrarSugerencia(fila, data.sugerencia);
        });
    });

    function editarCelda(celda) {
        if (celda.querySelector('.ext-cell-input')) return;
        var fila = celda.closest('.ext-mov');
        var movId = fila.dataset.movId;
        var campo = celda.dataset.campo;
        var valorOriginal = campo === 'importe' ? (celda.dataset.valor || '') : celda.textContent.trim();
        var contenidoOriginal = celda.innerHTML;

        var input = document.createElement('input');
        input.className = 'ext-cell-input';
        input.type = campo === 'importe' ? 'number' : 'text';
        if (campo === 'importe') input.step = '0.01';
        input.value = valorOriginal;
        celda.innerHTML = '';
        celda.appendChild(input);
        input.focus();
        input.select();

        var hecho = false;
        function fin(guardarCambio) {
            if (hecho) return; hecho = true;
            var nuevo = input.value.trim();
            if (!guardarCambio || nuevo === '' || nuevo === valorOriginal) {
                celda.innerHTML = contenidoOriginal;
                return;
            }
            guardar(movId, campo, nuevo, function(data) {
                if (campo === 'importe') {
                    celda.dataset.valor = data.importe;
                    celda.textContent = euro(data.importe);
                    celda.classList.remove('text-positive', 'text-negative');
                    celda.classList.add(data.importe >= 0 ? 'text-positive' : 'text-negative');
                } else {
                    celda.textContent = data.concepto;
                }
            });
        }
        input.addEventListener('keydown', function(e){
            if (e.key === 'Enter') { e.preventDefault(); fin(true); }
            if (e.key === 'Escape') { e.preventDefault(); fin(false); }
        });
        input.addEventListener('blur', function(){ fin(true); });
    }

    document.addEventListener('click', function(e) {
        var celda = e.target.closest('.ext-mov-concepto, .ext-mov-importe');
        if (celda) editarCelda(celda);
    });

    /* ---- Etiquetas ----
       Se ponen desde la propia fila porque etiquetar es un gesto de paso: si
       hay que irse a otra pantalla, no se hace. Al etiquetar se ofrece aplicar
       la etiqueta al resto del comercio, igual que con las categorías. */
    var URL_ETIQUETAR = "/extractos/movimiento/__ID__/etiquetar/";
    var URL_ETIQUETAR_COMERCIO = CFG.URL_ETIQUETAR_COMERCIO;
    var ETIQUETAS = CFG.ETIQUETAS;

    function pintarEtiquetas(contenedor, etiquetas) {
        contenedor.innerHTML = '';
        etiquetas.forEach(function(e) {
            var chip = document.createElement('span');
            chip.className = 'ext-tag';
            chip.style.setProperty('--tc', e.color);
            chip.dataset.etiquetaId = e.id;
            chip.textContent = e.nombre;
            var quitar = document.createElement('button');
            quitar.type = 'button';
            quitar.className = 'ext-tag-quitar';
            quitar.title = 'Quitar etiqueta';
            quitar.textContent = '×';
            chip.appendChild(quitar);
            contenedor.appendChild(chip);
        });
    }

    function etiquetar(movId, datos) {
        var body = new URLSearchParams();
        Object.keys(datos).forEach(function(k){ body.set(k, datos[k]); });
        return fetch(URL_ETIQUETAR.replace('__ID__', movId), {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function(r){ return r.json(); });
    }

    function ofrecerComercio(fila, sug) {
        quitarAviso();
        var aviso = document.createElement('div');
        aviso.className = 'ext-sugerencia';
        var texto = document.createElement('span');
        texto.className = 'ext-sugerencia-texto';
        texto.textContent = '¿Poner «' + sug.nombre + '» también a los otros ' +
            sug.n_similares + ' movimiento' + (sug.n_similares === 1 ? '' : 's') +
            ' de «' + sug.comercio + '»?';
        var acciones = document.createElement('span');
        acciones.className = 'ext-sugerencia-btns';

        var si = document.createElement('button');
        si.type = 'button'; si.className = 'btn btn-primary btn-sm'; si.textContent = 'Sí, a todos';
        si.addEventListener('click', function() {
            si.disabled = true;
            var body = new URLSearchParams();
            body.set('etiqueta_id', sug.etiqueta_id);
            body.set('comercio', sug.comercio);
            fetch(URL_ETIQUETAR_COMERCIO, {
                method: 'POST',
                headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
                body: body.toString()
            }).then(function(r){ return r.json(); }).then(function(data){
                if (!data.ok) { si.disabled = false; return; }
                texto.textContent = data.aplicados + ' movimiento(s) etiquetados como «' + data.etiqueta + '». Recargando…';
                acciones.remove();
                setTimeout(function(){ window.location.reload(); }, 800);
            }).catch(function(){ si.disabled = false; });
        });

        var no = document.createElement('button');
        no.type = 'button'; no.className = 'btn btn-ghost btn-sm'; no.textContent = 'Solo este';
        no.addEventListener('click', quitarAviso);

        acciones.appendChild(si); acciones.appendChild(no);
        aviso.appendChild(texto); aviso.appendChild(acciones);
        fila.parentNode.insertBefore(aviso, fila.nextSibling);
    }

    document.addEventListener('click', function(e) {
        var btn = e.target.closest('.ext-tag-add');
        if (btn) (function() {
            if (btn.dataset.abierto) return;
            btn.dataset.abierto = '1';
            var movId = btn.dataset.movId;
            var input = document.createElement('input');
            input.className = 'ext-tag-input';
            input.setAttribute('list', 'ext-etiquetas-existentes');
            input.placeholder = 'Etiqueta…';
            btn.parentNode.insertBefore(input, btn);
            input.focus();

            var cerrado = false;
            function cerrar(guardar) {
                if (cerrado) return; cerrado = true;
                var nombre = input.value.trim();
                input.remove();
                delete btn.dataset.abierto;
                if (!guardar || !nombre) return;
                etiquetar(movId, {nombre: nombre}).then(function(data) {
                    if (!data.ok) return;
                    pintarTodasLasEtiquetas(movId, data.etiquetas);
                    if (data.sugerencia) {
                        var fila = btn.closest('.ext-mov');
                        if (fila) ofrecerComercio(fila, data.sugerencia);
                    }
                }).catch(function(){});
            }
            input.addEventListener('keydown', function(ev) {
                if (ev.key === 'Enter') { ev.preventDefault(); cerrar(true); }
                if (ev.key === 'Escape') { ev.preventDefault(); cerrar(false); }
            });
            input.addEventListener('blur', function(){ cerrar(true); });
        })();
    });

    function pintarTodasLasEtiquetas(movId, etiquetas) {
        document.querySelectorAll('.ext-tags[data-mov-id="' + movId + '"]').forEach(function(c) {
            pintarEtiquetas(c, etiquetas);
        });
    }

    /* Quitar una etiqueta: delegado, porque los chips se repintan al vuelo. */
    document.addEventListener('click', function(e) {
        var boton = e.target.closest('.ext-tag-quitar');
        if (!boton) return;
        var chip = boton.closest('.ext-tag');
        var contenedor = chip.closest('.ext-tags');
        var movId = contenedor.dataset.movId;
        etiquetar(movId, {quitar: chip.dataset.etiquetaId}).then(function(data) {
            if (data.ok) pintarTodasLasEtiquetas(movId, data.etiquetas);
        }).catch(function(){});
    });

    /* ---- Imputar a un vehículo o propiedad ----
       La pata «real» de «cuánto me cuesta el coche»: lo presupuestado sale de
       Gastos, pero lo que de verdad se paga solo se sabe marcando aquí qué
       apuntes son suyos. Al elegir se cambia SOLO este movimiento y luego se
       pregunta, por separado, por los anteriores del mismo pagador y por los
       que se importen a partir de ahora (la hipoteca, el seguro, el alquiler
       llegan cada mes con el mismo concepto). */
    var URL_IMPUTAR = "/extractos/movimiento/__ID__/imputar/";
    var URL_IMPUTAR_COMERCIO = CFG.URL_IMPUTAR_COMERCIO;

    function pedirImputar(datos) {
        var body = new URLSearchParams();
        Object.keys(datos).forEach(function(k){ body.set(k, datos[k]); });
        return fetch(URL_IMPUTAR_COMERCIO, {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function(r){ return r.json(); });
    }

    function ofrecerImputarComercio(fila, movId, sug) {
        quitarAviso();
        var aviso = document.createElement('div');
        aviso.className = 'ext-sugerencia';
        var texto = document.createElement('span');
        texto.className = 'ext-sugerencia-texto';
        var acciones = document.createElement('span');
        acciones.className = 'ext-sugerencia-btns';
        aviso.appendChild(texto); aviso.appendChild(acciones);
        fila.parentNode.insertBefore(aviso, fila.nextSibling);

        var cambiados = 0;

        function boton(clase, etiqueta, alPulsar) {
            var b = document.createElement('button');
            b.type = 'button';
            b.className = 'btn ' + clase + ' btn-sm';
            b.textContent = etiqueta;
            b.addEventListener('click', function(){ alPulsar(b); });
            acciones.appendChild(b);
            return b;
        }

        function terminar(mensaje) {
            acciones.innerHTML = '';
            if (!cambiados) {
                texto.textContent = mensaje;
                setTimeout(function(){ aviso.remove(); }, 2500);
                return;
            }
            texto.textContent = mensaje + ' Recargando…';
            setTimeout(function(){ window.location.reload(); }, 900);
        }

        /* Quitar el activo con una regla guardada: si no se olvida, el mes que
           viene volvería a ponerse solo. */
        if (sug.olvidar) {
            texto.textContent = 'Los movimientos de «' + sug.concepto + '» que importes se asocian solos a «' +
                sug.nombre_recordado + '». ¿Dejar de hacerlo?';
            boton('btn-primary', 'Sí, dejar de asociarlos', function(b) {
                b.disabled = true;
                pedirImputar({movimiento_id: movId, olvidar: '1'}).then(function(data) {
                    if (!data.ok) { b.disabled = false; return; }
                    terminar('Hecho: «' + sug.concepto + '» ya no se asociará solo.');
                }).catch(function(){ b.disabled = false; });
            });
            boton('btn-ghost', 'No, mantenerlo', quitarAviso);
            return;
        }

        function preguntarFuturo(prefijo) {
            acciones.innerHTML = '';
            if (sug.recordado) {
                terminar(prefijo + 'Los de «' + sug.concepto + '» que importes ya se asocian solos a «' + sug.nombre + '».');
                return;
            }
            texto.textContent = prefijo + '¿Y los de «' + sug.concepto + '» que importes a partir de ahora?' +
                (sug.nombre_recordado ? ' (ahora van a «' + sug.nombre_recordado + '»)' : '') +
                ' ¿Asociarlos solos a «' + sug.nombre + '»?';
            boton('btn-primary', 'Sí, recordarlo', function(b) {
                b.disabled = true;
                pedirImputar({movimiento_id: movId, activo: sug.clave, futuro: '1'}).then(function(data) {
                    if (!data.ok) { b.disabled = false; return; }
                    terminar('Hecho: los de «' + sug.concepto + '» irán a «' + sug.nombre + '» al importar.');
                }).catch(function(){ b.disabled = false; });
            });
            boton('btn-ghost', 'No', function() { terminar('De acuerdo, los futuros los eliges tú.'); });
        }

        if (!sug.n_similares) {
            preguntarFuturo('');
            return;
        }

        texto.textContent = 'Asociado a «' + sug.nombre + '». Hay ' +
            plural(sug.n_similares, 'movimiento más', 'movimientos más') + ' de «' + sug.concepto + '» ya importados' +
            (sug.n_con_otro ? ' (' + sug.n_con_otro + ' con otro activo)' : '') + '. ¿Asociarlos también?';
        boton('btn-primary', 'Sí, también esos (' + sug.n_similares + ')', function(b) {
            b.disabled = true;
            pedirImputar({movimiento_id: movId, activo: sug.clave, pasado: '1'}).then(function(data) {
                if (!data.ok) { b.disabled = false; return; }
                cambiados = data.aplicados;
                preguntarFuturo('Listo: ' + plural(data.aplicados, 'movimiento', 'movimientos') + ' más en «' + data.activo + '». ');
            }).catch(function(){ b.disabled = false; });
        });
        boton('btn-ghost', 'Solo este', function() { preguntarFuturo(''); });
    }

    document.addEventListener('change', function(e) {
        var sel = e.target.closest('.ext-activo-select');
        if (!sel) return;
        quitarAviso();
        var movId = sel.dataset.movId;
        /* La fila se coge ANTES de pedir: al perder el foco el desplegable
           vuelve a ser un botón y, ya fuera de la página, no encontraría su
           fila para colgar debajo la pregunta. */
        var fila = sel.closest('.ext-mov');
        var body = new URLSearchParams();
        body.set('activo', sel.value);
        fetch(URL_IMPUTAR.replace('__ID__', movId), {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function(r){ return r.json(); }).then(function(data){
            if (!data.ok) return;
            sincronizarCampo(movId, 'ext-activo-select', sel.value, textoDe(sel), !!data.clave);
            destacar(movId);
            if (data.sugerencia && fila) ofrecerImputarComercio(fila, movId, data.sugerencia);
        }).catch(function(){});
    });

    /* ---- Pagos de gastos no mensuales ----
       El IBI se provisiona a 43 €/mes y se paga de golpe en junio: marcándolo
       aquí, junio deja de parecer un desastre y el pago se compara contra el
       año, que es su unidad. */
    var URL_PROVISION = "/extractos/movimiento/__ID__/provision/";

    document.addEventListener('change', function(e) {
        var sel = e.target.closest('.ext-provision-select');
        if (!sel) return;
        var movId = sel.dataset.movId;
        var body = new URLSearchParams();
        body.set('partida_id', sel.value);
        fetch(URL_PROVISION.replace('__ID__', movId), {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function(r){ return r.json(); }).then(function(data){
            if (!data.ok) return;
            sincronizarCampo(movId, 'ext-provision-select', sel.value, textoDe(sel), !!data.partida_id);
            destacar(movId);
        }).catch(function(){});
    });

    /* ---- Mover una categoría de pilar ----
       El bloque es lo que hace conciliable lo observado con el presupuesto, y
       el sitio natural para corregirlo es justo donde ves que está mal. */
    var URL_BLOQUE = CFG.URL_BLOQUE;

    document.addEventListener('click', function(e) {
        if (e.target.closest('.ext-bloque-select')) { e.preventDefault(); e.stopPropagation(); }
    });
    document.addEventListener('change', function(e) {
        var sel = e.target.closest('.ext-bloque-select');
        if (!sel) return;
        var body = new URLSearchParams();
        body.set('categoria_id', sel.dataset.categoriaId);
        body.set('tipo', sel.value);
        fetch(URL_BLOQUE, {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function(r){ return r.json(); }).then(function(data){
            if (data.ok) window.location.reload();
        }).catch(function(){});
    });

    /* ---- Meses que se cargan al abrirlos ----
       Los meses plegados llegan sin sus apuntes. Se piden la primera vez que se
       despliegan y ya se quedan: así ver el mes de arriba no cuesta cargar tres
       años de histórico. */
    var URL_FILAS_MES = CFG.URL_FILAS_MES;
    var EXTRACTO_ACTUAL = CFG.EXTRACTO_ACTUAL;

    function cargarMes(det) {
        if (!det.dataset.pendiente || det.dataset.cargando) return Promise.resolve();
        det.dataset.cargando = '1';
        var params = new URLSearchParams(window.location.search);
        params.set('anio_mes_anio', det.dataset.anio);
        params.set('anio_mes_mes', det.dataset.mes);
        if (EXTRACTO_ACTUAL) params.set('extracto', EXTRACTO_ACTUAL);
        var lista = det.querySelector('.ext-lista');
        return fetch(URL_FILAS_MES + '?' + params.toString(), {
            headers: {'X-Requested-With': 'XMLHttpRequest'}
        }).then(function(r){
            if (!r.ok) throw new Error('respuesta ' + r.status);
            return r.text();
        }).then(function(html){
            lista.innerHTML = html;
            delete det.dataset.pendiente;
            delete det.dataset.cargando;
            refrescarSeleccion();
        }).catch(function(){
            lista.innerHTML = '<div class="ext-mes-vacio">No se han podido cargar los movimientos de este mes.</div>';
            delete det.dataset.cargando;
        });
    }

    document.addEventListener('toggle', function(e) {
        var det = e.target;
        if (det.classList && det.classList.contains('ext-mes') && det.open) cargarMes(det);
    }, true);

    /* ---- Plegar / desplegar meses ---- */
    var btnExpandir = document.getElementById('ext-expandir-todo');
    var btnPlegar = document.getElementById('ext-plegar-todo');
    if (btnExpandir) btnExpandir.addEventListener('click', function() {
        document.querySelectorAll('.ext-mes').forEach(function(d){
            d.open = true;
            cargarMes(d);
        });
    });
    if (btnPlegar) btnPlegar.addEventListener('click', function() {
        document.querySelectorAll('.ext-mes').forEach(function(d){ d.open = false; });
    });

    document.addEventListener('click', function(e) {
        var btn = e.target.closest('.ext-del');
        if (!btn) return;
        if (!confirm('¿Eliminar este movimiento?')) return;
        var movId = btn.dataset.movId;
        fetch(URL_DEL.replace('__ID__', movId), {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'X-Requested-With': 'XMLHttpRequest'}
        }).then(function(r){ return r.json(); }).then(function(data){
            if (!data.ok) return;
            filasDe(movId).forEach(function(fila) {
                fila.style.transition = 'opacity .3s';
                fila.style.opacity = '0';
                setTimeout(function(){ fila.remove(); }, 300);
            });
            refrescarSeleccion();
        }).catch(function(){});
    });

    /* ---- Campos perezosos ----
       Los desplegables de una fila (categoría, pago anual, activo) ofrecen las
       mismas opciones en todas, así que la fila solo trae un botón con el valor
       actual y el <select> de verdad se clona del molde cuando hace falta. Es
       lo que baja la página del histórico de veinte megas a cuatro: el resto
       del código no se entera, porque los gestos ya iban delegados. */
    function materializar(boton) {
        var molde = document.getElementById(boton.dataset.molde);
        if (!molde) return null;
        var sel = molde.content.firstElementChild.cloneNode(true);
        sel.className = boton.dataset.clase + (boton.classList.contains('puesto') ? ' puesto' : '');
        sel.dataset.movId = boton.dataset.movId;
        sel.value = boton.dataset.valor || '';
        /* Se recuerda de dónde vino para poder volver al botón si se cierra sin
           tocar nada; si no, la fila se quedaría con un <select> abierto para
           siempre y volveríamos al problema del peso. */
        sel.dataset.textoBoton = boton.textContent;
        boton.replaceWith(sel);
        return sel;
    }

    function desmaterializar(sel, texto) {
        var boton = document.createElement('button');
        boton.type = 'button';
        boton.className = 'ext-campo-perezoso ' + (sel.dataset.clase || claseBoton(sel));
        if (sel.classList.contains('puesto')) boton.classList.add('puesto');
        boton.dataset.movId = sel.dataset.movId;
        boton.dataset.molde = moldeDe(sel);
        boton.dataset.clase = claseSelect(sel);
        boton.dataset.valor = sel.value;
        boton.textContent = texto !== undefined ? texto : textoDe(sel);
        sel.replaceWith(boton);
    }

    function claseSelect(sel) {
        return ['ext-cat-select', 'ext-provision-select', 'ext-activo-select']
            .filter(function(c){ return sel.classList.contains(c); })[0] || '';
    }
    function claseBoton(sel) {
        return {'ext-cat-select': 'ext-cat-boton',
                'ext-provision-select': 'ext-provision-boton',
                'ext-activo-select': 'ext-activo-boton'}[claseSelect(sel)] || '';
    }
    function moldeDe(sel) {
        return {'ext-cat-select': 'ext-molde-categoria',
                'ext-provision-select': 'ext-molde-provision',
                'ext-activo-select': 'ext-molde-activo'}[claseSelect(sel)] || '';
    }
    function textoDe(sel) {
        var opcion = sel.options[sel.selectedIndex];
        if (!opcion) return '';
        /* Con el valor vacío el botón enseña el rótulo corto, no el «— sin
           activo —» largo del desplegable, que en una fila estrecha no cabe. */
        if (!sel.value) {
            return {'ext-cat-select': 'Sin categorizar',
                    'ext-provision-select': '— pago anual —',
                    'ext-activo-select': '— activo —'}[claseSelect(sel)] || opcion.text;
        }
        return opcion.text;
    }

    /* Un mismo movimiento puede estar en pantalla dos veces (listado y modal), y
       cada copia puede estar en estado botón o en estado desplegable. Esto deja
       las dos diciendo lo mismo. */
    function sincronizarCampo(movId, claseSel, valor, texto, puesto) {
        var claseBtn = {'ext-cat-select': 'ext-cat-boton',
                        'ext-provision-select': 'ext-provision-boton',
                        'ext-activo-select': 'ext-activo-boton'}[claseSel];
        document.querySelectorAll(
            '.' + claseSel + '[data-mov-id="' + movId + '"], ' +
            '.' + claseBtn + '[data-mov-id="' + movId + '"]'
        ).forEach(function(el) {
            el.dataset.valor = valor;
            if (puesto !== undefined) el.classList.toggle('puesto', !!puesto);
            if (el.tagName === 'SELECT') {
                el.value = valor;
                el.dataset.textoBoton = texto;
            } else {
                el.textContent = texto;
            }
        });
    }

    document.addEventListener('click', function(e) {
        var boton = e.target.closest('.ext-campo-perezoso');
        if (!boton) return;
        e.preventDefault();
        var sel = materializar(boton);
        if (!sel) return;
        sel.focus();
        /* showPicker abre la lista sin un segundo clic; donde no exista, el
           focus ya deja el campo listo para teclear. */
        if (typeof sel.showPicker === 'function') {
            try { sel.showPicker(); } catch (err) {}
        }
    });

    /* Al salir sin cambiar nada, vuelve a ser un botón. */
    document.addEventListener('focusout', function(e) {
        var sel = e.target.closest('.ext-cat-select, .ext-provision-select, .ext-activo-select');
        if (!sel || !sel.dataset.textoBoton) return;
        setTimeout(function() {
            if (document.activeElement !== sel && sel.isConnected) desmaterializar(sel);
        }, 120);
    });

    /* ---- Desglose de una categoría, en un modal ----
       Al leer «Restaurantes 480 €» la pregunta siguiente es siempre «¿en qué?».
       Mandar a otra pantalla para responderla hacía perder el sitio, así que el
       desglose se abre encima y trae las MISMAS filas editables del listado:
       lo que se ve mal se arregla ahí mismo. */
    var URL_DESGLOSE = CFG.URL_DESGLOSE;
    var URL_EVOLUCION_BLOQUE = CFG.URL_EVOLUCION_BLOQUE;
    var modal = document.getElementById('ext-modal');
    var modalCuerpo = document.getElementById('ext-modal-cuerpo');
    var modalTitulo = document.getElementById('ext-modal-titulo');
    var focoPrevio = null;

    function cerrarModal() {
        if (!modal || modal.hidden) return;
        modal.hidden = true;
        modalCuerpo.innerHTML = '';
        modalBloque = null;
        bloqueOrigen = null;
        document.body.style.overflow = '';
        if (focoPrevio) { focoPrevio.focus(); focoPrevio = null; }
    }

    /* La categoría abierta, para poder cambiar de vista (el mes o su
       evolución) y de mes dentro de la evolución sin volver a la pantalla. */
    var modalClave = null;
    var modalComparar = false;
    /* El modal enseña una categoría o la evolución de un bloque entero. Si se
       ha llegado a una categoría desde su bloque, se recuerda el bloque (y su
       mes) para poder volver a él sin cerrar. */
    var modalBloque = null;
    var bloqueOrigen = null;

    function abrirModal(clave, nombre, disparador, comparar, extra) {
        if (!modal) return;
        if (disparador) focoPrevio = disparador;
        modalClave = clave;
        modalBloque = null;
        modalComparar = !!comparar;
        modalTitulo.textContent = nombre || 'Desglose';
        modalCuerpo.innerHTML = '<p class="ext-modal-cargando">Cargando el desglose…</p>';
        modal.hidden = false;
        document.body.style.overflow = 'hidden';
        cargarDesglose(extra || {});
    }

    function abrirBloque(tipo, nombre, disparador, foco) {
        if (!modal) return;
        if (disparador) focoPrevio = disparador;
        modalBloque = {tipo: tipo, nombre: nombre};
        modalClave = null;
        bloqueOrigen = null;
        modalComparar = false;
        modalTitulo.textContent = 'Evolución de ' + (nombre || 'bloque').toLowerCase();
        modalCuerpo.innerHTML = '<p class="ext-modal-cargando">Cargando la evolución…</p>';
        modal.hidden = false;
        document.body.style.overflow = 'hidden';
        cargarDesglose(foco ? {foco: foco} : {});
    }

    function cargarDesglose(extra) {
        /* Los filtros de la pantalla viajan tal cual y solo se cambia la
           categoría: lo que se ve dentro tiene que sumar exactamente lo que
           decía la fila de la que se ha entrado. */
        var params = new URLSearchParams(window.location.search);
        var url = URL_DESGLOSE;
        if (modalBloque) {
            url = URL_EVOLUCION_BLOQUE;
            params.set('bloque', modalBloque.tipo);
            params.delete('categoria');
            params.delete('vista');
        } else {
            params.set('categoria', modalClave);
            params.delete('bloque');
        }
        if (modalComparar) params.set('comparar', '1');
        Object.keys(extra).forEach(function(k){ params.set(k, extra[k]); });
        modalCuerpo.classList.add('cargando');
        fetch(url + '?' + params.toString(), {
            headers: {'X-Requested-With': 'XMLHttpRequest'}
        }).then(function(r){
            if (!r.ok) throw new Error('respuesta ' + r.status);
            return r.text();
        }).then(function(html){
            modalCuerpo.innerHTML = html;
            if (!modalBloque && bloqueOrigen) {
                var volver = document.createElement('button');
                volver.type = 'button';
                volver.className = 'mc-bl-volver';
                volver.textContent = '← Volver a ' + bloqueOrigen.nombre.toLowerCase();
                modalCuerpo.insertBefore(volver, modalCuerpo.firstChild);
            }
        }).catch(function(){
            modalCuerpo.innerHTML = '<p class="ext-modal-cargando">No se ha podido cargar el desglose.</p>';
        }).then(function(){
            modalCuerpo.classList.remove('cargando');
        });
    }

    document.addEventListener('click', function(e) {
        var abrir = e.target.closest('.ext-cat-abrir');
        if (abrir) {
            e.preventDefault();
            bloqueOrigen = null;
            abrirModal(abrir.dataset.categoria, abrir.dataset.nombre, abrir);
            return;
        }
        /* La evolución de un bloque entero, y desde ella cada categoría con
           el mismo mes en foco; «volver» regresa al bloque en ese mes. */
        var evoBloque = e.target.closest('.ext-bloque-evo');
        if (evoBloque) {
            e.preventDefault();
            abrirBloque(evoBloque.dataset.bloque, evoBloque.dataset.nombre, evoBloque);
            return;
        }
        var catBloque = e.target.closest('.mc-bl-cat');
        if (catBloque && modalBloque) {
            bloqueOrigen = {tipo: modalBloque.tipo, nombre: modalBloque.nombre, foco: catBloque.dataset.foco};
            abrirModal(catBloque.dataset.categoria, catBloque.dataset.nombre, null, false,
                       {vista: 'evolucion', foco: catBloque.dataset.foco});
            return;
        }
        if (e.target.closest('.mc-bl-volver') && bloqueOrigen) {
            var origen = bloqueOrigen;
            abrirBloque(origen.tipo, origen.nombre, null, origen.foco);
            return;
        }
        /* Una fila de «Frente a tu media» abre el mismo desglose, y además
           los meses con los que se compara: de ahí sale su «vs». */
        var fila = e.target.closest('.an-dv-abrir');
        if (fila) {
            abrirModal(fila.dataset.categoria, fila.dataset.nombre, fila, true);
            return;
        }
        /* Dentro del modal: cambiar entre el mes y su evolución, y en la
           evolución pinchar una barra para ver el desglose de ese mes. */
        var vista = e.target.closest('.mc-vista');
        if (vista && modalClave !== null && !modalBloque) {
            if (!vista.classList.contains('activa')) {
                cargarDesglose(vista.dataset.vista === 'evolucion' ? {vista: 'evolucion'} : {});
            }
            return;
        }
        var barraMes = e.target.closest('.mc-ev-barra');
        if (barraMes && (modalClave !== null || modalBloque)) {
            if (!barraMes.classList.contains('foco')) {
                cargarDesglose(modalBloque ? {foco: barraMes.dataset.foco}
                                           : {vista: 'evolucion', foco: barraMes.dataset.foco});
            }
            return;
        }
        if (e.target.closest('[data-cerrar-modal]')) cerrarModal();
    });
    document.addEventListener('keydown', function(e) {
        if (e.key === 'Escape') cerrarModal();
        var fila = e.target.closest && e.target.closest('.an-dv-abrir');
        if (fila && (e.key === 'Enter' || e.key === ' ')) {
            e.preventDefault();
            abrirModal(fila.dataset.categoria, fila.dataset.nombre, fila, true);
        }
    });

    /* ---- Cambio en bloque ----
       Repasar un mes es marcar diez apuntes del mismo tipo y decidir una vez.
       Hacerlo de uno en uno es lo que deja los meses a medio categorizar. */
    var URL_LOTE = CFG.URL_LOTE;
    var barra = document.getElementById('ext-lote');
    var cuenta = document.getElementById('ext-lote-num');

    function marcadas() {
        return Array.prototype.slice.call(document.querySelectorAll('.ext-check:checked'));
    }

    function refrescarSeleccion() {
        if (!barra) return;
        /* Un movimiento pintado dos veces (listado y modal) cuenta una: lo que
           importa son los ids distintos, no las casillas. */
        var ids = {};
        marcadas().forEach(function(c){ ids[c.dataset.movId] = true; });
        var n = Object.keys(ids).length;
        cuenta.textContent = n;
        barra.hidden = n === 0;
        document.querySelectorAll('.ext-mov').forEach(function(fila) {
            fila.classList.toggle('ext-marcada', !!ids[fila.dataset.movId]);
        });
        return Object.keys(ids);
    }

    function limpiarSeleccion() {
        marcadas().forEach(function(c){ c.checked = false; });
        refrescarSeleccion();
    }

    document.addEventListener('change', function(e) {
        var check = e.target.closest('.ext-check');
        if (!check) return;
        /* Si el movimiento está en pantalla dos veces, las dos casillas van
           juntas: ver una marcada y la otra no es desconcertante. */
        document.querySelectorAll('.ext-check[data-mov-id="' + check.dataset.movId + '"]')
            .forEach(function(otra){ otra.checked = check.checked; });
        refrescarSeleccion();
    });

    /* Cambiar veinte apuntes de golpe es el gesto con MÁS criterio detrás, y
       era el único sitio donde no se preguntaba si ese criterio debía quedarse.
       Se pregunta sobre la propia barra de selección, que es donde está el ojo. */
    function preguntarReglasDelLote(sug) {
        var aviso = document.createElement('div');
        aviso.className = 'ext-lote-aviso';

        var texto = document.createElement('span');
        var cuantos = sug.patrones.length;
        texto.textContent = '¿Quieres que ' +
            (cuantos === 1 ? '«' + sug.patrones[0] + '» sea' : 'estos ' + cuantos + ' comercios sean') +
            ' «' + sug.categoria + '» también en lo que importes a partir de ahora?';
        texto.title = sug.patrones.join(' · ');

        var si = document.createElement('button');
        si.type = 'button';
        si.className = 'btn btn-primary btn-sm';
        si.textContent = 'Sí, recordarlo';

        var no = document.createElement('button');
        no.type = 'button';
        no.className = 'btn btn-ghost btn-sm';
        no.textContent = 'No, solo esta vez';

        si.addEventListener('click', function() {
            si.disabled = true;
            var body = new URLSearchParams();
            body.set('categoria_id', sug.categoria_id);
            body.set('accion', 'solo_regla');
            sug.patrones.forEach(function(p){ body.append('patron', p); });
            fetch(URL_APRENDER, {
                method: 'POST',
                headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
                body: body.toString()
            }).then(function(){ window.location.reload(); })
              .catch(function(){ window.location.reload(); });
        });
        no.addEventListener('click', function(){ window.location.reload(); });

        aviso.appendChild(texto);
        aviso.appendChild(si);
        aviso.appendChild(no);
        /* Al lado de la barra, no DENTRO: vaciarla se llevaría por delante los
           desplegables a los que apuntan los manejadores de más abajo. */
        var previo = document.querySelector('.ext-lote-aviso');
        if (previo) previo.remove();
        barra.hidden = true;
        barra.parentNode.insertBefore(aviso, barra.nextSibling);
    }

    function aplicarLote(datos, confirmacion) {
        var ids = refrescarSeleccion();
        if (!ids || !ids.length) return;
        if (confirmacion && !confirm(confirmacion.replace('__N__', ids.length))) return;

        var body = new URLSearchParams();
        Object.keys(datos).forEach(function(k){ body.set(k, datos[k]); });
        ids.forEach(function(id){ body.append('ids', id); });

        fetch(URL_LOTE, {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function(r){ return r.json(); }).then(function(data){
            if (!data.ok) return;
            if (data.sugerencia && data.sugerencia.patrones.length) {
                preguntarReglasDelLote(data.sugerencia);
                return;
            }
            /* Se recarga a propósito: un cambio en bloque mueve los totales, los
               pilares y el reparto por comercio, y dejarlos desfasados haría que
               la pantalla mintiera justo después de tocarla. */
            window.location.reload();
        }).catch(function(){});
    }

    var selCategoria = document.getElementById('ext-lote-categoria');
    if (selCategoria) selCategoria.addEventListener('change', function() {
        if (!selCategoria.value) return;
        aplicarLote({
            accion: 'categoria',
            categoria_id: selCategoria.value === '__ninguna__' ? '' : selCategoria.value
        });
        selCategoria.value = '';
    });

    var inpEtiqueta = document.getElementById('ext-lote-etiqueta');
    if (inpEtiqueta) inpEtiqueta.addEventListener('keydown', function(e) {
        if (e.key !== 'Enter') return;
        e.preventDefault();
        var nombre = inpEtiqueta.value.trim();
        if (!nombre) return;
        aplicarLote({accion: 'etiqueta', nombre: nombre});
        inpEtiqueta.value = '';
    });

    var selActivo = document.getElementById('ext-lote-activo');
    if (selActivo) selActivo.addEventListener('change', function() {
        if (!selActivo.value) return;
        aplicarLote({
            accion: 'activo',
            activo: selActivo.value === '__ninguno__' ? '' : selActivo.value
        });
        selActivo.value = '';
    });

    var selProvision = document.getElementById('ext-lote-provision');
    if (selProvision) selProvision.addEventListener('change', function() {
        if (!selProvision.value) return;
        aplicarLote({
            accion: 'provision',
            partida_id: selProvision.value === '__ninguno__' ? '' : selProvision.value
        });
        selProvision.value = '';
    });

    var selTraspaso = document.getElementById('ext-lote-traspaso');
    if (selTraspaso) selTraspaso.addEventListener('change', function() {
        if (selTraspaso.value === '') return;
        aplicarLote({accion: 'traspaso', es_traspaso: selTraspaso.value});
        selTraspaso.value = '';
    });

    var btnEliminarLote = document.getElementById('ext-lote-eliminar');
    if (btnEliminarLote) btnEliminarLote.addEventListener('click', function() {
        aplicarLote({accion: 'eliminar'}, '¿Eliminar __N__ movimientos? No se puede deshacer.');
    });

    var btnCancelarLote = document.getElementById('ext-lote-cancelar');
    if (btnCancelarLote) btnCancelarLote.addEventListener('click', limpiarSeleccion);

    var btnMarcarTodo = document.getElementById('ext-marcar-todo');
    if (btnMarcarTodo) btnMarcarTodo.addEventListener('click', function() {
        /* Solo lo que está a la vista: marcar meses plegados sin verlos y
           cambiarlos de golpe es la clase de sorpresa que nadie quiere. */
        var visibles = Array.prototype.slice.call(document.querySelectorAll('.ext-mes[open] .ext-check'));
        var todasMarcadas = visibles.length > 0 && visibles.every(function(c){ return c.checked; });
        visibles.forEach(function(c){ c.checked = !todasMarcadas; });
        refrescarSeleccion();
    });

    /* ---- «Esto no es un traspaso» ----
       La importación deduce los traspasos del texto: que hable de transferencia
       y mencione a alguien del hogar. Acierta casi siempre, pero una
       transferencia de tu primo, que se llama como tú, es un ingreso. Hasta
       ahora esa deducción no se podía tocar: ponerle una categoría no servía de
       nada porque la marca mandaba sobre ella. */
    var URL_TRASPASO = "/extractos/movimiento/__ID__/traspaso/";
    document.addEventListener('click', function (e) {
        var boton = e.target.closest('.ext-traspaso-boton');
        if (!boton) return;
        boton.disabled = true;
        var body = new URLSearchParams();
        body.set('es_traspaso', '0');
        fetch(URL_TRASPASO.replace('__ID__', boton.dataset.movId), {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (!data.ok) { boton.disabled = false; return; }
            /* Recarga: dejar de ser neutro mueve los totales del mes, los
               pilares y el reparto por comercio. */
            window.location.reload();
        }).catch(function () { boton.disabled = false; });
    });

    /* ---- Repartir un cobro en varias partes ----
       Un pago en Norauto puede ser los neumáticos Y la revisión anual: dos
       partidas del presupuesto que un movimiento con una sola categoría no
       podía representar. El apunte del banco se queda como está y deja de
       contar; lo que suma son sus partes. */
    var URL_DIVIDIR = "/extractos/movimiento/__ID__/dividir/";
    var URL_DESHACER = "/extractos/movimiento/__ID__/dividir/deshacer/";
    var cajaDividir = document.getElementById('ext-modal-dividir');
    var listaPartes = document.getElementById('ext-dividir-partes');
    var movDividiendo = null;
    var totalDividiendo = 0;

    function euroTexto(v) {
        return Number(v).toLocaleString('es-ES', {useGrouping: 'always', minimumFractionDigits: 2, maximumFractionDigits: 2}) + ' €';
    }

    function filaParte(concepto, importe, categoriaId, activo) {
        var fila = document.createElement('div');
        fila.className = 'ext-parte';

        var txt = document.createElement('input');
        txt.type = 'text'; txt.className = 'ext-parte-concepto';
        txt.placeholder = 'Qué fue (neumáticos, revisión…)';
        txt.value = concepto || '';

        var sel = document.getElementById('ext-molde-categoria')
            .content.firstElementChild.cloneNode(true);
        sel.className = 'ext-parte-categoria';
        /* Dentro del reparto, «repartir» no es una categoría posible. */
        var repartirAqui = sel.querySelector('option[value="__repartir__"]');
        if (repartirAqui) repartirAqui.remove();
        sel.value = categoriaId || '';

        /* El recibo de Mybox paga el seguro de los dos coches: cada parte va a
           su vehículo, y sin esta columna había que repartir, cerrar y volver
           fila a fila a imputarlas. */
        var act = null;
        var moldeActivo = document.getElementById('ext-molde-activo');
        if (moldeActivo) {
            act = moldeActivo.content.firstElementChild.cloneNode(true);
            act.className = 'ext-parte-activo';
            act.value = activo || '';
        }

        var num = document.createElement('input');
        num.type = 'number'; num.step = '0.01'; num.className = 'ext-parte-importe';
        num.value = importe !== undefined ? importe : '';

        var quitar = document.createElement('button');
        quitar.type = 'button'; quitar.className = 'ext-parte-quitar';
        quitar.textContent = '×'; quitar.title = 'Quitar esta parte';
        quitar.addEventListener('click', function () {
            fila.remove();
            repartirRestante();
        });

        num.addEventListener('input', repartirRestante);
        fila.append(txt, sel);
        if (act) fila.appendChild(act);
        fila.append(num, quitar);
        return fila;
    }

    function repartirRestante() {
        var campos = listaPartes.querySelectorAll('.ext-parte-importe');
        var suma = 0;
        campos.forEach(function (c) { suma += parseFloat(c.value) || 0; });
        var resto = Math.round((totalDividiendo - suma) * 100) / 100;
        var aviso = document.getElementById('ext-dividir-suma');
        var guardar = document.getElementById('ext-dividir-guardar');

        if (Math.abs(resto) < 0.005) {
            aviso.textContent = 'Las partes suman el cobro.';
            aviso.className = 'ext-dividir-suma ok';
            guardar.disabled = false;
        } else {
            /* Decir cuánto falta es más útil que decir que no cuadra: es el
               número que hay que escribir en la última parte. Se compara por
               SIGNO y no por «resto < 0», porque un gasto es negativo y ahí la
               comparación directa decía «te has pasado» cuando faltaba. */
            var falta = (totalDividiendo < 0) ? (resto < 0) : (resto > 0);
            aviso.textContent = (falta ? 'Falta por repartir ' : 'Te has pasado ') +
                euroTexto(Math.abs(resto));
            aviso.className = 'ext-dividir-suma mal';
            guardar.disabled = true;
        }
    }

    function abrirDividir(boton) {
        movDividiendo = boton.dataset.movId;
        totalDividiendo = parseFloat(boton.dataset.importe) || 0;
        document.getElementById('ext-dividir-concepto').textContent = boton.dataset.concepto;
        document.getElementById('ext-dividir-total').textContent = euroTexto(totalDividiendo);
        listaPartes.innerHTML = '';

        /* Si ya estaba repartido, se abren sus partes para poder corregirlas. */
        var partes = document.querySelectorAll(
            '.ext-mov-parte[data-padre="' + movDividiendo + '"]');
        if (partes.length) {
            partes.forEach(function (p) {
                listaPartes.appendChild(filaParte(
                    p.dataset.concepto, p.dataset.importe, p.dataset.categoria,
                    p.dataset.activo));
            });
            document.getElementById('ext-dividir-deshacer').hidden = false;
        } else {
            /* Dos filas de salida: repartir en una sola no es repartir. La
               primera lleva el total para que solo haya que corregir una. */
            listaPartes.appendChild(filaParte(
                '', totalDividiendo.toFixed(2), boton.dataset.categoria || '',
                boton.dataset.activo || ''));
            listaPartes.appendChild(filaParte('', '', '', boton.dataset.activo || ''));
            document.getElementById('ext-dividir-deshacer').hidden = true;
        }
        repartirRestante();
        /* Se vuelve siempre al primer paso: si no, reabrir el diálogo después
           de haber contestado enseñaba la pregunta anterior en vez de las
           partes. */
        var paso2Abierto = document.getElementById('ext-dividir-paso2');
        if (paso2Abierto) {
            paso2Abierto.hidden = true;
            document.getElementById('ext-dividir-acciones').innerHTML = '';
            paso2Abierto.previousElementSibling.hidden = false;
        }
        cajaDividir.hidden = false;
        document.body.style.overflow = 'hidden';
    }

    function cerrarDividir() {
        cajaDividir.hidden = true;
        document.body.style.overflow = '';
        movDividiendo = null;
    }

    document.addEventListener('click', function (e) {
        var boton = e.target.closest('.ext-dividir');
        if (boton) { e.preventDefault(); abrirDividir(boton); return; }
        if (e.target.closest('[data-cerrar-dividir]')) cerrarDividir();
    });
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && cajaDividir && !cajaDividir.hidden) cerrarDividir();
    });

    var btnAnadir = document.getElementById('ext-dividir-anadir');
    if (btnAnadir) btnAnadir.addEventListener('click', function () {
        listaPartes.appendChild(filaParte('', '', ''));
        repartirRestante();
    });

    /* ---- Segundo paso: llevar el reparto a los recibos parecidos ----
       Mismo guion que al cambiar una categoría: primero hasta dónde llega el
       cambio y, una vez aplicado, si además debe quedarse para lo que se
       importe a partir de ahora. Ocurre dentro del diálogo porque al guardar
       hay que recargar y la fila de debajo quedaría desfasada mientras tanto. */
    var URL_APRENDER_DIV = CFG.URL_APRENDER_DIV;
    var paso2 = document.getElementById('ext-dividir-paso2');
    var cuerpoDiv = paso2 ? paso2.previousElementSibling : null;

    function pedirDivision(datos) {
        var body = new URLSearchParams();
        Object.keys(datos).forEach(function (k) { body.set(k, datos[k]); });
        return fetch(URL_APRENDER_DIV, {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function (r) { return r.json(); });
    }

    function abrirPaso2(movId, sug) {
        var hecho = document.getElementById('ext-dividir-hecho');
        var pregunta = document.getElementById('ext-dividir-pregunta');
        var acciones = document.getElementById('ext-dividir-acciones');
        cuerpoDiv.hidden = true;
        paso2.hidden = false;
        hecho.textContent = 'Reparto guardado.';

        function boton(clase, etiqueta, titulo) {
            var b = document.createElement('button');
            b.type = 'button';
            b.className = 'btn ' + clase + ' btn-sm';
            b.textContent = etiqueta;
            if (titulo) b.title = titulo;
            acciones.appendChild(b);
            return b;
        }

        var pesos = sug.pesos.map(function (p) { return p + ' %'; }).join(' · ');

        /* Tercer paso: ya está aplicado, ahora si se recuerda. Y desde cuándo:
           la fecha sale del alcance que se acaba de elegir, no se vuelve a
           preguntar. Es la misma decisión dicha con otras palabras. */
        function preguntarRegla(ambito, aplicados) {
            acciones.innerHTML = '';
            if (aplicados) {
                hecho.textContent = 'Repartidos ' + aplicados +
                    (aplicados === 1 ? ' recibo más.' : ' recibos más.');
            }
            var cuando = ambito === 'todos'
                ? 'los próximos «' + sug.patron + '» que importes'
                : 'los «' + sug.patron + '» del ' + sug.fecha_texto + ' en adelante';
            pregunta.innerHTML = '¿Quieres que ' + cuando + ' se repartan así solos? ' +
                '<em>Se parten en la misma proporción (' + pesos + '); el total no cambia, ' +
                'lo anterior a esa fecha se queda como está y siempre puedes deshacerlo.</em>';

            var si = boton('btn-primary', 'Sí, recordarlo');
            var no = boton('btn-ghost', 'No, solo esta vez');
            si.addEventListener('click', function () {
                si.disabled = true;
                pedirDivision({
                    modelo: movId, patron: sug.patron,
                    accion: 'solo_regla', ambito: ambito
                }).then(function () { window.location.reload(); })
                  .catch(function () { window.location.reload(); });
            });
            no.addEventListener('click', function () { window.location.reload(); });
        }

        function aplicar(boton_, ambito) {
            boton_.disabled = true;
            var datos = {modelo: movId, patron: sug.patron, ambito: ambito, recordar: '0'};
            if (ambito === 'mes') { datos.anio = sug.anio; datos.mes = sug.mes; }
            pedirDivision(datos).then(function (data) {
                if (!data.ok) { boton_.disabled = false; return; }
                preguntarRegla(ambito, data.aplicados);
            }).catch(function () { boton_.disabled = false; });
        }

        /* Sin recibos a los que llevarlo solo queda la pregunta de la regla. */
        if (!sug.n_similares) { preguntarRegla('adelante', 0); return; }

        var yaRepartidos = sug.n_repartidos
            ? ' <em>(' + sug.n_repartidos + (sug.n_repartidos === 1
                ? ' ya repartido, que se volverá a repartir)</em>'
                : ' ya repartidos, que se volverán a repartir)</em>')
            : ' <em>sin repartir</em>';
        pregunta.innerHTML = 'Hay ' + sug.n_similares +
            (sug.n_similares === 1 ? ' recibo más' : ' recibos más') + ' de «' + sug.patron +
            '»' + yaRepartidos + '. ¿Los reparto igual? <em>En la misma proporción (' +
            pesos + '), porque los importes no se repiten.</em>';

        /* «De esta fecha en adelante» va primero y es el botón principal: es lo
           que se quiere cuando el recibo cambia de forma —el seguro pasa de tres
           coberturas a cuatro— y lo de antes tiene que quedarse como estaba.
           «Todos» reescribe también el pasado, así que va en segundo plano.

           Se ofrece SIEMPRE, también cuando no hay ningún recibo posterior que
           repartir: ahí no cambia nada hoy, pero es lo que fecha la regla, y es
           justo el caso en que el recibo acaba de cambiar de forma y todavía no
           ha llegado ninguno más. Sin este botón la única salida era «Todos»,
           que reescribe el pasado, o adivinar que «solo este» también fechaba la
           regla. */
        var adelante = boton('btn-primary',
            sug.n_adelante
                ? 'Del ' + sug.fecha_texto + ' en adelante (' + sug.n_adelante + ')'
                : 'De aquí en adelante',
            'Reparte así los de esta fecha en adelante y deja el pasado como está.');
        adelante.addEventListener('click', function () { aplicar(adelante, 'adelante'); });

        if (sug.n_mes) {
            var soloMes = boton('btn-secondary', 'Solo ' + sug.etiqueta_mes + ' (' + sug.n_mes + ')',
                                'Reparte únicamente los de ese mes.');
            soloMes.addEventListener('click', function () { aplicar(soloMes, 'mes'); });
        }
        var todos = boton('btn-secondary', 'Todos, también los anteriores (' + sug.n_similares + ')',
                          'Reparte todo el histórico de este comercio, también lo anterior.');
        todos.addEventListener('click', function () { aplicar(todos, 'todos'); });
        var solo = boton('btn-ghost', 'No, solo este');
        solo.addEventListener('click', function () { preguntarRegla('adelante', 0); });
    }

    var btnGuardarDiv = document.getElementById('ext-dividir-guardar');
    if (btnGuardarDiv) btnGuardarDiv.addEventListener('click', function () {
        if (!movDividiendo) return;
        var movId = movDividiendo;
        var body = new URLSearchParams();
        listaPartes.querySelectorAll('.ext-parte').forEach(function (fila) {
            body.append('importe', fila.querySelector('.ext-parte-importe').value);
            body.append('categoria_id', fila.querySelector('.ext-parte-categoria').value);
            body.append('concepto', fila.querySelector('.ext-parte-concepto').value);
            var campoActivo = fila.querySelector('.ext-parte-activo');
            body.append('activo', campoActivo ? campoActivo.value : '');
        });
        btnGuardarDiv.disabled = true;
        fetch(URL_DIVIDIR.replace('__ID__', movDividiendo), {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function (r) { return r.json(); }).then(function (data) {
            btnGuardarDiv.disabled = false;
            if (!data.ok) return;
            /* Con recibos parecidos o sin regla todavía, se pregunta antes de
               recargar. Si no hay nada que ofrecer, se recarga y ya: el reparto
               mueve los totales, los pilares y el desglose por comercio, y
               dejarlos desfasados haría mentir a la pantalla justo después de
               tocarla. */
            var sug = data.sugerencia;
            /* Se pregunta siempre que la regla NO haga ya exactamente esto: con
               «existe alguna regla» bastaba, así que corregir un reparto ya
               aprendido recargaba sin ofrecer nada y la corrección se quedaba en
               ese único recibo. */
            if (paso2 && sug && !sug.ya_hay_regla) {
                abrirPaso2(movId, sug);
                return;
            }
            window.location.reload();
        }).catch(function () { btnGuardarDiv.disabled = false; });
    });

    /* ---- Gastos compartidos ----
       Pagaste la cena de seis y te hicieron Bizum. El diálogo se actualiza en
       vivo al emparejar —se ve bajar «tu parte»—, y al cerrarlo se recarga la
       página si algo cambió: el gasto del mes, los pilares y los KPI se mueven
       y no pueden quedarse mintiendo. */
    var URL_COMP = "/extractos/movimiento/__ID__/compartido/";
    var cajaComp = document.getElementById('ext-modal-compartido');
    var compEstado = null;      // el del gasto que se está mirando
    var compCambiado = false;
    var compEntre = 2;

    function compEl(id) { return document.getElementById(id); }

    function compError(texto) {
        var p = compEl('ext-comp-error');
        p.textContent = texto || '';
        p.hidden = !texto;
    }

    function compPost(url, datos) {
        var body = new URLSearchParams();
        Object.keys(datos).forEach(function (k) { body.append(k, datos[k]); });
        compError('');
        return fetch(url, {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (!data.ok) { compError(data.mensaje || 'No se ha podido guardar.'); return; }
            compCambiado = true;
            pintarComp(data);
        }).catch(function () { compError('No se ha podido guardar. Revisa la conexión.'); });
    }

    function compEntreTexto() {
        var e = compEstado;
        if (!e) return;
        compEl('ext-comp-n').textContent = compEntre;
        var cadaUno = e.total / compEntre;
        var esperado = e.total - cadaUno;
        var falta = Math.round((esperado - e.reembolsado) * 100) / 100;
        var t = compEl('ext-comp-entre-texto');
        t.innerHTML = '';
        var a = document.createElement('span');
        a.innerHTML = 'a partes iguales, <b></b> cada uno · ';
        a.querySelector('b').textContent = euroTexto(cadaUno);
        t.appendChild(a);
        var b = document.createElement('span');
        if (falta > 0.009) {
            b.innerHTML = 'te faltan por cobrar <b></b>';
            b.querySelector('b').textContent = euroTexto(falta);
        } else if (falta < -0.009) {
            b.textContent = 'te han devuelto ' + euroTexto(-falta) + ' más de lo que toca';
        } else {
            b.className = 'ok';
            b.textContent = '✓ te lo han devuelto todo';
        }
        t.appendChild(b);
        /* El efectivo se propone con lo que le toca a cada uno, sin pasarse
           de lo que queda. Solo si no se está escribiendo ya otra cosa. */
        var form = compEl('ext-comp-tab-efectivo');
        if (!form.reembolso.value) {
            var sugerido = Math.min(cadaUno, e.pendiente);
            form.importe.value = sugerido > 0 ? sugerido.toFixed(2) : '';
        }
    }

    function compFilaOpcion(texto, importe, extra, chapa) {
        var op = document.createElement('button');
        op.type = 'button';
        op.className = 'ext-cubrir-opcion';
        var mas = document.createElement('span');
        mas.className = 'ext-comp-mas';
        mas.textContent = '+';
        var que = document.createElement('span');
        que.className = 'ext-cubrir-que';
        que.textContent = texto;
        op.append(mas, que);
        if (chapa) {
            var ch = document.createElement('span');
            ch.className = 'ext-comp-chapa';
            ch.textContent = chapa;
            op.appendChild(ch);
            op.classList.add('sugerido');
        }
        if (extra) {
            var ex = document.createElement('span');
            ex.className = 'ext-cubrir-resto';
            ex.textContent = extra;
            op.appendChild(ex);
        }
        var cuanto = document.createElement('span');
        cuanto.className = 'ext-cubrir-cuanto';
        cuanto.textContent = euro(importe);
        op.appendChild(cuanto);
        return op;
    }

    function compEditarEfectivo(r) {
        compTab('efectivo');
        var form = compEl('ext-comp-tab-efectivo');
        form.reembolso.value = r.id;
        form.importe.value = r.importe.toFixed(2);
        form.quien.value = (r.concepto || '').replace(/^Efectivo de /, '').replace(/^Efectivo · reembolso$/, '');
        form.fecha.value = r.fecha_iso;
        compEl('ext-comp-efectivo-ok').textContent = 'Guardar';
        compEl('ext-comp-efectivo-cancelar').hidden = false;
        form.importe.focus();
    }

    function compLimpiarEfectivo() {
        var form = compEl('ext-comp-tab-efectivo');
        form.reembolso.value = '';
        form.quien.value = '';
        form.fecha.value = compEstado ? compEstado.fecha_iso : '';
        compEl('ext-comp-efectivo-ok').textContent = 'Añadir';
        compEl('ext-comp-efectivo-cancelar').hidden = true;
        compEntreTexto();
    }

    function compTab(cual) {
        document.querySelectorAll('[data-comp-tab]').forEach(function (b) {
            b.classList.toggle('activa', b.dataset.compTab === cual);
        });
        compEl('ext-comp-tab-banco').hidden = cual !== 'banco';
        compEl('ext-comp-tab-efectivo').hidden = cual !== 'efectivo';
    }

    function pintarGasto(data) {
        var e = data.gasto;
        var nuevo = !compEstado || compEstado.id !== e.id;
        compEstado = e;
        compEl('ext-comp-gasto').hidden = false;
        compEl('ext-comp-ingreso').hidden = true;
        compEl('ext-comp-titulo').textContent = 'Gasto compartido';
        compEl('ext-comp-concepto').textContent = e.concepto;
        compEl('ext-comp-meta').textContent = e.fecha + (e.categoria ? ' · ' + e.categoria : '');
        compEl('ext-comp-total').textContent = euroTexto(e.total);
        compEl('ext-comp-devuelto').textContent = euroTexto(e.reembolsado);
        compEl('ext-comp-tuya').textContent = euroTexto(e.tu_parte);
        var pctTuya = e.total > 0 ? Math.max(0, Math.min(100, e.tu_parte / e.total * 100)) : 100;
        compEl('ext-comp-barra-tuya').style.width = pctTuya + '%';
        compEl('ext-comp-barra-devuelto').style.width = (100 - pctTuya) + '%';

        var nota = compEl('ext-comp-del-cobro');
        if (e.del_cobro > 0) {
            nota.textContent = 'Incluye ' + euroTexto(e.del_cobro) + ' emparejados con el cobro entero, repartidos entre sus partes. Se deshacen desde el cobro.';
            nota.hidden = false;
        } else if (e.dividido) {
            nota.textContent = 'Este cobro está repartido: lo que te devuelvan se reparte entre sus partes a prorrata.';
            nota.hidden = false;
        } else {
            nota.hidden = true;
        }

        if (nuevo) {
            /* Si todos te devolvieron lo mismo, la cuenta sale sola: 180 € a
               30 por cabeza son seis. Si no, uno más que los que ya pagaron. */
            compEntre = Math.max(2, e.reembolsos.length + 1);
            var cuota = e.reembolsos.length ? e.reembolsos[0].importe : 0;
            var iguales = cuota > 0 && e.reembolsos.every(function (r) { return Math.abs(r.importe - cuota) < 0.005; });
            if (iguales) {
                var n = e.total / cuota;
                if (Math.abs(n - Math.round(n)) < 0.01 && Math.round(n) > e.reembolsos.length) {
                    compEntre = Math.min(50, Math.round(n));
                }
            }
        }

        var cajaPuestos = compEl('ext-comp-puestos-caja');
        var lista = compEl('ext-comp-puestos');
        lista.innerHTML = '';
        cajaPuestos.hidden = !e.reembolsos.length;
        e.reembolsos.forEach(function (r) {
            var fila = document.createElement('div');
            fila.className = 'ext-comp-puesto';
            var tipo = document.createElement('span');
            tipo.className = 'ext-comp-tipo';
            tipo.textContent = r.manual ? 'efectivo' : 'banco';
            var que = document.createElement('span');
            que.className = 'ext-cubrir-que';
            que.textContent = r.fecha.slice(0, 5) + ' · ' + r.concepto;
            var cuanto = document.createElement('span');
            cuanto.className = 'ext-cubrir-cuanto';
            cuanto.textContent = euro(r.importe);
            fila.append(tipo, que, cuanto);
            if (r.manual) {
                var editar = document.createElement('button');
                editar.type = 'button';
                editar.className = 'ext-comp-accion';
                editar.textContent = 'editar';
                editar.addEventListener('click', function () { compEditarEfectivo(r); });
                fila.appendChild(editar);
            }
            var quitar = document.createElement('button');
            quitar.type = 'button';
            quitar.className = 'ext-comp-accion quitar';
            quitar.textContent = 'deshacer';
            quitar.title = r.manual
                ? 'Borra este efectivo: solo existía como reembolso.'
                : 'El ingreso vuelve a contar como lo que era.';
            quitar.addEventListener('click', function () {
                compPost(URL_COMP.replace('__ID__', e.id) + 'soltar/', {ingreso: r.id});
            });
            fila.appendChild(quitar);
            lista.appendChild(fila);
        });

        var cand = compEl('ext-comp-candidatos');
        cand.innerHTML = '';
        if (!data.candidatos.length) {
            cand.innerHTML = '<div class="ext-cubrir-vacio">No hay ingresos sin emparejar entre una semana antes y dos meses después. Si te lo dieron en mano, apúntalo en «En efectivo».</div>';
        }
        data.candidatos.forEach(function (c) {
            var op = compFilaOpcion(
                c.fecha.slice(0, 5) + ' · ' + c.concepto, c.importe,
                c.cabe ? '' : 'supera lo que queda',
                c.sugerido ? 'encaja' : ''
            );
            op.disabled = !c.cabe;
            op.addEventListener('click', function () {
                compPost(URL_COMP.replace('__ID__', e.id) + 'vincular/', {ingreso: c.id});
            });
            cand.appendChild(op);
        });

        if (nuevo) {
            compTab(data.candidatos.some(function (c) { return c.cabe; }) ? 'banco' : 'efectivo');
            compLimpiarEfectivo();
        } else {
            compLimpiarEfectivo();
        }
    }

    function pintarIngreso(data) {
        compEstado = null;
        compEl('ext-comp-gasto').hidden = true;
        compEl('ext-comp-ingreso').hidden = false;
        compEl('ext-comp-titulo').textContent = '¿De qué gasto te devolvieron esto?';
        compEl('ext-comp-ing-concepto').textContent = data.ingreso.concepto;
        compEl('ext-comp-ing-importe').textContent = euro(data.ingreso.importe);
        var lista = compEl('ext-comp-gastos');
        lista.innerHTML = '';
        if (!data.candidatos.length) {
            lista.innerHTML = '<div class="ext-cubrir-vacio">No hay gastos en los dos meses de antes en los que quepa este importe.</div>';
            return;
        }
        data.candidatos.forEach(function (g) {
            var extra = (g.categoria ? g.categoria + ' · ' : '') +
                (g.reembolsado > 0 ? 'ya devuelto ' + euroTexto(g.reembolsado) : 'nada devuelto aún');
            var op = compFilaOpcion(g.fecha.slice(0, 5) + ' · ' + g.concepto, g.importe, extra,
                                    g.sugerido ? 'encaja' : '');
            op.addEventListener('click', function () {
                compPost(URL_COMP.replace('__ID__', g.id) + 'vincular/', {ingreso: data.ingreso.id});
            });
            lista.appendChild(op);
        });
    }

    function pintarComp(data) {
        compEl('ext-comp-cargando').hidden = true;
        if (data.sentido === 'gasto') pintarGasto(data);
        else pintarIngreso(data);
        compEntreTexto();
    }

    function abrirCompartido(movId) {
        compEstado = null;
        compError('');
        compEl('ext-comp-gasto').hidden = true;
        compEl('ext-comp-ingreso').hidden = true;
        compEl('ext-comp-cargando').hidden = false;
        cajaComp.hidden = false;
        document.body.style.overflow = 'hidden';
        fetch(URL_COMP.replace('__ID__', movId), {headers: {'X-Requested-With': 'XMLHttpRequest'}})
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (!data.ok) throw new Error('mal');
                pintarComp(data);
            }).catch(function () {
                compEl('ext-comp-cargando').hidden = true;
                compError('No se ha podido cargar este movimiento.');
            });
    }

    function cerrarCompartido() {
        cajaComp.hidden = true;
        document.body.style.overflow = '';
        if (compCambiado) window.location.reload();
    }

    if (cajaComp) {
        document.addEventListener('click', function (e) {
            var boton = e.target.closest('.ext-compartir-abrir');
            if (boton) { e.preventDefault(); abrirCompartido(boton.dataset.movId); return; }
            if (e.target.closest('[data-cerrar-compartido]')) { cerrarCompartido(); return; }
            var tab = e.target.closest('[data-comp-tab]');
            if (tab) { compTab(tab.dataset.compTab); return; }
            var paso = e.target.closest('[data-entre]');
            if (paso && compEstado) {
                compEntre = Math.max(2, Math.min(50, compEntre + parseInt(paso.dataset.entre, 10)));
                compEntreTexto();
            }
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && !cajaComp.hidden) cerrarCompartido();
        });
        compEl('ext-comp-tab-efectivo').addEventListener('submit', function (e) {
            e.preventDefault();
            if (!compEstado) return;
            var form = e.target;
            compPost(URL_COMP.replace('__ID__', compEstado.id) + 'efectivo/', {
                importe: form.importe.value,
                quien: form.quien.value,
                fecha: form.fecha.value,
                reembolso: form.reembolso.value
            });
        });
        compEl('ext-comp-efectivo-cancelar').addEventListener('click', compLimpiarEfectivo);
    }

    /* ---- Emparejar dinero de la reserva con el pago que cubre ----
       Ahorras todo el año para la revisión del coche; cuando llega, metes esa
       reserva en la cuenta. Sin decir a qué pago va, entra como un ingreso
       suelto y el mes del pago parece un desastre que no fue. Emparejado, el
       presupuesto del mes solo carga lo que la reserva NO cubrió —y la ficha
       del coche sigue diciendo que la revisión costó 1.200, porque eso es lo
       que cuesta, lo pagaras con lo que lo pagaras—. */
    var URL_CUBRIR = "/extractos/movimiento/__ID__/cubrir/";
    var URL_CANDIDATOS = "/extractos/movimiento/reserva/candidatos/";
    var URL_SIN_RESERVA = "/extractos/movimiento/__ID__/sin-reserva/";
    var cajaCubrir = document.getElementById('ext-modal-cubrir');
    var listaCubrir = document.getElementById('ext-cubrir-lista');
    var movCubriendo = null;

    /* El enlace lo guarda SIEMPRE el ingreso: es el que lleva el campo. Da
       igual desde qué fila se haya abierto el diálogo, aquí se traduce a
       «este ingreso cubre este gasto». */
    function postCobertura(ingresoId, pagos, anadir) {
        var body = new URLSearchParams();
        if (!pagos.length) body.append('cubre', '');
        pagos.forEach(function (id) { body.append('cubre', id); });
        if (anadir) body.append('anadir', '1');
        return fetch(URL_CUBRIR.replace('__ID__', ingresoId), {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function (r) { return r.json(); });
    }

    function avisarSinDinero(data) {
        if (data.sin_dinero && data.sin_dinero.length) {
            alert('El ingreso no llega para todos: se han quedado sin cubrir ' +
                  data.sin_dinero.join(', ') + '.');
        }
    }

    function guardarCobertura(ingresoId, pagoId) {
        postCobertura(ingresoId, pagoId ? [pagoId] : [], false).then(function (data) {
            if (!data.ok) { alert('No se ha podido emparejar ese movimiento.'); return; }
            /* Recarga: emparejar cambia el peso del mes, los pilares y los KPI.
               Dejarlos como estaban haría mentir a la pantalla justo después
               de tocarla. */
            window.location.reload();
        }).catch(function () {});
    }

    function filaCandidato(p, elegida, conMarca) {
        var op = document.createElement('button');
        op.type = 'button';
        op.className = 'ext-cubrir-opcion' + (elegida ? ' elegida' : '');

        if (conMarca) {
            var marca = document.createElement('span');
            marca.className = 'ext-cubrir-marca';
            op.appendChild(marca);
        }

        var que = document.createElement('span');
        que.className = 'ext-cubrir-que';
        que.textContent = p.etiqueta;

        var cuanto = document.createElement('span');
        cuanto.className = 'ext-cubrir-cuanto';
        cuanto.textContent = euroTexto(p.importe);

        op.append(que, cuanto);
        if (p.ya_cubre) {
            var ya = document.createElement('span');
            ya.className = 'ext-cubrir-ya';
            ya.textContent = 'ya cubre: ' + p.ya_cubre;
            ya.title = 'Ya pone dinero en ' + p.ya_cubre + '. Elegirlo AÑADE este pago, no le quita el otro.';
            op.appendChild(ya);
        }
        /* Si ya le habías metido dinero antes, lo que importa no es lo que
           costó sino lo que queda por cubrir. */
        if (p.cubierto > 0) {
            var resto = document.createElement('span');
            resto.className = 'ext-cubrir-resto';
            resto.textContent = 'ya cubierto ' + euroTexto(p.cubierto) +
                ' · falta ' + euroTexto(p.pendiente);
            op.appendChild(resto);
        }
        if (p.bloqueado) {
            op.disabled = true;
            op.title = 'Este ingreso está repartido a mano en partes: deshaz el reparto para emparejarlo.';
        }
        return op;
    }

    var pieCubrir = document.getElementById('ext-cubrir-pie');
    var btnGuardarCubrir = document.getElementById('ext-cubrir-guardar');
    var btnNoMas = document.getElementById('ext-cubrir-no-mas');
    var elegidosCubrir = null;   /* id -> importe del pago, en modo varios */
    var importeIngreso = 0;
    var inicialesCubrir = '';
    var huboCambioCubrir = false;

    function pintarResumen() {
        var ids = Object.keys(elegidosCubrir || {});
        var suma = ids.reduce(function (a, id) { return a + Math.max(elegidosCubrir[id], 0); }, 0);
        var texto = ids.length
            ? ids.length + (ids.length === 1 ? ' pago' : ' pagos') + ' · suman ' + euroTexto(suma) +
              ' · el ingreso es de ' + euroTexto(importeIngreso)
            : 'Marca los pagos que cubre este dinero.';
        if (ids.length && suma > importeIngreso + 0.005) texto += ' — no llega para todo: se reparte por fecha';
        document.getElementById('ext-cubrir-resumen').textContent = texto;
        var cambiado = ids.slice().sort().join(',') !== inicialesCubrir;
        btnGuardarCubrir.disabled = !cambiado;
        btnGuardarCubrir.textContent = ids.length ? 'Asignar ' + ids.length : 'Quitar emparejamiento';
    }

    /* Desde el ingreso: la lista se marca entera —varios pagos a la vez— y se
       guarda de una vez. `pregunta` es el paso que sigue a emparejar desde la
       fila de un pago: «¿hay más movimientos que asignar a este ingreso?». */
    function abrirIngreso(ingresoId, concepto, importe, pregunta) {
        movCubriendo = ingresoId;
        importeIngreso = importe;
        document.getElementById('ext-cubrir-concepto').textContent = concepto || '';
        document.getElementById('ext-cubrir-importe').textContent = euroTexto(importe);
        document.getElementById('ext-cubrir-titulo').textContent = pregunta
            ? '¿Hay más movimientos que quieras asignar a este ingreso?'
            : '¿Qué pagos cubre este dinero?';
        document.getElementById('ext-cubrir-ayuda').textContent = pregunta
            ? '— emparejado. Si este dinero de la reserva también pagó otros movimientos, márcalos y pulsa «Asignar».'
            : '— si es dinero que tenías apartado, marca los pagos a los que va (pueden ser varios) y el mes solo cargará lo que la reserva no cubra.';
        document.getElementById('ext-cubrir-titulillo').textContent = 'Gastos cercanos';
        document.getElementById('ext-cubrir-quitar').hidden = true;
        document.getElementById('ext-cubrir-puestos').hidden = true;
        document.getElementById('ext-cubrir-sin-reserva').hidden = true;
        btnNoMas.hidden = !pregunta;
        pieCubrir.hidden = true;
        listaCubrir.innerHTML = '<div class="ext-modal-cargando">Buscando movimientos cercanos…</div>';
        cajaCubrir.hidden = false;
        document.body.style.overflow = 'hidden';

        fetch(URL_CANDIDATOS + '?mov=' + encodeURIComponent(ingresoId), {
            headers: {'X-Requested-With': 'XMLHttpRequest'}
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (!data.ok) throw new Error('mal');
            listaCubrir.innerHTML = '';
            if (!data.candidatos.length) {
                listaCubrir.innerHTML = '<div class="ext-cubrir-vacio">No hay gastos en los dos meses de alrededor a los que emparejar esto.</div>';
                if (pregunta) { pieCubrir.hidden = false; btnGuardarCubrir.hidden = true; }
                return;
            }
            var elegidos = (data.elegidos || []).map(String);
            var varios = data.puede_varios !== false;
            document.getElementById('ext-cubrir-quitar').hidden = varios || !elegidos.length;
            elegidosCubrir = {};
            data.candidatos.forEach(function (p) {
                if (elegidos.indexOf(String(p.id)) >= 0) elegidosCubrir[p.id] = Math.abs(p.importe);
            });
            inicialesCubrir = Object.keys(elegidosCubrir).sort().join(',');

            data.candidatos.forEach(function (p) {
                var op = filaCandidato(p, elegidos.indexOf(String(p.id)) >= 0, varios);
                op.addEventListener('click', function () {
                    /* Un trozo de un ingreso ya repartido solo cambia de pago. */
                    if (!varios) { guardarCobertura(ingresoId, p.id); return; }
                    if (elegidosCubrir[p.id] !== undefined) {
                        delete elegidosCubrir[p.id];
                        op.classList.remove('elegida');
                    } else {
                        elegidosCubrir[p.id] = Math.abs(p.importe);
                        op.classList.add('elegida');
                    }
                    pintarResumen();
                });
                listaCubrir.appendChild(op);
            });
            if (varios) {
                btnGuardarCubrir.hidden = false;
                pieCubrir.hidden = false;
                pintarResumen();
            }
        }).catch(function () {
            listaCubrir.innerHTML = '<div class="ext-cubrir-vacio">No se ha podido cargar la lista.</div>';
        });
    }

    btnGuardarCubrir.addEventListener('click', function () {
        if (!movCubriendo || !elegidosCubrir) return;
        btnGuardarCubrir.disabled = true;
        postCobertura(movCubriendo, Object.keys(elegidosCubrir), false).then(function (data) {
            if (!data.ok) {
                btnGuardarCubrir.disabled = false;
                alert('No se ha podido emparejar: ' + (data.error || 'error'));
                return;
            }
            avisarSinDinero(data);
            window.location.reload();
        }).catch(function () { btnGuardarCubrir.disabled = false; });
    });
    btnNoMas.addEventListener('click', function () { window.location.reload(); });

    function abrirCubrir(boton) {
        var importe = parseFloat(boton.dataset.importe) || 0;
        var esGasto = importe < 0;
        if (!esGasto) {
            abrirIngreso(boton.dataset.movId, boton.dataset.concepto, importe, false);
            return;
        }
        movCubriendo = boton.dataset.movId;
        btnNoMas.hidden = true;
        pieCubrir.hidden = true;
        elegidosCubrir = null;

        document.getElementById('ext-cubrir-concepto').textContent = boton.dataset.concepto || '';
        document.getElementById('ext-cubrir-importe').textContent = euroTexto(importe);
        document.getElementById('ext-cubrir-titulo').textContent = '¿Pagaste parte de esto con la reserva?';
        document.getElementById('ext-cubrir-ayuda').textContent =
            '— elige el ingreso con el que metiste el dinero de la hucha. Lo que la reserva no cubra es lo que le pesará al mes.';
        document.getElementById('ext-cubrir-titulillo').textContent = 'Ingresos cercanos';
        document.getElementById('ext-cubrir-quitar').hidden = true;
        document.getElementById('ext-cubrir-puestos').hidden = true;
        var btnSin = document.getElementById('ext-cubrir-sin-reserva');
        btnSin.hidden = !boton.dataset.anual;
        btnSin.dataset.valor = boton.dataset.sinReserva ? '0' : '1';
        btnSin.textContent = boton.dataset.sinReserva
            ? 'Sí salió de la reserva: volver a repartirlo en el año'
            : 'La hucha no llegaba: no salió de la reserva, cuenta entero en el mes';
        listaCubrir.innerHTML = '<div class="ext-modal-cargando">Buscando movimientos cercanos…</div>';
        cajaCubrir.hidden = false;
        document.body.style.overflow = 'hidden';

        var gastoId = movCubriendo;
        fetch(URL_CANDIDATOS + '?mov=' + encodeURIComponent(gastoId), {
            headers: {'X-Requested-With': 'XMLHttpRequest'}
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (!data.ok) throw new Error('mal');

            /* Lo ya emparejado, para poder soltarlo sin ir a buscar la fila
               del ingreso, que es justo lo que no se encuentra. */
            var cajaPuestos = document.getElementById('ext-cubrir-puestos');
            var listaPuestos = document.getElementById('ext-cubrir-puestos-lista');
            listaPuestos.innerHTML = '';
            cajaPuestos.hidden = !data.puestos.length;
            data.puestos.forEach(function (c) {
                var fila = document.createElement('div');
                fila.className = 'ext-cubrir-puesta';
                var que = document.createElement('span');
                que.className = 'ext-cubrir-que';
                que.textContent = c.etiqueta;
                var cuanto = document.createElement('span');
                cuanto.className = 'ext-cubrir-cuanto';
                cuanto.textContent = euroTexto(c.importe);
                var soltar = document.createElement('button');
                soltar.type = 'button';
                soltar.className = 'ext-cubrir-soltar';
                soltar.textContent = 'quitar';
                soltar.addEventListener('click', function () { guardarCobertura(c.id, ''); });
                fila.append(que, cuanto, soltar);
                listaPuestos.appendChild(fila);
            });

            listaCubrir.innerHTML = '';
            if (!data.candidatos.length) {
                listaCubrir.innerHTML = '<div class="ext-cubrir-vacio">' +
                    'No hay ingresos en los dos meses de alrededor. Importa el traspaso con el que sacaste el dinero y vuelve aquí.' +
                    '</div>';
                return;
            }
            data.candidatos.forEach(function (p) {
                var op = filaCandidato(p, false, false);
                op.addEventListener('click', function () {
                    /* El que guarda es el ingreso elegido, y este pago se SUMA
                       a los que ya cubriera. Luego se pregunta si hay más. */
                    postCobertura(p.id, [gastoId], true).then(function (res) {
                        if (!res.ok) { alert('No se ha podido emparejar ese movimiento.'); return; }
                        avisarSinDinero(res);
                        huboCambioCubrir = true;
                        var concepto = p.etiqueta.replace(/^\d\d\/\d\d · /, '');
                        abrirIngreso(res.ingreso || p.id, concepto, p.importe, true);
                    }).catch(function () {});
                });
                listaCubrir.appendChild(op);
            });
        }).catch(function () {
            listaCubrir.innerHTML = '<div class="ext-cubrir-vacio">No se ha podido cargar la lista.</div>';
        });
    }

    function cerrarCubrir() {
        /* Si ya se emparejó algo (el primer paso desde la fila de un pago), la
           pantalla tiene que enseñarlo aunque se cierre sin asignar más. */
        if (huboCambioCubrir) { window.location.reload(); return; }
        cajaCubrir.hidden = true;
        document.body.style.overflow = '';
        movCubriendo = null;
    }

    document.addEventListener('click', function (e) {
        var boton = e.target.closest('.ext-cubre-boton');
        if (boton) { e.preventDefault(); abrirCubrir(boton); return; }
        if (e.target.closest('[data-cerrar-cubrir]')) cerrarCubrir();
    });
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && cajaCubrir && !cajaCubrir.hidden) cerrarCubrir();
    });

    var btnQuitarCobertura = document.getElementById('ext-cubrir-quitar');
    if (btnQuitarCobertura) btnQuitarCobertura.addEventListener('click', function () {
        if (movCubriendo) guardarCobertura(movCubriendo, '');
    });

    var btnSinReserva = document.getElementById('ext-cubrir-sin-reserva');
    if (btnSinReserva) btnSinReserva.addEventListener('click', function () {
        if (!movCubriendo) return;
        var body = new URLSearchParams();
        body.append('valor', btnSinReserva.dataset.valor || '0');
        fetch(URL_SIN_RESERVA.replace('__ID__', movCubriendo), {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'},
            body: body.toString()
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (!data.ok) { alert('No se ha podido guardar.'); return; }
            /* Cambia el peso del mes, los pilares y los KPI: recargar. */
            window.location.reload();
        }).catch(function () {});
    });

    var btnDeshacer = document.getElementById('ext-dividir-deshacer');
    if (btnDeshacer) btnDeshacer.addEventListener('click', function () {
        if (!movDividiendo) return;
        if (!confirm('¿Deshacer el reparto? El cobro volverá a contar entero.')) return;
        fetch(URL_DESHACER.replace('__ID__', movDividiendo), {
            method: 'POST',
            headers: {'X-CSRFToken': getCsrf(), 'X-Requested-With': 'XMLHttpRequest'}
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.ok) window.location.reload();
        }).catch(function () {});
    });
})();
