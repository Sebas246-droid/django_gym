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
REGLAMENTO = (
    'Yo, {nombre}, al inscribirme en {gym}, declaro y acepto lo siguiente:'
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


def texto(cliente):
    """El reglamento con el nombre del socio y de su gimnasio ya puestos."""
    return REGLAMENTO.format(nombre=cliente.nombre, gym=cliente.gym.nombre)
