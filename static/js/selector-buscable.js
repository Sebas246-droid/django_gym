/*
  Selector con buscador: convierte un <select data-buscable> en un campo donde
  se escribe el numero o el nombre y salen solo las coincidencias.

  Una lista de cien socios en un select no se puede recorrer en la caja: hay
  que bajar y bajar hasta encontrar a la persona. Aqui se teclea "1024" o
  "abi" y listo. El select original se queda (oculto) y es el que se manda en
  el formulario, asi que el servidor no cambia y sin JavaScript sigue
  funcionando el select normal.

  Teclado: flechas para moverse, Enter elige, Escape cierra.
*/
(function () {
  'use strict';

  function normalizar(texto) {
    return (texto || '')
      .toLowerCase()
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .trim();
  }

  function mejorar(select) {
    var vacia = select.querySelector('option[value=""]');
    var textoVacio = vacia ? vacia.textContent.trim() : '';
    var opciones = Array.prototype.filter
      .call(select.options, function (o) { return o.value !== ''; })
      .map(function (o) {
        var texto = o.textContent.trim();
        var numero = texto.split(' - ')[0];
        return { valor: o.value, texto: texto, numero: numero, buscar: normalizar(texto) };
      });

    var caja = document.createElement('div');
    caja.className = 'buscable';
    var campo = document.createElement('input');
    // text y no search: asi toma el estilo de los demas campos del formulario.
    campo.type = 'text';
    campo.setAttribute('enterkeyhint', 'done');
    campo.autocomplete = 'off';
    campo.className = 'buscable-campo';
    // Sin elegir a nadie se lee que es venta de mostrador y como buscar.
    var pista = (textoVacio ? textoVacio + ' \u00b7 ' : '') +
      (select.dataset.buscable || 'escribe numero o nombre').toLowerCase();
    campo.placeholder = pista;
    campo.setAttribute('role', 'combobox');
    campo.setAttribute('aria-expanded', 'false');
    if (select.id) {
      campo.id = select.id;
      select.id = select.id + '-original';
    }
    var quitar = document.createElement('button');
    quitar.type = 'button';
    quitar.className = 'buscable-quitar';
    quitar.setAttribute('aria-label', 'Quitar');
    quitar.textContent = '\u00d7';
    var lista = document.createElement('ul');
    lista.className = 'buscable-lista';
    lista.setAttribute('role', 'listbox');
    lista.hidden = true;

    caja.appendChild(campo);
    caja.appendChild(quitar);
    caja.appendChild(lista);
    select.parentNode.insertBefore(caja, select);
    select.hidden = true;
    select.tabIndex = -1;

    var visibles = [];
    var marcada = -1;

    function elegida() {
      return opciones.filter(function (o) { return o.valor === select.value; })[0];
    }

    function mostrarElegida() {
      var o = elegida();
      campo.value = o ? o.texto : '';
      campo.placeholder = o ? '' : pista;
      caja.classList.toggle('con-valor', !!o);
    }

    function elegir(o) {
      select.value = o ? o.valor : '';
      select.dispatchEvent(new Event('change', { bubbles: true }));
      cerrar();
      mostrarElegida();
    }

    function cerrar() {
      lista.hidden = true;
      campo.setAttribute('aria-expanded', 'false');
      marcada = -1;
    }

    function pintar() {
      var q = normalizar(campo.value);
      var o = elegida();
      if (o && campo.value === o.texto) { q = ''; }
      if (q) {
        // El numero exacto va primero; luego los que empiezan igual; luego
        // los que lo contienen en cualquier parte del nombre.
        visibles = opciones
          .map(function (op) {
            var peso = op.numero === q ? 0
              : op.numero.indexOf(q) === 0 ? 1
              : op.buscar.split(/\s+/).some(function (p) { return p.indexOf(q) === 0; }) ? 2
              : op.buscar.indexOf(q) !== -1 ? 3 : -1;
            return { op: op, peso: peso };
          })
          .filter(function (x) { return x.peso >= 0; })
          .sort(function (a, b) { return a.peso - b.peso; })
          .map(function (x) { return x.op; });
      } else {
        visibles = opciones.slice();
      }
      visibles = visibles.slice(0, 40);
      lista.innerHTML = '';
      if (!visibles.length) {
        var nada = document.createElement('li');
        nada.className = 'buscable-nada';
        nada.textContent = 'Nadie con ese numero o nombre';
        lista.appendChild(nada);
      }
      visibles.forEach(function (op, i) {
        var li = document.createElement('li');
        li.setAttribute('role', 'option');
        var num = document.createElement('b');
        num.textContent = op.numero;
        li.appendChild(num);
        li.appendChild(document.createTextNode(' ' + op.texto.slice(op.numero.length + 3)));
        li.addEventListener('mousedown', function (e) {
          e.preventDefault();
          elegir(op);
        });
        if (i === marcada) { li.className = 'marcada'; }
        lista.appendChild(li);
      });
      lista.hidden = false;
      campo.setAttribute('aria-expanded', 'true');
    }

    function marcar(i) {
      if (!visibles.length) { return; }
      marcada = (i + visibles.length) % visibles.length;
      Array.prototype.forEach.call(lista.children, function (li, j) {
        li.classList.toggle('marcada', j === marcada);
      });
      var li = lista.children[marcada];
      if (li && li.scrollIntoView) { li.scrollIntoView({ block: 'nearest' }); }
    }

    campo.addEventListener('focus', function () {
      campo.select();
      pintar();
    });
    campo.addEventListener('input', function () {
      marcada = visibles.length ? 0 : -1;
      pintar();
      marcar(0);
    });
    campo.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); if (lista.hidden) { pintar(); } marcar(marcada + 1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); marcar(marcada - 1); }
      else if (e.key === 'Enter') {
        // Enter elige; no manda el cobro por accidente.
        if (!lista.hidden) {
          e.preventDefault();
          if (visibles[marcada]) { elegir(visibles[marcada]); }
          else if (visibles.length === 1) { elegir(visibles[0]); }
        }
      }
      else if (e.key === 'Escape') { cerrar(); mostrarElegida(); }
    });
    campo.addEventListener('blur', function () {
      // Lo que quedo escrito sin elegir no cuenta: vuelve a lo elegido.
      setTimeout(function () { cerrar(); mostrarElegida(); }, 120);
    });
    quitar.addEventListener('click', function () {
      elegir(null);
      campo.focus();
    });

    mostrarElegida();
  }

  function iniciar() {
    document.querySelectorAll('select[data-buscable]').forEach(mejorar);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', iniciar);
  } else {
    iniciar();
  }
})();
