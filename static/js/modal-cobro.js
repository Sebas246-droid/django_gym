/*
 * Modal de cobro del punto de venta.
 *
 * Al tocar Cobrar no se manda la venta: se abre el modal con el total, la
 * forma de pago y, si es efectivo, con cuanto pagan y el cambio. Solo se
 * confirma cuando el efectivo alcanza. Sin JavaScript el formulario se manda
 * directo, en efectivo.
 */
(function () {
  'use strict';

  var dialogo = document.querySelector('[data-modal-cobro]');
  if (!dialogo || typeof dialogo.showModal !== 'function') return;
  var form = dialogo.closest('form');
  var subtotal = parseFloat(dialogo.dataset.subtotal) || 0;
  var descuento = form.querySelector('[name=descuento]');
  var totalTxt = dialogo.querySelector('[data-total]');
  var recibido = dialogo.querySelector('[name=recibido]');
  var efectivo = dialogo.querySelector('[data-efectivo]');
  var sinEfectivo = dialogo.querySelector('[data-sin-efectivo]');
  var billetes = dialogo.querySelector('[data-billetes]');
  var caja = dialogo.querySelector('[data-cambio-caja]');
  var cambioTitulo = dialogo.querySelector('[data-cambio-titulo]');
  var cambioTxt = dialogo.querySelector('[data-cambio]');
  var confirmar = dialogo.querySelector('[data-confirmar-cobro]');

  function dinero(n) {
    var entero = Math.abs(n) % 1 === 0;
    var partes = Math.abs(n).toFixed(entero ? 0 : 2).split('.');
    partes[0] = partes[0].replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
    return (n < 0 ? '-' : '') + '$' + partes.join('.');
  }

  function total() {
    var d = parseFloat(descuento && descuento.value) || 0;
    return Math.max(Math.round((subtotal - Math.max(d, 0)) * 100) / 100, 0);
  }

  function metodo() {
    var marcado = form.querySelector('[name=metodo_pago]:checked');
    return marcado ? marcado.value : 'efectivo';
  }

  function leerRecibido() {
    var v = recibido.value.replace(/[$,\s]/g, '');
    return v === '' ? null : parseFloat(v);
  }

  // Atajos: el monto exacto y los billetes que alcanzan a pagar el total.
  function pintarBilletes(t) {
    var montos = [t];
    [20, 50, 100, 200, 500, 1000].forEach(function (b) {
      var redondo = Math.ceil(t / b) * b;
      if (redondo > t && montos.indexOf(redondo) === -1) montos.push(redondo);
    });
    montos.sort(function (a, b) { return a - b; });
    billetes.innerHTML = '';
    montos.slice(0, 5).forEach(function (m, i) {
      var b = document.createElement('button');
      b.type = 'button';
      b.textContent = i === 0 ? 'Exacto' : dinero(m);
      b.addEventListener('click', function () {
        recibido.value = String(m);
        actualizar();
        confirmar.focus();
      });
      billetes.appendChild(b);
    });
  }

  function actualizar() {
    var t = total();
    totalTxt.textContent = dinero(t);
    var enEfectivo = metodo() === 'efectivo';
    efectivo.hidden = !enEfectivo;
    sinEfectivo.hidden = enEfectivo;
    recibido.disabled = !enEfectivo;
    if (!enEfectivo) {
      confirmar.disabled = false;
      return;
    }
    var r = leerRecibido();
    if (r === null || isNaN(r)) {
      caja.classList.remove('falta');
      cambioTitulo.textContent = 'Cambio';
      cambioTxt.textContent = '$0';
      confirmar.disabled = true;
    } else if (r < t) {
      caja.classList.add('falta');
      cambioTitulo.textContent = 'Falta';
      cambioTxt.textContent = dinero(t - r);
      confirmar.disabled = true;
    } else {
      caja.classList.remove('falta');
      cambioTitulo.textContent = 'Cambio';
      cambioTxt.textContent = dinero(Math.round((r - t) * 100) / 100);
      confirmar.disabled = false;
    }
  }

  function abrir() {
    recibido.value = '';
    pintarBilletes(total());
    actualizar();
    dialogo.showModal();
    if (metodo() === 'efectivo') recibido.focus();
  }

  form.addEventListener('submit', function (e) {
    if (!dialogo.open) {
      e.preventDefault();
      abrir();
      return;
    }
    // Enter con el efectivo incompleto no cobra.
    actualizar();
    if (confirmar.disabled) e.preventDefault();
  });

  form.querySelectorAll('[name=metodo_pago]').forEach(function (r) {
    r.addEventListener('change', function () {
      actualizar();
      if (metodo() === 'efectivo') recibido.focus();
    });
  });
  recibido.addEventListener('input', actualizar);
  dialogo.querySelector('[data-cerrar-cobro]').addEventListener('click', function () {
    dialogo.close();
  });
})();
