#!/usr/bin/env python3
"""
Anatix — cliente de terminal para hubs Pybricks (Bluetooth ou cabo USB)

Conecta no hub, mantém o handshake (ATP PING, ou ANX PING com --v1), mostra
a telemetria ao vivo com a saúde da conexão e, se quiser, grava tudo em CSV
e as sessões do robô em JSON Lines. Também pode enviar e iniciar o programa.

Instalação:
    pip install pybricksdev

Exemplos:
    python anatix_host.py --ble                         # primeiro hub Pybricks
    python anatix_host.py --ble "Pybricks Hub" --csv corrida.csv
    python anatix_host.py --usb --programa meu_robo.py
    python anatix_host.py --ble --sessoes sessoes.jsonl   # grava cada sessão
    python anatix_host.py --ble --v1                    # protocolo antigo

Com --programa, o anatix.py precisa estar na mesma pasta do programa.
Sem --programa, inicie o programa pelo botão do hub depois de conectar.
"""
import argparse
import asyncio
import csv
import json
import os
import sys
import time
from collections import deque

from anatix_protocol import ConnectionHealth, parse_line

PING_S = 0.5
BANDWIDTH = {"ble": 4000, "usb": 16000}


class Painel:
    def __init__(self, csv_path):
        self.hello = None
        self.values = {}
        self.states = {}
        self.sections = {}
        self.loop = None
        self.events = deque(maxlen=8)
        self.console = deque(maxlen=8)
        self.invalid = 0
        self.frames = 0
        self._csv_file = None
        self._csv = None
        self.health = ConnectionHealth()
        self.session = None  # {"id", "name", "inicio", "pacotes"}
        self.last_session = None
        self.meta = {}
        self.schema = {}
        self._sessions_file = None
        if csv_path:
            self._csv_file = open(csv_path, "w", newline="", encoding="utf-8")
            self._csv = csv.writer(self._csv_file)
            self._csv.writerow(["pc_s", "robo_ms", "tipo", "nome", "valor"])

    def record_sessions(self, path):
        """Grava cada sessão do robô (todos os pacotes) em JSON Lines."""
        self._sessions_file = open(path, "a", encoding="utf-8")

    def close(self):
        if self._csv_file:
            self._csv_file.close()
        if self._sessions_file:
            self._sessions_file.close()

    def _row(self, ms, kind, name, value):
        if self._csv:
            self._csv.writerow(["%.3f" % time.time(), ms, kind, name, value])

    def feed_atp(self, p):
        """Pacote ATP 1.0 -> mesmo painel do v1, mais sessão e saúde."""
        status = self.health.feed(p)
        if status == "duplicate":
            return None
        self.frames += 1
        t, ms = p["type"], p["timestamp"]
        if self.session is not None:
            self.session["pacotes"].append(p)
        if t == "hello":
            self.hello = {"versao": p["protocol"], "robo": p["deviceId"], "placa": p.get("board", "?"),
                          "periodo": p.get("heartbeatMs")}
            self.sections.clear()
            if status == "restart":
                self.console.append("[anatix] o robô reiniciou")
        elif t == "telemetry":
            for k, v in p["data"].items():
                self.values[k] = "—" if v is None else v
                self._row(ms, "V", k, "" if v is None else v)
        elif t == "event":
            nome = p.get("name") or ""
            txt = " ".join(str(x) for x in (nome, p.get("message"), p.get("value")) if x not in (None, ""))
            self.events.append("%8.2fs  %-8s %s" % (ms / 1000, p["level"], txt))
            if p["level"] == "state" and nome:
                self.states[nome] = p.get("value")
            self._row(ms, "E", p["level"] + (":" + nome if nome else ""), txt)
        elif t == "heartbeat":
            lp = p.get("loop", {})
            self.loop = [lp.get("hz", 0), lp.get("avgUs", 0), lp.get("maxUs", 0), p.get("ram", -1), p.get("drops", 0)]
            for k, s in p.get("sections", {}).items():
                self.sections[k] = [s["count"], s["avgUs"], s["maxUs"]]
            self._row(ms, "L", "loop_hz", lp.get("hz", 0))
        elif t == "schema":
            for v in p.get("variables", []):
                self.schema[v["key"]] = v
        elif t == "metadata":
            self.meta.update(p["data"])
        elif t == "session_start":
            self.session = {"id": p.get("sessionId"), "name": p.get("name"), "inicio": time.time(), "pacotes": [p]}
            self.console.append("[sessão] início: %s (%s)" % (p.get("name"), p.get("sessionId")))
        elif t == "session_end":
            s = self.session or {"id": p.get("sessionId"), "name": None, "inicio": time.time(), "pacotes": [p]}
            self.last_session = dict(p, name=s["name"])
            self.console.append("[sessão] fim: %s · %s · %.1f s · %d amostras · %d eventos" % (
                s["name"], p.get("result"), p.get("duration", 0) / 1000, p.get("samples", 0), p.get("events", 0)))
            if self._sessions_file:
                self._sessions_file.write(json.dumps({
                    "sessionId": s["id"], "name": s["name"], "result": p.get("result"),
                    "durationMs": p.get("duration"), "samples": p.get("samples"), "events": p.get("events"),
                    "metadata": self.meta, "schema": list(self.schema.values()), "packets": s["pacotes"],
                    "health": {"lost": self.health.lost, "duplicates": self.health.duplicates,
                               "robotDrops": self.health.robot_drops},
                }, ensure_ascii=False) + "\n")
                self._sessions_file.flush()
            self.session = None
        return t

    def feed(self, line):
        f = parse_line(line)
        if f["kind"] == "atp":
            return self.feed_atp(f["packet"])
        if f["kind"] == "console":
            if f["text"].strip():
                self.console.append(f["text"])
            return None
        if f["kind"] == "invalid":
            self.invalid += 1
            self.health.invalid += 1
            return None
        self.frames += 1
        t, ms, fl = f["type"], f["ms"], f["fields"]
        row = None
        if t == "H" and len(fl) >= 4:
            self.hello = {"versao": fl[0], "robo": fl[1], "placa": fl[2], "periodo": fl[3]}
            self.sections.clear()
        elif t == "V" and len(fl) >= 2:
            self.values[fl[0]] = fl[1]
            row = (fl[0], fl[1])
        elif t == "E" and len(fl) >= 2:
            self.events.append("%8.2fs  %s (%s)" % (ms / 1000, fl[0], fl[1]))
            row = (fl[0], fl[1])
        elif t == "S" and len(fl) >= 2:
            self.states[fl[0]] = fl[1]
            row = (fl[0], fl[1])
        elif t == "T" and len(fl) >= 4:
            self.sections[fl[0]] = fl[1:4]
        elif t == "L" and len(fl) >= 5:
            self.loop = fl[:5]
            row = ("loop_hz", fl[0])
        elif t == "M" and fl:
            self.console.append("[robô] " + fl[0])
            row = ("log", fl[0])
        if row and self._csv:
            self._csv.writerow(["%.3f" % time.time(), ms, t, row[0], row[1]])
        return t

    def render(self, transporte, conectado):
        out = ["\x1b[2J\x1b[H"]
        h = self.hello
        titulo = "%s (%s)" % (h["robo"], h["placa"]) if h else "aguardando o programa do robô..."
        out.append("ANATIX · %s · %s · %s\n" % (transporte.upper(), titulo,
                                              "conectado" if conectado else "sem telemetria"))
        out.append("pacotes: %d   inválidos: %d\n" % (self.frames, self.invalid))
        if self.health.received:
            out.append("CONEXÃO  %s\n" % self.health.summary())
        if self.session:
            out.append("SESSÃO   %s (%s) · gravando há %.0f s\n" % (
                self.session["name"], self.session["id"], time.time() - self.session["inicio"]))
        elif self.last_session:
            out.append("SESSÃO   última: %s · %s\n" % (self.last_session["name"], self.last_session.get("result")))
        out.append("\n")
        if self.loop:
            hz, avg, mx, ram, drops = self.loop
            ram_txt = "-" if str(ram) == "-1" else "%s B" % ram
            out.append("LOOP  %s Hz   média %.2f ms   pior %.2f ms   RAM livre %s   descartes %s\n\n"
                       % (hz, int(avg) / 1000, int(mx) / 1000, ram_txt, drops))
        if self.values:
            out.append("MÉTRICAS\n")
            for k in sorted(self.values):
                v = self.values[k]
                if isinstance(v, float):
                    v = "%.3f" % v
                unit = self.schema.get(k, {}).get("unit", "")
                out.append("  %-24s %s %s\n" % (k, v, unit))
            out.append("\n")
        if self.states:
            out.append("ESTADOS\n")
            for k, v in sorted(self.states.items()):
                out.append("  %-24s %s\n" % (k, v))
            out.append("\n")
        if self.sections:
            out.append("TEMPOS            execuções    média (ms)    pior (ms)\n")
            for k, (n, avg, mx) in sorted(self.sections.items()):
                out.append("  %-16s %9s %13.2f %12.2f\n" % (k, n, int(avg) / 1000, int(mx) / 1000))
            out.append("\n")
        if self.events:
            out.append("EVENTOS\n" + "".join("  %s\n" % e for e in self.events) + "\n")
        if self.console:
            out.append("CONSOLE\n" + "".join("  %s\n" % c for c in self.console))
        sys.stdout.write("".join(out))
        sys.stdout.flush()


