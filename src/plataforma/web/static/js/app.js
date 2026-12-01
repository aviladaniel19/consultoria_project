// Comportamiento del frontend. HTMX hace las peticiones; aquí solo hay ajustes de interfaz.
(function () {
  "use strict";

  // ---- tema claro / oscuro: el botón cambia el <meta name="color-scheme"> y el CSS lo refleja.
  // El valor inicial lo aplica un script en <head>. Sin elección guardada se sigue al sistema.
  var metaTema = document.querySelector('meta[name="color-scheme"]');
  var sistemaOscuro = matchMedia("(prefers-color-scheme: dark)");
  function temaVisible() {
    var c = metaTema.content;
    return c === "dark" || c === "light" ? c : (sistemaOscuro.matches ? "dark" : "light");
  }
  function aplicarTema(valor) { metaTema.content = valor === "dark" || valor === "light" ? valor : "light dark"; }
  document.addEventListener("click", function (ev) {
    if (!ev.target.closest("[data-cambiar-tema]")) return;
    var destino = temaVisible() === "dark" ? "light" : "dark";
    // si el destino coincide con el sistema, el usuario deshace su ajuste: no se fija (así sigue al
    // sistema cuando este cambie de tema por la noche); solo se guarda lo que difiere de él
    var valor = destino === (sistemaOscuro.matches ? "dark" : "light") ? null : destino;
    aplicarTema(valor);
    try { if (valor) localStorage.setItem("tema", valor); else localStorage.removeItem("tema"); } catch (e) { /* bloqueado */ }
  });
  // Política de Cookies: borrar la preferencia de tema guardada y volver a seguir al sistema
  document.addEventListener("click", function (ev) {
    if (!ev.target.closest("[data-restablecer-tema]")) return;
    try { localStorage.removeItem("tema"); } catch (e) { /* bloqueado */ }
    aplicarTema(null);
    var estado = document.querySelector("[data-restablecer-estado]");
    if (estado) estado.textContent = "Listo: se borró tu preferencia y ahora se sigue el tema de tu sistema.";
  });
  window.addEventListener("storage", function (ev) {   // otra pestaña cambió el tema
    if (ev.key === "tema" || ev.key === null) {
      try { aplicarTema(localStorage.getItem("tema")); } catch (e) { /* bloqueado */ }
    }
  });

  // ---- buscador universal: Ctrl+K o "/" lo enfocan; flechas recorren resultados; Esc cierra
  var buscador = document.getElementById("buscador");
  var resultados = document.getElementById("resultados");
  document.addEventListener("keydown", function (ev) {
    var enCampo = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
    if ((ev.key === "k" && (ev.ctrlKey || ev.metaKey)) || (ev.key === "/" && !enCampo)) {
      if (buscador) { ev.preventDefault(); buscador.focus(); buscador.select(); }
    }
    if (ev.key === "Escape" && resultados) { resultados.replaceChildren(); }
    if (ev.key === "Escape") {
      var abierto = document.querySelector(".menu-descarga[open]");
      if (abierto) { abierto.removeAttribute("open"); abierto.querySelector("summary").focus(); }
    }
    var esFlecha = ev.key === "ArrowDown" || ev.key === "ArrowUp";
    if (esFlecha && resultados && (resultados.contains(document.activeElement) || document.activeElement === buscador)) {
      var enlaces = Array.prototype.slice.call(resultados.querySelectorAll("a"));
      if (!enlaces.length) return;
      ev.preventDefault();
      var i = enlaces.indexOf(document.activeElement);
      i = ev.key === "ArrowDown" ? Math.min(i + 1, enlaces.length - 1) : i - 1;
      if (i < 0) buscador.focus(); else enlaces[i].focus();
    }
  });
  document.addEventListener("click", function (ev) {
    if (resultados && !ev.target.closest(".buscador")) resultados.replaceChildren();
    var menu = document.querySelector(".menu-descarga[open]");
    if (menu && !ev.target.closest(".menu-descarga")) menu.removeAttribute("open");
  });

  // ---- copiar al portapapeles, con respaldo si el navegador lo impide
  function avisar(texto) {
    var aviso = document.createElement("div");
    aviso.className = "aviso-copia";
    aviso.setAttribute("role", "status");
    aviso.textContent = texto;
    document.body.appendChild(aviso);
    setTimeout(function () { aviso.remove(); }, 1800);
  }
  document.addEventListener("click", function (ev) {
    var btn = ev.target.closest("[data-copiar]");
    if (!btn) return;
    var origen = document.getElementById(btn.getAttribute("data-copiar"));
    var texto = origen ? origen.textContent : btn.getAttribute("data-texto");
    function respaldo() {
      if (!origen) return;
      var rango = document.createRange();
      rango.selectNodeContents(origen);
      var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(rango);
      avisar("Texto seleccionado: usa Ctrl+C");
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(texto.trim()).then(function () { avisar("Copiado"); }, respaldo);
    } else { respaldo(); }
  });

  // ---- filtros del explorador: agregar y quitar filas
  document.addEventListener("click", function (ev) {
    var agregar = ev.target.closest("[data-agregar-filtro]");
    if (agregar) {
      var plantilla = document.getElementById("plantilla-filtro");
      var lista = document.getElementById("lista-filtros");
      lista.appendChild(plantilla.content.cloneNode(true));
      var vacio = document.querySelector(".sin-filtros");
      if (vacio) vacio.hidden = true;
      lista.lastElementChild.querySelector("select").focus();
    }
    var quitar = ev.target.closest("[data-quitar-filtro]");
    if (quitar) {
      var form = quitar.closest("form");
      quitar.closest(".filtro").remove();
      if (window.htmx) htmx.trigger(form, "submit");
    }
  });
  document.addEventListener("change", function (ev) {
    var el = ev.target;
    // los operadores "vacío" no usan valor; readonly y no disabled, para que la fila conserve
    // sus tres campos al enviarse y columnas, operadores y valores sigan emparejados
    if (el.matches(".filtro select[name=fo]")) {
      var valor = el.closest(".filtro").querySelector("[name=fv]");
      var sinValor = el.value === "vacio" || el.value === "no_vacio";
      valor.readOnly = sinValor;
      if (sinValor) valor.value = "";
    }
    if (el.matches("select[data-navegar]")) location.href = el.value;
    if (el.matches("[data-enviar-al-cambiar]") && el.form && window.htmx) htmx.trigger(el.form, "submit");
  });

  // ---- pestañas de la ficha: estado seleccionado y enlace directo por #
  document.addEventListener("click", function (ev) {
    var tab = ev.target.closest('.pestanas [role="tab"]');
    if (!tab) return;
    tab.parentElement.querySelectorAll('[role="tab"]').forEach(function (t) {
      t.setAttribute("aria-selected", t === tab ? "true" : "false");
      t.tabIndex = t === tab ? 0 : -1;                       // solo la activa entra en el orden de Tab
    });
    var panel = document.querySelector('[role="tabpanel"][aria-labelledby]');
    if (panel) panel.setAttribute("aria-labelledby", tab.id);
    history.replaceState(null, "", "#" + tab.dataset.pestana);
  });
  // flechas, Inicio y Fin mueven el foco entre pestañas; Enter o espacio la activan. El contenido se
  // pide al servidor, así que no se activa al pasar: cada flecha sería una petición.
  document.addEventListener("keydown", function (ev) {
    var tab = ev.target.closest && ev.target.closest('.pestanas [role="tab"]');
    if (!tab) return;
    var tabs = Array.prototype.slice.call(tab.parentElement.querySelectorAll('[role="tab"]'));
    var i = tabs.indexOf(tab);
    var j = { ArrowRight: (i + 1) % tabs.length, ArrowLeft: (i - 1 + tabs.length) % tabs.length,
              Home: 0, End: tabs.length - 1 }[ev.key];
    if (j === undefined) return;
    ev.preventDefault();
    tabs[j].focus();
    tabs[j].scrollIntoView({ block: "nearest", inline: "nearest" });
  });
  document.addEventListener("DOMContentLoaded", function () {
    var hash = location.hash.replace("#", "");
    var tab = hash && document.querySelector('.pestanas [data-pestana="' + hash + '"]');
    if (tab && tab.getAttribute("aria-selected") !== "true") tab.click();
  });
})();

