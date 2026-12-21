"""
El reglamento y carta responsiva que firma cada socio al inscribirse.

Es el aviso de siempre de cualquier gimnasio: que esta en condiciones de hacer
ejercicio, que lo hace bajo su responsabilidad, las reglas de la casa y para
que se usan sus datos. Se firma en la pantalla y se guarda una copia del texto
con la firma (ver FirmaReglamento): este texto puede cambiar manana, y lo que
hay que poder probar es que firmo esto y no otra cosa.
"""

#: Cada parrafo en una sola linea: la pantalla lo pinta tal cual, con sus
#: saltos, y los cortes del codigo saldrian como cortes de verdad.
#: Como empieza cuando firma el propio socio.
ENTRADA_SOCIO = 'Yo, {nombre}, al inscribirme en {gym}, declaro y acepto lo siguiente:'

#: Como empieza cuando es menor: firma su padre, madre o tutor por el, y en
#: los puntos que siguen "yo" y "mi" se leen como el menor.
ENTRADA_MENOR = (
    'Yo, {tutor}, padre, madre o tutor de {nombre}, quien es menor de edad, lo'
    ' inscribo en {gym} y en su nombre declaro y acepto lo siguiente. Ademas me'
    ' hago responsable de su conducta y de su cuidado dentro de las'
    ' instalaciones.'
)

REGLAMENTO = (
    '{entrada}'
    '\n\n'
    '1. Salud. Estoy en condiciones fisicas y de salud para hacer ejercicio. No'
    ' tengo ninguna enfermedad o lesion que me lo impida, o ya lo consulte con mi'
    ' medico. Si mi salud cambia, le avisare al personal.'
    '\n\n'
    '2. Responsabilidad. Entiendo que el ejercicio tiene riesgos de lesion. Uso'
    ' las instalaciones, los aparatos y las clases bajo mi propia'
    ' responsabilidad, y libero a {gym}, a sus duenos y a su personal de'
    ' cualquier lesion o dano que sufra, salvo los que causen por su descuido.'
    '\n\n'
    '3. Reglas de la casa. Me comprometo a: usar ropa y calzado deportivo; traer'
    ' toalla y limpiar los aparatos despues de usarlos; regresar pesas, discos y'
    ' accesorios a su lugar; compartir los aparatos y respetar a los demas'
    ' socios; no entrar bajo el efecto de alcohol o drogas; y seguir las'
    ' indicaciones del personal.'
    '\n\n'
    '4. Pertenencias. {gym} no se hace responsable por objetos perdidos,'
    ' olvidados o danados dentro de sus instalaciones.'
    '\n\n'
    '5. Membresia. Mi membresia es personal e intransferible: mi numero de socio'
    ' y mi credencial son solo para mi. Los pagos no son reembolsables.'
    '\n\n'
    '6. Incumplimiento. Si no respeto este reglamento, {gym} puede suspender o'
    ' cancelar mi membresia sin reembolso.'
    '\n\n'
    '7. Datos personales. Autorizo a {gym} a usar mis datos (nombre, telefono,'
    ' foto) solo para administrar mi membresia y mi acceso. No se comparten con'
    ' nadie mas, y puedo pedir en recepcion que los corrijan o los borren.'
    '\n\n'
    'Al firmar declaro que lei este reglamento y que lo acepto.'
)


def texto(cliente, tutor=''):
    """
    El reglamento con los nombres ya puestos. En un menor la entrada habla del
    tutor; sin su nombre todavia, sale un hueco para que se vea que falta.
    """
    gym = cliente.gym.nombre
    if cliente.es_menor:
        entrada = ENTRADA_MENOR.format(
            tutor=tutor or '________________', nombre=cliente.nombre, gym=gym
        )
    else:
        entrada = ENTRADA_SOCIO.format(nombre=cliente.nombre, gym=gym)
    return REGLAMENTO.format(entrada=entrada, gym=gym)
