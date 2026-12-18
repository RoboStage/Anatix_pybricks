"""
Testes no PC (CPython) do ATP 1.0 no anatix.py, com o Pybricks simulado.

    python tests/test_atp.py
"""
import io
import json
import os
import sys
import types

# ---- Pybricks falso ----------------------------------------------------------
_fake_ms = [0]
_stdin_queue = []


class StopWatch:
    def time(self):
        return _fake_ms[0]


def wait(ms):
    _fake_ms[0] += ms


def read_input_byte():
    return _stdin_queue.pop(0) if _stdin_queue else None


pybricks = types.ModuleType("pybricks")
pybricks.version = ("primehub", "4.0.0", "teste")
tools = types.ModuleType("pybricks.tools")
tools.StopWatch = StopWatch
tools.wait = wait
tools.read_input_byte = read_input_byte
pybricks.tools = tools
sys.modules["pybricks"] = pybricks
sys.modules["pybricks.tools"] = tools

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "host"))
import anatix  # noqa: E402
from anatix_protocol import ConnectionHealth, parse_line  # noqa: E402

anatix.ticks_us = lambda: _fake_ms[0] * 1000
anatix.ticks_diff = lambda a, b: a - b

out = io.StringIO()
anatix.stdout = out


def send(cmd):
    _stdin_queue.extend((cmd + "\n").encode())


def packets():
    """Linhas enviadas desde a última chamada, já interpretadas."""
    lines = out.getvalue().splitlines()
    out.seek(0)
    out.truncate()
    res = []
    for line in lines:
        p = parse_line(line)
        assert p["kind"] in ("atp", "frame"), "linha inválida: " + line
        res.append(p["packet"] if p["kind"] == "atp" else p)
    return res


def of(ps, kind):
    return [p for p in ps if isinstance(p, dict) and p.get("type") == kind]


def run(n, step_ms=10, a=None):
    a = a or anx_
    for _ in range(n):
        a.update()
        _fake_ms[0] += step_ms


class Hub:
    class battery:
        @staticmethod
        def voltage():
            return 8123


falhas = 0


def check(cond, msg):
    global falhas
    if not cond:
        falhas += 1
        print("FALHOU:", msg)
    else:
        print("ok:", msg)


# ---- Handshake ----------------------------------------------------------------
anx_ = anatix.Anatix()
anx_.begin("Robo \"01\"", Hub())
anx_.declare("gyro.heading", "Orientação", unit="deg", group="Navigation")
anx_.declare("auto.state", "Estado", type="string", group="Autonomous")
anx_.metadata("codeVersion", "v1.4")
anx_.update()
anx_.put("x", 1)
check(out.getvalue() == "", "nada é enviado antes do PING")

send("ATP PING 5")
anx_.update()
ps = packets()
check(all(p["protocol"] == "atp/1.0" for p in ps), "todas as linhas são pacotes ATP válidos")
check(ps[0]["type"] == "hello" and ps[0]["deviceId"] == 'Robo "01"' and ps[0]["sdk"] == "anatix-pybricks/0.2.0",
      "hello com deviceId escapado e sdk")
check(ps[0]["board"] == "primehub" and ps[0]["telemetryHz"] == 10 and ps[0]["session"] is None, "hello com placa e frequência")
sch = of(ps, "schema")
check(len(sch) == 1 and [v["key"] for v in sch[0]["variables"]] == ["hub.battery", "gyro.heading", "auto.state"],
      "schema com a bateria automática e as variáveis declaradas")
check(sch[0]["variables"][1]["unit"] == "deg" and sch[0]["variables"][2]["type"] == "string", "unidade e tipo no schema")
check(of(ps, "metadata")[0]["data"] == {"codeVersion": "v1.4"}, "metadata ao conectar")
check(of(ps, "pong")[0]["id"] == 5, "pong com o mesmo id")
check([p["sequence"] for p in ps] == list(range(len(ps))), "sequence começa em 0 e sobe de 1 em 1")