async def conectar(args):
    from pybricksdev.connections.pybricks import PybricksHubBLE, PybricksHubUSB

    if args.usb:
        from usb.core import find as find_usb
        from pybricksdev.usb import (
            LEGO_USB_VID,
            MINDSTORMS_INVENTOR_USB_PID,
            SPIKE_ESSENTIAL_USB_PID,
            SPIKE_PRIME_USB_PID,
        )

        def eh_pybricks(dev):
            try:
                return (
                    dev.idVendor == LEGO_USB_VID
                    and dev.idProduct in (SPIKE_PRIME_USB_PID, SPIKE_ESSENTIAL_USB_PID,
                                          MINDSTORMS_INVENTOR_USB_PID)
                    and (dev.product or "").endswith("Pybricks")
                )
            except Exception:
                return False

        dev = find_usb(custom_match=eh_pybricks)
        if dev is None:
            sys.exit("Hub Pybricks não encontrado no USB. O firmware precisa ter USB habilitado.")
        hub = PybricksHubUSB(dev)
    else:
        from pybricksdev.ble import find_device

        nome = args.ble if isinstance(args.ble, str) else None
        print("Procurando %s por Bluetooth..." % (nome or "hub Pybricks"))
        hub = PybricksHubBLE(await find_device(nome))

    await hub.connect()
    return hub


