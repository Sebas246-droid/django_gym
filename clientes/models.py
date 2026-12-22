import re
from datetime import timedelta

from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError, models, transaction
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone
from django.utils.text import slugify

from core.archivos import RutaPorGym, validar_comprobante
from core.models import GymModel


class Membresia(GymModel):
    """Catalogo de membresias del gimnasio."""

    nombre = models.CharField(max_length=120)
    precio = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    duracion_dias = models.PositiveIntegerField(default=30)
    descripcion = models.TextField(blank=True)
    foto = models.ImageField(
        upload_to='membresias/',
        blank=True,
        null=True,
        help_text='Se usa en la pagina publica. Sin foto la tarjeta sale solo con texto.',
    )
    # La decision de publicar se toma desde el sitio web, no al crear el
    # catalogo: casi siempre se dan de alta membresias internas (cortesias,
    # convenios) que no van en la pagina.
    visible_en_sitio = models.BooleanField(
        default=False, help_text='Aparece en la pagina publica del gimnasio.'
    )

    class Meta:
        ordering = ['nombre']
        verbose_name = 'Membresia'
        verbose_name_plural = 'Membresias'

    def __str__(self):
        return f'{self.nombre} ({self.duracion_dias} dias)'


#: Cuanto entrena a la semana. Multiplica el gasto en reposo para estimar el
#: consumo diario, asi que el valor guardado no cambia aunque cambie el texto.
NIVELES_ACTIVIDAD = [
    ('sedentario', 'Nada o casi nada'),
    ('ligero', '1 a 3 dias por semana'),
    ('moderado', '3 a 5 dias por semana'),
    ('intenso', '6 o 7 dias por semana'),
]


