/*
  Busqueda en vivo para listas paginadas: <form data-filtro-vivo="#zona">.

  Mientras se escribe, pide al servidor la misma pagina con el filtro y cambia
  solo la zona de resultados (tabla y paginacion), sin recargar: el cursor se
  queda en el campo. La lista va paginada, asi que no se puede filtrar en el
  navegador como en la caja: los demas clientes no estan en la pagina.

  Sin JavaScript el formulario sigue funcionando con el boton Buscar.
*/
(function () {
  'use strict';

  function iniciar(form) {
    var zona = document.querySelector(form.getAttribute('data-filtro-vivo'));
    if (!zona || !window.fetch || !window.DOMParser) { return; }
    var espera = null;
    var pedido = null;
    var ultima = '';

    function direccion() {
      var params = new URLSearchParams(new FormData(form));
      params.delete('page');  // filtro nuevo: de vuelta a la primera pagina
      var q = params.toString();
      return (form.getAttribute('action') || location.pathname) + (q ? '?' + q : '');
    }

    function pedir() {
      var url = direccion();
      if (url === ultima) { return; }
      ultima = url;
      if (pedido && pedido.abort) { pedido.abort(); }
      pedido = window.AbortController ? new AbortController() : null;
      zona.classList.add('cargando');
      fetch(url, {
        credentials: 'same-origin',
        headers: { 'X-Requested-With': 'fetch' },
        signal: pedido ? pedido.signal : undefined,
      })
        .then(function (r) { return r.text(); })
        .then(function (html) {
          var doc = new DOMParser().parseFromString(html, 'text/html');
          var nueva = doc.querySelector(form.getAttribute('data-filtro-vivo'));
          if (nueva) { zona.innerHTML = nueva.innerHTML; }
          zona.classList.remove('cargando');
          // La direccion se queda con el filtro: al recargar o volver se ve igual.
          history.replaceState(null, '', url);
        })
        .catch(function (e) {
          if (e && e.name === 'AbortError') { return; }
          zona.classList.remove('cargando');
        });
    }

    form.addEventListener('input', function (e) {
      if (e.target.name !== 'q') { return; }
      clearTimeout(espera);
      espera = setTimeout(pedir, 280);
    });
    // Enter busca al momento, sin esperar.
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      clearTimeout(espera);
      pedir();
    });
  }

  function arrancar() {
    Array.prototype.forEach.call(document.querySelectorAll('form[data-filtro-vivo]'), iniciar);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', arrancar);
  } else {
    arrancar();
  }
})();