async def main(args):
    from pybricksdev.ble.pybricks import StatusFlag

    transporte = "usb" if args.usb else "ble"
    hub = await conectar(args)
    painel = Painel(args.csv)
    if args.sessoes:
        painel.record_sessions(args.sessoes)

    # Recebe as linhas do stdout do hub numa fila (sem imprimir direto).
    hub.print_output = False
    hub._enable_line_handler = True

    if args.programa:
        print("Enviando e iniciando %s..." % args.programa)
        await hub.run(args.programa, wait=False, print_output=False, line_handler=True)

    estado = {"telemetria": False, "ultimo_frame": 0.0, "ping": 0}

    def rodando():
        return bool(hub.status_observable.value & StatusFlag.USER_PROGRAM_RUNNING)

    async def pinger():
        while True:
            if rodando():
                try:
                    if args.v1:
                        await hub.write_line("ANX PING")
                    else:
                        estado["ping"] = (estado["ping"] + 1) % 2147483647
                        painel.health.ping_sent(estado["ping"])
                        await hub.write_line("ATP PING %d" % estado["ping"])
                except Exception:
                    pass
            await asyncio.sleep(PING_S)

    async def leitor():
        while True:
            linha = await hub.read_line()
            tipo = painel.feed(linha)
            if tipo:
                estado["ultimo_frame"] = time.monotonic()
            if tipo in ("H", "hello"):
                prefixo = "ANX" if args.v1 else "ATP"
                await hub.write_line("%s BW %d" % (prefixo, args.banda or BANDWIDTH[transporte]))
                if args.rate:
                    await hub.write_line("%s RATE %d" % (prefixo, args.rate))
                if args.hz and not args.v1:
                    await hub.write_line("ATP HZ %d" % args.hz)

    async def tela():
        while True:
            ativo = time.monotonic() - estado["ultimo_frame"] < 2.5
            painel.render(transporte, ativo)
            await asyncio.sleep(0.5)

    tarefas = [asyncio.ensure_future(t()) for t in (pinger, leitor, tela)]
    try:
        await hub.race_disconnect(asyncio.gather(*tarefas))
    except Exception as e:
        print("\nConexão encerrada: %s" % e)
    finally:
        for t in tarefas:
            t.cancel()
        try:
            if rodando():
                await hub.write_line("ANX STOP" if args.v1 else "ATP STOP")
            await hub.disconnect()
        except Exception:
            pass
        painel.close()
        if args.sessoes:
            print("Sessões gravadas em %s" % os.path.abspath(args.sessoes))
        if args.csv:
            print("CSV salvo em %s" % os.path.abspath(args.csv))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Telemetria Anatix para hubs Pybricks")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--ble", nargs="?", const=True, metavar="NOME",
                   help="conectar por Bluetooth (opcional: nome do hub)")
    g.add_argument("--usb", action="store_true", help="conectar pelo cabo USB")
    p.add_argument("--programa", help="arquivo .py para enviar e iniciar no hub")
    p.add_argument("--csv", help="grava métricas, eventos e estados em CSV")
    p.add_argument("--rate", type=int, help="período do heartbeat em ms (20 a 10000)")
    p.add_argument("--hz", type=int, help="lotes de telemetria por segundo no ATP (1 a 100)")
    p.add_argument("--sessoes", help="grava as sessões do robô em JSON Lines (uma por linha)")
    p.add_argument("--v1", action="store_true", help="usa o protocolo antigo ($ANX) em vez do ATP")
    p.add_argument("--banda", type=int, help="banda máxima da telemetria em bytes/s")
    try:
        asyncio.run(main(p.parse_args()))
    except KeyboardInterrupt:
        pass
