// Botón "Copiar" del panel: copia el valor del campo indicado en data-copiar.
document.addEventListener("click", function (evento) {
  var boton = evento.target.closest("[data-copiar]");
  if (!boton) return;
  var campo = document.getElementById(boton.getAttribute("data-copiar"));
  if (!campo) return;
  var avisar = function () {
    var texto = boton.textContent;
    boton.textContent = "¡Copiado!";
    setTimeout(function () { boton.textContent = texto; }, 2000);
  };
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(campo.value).then(avisar);
  } else {
    campo.select();
    document.execCommand("copy");
    avisar();
  }
});