class Cliente(GymModel):
    SEXOS = [('M', 'Masculino'), ('F', 'Femenino'), ('O', 'Otro')]

    gym = models.ForeignKey(
        'core.Gym', on_delete=models.CASCADE, related_name='clientes'
    )
    sucursal = models.ForeignKey(
        'core.Sucursal', on_delete=models.PROTECT, related_name='clientes'
    )
    numero_usuario = models.CharField(
        max_length=5,
        blank=True,
        db_index=True,
        help_text='Numero que teclea el cliente en el check-in. Se asigna solo.',
    )
    nombre = models.CharField(max_length=150)
    telefono = models.CharField(max_length=30, blank=True)
    correo = models.EmailField(blank=True)
    sexo = models.CharField(max_length=1, choices=SEXOS, blank=True)
    fecha_nacimiento = models.DateField(null=True, blank=True)
    # Datos estables que necesita la calculadora de calorias. Capturarlos al dar
    # de alta ahorra preguntas despues: el peso es lo unico que cambia seguido.
    estatura_cm = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text='En centimetros, por ejemplo 175.'
    )
    nivel_actividad = models.CharField(
        max_length=12,
        choices=NIVELES_ACTIVIDAD,
        blank=True,
        help_text='Cuanto entrena a la semana.',
    )
    foto = models.ImageField(upload_to='clientes/', blank=True, null=True)
    nombre_contacto_emergencia = models.CharField(max_length=150, blank=True)
    telefono_contacto_emergencia = models.CharField(max_length=30, blank=True)
    # Quien lo dio de alta. La fecha y hora ya las guarda created_at; esto es
    # el "por quien". Vacio en los socios de antes de que existiera.
    registrado_por = models.ForeignKey(
        'accounts.User',
        on_delete=models.SET_NULL,
        related_name='clientes_registrados',
        null=True,
        blank=True,
    )
    # Un menor no puede firmar por si mismo la carta responsiva: la firma su
    # padre, madre o tutor, y el texto lo dice asi.
    es_menor = models.BooleanField(
        'Es menor de edad',
        default=False,
        help_text='El reglamento lo firma su padre, madre o tutor.',
    )
    # Quien trabaja en el gimnasio. Checa en el mismo acceso que los socios,
    # con su numero, credencial o rostro, pero no necesita membresia y no
    # cuenta en la cartera: si contara, el tablero diria que hay mas socios
    # de los que pagan y el staff saldria como "sin membresia".
    es_staff = models.BooleanField(
        'Es staff',
        default=False,
        help_text='Trabaja en el gimnasio: entra sin membresia y su asistencia '
        'cuenta como horas de trabajo.',
    )

    class Meta:
        ordering = ['nombre']
        unique_together = [('gym', 'numero_usuario')]
        verbose_name = 'Cliente'
        verbose_name_plural = 'Clientes'

    def __str__(self):
        return self.nombre

    #: Cuantas veces se recalcula el numero si otra alta se adelanto.
    INTENTOS_NUMERO = 5

    def save(self, *args, **kwargs):
        if self.numero_usuario:
            return super().save(*args, **kwargs)

        # Calcular el numero y guardarlo son dos pasos, asi que dos altas a la
        # vez pueden sacar el mismo. Quien decide es el indice unico de la base:
        # si rebota, se recalcula y se reintenta.
        for intento in range(self.INTENTOS_NUMERO):
            self.numero_usuario = self.siguiente_numero(self.gym_id)
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError:
                if not self._numero_ocupado() or intento == self.INTENTOS_NUMERO - 1:
                    raise  # el choque fue por otra cosa, o ya se intento de mas
                self.numero_usuario = ''

    def _numero_ocupado(self):
        """Distingue el choque de numero de cualquier otro error de integridad."""
        return (
            Cliente.objects.filter(
                gym_id=self.gym_id, numero_usuario=self.numero_usuario
            )
            .exclude(pk=self.pk)
            .exists()
        )

    @staticmethod
    def siguiente_numero(gym_id):
        """
        Numeros de 4 digitos a partir del 1000, consecutivos por gimnasio.

        Los de las bajas no se reciclan: el numero identifica a una persona en
        el historial de asistencias y reusarlo mezclaria a dos.
        """
        # El maximo lo saca la base. Hay que compararlos como numeros, no como
        # texto, o '999' saldria mayor que '1000'.
        mayor = (
            Cliente.objects.filter(gym_id=gym_id, numero_usuario__regex=r'^\d+$')
            .annotate(valor=Cast('numero_usuario', models.IntegerField()))
            .aggregate(mayor=models.Max('valor'))['mayor']
        )
        return str(1000 if mayor is None else mayor + 1)

    @property
    def firma_reglamento_o_nada(self):
        """
        Su firma del reglamento, o None. El acceso inverso de un OneToOne
        revienta cuando no hay fila, y en una plantilla eso se ve como si no
        hubiera firmado aunque el error fuera otro.
        """
        try:
            return self.firma_reglamento
        except ObjectDoesNotExist:
            return None

    @property
    def nombre_de_archivo(self):
        """
        Como se llama su credencial al guardarla. Lleva nombre y numero porque
        acaba en la carpeta de descargas de recepcion junto a otras veinte:
        'credencial.png' repetido no lo encuentra nadie.
        """
        return f'credencial-{self.numero_usuario}-{slugify(self.nombre)}.png'

    @property
    def faltantes(self):
        """Lo que le falta a la ficha para estar completa, en palabras."""
        faltan = []
        if self.firma_reglamento_o_nada is None:
            faltan.append('Sin firma')
        if not self.foto:
            faltan.append('Sin foto')
        if not self.telefono:
            faltan.append('Sin telefono')
        return faltan

    @classmethod
    def con_telefono(cls, gym, telefono, excluir=None):
        """
        Los socios activos que ya tienen ese telefono.

        Se comparan solo los digitos y los ultimos diez, que es el numero sin
        lada de pais: las fichas viejas se capturaron con espacios o guiones,
        y "+52 55 1234 5678" es el mismo telefono que "5512345678".
        """
        digitos = re.sub(r'\D', '', telefono or '')[-10:]
        if len(digitos) < 7:
            return []
        candidatos = cls.objects.filter(
            gym=gym, activo=True, telefono__endswith=digitos[-4:]
        ).order_by('nombre')
        if excluir:
            candidatos = candidatos.exclude(pk=excluir)
        return [
            c for c in candidatos
            if re.sub(r'\D', '', c.telefono)[-10:] == digitos
        ]

    #: Lo mismo que `faltantes`, como filtro de base de datos.
    INCOMPLETO = (
        Q(firma_reglamento__isnull=True)
        | Q(foto='')
        | Q(foto__isnull=True)
        | Q(telefono='')
    )

    @property
    def membresia_vigente(self):
        return (
            ClienteMembresia.vigentes_en()
            .filter(cliente=self)
            .order_by('-fin')
            .first()
        )

    @property
    def esta_al_corriente(self):
        return self.membresia_vigente is not None

    @property
    def ultima_membresia(self):
        """
        La mas reciente aunque este vencida: sirve para avisar en el acceso.
        Una cancelada no cuenta, o el aviso hablaria de algo que se deshizo.
        """
        return (
            self.membresias.filter(activo=True)
            .exclude(estado=ClienteMembresia.CANCELADA)
            .order_by('-fin')
            .first()
        )

    @property
    def dias_restantes(self):
        vigente = self.membresia_vigente
        if not vigente:
            return None
        return (vigente.fin - timezone.localdate()).days

    @property
    def inicio_siguiente_membresia(self):
        """
        Desde cuando corre la siguiente membresia.

        Si renueva antes de que se le acabe la actual, arranca al dia siguiente
        de esa: empezar hoy le borraria los dias que le quedaban pagados.
        """
        vigente = self.membresia_vigente
        hoy = timezone.localdate()
        if vigente is None:
            return hoy
        return max(vigente.fin + timedelta(days=1), hoy)


