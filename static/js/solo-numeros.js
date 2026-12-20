/*
 * Campos que solo admiten numeros, como el telefono: cualquier otra cosa se
 * quita al momento, tecleada o pegada. Marcados con data-solo-numeros.
 * En ES5 a proposito: corre tambien en iPads viejos.
 */
(function () {
  document.addEventListener('input', function (e) {
    var campo = e.target;
    if (!campo || !campo.hasAttribute || !campo.hasAttribute('data-solo-numeros')) return;
    var limpio = campo.value.replace(/\D/g, '');
    if (limpio !== campo.value) campo.value = limpio;
  });
})();
