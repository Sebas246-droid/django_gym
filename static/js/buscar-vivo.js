/*
 * Caja: filtra los productos mientras se escribe, sin recargar ni darle a
 * Buscar. Todos los productos ya vienen en la pagina, asi que es al momento.
 * Sin acentos ni mayusculas: "proteina" encuentra "Proteína".
 * Si la pagina vino filtrada del servidor y se busca algo mas amplio, se
 * pide de nuevo al servidor, porque esos productos no estan en la pagina.
 * ES5 a proposito: corre tambien en iPads viejos.
 */
(function () {
  function limpio(t) {
    t = (t || '').toLowerCase();
    return t.normalize ? t.normalize('NFD').replace(/[\u0300-\u036f]/g, '') : t;
  }

  document.addEventListener('DOMContentLoaded', function () {
    var form = document.querySelector('[data-buscar-vivo]');
    if (!form) return;
    var campo = form.querySelector('input[name=q]');
    var tarjetas = document.querySelectorAll('[data-buscar]');
    var vacio = document.querySelector('[data-sin-resultados][hidden], [data-sin-resultados]');
    var inicial = limpio(campo.value).trim();
    var espera = null;
    // Si la pagina vino de una categoria, solo trae esos productos: cambiar
    // de categoria entonces es pedir la pagina, no filtrar.
    var catInicial = form.getAttribute('data-categoria-inicial') || '';
    var catActual = catInicial;
    var botones = document.querySelectorAll('.pos-categorias [data-cat]');

    for (var i = 0; i < tarjetas.length; i++) {
      tarjetas[i]._texto = limpio(tarjetas[i].getAttribute('data-buscar'));
    }

    function filtrar() {
      var q = limpio(campo.value).trim();
      // Vino filtrada y ahora se busca otra cosa: faltan productos en la pagina.
      if (inicial && q.indexOf(inicial) === -1) {
        clearTimeout(espera);
        espera = setTimeout(function () { form.submit(); }, 400);
        return;
      }
      var palabras = q.split(/\s+/);
      var visibles = 0;
      for (var i = 0; i < tarjetas.length; i++) {
        var t = tarjetas[i];
        var ok = !catActual || t.getAttribute('data-categoria') === catActual;
        for (var j = 0; ok && j < palabras.length; j++) {
          if (palabras[j] && t._texto.indexOf(palabras[j]) === -1) { ok = false; break; }
        }
        t.hidden = !ok;
        if (ok) visibles++;
        // Al agregar al carrito se regresa con la misma busqueda.
        var oculto = t.querySelector('input[name=q]');
        if (oculto) oculto.value = campo.value;
        var ocultoCat = t.querySelector('input[name=categoria]');
        if (ocultoCat && !catInicial) ocultoCat.value = catActual;
      }
      if (vacio && tarjetas.length) vacio.hidden = visibles > 0;
    }

    if (!catInicial) {
      for (var b = 0; b < botones.length; b++) {
        botones[b].addEventListener('click', function (e) {
          e.preventDefault();
          catActual = this.getAttribute('data-cat');
          for (var k = 0; k < botones.length; k++) {
            botones[k].classList.toggle('activa', botones[k] === this);
          }
          filtrar();
        });
      }
    }

    campo.addEventListener('input', filtrar);
    // La "x" del buscador en Safari vacia el campo con el evento search.
    campo.addEventListener('search', filtrar);
  });
})();