class Huella(GymModel):
    """
    La huella enrolada de un socio, para entrar sin teclear su numero.

    Se guarda la *plantilla* que devuelve el lector, nunca la imagen del dedo:
    pesa menos, no se puede volver a convertir en huella y es lo unico que
    necesita la comparacion. Son datos personales sensibles, asi que no salen
    de la base ni se suben al bucket junto con las fotos.

    El formato de la plantilla es propietario de cada marca: por eso se anota
    con que lector se enrolo. Si algun dia se cambia de modelo, esa columna
    dice a quien hay que volver a enrolar.
    """

    DEDOS = [
        ('indice_der', 'Indice derecho'),
        ('pulgar_der', 'Pulgar derecho'),
        ('indice_izq', 'Indice izquierdo'),
        ('pulgar_izq', 'Pulgar izquierdo'),
    ]

    cliente = models.ForeignKey(
        Cliente, on_delete=models.CASCADE, related_name='huellas'
    )
    dedo = models.CharField(max_length=12, choices=DEDOS, default='indice_der')
    plantilla = models.BinaryField(editable=False)
    calidad = models.PositiveSmallIntegerField(
        default=0, help_text='Que tan buena salio la lectura, de 0 a 100.'
    )
    lector = models.CharField(
        max_length=40,
        blank=True,
        help_text='Con que lector se enrolo. Las plantillas no son compatibles '
                  'entre marcas.',
    )

    class Meta:
        ordering = ['cliente', 'dedo']
        unique_together = [('cliente', 'dedo')]
        verbose_name = 'Huella'
        verbose_name_plural = 'Huellas'

    def __str__(self):
        return f'{self.cliente} - {self.get_dedo_display()}'


class ConsentimientoRostro(GymModel):
    """
    La autorizacion del socio para que el gimnasio use su rostro al entrar.

    El rostro es dato personal sensible, y la ley mexicana pide consentimiento
    expreso y por escrito antes de tocarlo. Por eso no es papeleo alrededor de
    la funcion: sin esta firma no se puede enrolar una cara, y borrarla borra
    tambien los rostros guardados.

    Se conserva el texto exacto que se acepto, no una referencia al aviso: el
    aviso se puede reescribir manana, y lo que hay que poder probar es que
    firmo esto y no otra cosa.
    """

    cliente = models.OneToOneField(
        Cliente, on_delete=models.CASCADE, related_name='consentimiento_rostro'
    )
    firma = models.ImageField(
        upload_to=RutaPorGym('consentimientos'),
        help_text='El trazo que el socio hizo en la pantalla.',
    )
    texto = models.TextField(help_text='El aviso tal como se le enseño.')
    aceptado_en = models.DateTimeField(default=timezone.now)
    usuario = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        related_name='consentimientos_tomados',
        null=True,
        help_text='Quien lo capturo, por si despues hay que preguntarle.',
    )

    class Meta:
        verbose_name = 'Consentimiento de rostro'
        verbose_name_plural = 'Consentimientos de rostro'

    def __str__(self):
        return f'Consentimiento de {self.cliente}'