// ---- carga de datos
(function () {
  "use strict";
  // zona de archivo: muestra el nombre elegido y resalta al arrastrar encima
  document.addEventListener("change", function (ev) {
    var input = ev.target;
    if (input.matches("[data-nombre-archivo]")) {
      var zona = input.closest(".zona-archivo");
      var texto = zona.querySelector("[data-texto-archivo]");
      if (input.files.length) { texto.textContent = input.files[0].name; zona.classList.add("con-archivo"); }
    }
    // reemplazar archivo desde Salud: se envía al elegirlo
    if (input.matches("[data-enviar-al-elegir]") && input.files.length) input.form.submit();
  });
  ["dragenter", "dragover"].forEach(function (tipo) {
    document.addEventListener(tipo, function (ev) {
      var zona = ev.target.closest && ev.target.closest(".zona-archivo");
      if (zona) zona.classList.add("encima");
    });
  });
  ["dragleave", "drop"].forEach(function (tipo) {
    document.addEventListener(tipo, function (ev) {
      var zona = ev.target.closest && ev.target.closest(".zona-archivo");
      if (zona) zona.classList.remove("encima");
    });
  });
  // configuración típica de las APIs de datos.gov.co (Socrata)
  document.addEventListener("click", function (ev) {
    if (!ev.target.closest("[data-preset-socrata]")) return;
    var form = document.getElementById("form-api");
    form.paginacion.value = "offset";
    form.param_limite.value = "$limit";
    form.param_desplazamiento.value = "$offset";
    form.tam_pagina.value = "1000";
    form.querySelector("details.avanzado").open = true;
    ev.target.textContent = "Paginación de datos.gov.co configurada";
  });
})();

