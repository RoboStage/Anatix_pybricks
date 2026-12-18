"""Leitor dos protocolos Anatix (lado do computador): ATP 1.0 e v1."""

import json
import time

ATP_TYPES = (
    "hello",
    "schema",
    "metadata",
    "telemetry",
    "event",
    "session_start",
    "session_end",
    "heartbeat",
    "ping",
    "pong",
)
MAX_LINE = 4096


def checksum(body: str) -> int:
    ck = 0
    for b in body.encode():
        ck ^= b
    return ck


def parse_line(line: str) -> dict:
    """Interpreta uma linha recebida do robô.

    Retorna um dict com:
      kind   "atp" (pacote ATP 1.0), "frame" (protocolo v1),
             "console" (saída comum do print) ou "invalid"
      packet o objeto JSON                 (só em atp)
      type   H, V, E, S, T, L ou M        (só em frames v1)
      ms     tempo do robô em ms          (só em frames v1)
      fields campos após <ms>; em M, um único campo com o texto inteiro
    """
    line = line.rstrip("\r\n")
    if line.startswith("{"):
        return _parse_atp(line)
    i = line.find("$ANX,")
    if i < 0:
        return {"kind": "console", "text": line}
    j = line.rfind("*")
    if j < i or len(line) < j + 3:
        return {"kind": "invalid", "text": line}
    body = line[i + 1 : j]
    try:
        expected = int(line[j + 1 : j + 3], 16)
    except ValueError:
        return {"kind": "invalid", "text": line}
    if checksum(body) != expected:
        return {"kind": "invalid", "text": line}
    parts = body.split(",", 3 if body[4:5] == "M" else -1)
    if len(parts) < 3:
        return {"kind": "invalid", "text": line}
    try:
        ms = int(parts[2])
    except ValueError:
        return {"kind": "invalid", "text": line}
    return {"kind": "frame", "type": parts[1], "ms": ms, "fields": parts[3:]}


def _parse_atp(line: str) -> dict:
    """Valida um pacote ATP: JSON, protocolo atp/1.x e campos do envelope."""
    if len(line) > MAX_LINE:
        return {"kind": "invalid", "text": line[:80]}
    try:
        p = json.loads(line)
    except ValueError:
        return {"kind": "invalid", "text": line}
    if not isinstance(p, dict) or not str(p.get("protocol", "")).startswith("atp/1."):
        return {"kind": "invalid", "text": line}
    if p.get("type") not in ATP_TYPES:
        return {"kind": "invalid", "text": line}
    if not isinstance(p.get("sequence"), int) or not isinstance(p.get("timestamp"), int):
        return {"kind": "invalid", "text": line}
    if p["type"] in ("telemetry", "metadata") and not isinstance(p.get("data"), dict):
        return {"kind": "invalid", "text": line}
    return {"kind": "atp", "packet": p}


class ConnectionHealth:
    """Saúde da conexão ATP (seção Connection Health do Anatix).

    Separa falhas de comunicação (lacunas, duplicados, latência, silêncio)
    das falhas do robô (descartes por falta de banda, reinício).
    """

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self.reset()

    def reset(self):
        self.last_seq = None
        self.last_ts = None
        self.received = 0
        self.lost = 0  # pacotes que não chegaram (lacunas em sequence)
        self.duplicates = 0
        self.restarts = 0  # timestamp voltou: o robô reiniciou
        self.robot_drops = 0  # descartados pelo próprio robô (heartbeat)
        self.invalid = 0
        self.latency_ms = None  # última medida ping -> pong
        self.latency_avg_ms = None
        self.heartbeat_ms = 250
        self.telemetry_hz = None
        self.last_packet_at = None
        self._pings = {}
        self._tel_times = []

    # -- ping / pong ----------------------------------------------------
    def ping_sent(self, ident):
        self._pings[ident] = self._clock()
        if len(self._pings) > 32:  # pings sem resposta não acumulam
            for k in sorted(self._pings)[:-32]:
                del self._pings[k]

    def _pong(self, ident):
        t0 = self._pings.pop(ident, None)
        if t0 is None:
            return
        ms = (self._clock() - t0) * 1000
        self.latency_ms = ms
        self.latency_avg_ms = ms if self.latency_avg_ms is None else 0.8 * self.latency_avg_ms + 0.2 * ms

    # -- pacotes --------------------------------------------------------
    def feed(self, packet):
        """Registra um pacote ATP. Retorna "restart" se o robô reiniciou,
        "gap" se houve perda, "duplicate" se repetido, senão None."""
        now = self._clock()
        self.last_packet_at = now
        seq, ts, kind = packet["sequence"], packet["timestamp"], packet["type"]
        status = None
        if kind == "hello":
            self.heartbeat_ms = packet.get("heartbeatMs", self.heartbeat_ms)
            if self.last_ts is not None and ts < self.last_ts:
                self.restarts += 1
                status = "restart"
            self.last_seq = None  # a sequência recomeça a cada conexão
        elif self.last_ts is not None and ts + 1000 < self.last_ts:
            self.restarts += 1
            self.last_seq = None
            status = "restart"
        if self.last_seq is not None and status is None:
            if seq == self.last_seq or (seq < self.last_seq and seq >= self.last_seq - 64):
                self.duplicates += 1
                return "duplicate"
            if seq > self.last_seq + 1:
                self.lost += seq - self.last_seq - 1
                status = "gap"
        self.last_seq = seq
        self.last_ts = ts
        self.received += 1
        if kind == "pong" and isinstance(packet.get("id"), int):
            self._pong(packet["id"])
        elif kind == "heartbeat":
            self.robot_drops += int(packet.get("drops", 0) or 0)
        elif kind == "telemetry":
            self._tel_times.append(now)
            self._tel_times = [t for t in self._tel_times if now - t <= 2.0]
            if len(self._tel_times) >= 2:
                span = self._tel_times[-1] - self._tel_times[0]
                self.telemetry_hz = (len(self._tel_times) - 1) / span if span > 0 else None
        return status

    def silent(self):
        """True se nada chega há mais de 3 heartbeats (desconexão)."""
        if self.last_packet_at is None:
            return False
        return (self._clock() - self.last_packet_at) * 1000 > 3 * max(self.heartbeat_ms, 100)

    def loss_ratio(self):
        total = self.received + self.lost
        return self.lost / total if total else 0.0

    def summary(self):
        lat = "—" if self.latency_avg_ms is None else "%.0f ms" % self.latency_avg_ms
        hz = "—" if self.telemetry_hz is None else "%.1f Hz" % self.telemetry_hz
        return "latência %s · telemetria %s · perdidos %d (%.1f%%) · duplicados %d · descartes no robô %d" % (
            lat,
            hz,
            self.lost,
            100 * self.loss_ratio(),
            self.duplicates,
            self.robot_drops,
        )