# ---- Telemetria em lote ------------------------------------------------------
for i in range(100):  # 1 s a 100 Hz de loop
    anx_.put("gyro.heading", i * 0.5)
    anx_.put("linha.ok", i % 2 == 0)
    anx_.put("auto.state", "seguir")
    anx_.put("ruim", float("nan"))
    with anx_.scope("pid"):
        _fake_ms[0] += 2
    anx_.update()
    _fake_ms[0] += 8
    if i == 50:
        send("ATP PING 6")
ps = packets()
tel = of(ps, "telemetry")
check(9 <= len(tel) <= 11, "~10 lotes de telemetria por segundo (%d)" % len(tel))
d = tel[1]["data"]
check(isinstance(d["gyro.heading"], float) and d["auto.state"] == "seguir" and isinstance(d["linha.ok"], bool),
      "números, booleanos e textos no mesmo lote")
check(d["ruim"] is None, "NaN vira null")
check(any("hub.battery" in t["data"] and t["data"]["hub.battery"] == 8.123 for t in tel), "bateria automática no ATP")
hb = of(ps, "heartbeat")
check(len(hb) >= 3 and "pid" in hb[-1].get("sections", {}) and hb[-1]["loop"]["hz"] > 0, "heartbeat com loop e seções")
check(all(h["drops"] == 0 for h in hb), "sem descartes com banda sobrando")
seqs = [p["sequence"] for p in ps]
check(all(b == a + 1 for a, b in zip(seqs, seqs[1:])), "sequence sem lacunas")

# ---- Eventos e estados ---------------------------------------------------------
anx_.warning("refletância baixa")
anx_.event("obstaculo", 18.7)
anx_.event("info", "Curva concluída")
anx_.decision("desviar", name="lado", value="esquerda")
anx_.state("modo", "seguindo")
anx_.state("modo", "seguindo")
anx_.state("modo", "desviando")
anx_.log('texto com "aspas"\ne quebra')
run(20)
ps = packets()
ev = of(ps, "event")
check(len(ev) == 7, "7 eventos (estado repetido não conta)")
check(ev[0]["level"] == "warning" and ev[0]["message"] == "refletância baixa", "warning com mensagem (UTF-8)")
check(ev[1]["level"] == "info" and ev[1]["name"] == "obstaculo" and ev[1]["value"] == 18, "evento clássico vira info com name e value")
check(ev[2]["level"] == "info" and ev[2]["message"] == "Curva concluída", 'event("info", "...") da API do SDK')
check(ev[3]["level"] == "decision" and ev[3]["value"] == "esquerda", "decision com nome e valor de texto")
check(ev[5]["level"] == "state" and ev[5]["name"] == "modo" and ev[5]["value"] == "desviando", "estado vira evento state")
check(ev[6]["message"] == 'texto com "aspas"\ne quebra', "log escapado e recuperado intacto")
check(any(t["data"].get("modo") == "desviando" for t in of(ps, "telemetry")), "estado também vira variável de texto")

# ---- Sessão ----------------------------------------------------------------------
anx_.start_session("Teste de navegação")
for i in range(150):
    anx_.put("gyro.heading", i)
    anx_.update()
    _fake_ms[0] += 10
    if i % 50 == 0:
        send("ATP PING 20")
anx_.success("chegou")
anx_.end_session(anatix.SUCCESS)
anx_.put("gyro.heading", -1)
run(20)
ps = packets()
ini, fim = of(ps, "session_start"), of(ps, "session_end")
check(len(ini) == 1 and ini[0]["name"] == "Teste de navegação" and ini[0]["sessionId"], "session_start com nome e sessionId")
sid = ini[0]["sessionId"]
during = [p for p in ps if ini[0]["sequence"] <= p["sequence"] <= fim[0]["sequence"]]
check(all(p.get("sessionId") == sid for p in during), "pacotes da sessão levam o sessionId")
check(fim[0]["result"] == "success" and fim[0]["duration"] >= 1490 and fim[0]["samples"] >= 14 and fim[0]["events"] == 1,
      "session_end com resultado, duração, amostras e eventos")
check(all("sessionId" not in p for p in ps if p["sequence"] > fim[0]["sequence"]), "depois do fim, sem sessionId")
check(not anx_.in_session(), "in_session() falso após o fim")