class FirmaReglamento(GymModel):
    """
    El reglamento y carta responsiva que el socio firmo al inscribirse.

    Igual que el consentimiento del rostro, se guarda el texto exacto que leyo
    y no una referencia: si el reglamento cambia, esta firma sigue diciendo lo
    que acepto ese dia.
    """

    cliente = models.OneToOneField(
        Cliente, on_delete=models.CASCADE, related_name='firma_reglamento'
    )
    firma = models.ImageField(
        upload_to=RutaPorGym('reglamentos'),
        help_text='El trazo que el socio hizo en la pantalla.',
    )
    texto = models.TextField(help_text='El reglamento tal como se le enseno.')
    # Solo en un menor: quien firmo por el. El trazo de `firma` es el suyo.
    tutor = models.CharField('Padre, madre o tutor', max_length=150, blank=True)
    aceptado_en = models.DateTimeField(default=timezone.now)
    usuario = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        related_name='reglamentos_tomados',
        null=True,
        help_text='Quien lo capturo.',
    )

    class Meta:
        verbose_name = 'Firma de reglamento'
        verbose_name_plural = 'Firmas de reglamento'

    def __str__(self):
        return f'Reglamento de {self.cliente}'


class Rostro(GymModel):
    """
    Una captura del rostro de un socio, para que entre sin teclear su numero.

    Se guarda el *descriptor*: los 128 numeros con los que el modelo describe
    una cara. No es la foto ni se puede volver a convertir en ella, igual que
    la plantilla de la huella. La foto nunca sale del navegador.

    Hay varias por socio a proposito: tres tomas desde angulos distintos
    reconocen mejor que un promedio de las tres, que acaba pareciendose a
    todos y a ninguno.
    """

    cliente = models.ForeignKey(
        Cliente, on_delete=models.CASCADE, related_name='rostros'
    )
    descriptor = models.JSONField(editable=False)
    usuario = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        related_name='rostros_enrolados',
        null=True,
    )

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Rostro'
        verbose_name_plural = 'Rostros'

    def __str__(self):
        return f'Rostro de {self.cliente}'


