/*
 * Un formulario se manda una sola vez. En el iPad, con una foto que tarda en
 * subir, un segundo toque en "Guardar" mandaba otra vez el alta y salia el
 * mismo socio dos veces con numeros distintos.
 *
 * Se bloquea despues de que el formulario de verdad se envio: si otro script
 * cancelo el envio (por ejemplo, falta la firma), el boton sigue vivo.
 * En ES5 a proposito: corre tambien en iPads viejos.
 */
(function () {
  function botones(form) {
    return form.querySelectorAll('button[type="submit"], button:not([type]), input[type="submit"]');
  }

  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!form || (form.method || '').toLowerCase() !== 'post') return;
    setTimeout(function () {
      if (e.defaultPrevented) return;
      var lista = botones(form);
      for (var i = 0; i < lista.length; i++) {
        lista[i].disabled = true;
        lista[i].setAttribute('data-bloqueado', '');
      }
      form.setAttribute('aria-busy', 'true');
      // Por si la red se cae y la pagina no cambia: que se pueda reintentar.
      setTimeout(function () { liberar(form); }, 15000);
    }, 0);
  });

  function liberar(form) {
    var lista = form.querySelectorAll('[data-bloqueado]');
    for (var i = 0; i < lista.length; i++) {
      lista[i].disabled = false;
      lista[i].removeAttribute('data-bloqueado');
    }
    form.removeAttribute('aria-busy');
  }

  // Al volver con "atras" el navegador puede mostrar la pagina congelada.
  window.addEventListener('pageshow', function () {
    var formas = document.querySelectorAll('form[aria-busy]');
    for (var i = 0; i < formas.length; i++) liberar(formas[i]);
  });
})();