# ---- Banda curta: descarta sem travar, ninguém fica de fora --------------------
send("ATP PING 7")
anx_.update()
packets()
anx_.set_bandwidth(2500)
send("ATP HZ 20")
keys = ["motor.esquerdo.velocidade", "motor.direito.velocidade", "mecanismo.elevador.erro", "sensor.refletancia.esquerda",
        "sensor.refletancia.direita", "navegacao.orientacao"]
for i in range(300):
    for k in keys:
        anx_.put(k, i * 1.5)
    anx_.update()
    _fake_ms[0] += 10
    if i % 50 == 0:
        send("ATP PING %d" % (100 + i))
ps = packets()
hb = of(ps, "heartbeat")
check(len(hb) >= 3, "heartbeat continua saindo com a banda curta (%d)" % len(hb))
check(sum(h["drops"] for h in hb) > 0, "heartbeat informa os descartes")
counts = [sum(1 for t in of(ps, "telemetry") if k in t["data"]) for k in keys]
check(min(counts) > 0 and max(counts) <= 2 * min(counts) + 2, "rodízio: nenhuma variável fica de fora %s" % counts)
check(all(len(json.dumps(t)) < 1100 for t in of(ps, "telemetry")), "pacotes limitados ao tamanho máximo")
anx_.set_bandwidth(4000)

# ---- Comandos ------------------------------------------------------------------------
send("ATP PING")
anx_.update()
check(of(packets(), "pong")[0]["id"] is None, "PING sem id responde id null")
send("ATP HELLO")
anx_.update()
ps = packets()
check(len(of(ps, "hello")) == 1 and len(of(ps, "schema")) == 1 and len(of(ps, "metadata")) == 1, "ATP HELLO reenvia hello, schema e metadata")
anx_.declare("novo", "Novo")
anx_.metadata("profile", "navigation")
ps = packets()
check([v["key"] for v in of(ps, "schema")[0]["variables"]] == ["novo"] and of(ps, "metadata")[0]["data"] == {"profile": "navigation"},
      "declarar depois de conectado envia só o novo item")

# ---- Volta para o v1 sem reiniciar ----------------------------------------------
send("ANX PING")
anx_.update()
anx_.put("dist", 12.5)
anx_.put("auto.state", "resgate")
anx_.put("auto.state", "resgate")
anx_.warning("bateria baixa")
ps = packets()
check(ps[0].get("type") == "H" and anx_.protocol() == "v1", "ANX PING troca para o v1")
check(any(p.get("type") == "V" and p["fields"] == ["dist", "12.500"] for p in ps), "no v1, put numérico vira V")
check(sum(1 for p in ps if p.get("type") == "S" and p["fields"] == ["auto.state", "resgate"]) == 1, "no v1, texto vira S só quando muda")
check(any(p.get("type") == "M" and p["fields"][0] == "[warning] bateria baixa" for p in ps), "no v1, evento com nível vira M")
send("ATP PING 9")
anx_.update()
check(packets()[0]["type"] == "hello" and anx_.protocol() == "atp", "ATP PING volta para o ATP")

send("ATP STOP")
anx_.update()
anx_.put("x", 1)
run(5)
check(out.getvalue() == "" and not anx_.connected(), "ATP STOP para de transmitir")

send("ATP PING 10")
anx_.update()
packets()
run(250)
packets()
anx_.put("x", 1)
run(3)
check(out.getvalue() == "" and not anx_.connected(), "timeout sem PING desliga")

# ---- API da proposta de SDK (seção 8.2) ---------------------------------------------
sdk = anatix.Anatix(device_id="robot-01")
sdk.connect()
send("ATP PING 1")
sdk.update()
sdk.start_session("Teste de navegação")
heading, target = 87.5, 90
sdk.send({"gyro.heading": heading, "gyro.target": target, "gyro.error": target - heading})
sdk.event("info", "Curva concluída")
_fake_ms[0] += 200
sdk.update()
sdk.end_session()
ps = packets()
t = of(ps, "telemetry")
check(ps[0]["deviceId"] == "robot-01" and t and t[0]["data"] == {"gyro.heading": 87.5, "gyro.target": 90, "gyro.error": 2.5},
      "Anatix(device_id=...).connect() + send({...}) como na proposta")
