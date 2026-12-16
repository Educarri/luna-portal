// Tema del portal y del panel: sigue al sistema hasta que la persona elige claro u oscuro con el botón.
// La elección se guarda solo en este navegador (localStorage); si no se puede leer, sigue al sistema.
// Se carga en <head> sin defer para aplicar el tema antes de dibujar la página (sin parpadeo).
(function () {
  var raiz = document.documentElement;
  var sistemaOscuro = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  var CLAVE = "luna-tema";
  var CLAVE_VIEJA = "panel-tema";  // la usaba solo el panel; se migra una vez

  function valido(v) { return v === "claro" || v === "oscuro" ? v : null; }
  function leer() {
    try {
      var v = valido(localStorage.getItem(CLAVE));
      if (!v) {
        v = valido(localStorage.getItem(CLAVE_VIEJA));
        if (v) localStorage.setItem(CLAVE, v);
      }
      localStorage.removeItem(CLAVE_VIEJA);
      return v;
    } catch (e) { return null; }
  }
  function guardar(v) {
    try { localStorage.setItem(CLAVE, v); } catch (e) { /* sin almacenamiento: solo esta visita */ }
  }
  function esOscuro() {
    var elegido = raiz.getAttribute("data-tema");
    if (elegido) return elegido === "oscuro";
    return !!(sistemaOscuro && sistemaOscuro.matches);
  }
  function reflejar() {
    var oscuro = esOscuro();
    raiz.classList.toggle("tema-oscuro-activo", oscuro);
    var botones = document.querySelectorAll("[data-cambiar-tema]");
    for (var i = 0; i < botones.length; i++) {
      botones[i].setAttribute("aria-pressed", oscuro ? "true" : "false");
      botones[i].setAttribute("aria-label", oscuro ? "Cambiar a modo claro" : "Cambiar a modo oscuro");
      botones[i].setAttribute("title", oscuro ? "Modo claro" : "Modo oscuro");
    }
  }

  var inicial = leer();
  if (inicial) raiz.setAttribute("data-tema", inicial);
  reflejar();

  document.addEventListener("DOMContentLoaded", reflejar);
  document.addEventListener("click", function (evento) {
    if (!evento.target.closest("[data-cambiar-tema]")) return;
    var nuevo = esOscuro() ? "claro" : "oscuro";
    raiz.setAttribute("data-tema", nuevo);
    guardar(nuevo);
    reflejar();
  });
  if (sistemaOscuro && sistemaOscuro.addEventListener) sistemaOscuro.addEventListener("change", reflejar);
})();
