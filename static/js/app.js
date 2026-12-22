/* Lo que comparten todas las pantallas: menú, avisos y chat del asistente.
   Vive aquí y no dentro de base.html para que el navegador lo guarde una vez
   en vez de volver a descargarlo con cada página. */
(function () {
"use strict";

function getCsrf() {
    var m = document.cookie.match(/csrftoken=([^;]+)/);
    return m ? m[1] : "";
}

/* Todo lo que se mete en innerHTML y ha escrito alguien (el nombre de un
   fondo, de una casa...) pasa por aquí: es texto, nunca HTML. */
function escapar(texto) {
    return String(texto == null ? "" : texto).replace(/[&<>"']/g, function (c) {
        return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c];
    });
}

function cuandoLibre(fn) {
    if ("requestIdleCallback" in window) requestIdleCallback(fn, {timeout: 3000});
    else setTimeout(fn, 600);
}

// ─── Avisos de la página ───
document.querySelectorAll('.app-mensaje-cerrar').forEach(function (b) {
    b.addEventListener('click', function () { b.closest('.app-mensaje').remove(); });
});

// ─── Navegación ───
function cerrarMenus() {
    document.querySelectorAll(".nav-user-menu").forEach(function (m) { m.classList.remove("open"); });
    document.querySelectorAll(".nav-user-toggle").forEach(function (t) { t.setAttribute("aria-expanded", false); });
    var avisos = document.getElementById("nav-bell-panel");
    if (avisos) avisos.classList.remove("open");
}

(function () {
    // --- Hamburguesa (sidebar off-canvas en móvil) ---
    const navToggle = document.querySelector(".nav-toggle");
    const sidebar = document.querySelector(".sidebar");
    const sidebarBackdrop = document.getElementById("sidebar-backdrop");
    function cerrarSidebar() {
        if (!sidebar) return;
        sidebar.classList.remove("nav-open");
        if (navToggle) navToggle.setAttribute("aria-expanded", false);
    }
    if (navToggle && sidebar) {
        navToggle.addEventListener("click", function (e) {
            e.stopPropagation();
            const open = sidebar.classList.toggle("nav-open");
            navToggle.setAttribute("aria-expanded", open);
        });
    }
    if (sidebarBackdrop) {
        sidebarBackdrop.addEventListener("click", cerrarSidebar);
    }
    const botonMas = document.querySelector(".barra-movil-mas");
    if (botonMas && sidebar) {
        botonMas.addEventListener("click", function (e) {
            e.stopPropagation();
            const open = sidebar.classList.toggle("nav-open");
            if (navToggle) navToggle.setAttribute("aria-expanded", open);
        });
    }

    // --- Dropdowns ---
    document.querySelectorAll(".nav-user-toggle").forEach(function (toggle) {
        const menu = toggle.nextElementSibling;
        if (!menu || !menu.classList.contains("nav-user-menu")) return;
        toggle.addEventListener("click", function (e) {
            e.stopPropagation();
            const abrir = !menu.classList.contains("open");
            cerrarMenus();
            menu.classList.toggle("open", abrir);
            toggle.setAttribute("aria-expanded", abrir);
        });
    });

    document.addEventListener("click", function (e) {
        // Dentro del panel de avisos se puede leer y pulsar sin que se cierre.
        if (e.target.closest && e.target.closest(".nav-bell-panel")) return;
        cerrarMenus();
    });
    document.addEventListener("keydown", function (e) {
        if (e.key !== "Escape") return;
        cerrarMenus();
        cerrarSidebar();
    });
})();

// ─── Campana de notificaciones ───
(function () {
    var bellBtn = document.getElementById("nav-bell-btn");
    var bellPanel = document.getElementById("nav-bell-panel");
    var bellDot = document.getElementById("nav-bell-dot");
    var bellList = document.getElementById("nav-bell-list");
    var dismissAllBtn = document.getElementById("nav-bell-dismiss-all");

    if (!bellBtn) return;

    /* El punto rojo se recuerda un par de minutos por pestaña: preguntarlo en
       cada página era una petición más por clic para una respuesta que casi
       nunca cambia. Al abrir el panel siempre se pregunta de nuevo. */
    var CLAVE_AVISOS = "treasure_avisos", VIGENCIA = 120000;
    function recordar(hay) {
        try { sessionStorage.setItem(CLAVE_AVISOS, JSON.stringify({t: Date.now(), hay: hay})); } catch (e) {}
    }
    function recordado() {
        try {
            var v = JSON.parse(sessionStorage.getItem(CLAVE_AVISOS));
            return v && Date.now() - v.t < VIGENCIA ? v : null;
        } catch (e) { return null; }
    }

    function renderNotificaciones(items) {
        recordar(!!(items && items.length));
        if (!items || items.length === 0) {
            bellDot.classList.remove("visible");
            bellList.innerHTML = '<div class="nav-bell-empty">Sin notificaciones pendientes</div>';
            return;
        }
        bellDot.classList.add("visible");
        bellList.innerHTML = items.map(function (a) {
            return '<div class="nav-bell-item ' + escapar(a.tipo) + '" data-key="' + escapar(a.key) + '">' +
                '<span class="nav-bell-icon"><svg class="icon"><use href="#i-info"/></svg></span>' +
                '<div class="nav-bell-body">' +
                '<span class="nav-bell-text">' + escapar(a.texto) + '</span>' +
                '<div class="nav-bell-actions">' +
                '<a href="' + escapar(a.link) + '" class="nav-bell-action-link">' + escapar(a.link_text) + '</a>' +
                '<button class="nav-bell-dismiss" data-key="' + escapar(a.key) + '" title="Descartar">Descartar</button>' +
                '</div></div></div>';
        }).join("");

        bellList.querySelectorAll(".nav-bell-dismiss").forEach(function (btn) {
            btn.addEventListener("click", function (e) {
                e.stopPropagation();
                dismissar(btn.dataset.key);
            });
        });
    }

    function cargarNotificaciones() {
        fetch("/ui/notificaciones/", {headers: {"X-Requested-With": "XMLHttpRequest"}})
            .then(function (r) { return r.json(); })
            .then(function (data) { renderNotificaciones(data.alertas); })
            .catch(function () {
                bellList.innerHTML = '<div class="nav-bell-empty">Error al cargar notificaciones</div>';
            });
    }

    function dismissar(key) {
        fetch("/ui/notificaciones/descartar/", {
            method: "POST",
            headers: {
                "X-CSRFToken": getCsrf(),
                "Content-Type": "application/json",
                "X-Requested-With": "XMLHttpRequest"
            },
            body: JSON.stringify({key: key})
        }).then(function (r) { return r.json(); })
          .then(function (data) { renderNotificaciones(data.alertas); });
    }

    dismissAllBtn.addEventListener("click", function (e) {
        e.stopPropagation();
        fetch("/ui/notificaciones/descartar-todas/", {
            method: "POST",
            headers: {
                "X-CSRFToken": getCsrf(),
                "Content-Type": "application/json",
                "X-Requested-With": "XMLHttpRequest"
            },
            body: JSON.stringify({})
        }).then(function (r) { return r.json(); })
          .then(function (data) { renderNotificaciones(data.alertas); });
    });

    bellBtn.addEventListener("click", function (e) {
        e.stopPropagation();
        var isOpen = !bellPanel.classList.contains("open");
        cerrarMenus();
        bellPanel.classList.toggle("open", isOpen);
        if (isOpen) cargarNotificaciones();
    });

    // El punto rojo, cuando el navegador ya no tenga nada mejor que hacer.
    var previo = recordado();
    if (previo) {
        bellDot.classList.toggle("visible", previo.hay);
    } else {
        cuandoLibre(function () {
            fetch("/ui/notificaciones/", {headers: {"X-Requested-With": "XMLHttpRequest"}})
                .then(function (r) { return r.json(); })
                .then(function (data) {
                    var hay = !!(data.alertas && data.alertas.length);
                    recordar(hay);
                    bellDot.classList.toggle("visible", hay);
                }).catch(function () {});
        });
    }
})();

// ─── Chat del asistente ───
(function () {
    var toggleBtn = document.getElementById("ia-chat-toggle-btn");
    var panel = document.getElementById("ia-chat-panel");
    if (!toggleBtn) return;

    var transcript = document.getElementById("ia-chat-transcript");
    var proposalSlot = document.getElementById("ia-chat-proposal-slot");
    var form = document.getElementById("ia-chat-form");
    var input = document.getElementById("ia-chat-input");
    var nuevaBtn = document.getElementById("ia-chat-nueva");
    var minimizarBtn = document.getElementById("ia-chat-minimizar");
    var selectAgente = document.getElementById("ia-chat-agente");

    var STORAGE_KEY = "ia_chat_state";
    var MENSAJE_BIENVENIDA = transcript.innerHTML;

    function leerEstado() {
        try { return JSON.parse(localStorage.getItem(STORAGE_KEY)) || {}; } catch (e) { return {}; }
    }
    function guardarEstado(estado) {
        try { localStorage.setItem(STORAGE_KEY, JSON.stringify(estado)); } catch (e) {}
    }

    function renderMensaje(rol, texto) {
        var el = document.createElement("div");
        el.className = "ia-chat-bubble " + rol;
        if (rol === "assistant" && window.renderMarkdownIA) {
            el.innerHTML = window.renderMarkdownIA(texto);
        } else {
            el.textContent = texto;
        }
        transcript.appendChild(el);
        el.scrollIntoView({block: "end"});
        return el;
    }

    function renderPaso(texto) {
        var el = document.createElement("div");
        el.className = "ia-chat-paso";
        el.textContent = texto;
        transcript.appendChild(el);
        el.scrollIntoView({block: "end"});
        return el;
    }

    function renderThinking() {
        var el = document.createElement("div");
        el.className = "ia-chat-thinking";
        el.setAttribute("aria-label", "El asistente está pensando");
        el.innerHTML = "<span></span><span></span><span></span>";
        transcript.appendChild(el);
        el.scrollIntoView({block: "end"});
        return el;
    }

    function cargarConversacion(convId) {
        transcript.innerHTML = "";
        proposalSlot.innerHTML = "";
        fetch("/asistente-ia/api/conversaciones/" + convId + "/mensajes/")
            .then(function (r) { return r.json(); })
            .then(function (data) {
                (data.mensajes || []).forEach(function (m) {
                    if (m.rol === "system") renderPaso(m.contenido);
                    else renderMensaje(m.rol, m.contenido);
                });
                selectAgente.value = data.agente_id ? String(data.agente_id) : "ninguno";
                if (data.accion_propuesta) renderPropuesta(data.accion_propuesta);
            });
    }

    function cargarAgentes(seleccionado) {
        return fetch("/asistente-ia/api/agentes/")
            .then(function (r) { return r.json(); })
            .then(function (data) {
                selectAgente.innerHTML = '<option value="ninguno">Sin agente</option>';
                (data.agentes || []).forEach(function (a) {
                    var opt = document.createElement("option");
                    opt.value = a.id;
                    opt.textContent = a.nombre + (a.es_predeterminado ? " (predeterminado)" : "");
                    selectAgente.appendChild(opt);
                });
                var estadoActual = leerEstado();
                var elegido = seleccionado || estadoActual.agenteId;
                if (elegido) selectAgente.value = String(elegido);
                if (!selectAgente.value) selectAgente.value = "ninguno";
            });
    }

    selectAgente.addEventListener("change", function () {
        var estadoActual = leerEstado();
        estadoActual.agenteId = selectAgente.value;
        guardarEstado(estadoActual);
        if (estadoActual.conversacionId) {
            fetch("/asistente-ia/api/conversaciones/" + estadoActual.conversacionId + "/agente/", {
                method: "POST",
                headers: {"X-CSRFToken": getCsrf(), "Content-Type": "application/json"},
                body: JSON.stringify({agente_id: selectAgente.value})
            }).then(function (r) { return r.json(); }).then(function (data) {
                if (data.ok) renderPaso("Agente cambiado a: " + data.titulo);
            });
        }
    });

    /* Los agentes y la conversación se piden la primera vez que se abre el
       chat, no en cada página: casi siempre está cerrado. */
    var preparado = false;
    function abrir() {
        panel.classList.add("open");
        if (preparado) return;
        preparado = true;
        cargarAgentes().then(function () {
            var actual = leerEstado();
            if (actual.conversacionId) cargarConversacion(actual.conversacionId);
        }).catch(function () { preparado = false; });
    }

    var estado = leerEstado();
    if (estado.open) abrir();

    toggleBtn.addEventListener("click", function () {
        var abierto = !panel.classList.contains("open");
        if (abierto) { abrir(); input.focus(); } else panel.classList.remove("open");
        estado = leerEstado();
        estado.open = abierto;
        guardarEstado(estado);
    });

    minimizarBtn.addEventListener("click", function () {
        panel.classList.remove("open");
        estado = leerEstado();
        estado.open = false;
        guardarEstado(estado);
    });

    function crearConversacion() {
        return fetch("/asistente-ia/api/conversaciones/nueva/", {
            method: "POST",
            headers: {"X-CSRFToken": getCsrf(), "Content-Type": "application/json"},
            body: JSON.stringify({agente_id: selectAgente.value})
        }).then(function (r) { return r.json(); });
    }

    nuevaBtn.addEventListener("click", function () {
        crearConversacion().then(function (data) {
            estado = leerEstado();
            estado.conversacionId = data.id;
            estado.open = true;
            guardarEstado(estado);
            panel.classList.add("open");
            transcript.innerHTML = MENSAJE_BIENVENIDA;
            proposalSlot.innerHTML = "";
        });
    });

    form.addEventListener("submit", function (e) {
        e.preventDefault();
        var texto = input.value.trim();
        if (!texto) return;
        estado = leerEstado();
        input.value = "";
        if (!estado.conversacionId) {
            crearConversacion().then(function (data) {
                estado.conversacionId = data.id;
                guardarEstado(estado);
                enviarMensaje(estado.conversacionId, texto);
            });
        } else {
            enviarMensaje(estado.conversacionId, texto);
        }
    });

    function enviarMensaje(convId, texto) {
        renderMensaje("user", texto);
        var indicador = renderThinking();

        // El agente puede encadenar varias consultas con Opus/Sonnet, que
        // son lentos. Damos margen amplio (el servidor acota el turno a
        // ~230 s) y solo abortamos si se supera claramente ese margen.
        var controlador = ("AbortController" in window) ? new AbortController() : null;
        var temporizador = setTimeout(function () {
            if (controlador) controlador.abort();
        }, 290000);

        fetch("/asistente-ia/api/conversaciones/" + convId + "/mensajes/", {
            method: "POST",
            headers: {"X-CSRFToken": getCsrf(), "Content-Type": "application/json"},
            body: JSON.stringify({mensaje: texto}),
            signal: controlador ? controlador.signal : undefined
        }).then(function (r) { return r.json(); }).then(function (data) {
            clearTimeout(temporizador);
            indicador.remove();
            (data.pasos || []).forEach(renderPaso);
            if (data.error) { renderMensaje("error", data.error); return; }
            renderMensaje("assistant", data.respuesta);
            if (data.accion_propuesta) renderPropuesta(data.accion_propuesta);
        }).catch(function (err) {
            clearTimeout(temporizador);
            indicador.remove();
            if (err && err.name === "AbortError") {
                renderMensaje("error", "El asistente ha tardado demasiado. Prueba con Haiku o con una pregunta más concreta.");
            } else {
                renderMensaje("error", "No se pudo contactar con el asistente. Reinténtalo en unos segundos.");
            }
        });
    }

    function renderPropuesta(accion) {
        proposalSlot.innerHTML =
            '<div class="ia-chat-bubble assistant"><strong>Propuesta:</strong> ' + escapar(accion.resumen) +
            '<div style="margin-top:8px;">' +
            '<button type="button" class="ia-confirmar" data-id="' + escapar(accion.id) + '">Confirmar</button> ' +
            '<button type="button" class="ia-rechazar" data-id="' + escapar(accion.id) + '">Rechazar</button>' +
            '</div></div>';
        proposalSlot.querySelector(".ia-confirmar").addEventListener("click", function () {
            resolverAccion(accion.id, "confirmar");
        });
        proposalSlot.querySelector(".ia-rechazar").addEventListener("click", function () {
            resolverAccion(accion.id, "rechazar");
        });
    }

    function resolverAccion(id, tipo) {
        fetch("/asistente-ia/api/acciones/" + id + "/" + tipo + "/", {
            method: "POST",
            headers: {"X-CSRFToken": getCsrf()}
        }).then(function (r) { return r.json(); }).then(function (data) {
            proposalSlot.innerHTML = "";
            renderMensaje("assistant", data.mensaje || "Listo.");
        });
    }

    document.querySelectorAll(".ia-chat-abrir").forEach(function (btn) {
        btn.addEventListener("click", function () {
            estado = leerEstado();
            estado.open = true;
            guardarEstado(estado);
            abrir();
            input.focus();
        });
    });
})();

})();