check(of(ps, "session_end")[0]["result"] == "not_evaluated", "end_session() sem resultado = not_evaluated")

off = anatix.Anatix()
off.begin("X", enabled=False)
off.put("a", 1)
off.send({"a": 1})
off.start_session("s")
off.warning("w")
off.declare("a")
off.metadata("k", "v")
off.end_session()
check(out.getvalue() == "" and not off.in_session(), "enabled=False desliga também a API nova")

# ---- Saúde da conexão (lado do computador) --------------------------------------
clock = [0.0]
h = ConnectionHealth(clock=lambda: clock[0])


def pk(kind, seq, ts, **kw):
    d = {"protocol": "atp/1.0", "type": kind, "deviceId": "r", "sequence": seq, "timestamp": ts}
    d.update(kw)
    return d


h.feed(pk("hello", 0, 10, heartbeatMs=250))
h.ping_sent(42)
clock[0] = 0.035
h.feed(pk("pong", 1, 40, id=42))
check(abs(h.latency_ms - 35) < 0.01, "latência medida pelo pong")
h.feed(pk("telemetry", 2, 100, data={}))
check(h.feed(pk("telemetry", 5, 200, data={})) == "gap" and h.lost == 2, "lacuna em sequence conta perdidos")
check(h.feed(pk("telemetry", 5, 200, data={})) == "duplicate" and h.duplicates == 1, "sequence repetida conta duplicado")
h.feed(pk("heartbeat", 6, 250, drops=3))
check(h.robot_drops == 3, "descartes do robô vêm do heartbeat")
check(h.feed(pk("hello", 0, 5)) == "restart" and h.restarts == 1, "timestamp menor no hello = robô reiniciou")
clock[0] = 2.0
check(h.silent(), "silêncio por mais de 3 heartbeats = desconexão")
check(parse_line('{"protocol":"atp/1.0","type":"telemetry"')["kind"] == "invalid", "JSON cortado é inválido")
check(parse_line('{"protocol":"atp/2.0","type":"hello","sequence":0,"timestamp":0}')["kind"] == "invalid",
      "versão de protocolo desconhecida é rejeitada")
check(parse_line("$ANX,V,1520,distancia_cm,23.400*23")["kind"] == "frame", "frames v1 continuam sendo lidos")

# ---- Cliente de terminal lê a saída real da biblioteca ------------------------------
import tempfile  # noqa: E402

from anatix_host import Painel  # noqa: E402

rob = anatix.Anatix()
rob.begin("Robo-T", Hub())
rob.metadata("codeVersion", "v2")
send("ATP PING 1")
rob.update()
rob.start_session("Corrida 1")
for i in range(60):
    rob.put("sensor.left", 40 + i)
    rob.state("modo", "seguir" if i < 30 else "desviar")
    with rob.scope("pid"):
        _fake_ms[0] += 1
    rob.update()
    _fake_ms[0] += 9
rob.error("sensor sem resposta")
rob.end_session(anatix.PARTIAL)
linhas_robo = out.getvalue().splitlines()
out.seek(0)
out.truncate()
arq = os.path.join(tempfile.mkdtemp(), "sessoes.jsonl")
painel = Painel(None)
painel.record_sessions(arq)
for linha in linhas_robo:
    painel.feed(linha)
painel.close()
check(painel.values.get("sensor.left") == 99 and painel.states.get("modo") == "desviar", "painel mostra variáveis e estados do ATP")
check("pid" in painel.sections and painel.loop and painel.health.lost == 0, "painel mostra seções, loop e saúde da conexão")
sessoes = [json.loads(x) for x in open(arq, encoding="utf-8")]
check(len(sessoes) == 1 and sessoes[0]["result"] == "partial" and sessoes[0]["metadata"] == {"codeVersion": "v2"}
      and sessoes[0]["packets"][0]["type"] == "session_start" and sessoes[0]["packets"][-1]["type"] == "session_end",
      "--sessoes grava a sessão inteira em JSON Lines")

print()
print("TODOS OK" if not falhas else "%d FALHA(S)" % falhas)
sys.exit(1 if falhas else 0)
