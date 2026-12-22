/*
 * Avisa al momento si el telefono que se teclea ya es de un socio, con
 * botones para editar sus datos o venderle membresia. Asi no se inscribe dos
 * veces a quien vuelve. No bloquea nada: un familiar puede compartir numero.
 * Campos marcados con data-telefono-registrado="<url>". ES5 a proposito.
 */
(function () {
  var espera = null;

  function esc(t) {
    var d = document.createElement('div');
    d.textContent = t == null ? '' : String(t);
    return d.innerHTML;
  }

  function caja(campo) {
    var c = campo.nextElementSibling;
    if (!c || !c.classList.contains('aviso-telefono')) {
      c = document.createElement('div');
      c.className = 'aviso-telefono';
      c.hidden = true;
      campo.parentNode.insertBefore(c, campo.nextSibling);
    }
    return c;
  }

  function revisar(campo) {
    var digitos = campo.value.replace(/\D/g, '');
    var c = caja(campo);
    if (digitos.length < 7) { c.hidden = true; return; }
    var url = campo.getAttribute('data-telefono-registrado') +
      '?tel=' + encodeURIComponent(digitos) +
      '&excluir=' + encodeURIComponent(campo.getAttribute('data-excluir') || '');
    var xhr = new XMLHttpRequest();
    xhr.open('GET', url);
    xhr.onload = function () {
      if (xhr.status !== 200) return;
      // Si siguio tecleando, esta respuesta ya no es la del numero de ahora.
      if (campo.value.replace(/\D/g, '') !== digitos) return;
      var socios = JSON.parse(xhr.responseText).socios;
      if (!socios.length) { c.hidden = true; return; }
      var html = '<strong>Este telefono ya esta registrado</strong>';
      for (var i = 0; i < socios.length; i++) {
        var s = socios[i];
        html += '<div class="aviso-telefono-socio">' +
          '<a href="' + esc(s.ficha) + '">' + esc(s.nombre) + '</a> ' +
          '<span class="texto-tenue">#' + esc(s.numero) + '</span>' +
          '<span class="aviso-telefono-botones">' +
          '<a href="' + esc(s.editar) + '" class="btn btn-mini">Editar datos</a>' +
          '<a href="' + esc(s.vender) + '" class="btn btn-mini">Vender membresia</a>' +
          '</span></div>';
      }
      html += '<small class="texto-tenue">Si es otra persona (un familiar), sigue llenando.</small>';
      c.innerHTML = html;
      c.hidden = false;
    };
    xhr.send();
  }

  document.addEventListener('input', function (e) {
    var campo = e.target;
    if (!campo || !campo.hasAttribute || !campo.hasAttribute('data-telefono-registrado')) return;
    clearTimeout(espera);
    espera = setTimeout(function () { revisar(campo); }, 350);
  });
})();