class ClienteMembresia(GymModel):
    """Historial completo de compras de membresias (incluye el cobro)."""

    VIGENTE = 'vigente'
    VENCIDA = 'vencida'
    CANCELADA = 'cancelada'
    #: A cuantos dias de vencer se empieza a avisar. Vive aqui y no en cada
    #: pantalla porque el tablero y la lista de clientes tienen que cortar por
    #: el mismo dia: con dos numeros distintos, el dueno ve siete por vencer en
    #: una pantalla y cinco en la otra y deja de creerle a las dos.
    DIAS_AVISO = 5
    ESTADOS = [
        (VIGENTE, 'Vigente'),
        (VENCIDA, 'Vencida'),
        (CANCELADA, 'Cancelada'),
    ]
    METODOS_PAGO = [
        ('efectivo', 'Efectivo'),
        ('tarjeta', 'Tarjeta'),
        ('transferencia', 'Transferencia'),
    ]

    cliente = models.ForeignKey(
        Cliente, on_delete=models.CASCADE, related_name='membresias'
    )
    membresia = models.ForeignKey(
        Membresia, on_delete=models.PROTECT, related_name='ventas'
    )
    # En que sede se cobro. Se guarda aqui y no se deduce del usuario porque el
    # usuario cambia de sucursal: sin esta columna, mover a un recepcionista de
    # sede reescribia a que sucursal pertenecen todas sus ventas pasadas.
    sucursal = models.ForeignKey(
        'core.Sucursal',
        on_delete=models.PROTECT,
        related_name='membresias_vendidas',
        null=True,
        blank=True,
    )
    inicio = models.DateField(default=timezone.localdate)
    fin = models.DateField(blank=True)
    estado = models.CharField(max_length=12, choices=ESTADOS, default='vigente')
    precio = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    descuento = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    metodo_pago = models.CharField(
        max_length=15, choices=METODOS_PAGO, default='efectivo'
    )
    fecha_pago = models.DateTimeField(default=timezone.now)
    # Lo que el socio entrego al comprar, cuando no pago completo. Vacio es que
    # pago todo: asi las ventas de antes de que existiera siguen cuadrando sin
    # tocarlas. Lo que falta se va cubriendo con abonos, cada uno con su fecha,
    # porque el dinero entra al cajon el dia del abono y no el de la venta.
    anticipo = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )
    # Foto del ticket o PDF de la transferencia. Sirve para aclarar un cobro
    # que el socio reclama meses despues, cuando ya nadie se acuerda.
    comprobante = models.FileField(
        upload_to=RutaPorGym('comprobantes'),
        blank=True,
        null=True,
        validators=validar_comprobante,
        help_text='Foto o PDF del pago. Opcional.',
    )
    observaciones = models.TextField(blank=True)
    usuario = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        related_name='membresias_cobradas',
        null=True,
    )
    # Puesto cuando se cobro en el punto de venta. Ese dinero ya esta contado
    # en la venta, asi que sumarlo otra vez aqui duplicaria los ingresos.
    # Es de uno a varios: una linea con cantidad 2 son dos periodos seguidos.
    venta_detalle = models.ForeignKey(
        'ventas.VentaDetalle',
        on_delete=models.SET_NULL,
        related_name='membresias_asignadas',
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ['-fecha_pago']
        verbose_name = 'Membresia de cliente'
        verbose_name_plural = 'Membresias de clientes'

    def __str__(self):
        return f'{self.cliente} - {self.membresia}'

    @property
    def total(self):
        return self.precio - self.descuento

    @property
    def cobrado_al_vender(self):
        """Lo que entro a caja el dia de la venta."""
        return self.total if self.anticipo is None else self.anticipo

    @property
    def pagado(self):
        abonado = sum(a.monto for a in self.abonos.all() if a.activo)
        return self.cobrado_al_vender + abonado

    @property
    def saldo(self):
        """Lo que todavia debe. Nunca negativo."""
        return max(self.total - self.pagado, 0)

    @property
    def debe(self):
        return self.estado != self.CANCELADA and self.saldo > 0

    @classmethod
    def vigentes_en(cls, dia=None):
        """
        Las que de verdad dan acceso ese dia.

        Una cancelada tiene fechas que siguen abarcando hoy, asi que sin
        excluirla el socio entraria al gimnasio con una membresia deshecha.
        """
        dia = dia or timezone.localdate()
        return cls.objects.filter(
            activo=True, inicio__lte=dia, fin__gte=dia
        ).exclude(estado=cls.CANCELADA)

    @classmethod
    def con_saldo(cls, gym):
        """
        Las que quedaron a deber y no se han liquidado, con `debe` anotado.
        Se calcula en la base para poder filtrar la lista de clientes por
        quien debe sin recorrerlos uno por uno.
        """
        dinero = DecimalField(max_digits=12, decimal_places=2)
        abonado = Coalesce(
            Sum('abonos__monto', filter=Q(abonos__activo=True)),
            Value(0),
            output_field=dinero,
        )
        return (
            cls.objects.filter(gym=gym, activo=True, anticipo__isnull=False)
            .exclude(estado=cls.CANCELADA)
            .annotate(
                debe_calc=F('precio') - F('descuento') - F('anticipo') - abonado
            )
            .filter(debe_calc__gt=0)
        )

    @classmethod
    def cobradas_aparte(cls, gym, dia, sucursal=None, hasta=None):
        """
        Las cobradas desde su propia pantalla, que son las unicas cuyo dinero
        no esta ya dentro de una Venta. Contar tambien las del punto de venta
        duplicaria los ingresos del dia.

        Con `sucursal` se acota a una sede. Se deja fuera lo que no tiene sede
        grabada: son cobros viejos de antes de que existiera la columna, y
        colgarselos a una sucursal cualquiera seria inventar el dato.
        """
        # Con `hasta` es un rango de dias, para el corte de varios dias.
        qs = cls.objects.filter(
            gym=gym,
            activo=True,
            fecha_pago__date__gte=dia,
            fecha_pago__date__lte=hasta or dia,
            venta_detalle__isnull=True,
        ).exclude(estado=cls.CANCELADA)
        if sucursal is not None:
            qs = qs.filter(sucursal=sucursal)
        return qs

    def save(self, *args, **kwargs):
        if not self.fin:
            self.fin = self.inicio + timedelta(days=self.membresia.duracion_dias)
        if self.estado == self.VIGENTE and self.fin < timezone.localdate():
            self.estado = self.VENCIDA
        super().save(*args, **kwargs)


class Abono(GymModel):
    """
    Un pago a cuenta de una membresia que se vendio sin cobrar completa.

    Va en su propia tabla y no sumado a la venta porque el corte del dia tiene
    que contar el dinero el dia que de verdad entro al cajon.
    """

    membresia = models.ForeignKey(
        ClienteMembresia, on_delete=models.CASCADE, related_name='abonos'
    )
    sucursal = models.ForeignKey(
        'core.Sucursal',
        on_delete=models.PROTECT,
        related_name='abonos',
        null=True,
        blank=True,
    )
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    metodo_pago = models.CharField(
        max_length=15, choices=ClienteMembresia.METODOS_PAGO, default='efectivo'
    )
    fecha = models.DateTimeField(default=timezone.now)
    usuario = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        related_name='abonos_cobrados',
        null=True,
    )

    class Meta:
        ordering = ['-fecha']
        verbose_name = 'Abono'
        verbose_name_plural = 'Abonos'

    def __str__(self):
        return f'Abono de {self.monto} a {self.membresia}'

    @classmethod
    def cobrados_en(cls, gym, dia, sucursal=None, hasta=None):
        """Los abonos que entraron ese dia (o hasta `hasta`), sin cancelados."""
        qs = cls.objects.filter(
            gym=gym, activo=True, fecha__date__gte=dia, fecha__date__lte=hasta or dia
        ).exclude(
            membresia__estado=ClienteMembresia.CANCELADA
        )
        if sucursal is not None:
            qs = qs.filter(sucursal=sucursal)
        return qs


