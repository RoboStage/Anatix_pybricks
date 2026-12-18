"""
Exemplo Anatix — missões sem loop (estilo FLL) com multitarefa

Programas do tipo "anda 500 mm, gira 90°, levanta o braço" não têm um
loop onde chamar anx.update(). A solução é rodar anx.keep_alive() em
paralelo, com multitask() do Pybricks. Os movimentos usam `await`.

Cada saída vira uma SESSÃO no Anatix (modo de gravação Automático), com
resultado, duração e eventos. Assim dá para comparar a saída de hoje com
a de ontem no Compare, sem anotar nada à mão.

As variáveis usam os nomes do perfil Navigation do Anatix (gyro.heading,
gyro.target, gyro.error, drive.velocity...), então o dashboard do perfil
já sabe onde mostrar cada uma.
"""
from pybricks.hubs import PrimeHub
from pybricks.parameters import Port, Direction
from pybricks.pupdevices import Motor
from pybricks.robotics import DriveBase
from pybricks.tools import multitask, run_task, wait

import anatix
from anatix import anx

hub = PrimeHub()
motor_esq = Motor(Port.A, Direction.COUNTERCLOCKWISE)
motor_dir = Motor(Port.B)
braco = Motor(Port.C)
robo = DriveBase(motor_esq, motor_dir, wheel_diameter=56, axle_track=112)
robo.use_gyro(True)

anx.begin("Robo-FLL", hub)
anx.metadata("profile", "navigation")
anx.metadata("competition", "fll")
anx.metadata("codeVersion", "saida-azul-v4")  # troque a cada mudança no código
anx.declare("gyro.heading", "Orientação", unit="deg", group="Navigation")
anx.declare("gyro.target", "Orientação desejada", unit="deg", group="Navigation")
anx.declare("gyro.error", "Erro angular", unit="deg", group="Navigation")
anx.declare("drive.distance", "Distância percorrida", unit="mm", group="Navigation")
anx.declare("drive.velocity", "Velocidade", unit="mm/s", group="Navigation")
anx.declare("auto.state", "Missão", type="string", group="Autonomous")

alvo = [0]  # orientação desejada no momento (lida pela telemetria)


async def girar(graus):
    alvo[0] += graus
    anx.action("girar %d graus" % graus)
    await robo.turn(graus)


async def missao_1():
    anx.state("auto.state", "m01_ida")
    with anx.scope("m01"):  # tempo da missão inteira
        anx.action("reta 500 mm")
        await robo.straight(500)
        await girar(90)

        anx.state("auto.state", "m01_braco")
        await braco.run_angle(500, 180)
        await braco.run_angle(500, -180)

        anx.state("auto.state", "m01_volta")
        await girar(-90)
        await robo.straight(-500)

    erro = alvo[0] - hub.imu.heading()
    if abs(erro) > 5:
        anx.warning("voltou torto", name="gyro.error", value=round(erro, 1))
        return False
    anx.success("missão 1 concluída")
    return True


async def sensores():
    # Telemetria contínua enquanto a missão anda.
    while True:
        h = hub.imu.heading()
        anx.put("gyro.heading", h)
        anx.put("gyro.target", alvo[0])
        anx.put("gyro.error", alvo[0] - h)
        dist, vel, _, _ = robo.state()
        anx.put("drive.distance", dist)
        anx.put("drive.velocity", vel)
        await wait(50)


async def saida():
    anx.start_session("Saída azul")
    ok = await missao_1()
    anx.end_session(anatix.SUCCESS if ok else anatix.PARTIAL)


async def principal():
    await multitask(saida(), sensores(), anx.keep_alive(), race=True)
    await wait(300)  # dá tempo de os últimos pacotes saírem


run_task(principal())