// ---- casillas de consentimiento ligadas a un dato personal opcional: son obligatorias solo si ese campo se llena
// (el servidor lo exige igual; esto solo evita enviar un formulario que va a ser rechazado)
(function () {
  "use strict";
  function ajustar(form) {
    form.querySelectorAll("fieldset[data-si-campo]").forEach(function (fs) {
      var campo = form.elements[fs.getAttribute("data-si-campo")];
      var lleno = !!campo && campo.value.trim() !== "";
      fs.querySelectorAll("input[type=checkbox]").forEach(function (c) { c.required = lleno; });
    });
  }
  document.addEventListener("input", function (ev) { if (ev.target.form) ajustar(ev.target.form); });
  document.addEventListener("DOMContentLoaded", function () { document.querySelectorAll("form").forEach(ajustar); });
})();

// ---- validación de formularios: el error aparece solo después de que la persona interactúa
(function () {
  "use strict";
  var contador = 0, anuncio = null;

  // una región cortés para toda la página: anuncia el error al salir del campo, un instante
  // después para no pisar la lectura del campo siguiente
  function anunciar(texto) {
    if (!anuncio) {
      anuncio = document.createElement("div");
      anuncio.className = "solo-lector";
      anuncio.setAttribute("aria-live", "polite");
      document.body.append(anuncio);
    }
    anuncio.textContent = "";
    setTimeout(function () { anuncio.textContent = texto; }, 400);
  }
  function nombreDe(campo) {
    var etiqueta = campo.labels && campo.labels[0];
    if (!etiqueta) return "";
    var copia = etiqueta.cloneNode(true);
    copia.querySelectorAll("input, select, textarea, .error-campo").forEach(function (n) { n.remove(); });
    return copia.textContent.replace(/\s+/g, " ").trim();
  }
  // el mensaje solo se enlaza con aria-describedby mientras se muestra: el texto al que apunta
  // aria-describedby se lee aunque esté oculto
  function describir(campo, id, mostrar) {
    var ids = (campo.getAttribute("aria-describedby") || "").split(/\s+/).filter(function (x) { return x && x !== id; });
    if (mostrar) ids.push(id);
    if (ids.length) campo.setAttribute("aria-describedby", ids.join(" "));
    else campo.removeAttribute("aria-describedby");
  }
  function revisar(campo, anunciarError) {
    if (!campo.willValidate || campo.type === "hidden") return;
    var invalido = campo.matches(":user-invalid");   // solo tras interactuar o intentar enviar
    campo.setAttribute("aria-invalid", invalido ? "true" : "false");
    var aviso = campo._aviso;
    if (!invalido) {
      if (aviso) { describir(campo, aviso.id, false); aviso.remove(); campo._aviso = null; }
      return;
    }
    if (!aviso) {
      aviso = campo._aviso = document.createElement("span");
      aviso.className = "error-campo";
      aviso.id = "error-campo-" + (++contador);
      aviso.setAttribute("aria-hidden", "true");     // se ve; el lector de pantalla lo recibe como descripción
      var etiqueta = campo.closest("label");
      if (etiqueta && !etiqueta.classList.contains("zona-archivo")) etiqueta.append(aviso);
      else (etiqueta || campo).insertAdjacentElement("afterend", aviso);
    }
    var previo = aviso.textContent;
    aviso.textContent = campo.validationMessage;
    describir(campo, aviso.id, true);
    if (anunciarError && previo !== aviso.textContent) anunciar((nombreDe(campo) + ": " + aviso.textContent).replace(/^: /, ""));
  }

  // un campo con restricciones empieza en aria-invalid="false": Firefox y Safari exponen un campo
  // obligatorio vacío como inválido desde que carga la página
  function iniciar(raiz) {
    if (!raiz.querySelectorAll) return;
    raiz.querySelectorAll("[required], [min], [max], [pattern], input[type=url], input[type=email]").forEach(function (c) {
      if (c.willValidate && !c.hasAttribute("aria-invalid")) c.setAttribute("aria-invalid", "false");
    });
  }
  document.addEventListener("DOMContentLoaded", function () { iniciar(document); });
  document.addEventListener("htmx:load", function (ev) { iniciar(ev.target); });

  ["focusout", "change", "input"].forEach(function (tipo) {
    document.addEventListener(tipo, function (ev) {
      var c = ev.target;
      if (c.matches && c.matches("input, select, textarea")) revisar(c, tipo !== "input");
    }, true);
  });
  // tras un envío fallido el navegador lleva el foco al primer campo inválido y el lector lo anuncia
  document.addEventListener("invalid", function (ev) { revisar(ev.target, false); }, true);

  // ---- imprimir o guardar como PDF (recibo de AWS)
  document.addEventListener("click", function (ev) {
    if (ev.target.closest("[data-imprimir]")) window.print();
  });

  // ---- confirmación antes de acciones que no se deshacen fácil (desactivar una cuenta, revocar una clave).
  // El botón o el formulario llevan data-confirmar="pregunta". Sin JavaScript la acción se envía sin preguntar.
  document.addEventListener("submit", function (ev) {
    var boton = ev.submitter;
    var pregunta = (boton && boton.getAttribute("data-confirmar")) || ev.target.getAttribute("data-confirmar");
    if (pregunta && !window.confirm(pregunta)) ev.preventDefault();
  });
})();