class Asistencia(GymModel):
    """Registro de entradas y salidas."""

    ENTRADA = 'entrada'
    SALIDA = 'salida'
    TIPOS = [(ENTRADA, 'Entrada'), (SALIDA, 'Salida')]

    sucursal = models.ForeignKey(
        'core.Sucursal', on_delete=models.PROTECT, related_name='asistencias'
    )
    cliente = models.ForeignKey(
        Cliente, on_delete=models.CASCADE, related_name='asistencias'
    )
    usuario = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        related_name='asistencias_registradas',
        null=True,
    )
    entrenamiento = models.ForeignKey(
        'entrenamiento.Entrenamiento',
        on_delete=models.SET_NULL,
        related_name='asistencias',
        null=True,
        blank=True,
    )
    fecha_hora = models.DateTimeField(default=timezone.now)
    tipo = models.CharField(max_length=8, choices=TIPOS, default=ENTRADA)

    class Meta:
        ordering = ['-fecha_hora']
        verbose_name = 'Asistencia'
        verbose_name_plural = 'Asistencias'

    def __str__(self):
        return f'{self.cliente} - {self.get_tipo_display()}'


def jornadas(asistencias):
    """
    Junta las checadas de una persona en un dia en pares de entrada y salida.

    Recibe las asistencias ordenadas por hora. Una entrada sin su salida queda
    abierta (salida None): es quien olvido checar al irse, o quien sigue
    dentro. Una salida sin entrada antes se muestra sola, con entrada None.
    """
    pares = []
    abierta = None
    for a in asistencias:
        if a.tipo == Asistencia.ENTRADA:
            if abierta is not None:
                pares.append((abierta, None))
            abierta = a
        else:
            pares.append((abierta, a))
            abierta = None
    if abierta is not None:
        pares.append((abierta, None))
    return pares
