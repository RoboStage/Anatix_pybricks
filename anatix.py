"""
Anatix para Pybricks — telemetria em tempo real para o RoboStage
=================================================================

Versão em MicroPython (Pybricks) da biblioteca Anatix para Arduino.
Fala os mesmos dois protocolos; quem escolhe é o computador:

  * "ATP PING <id>" -> Anatix Telemetry Protocol 1.0, um JSON por linha
                       (docs/ATP.md)
  * "ANX PING"      -> protocolo de texto v1, $ANX,<tipo>,<ms>,...*<CK>
                       (docs/PROTOCOLO.md)

O transporte é a saída padrão do Pybricks (print/stdout) e a entrada
padrão (stdin). Por isso funciona igual por:

  * Bluetooth  (serviço Pybricks — SPIKE, Robot Inventor, Technic, City...)
  * Cabo USB   (SPIKE Prime/Essential e Robot Inventor com firmware
                Pybricks que tenha USB habilitado)

Princípios (iguais aos da versão Arduino):

  * Nada é transmitido até o computador pedir (PING).
  * Sem PING por ANATIX_TIMEOUT_MS, a telemetria se desliga sozinha.
  * Nunca trava o robô: há um limite de banda (bytes/s). Telemetria acima
    dele fica para depois ou é descartada e contada ("drops").
  * anx.begin(..., enabled=False) troca tudo por funções vazias.

Uso rápido:

    from pybricks.hubs import PrimeHub
    from anatix import anx

    hub = PrimeHub()
    anx.begin("MeuRobo", hub)
    anx.start_session("Teste de navegação")          # opcional

    while True:
        anx.put("gyro.heading", hub.imu.heading())   # vai no próximo lote
        anx.put("auto.state", "resgate")             # números, bool e texto
        anx.warning("refletância baixa")             # evento com nível
        with anx.scope("pid"):                       # mede o tempo do bloco
            calcula_pid()
        anx.update()                                 # 1x por volta do loop

Programas sem loop (missões FLL com robot.straight(), robot.turn()...):
rode anx.keep_alive() em paralelo com multitask() — veja
examples/missoes_fll.py.
"""

from pybricks.tools import StopWatch, wait

try:
    from pybricks.tools import read_input_byte  # Pybricks >= 3.3
except ImportError:
    read_input_byte = None

try:
    from usys import stdout, stdin
except ImportError:  # CPython (testes no PC)
    from sys import stdout, stdin

try:
    from utime import ticks_us, ticks_diff
except ImportError:
    ticks_us = None
    ticks_diff = None

try:
    import gc

    _mem_free = gc.mem_free
except (ImportError, AttributeError):
    _mem_free = None

try:
    from urandom import getrandbits as _randbits
except ImportError:
    try:
        from random import getrandbits as _randbits
    except ImportError:
        _randbits = None


ANATIX_PROTOCOL_VERSION = 1  # protocolo de texto $ANX
ANATIX_ATP_VERSION = "atp/1.0"
ANATIX_SDK_VERSION = "0.2.0"

# ---- Configuração ---------------------------------------------------------
ANATIX_TIMEOUT_MS = 2000  # sem PING por esse tempo => para de transmitir
ANATIX_REPORT_MS = 250  # período dos relatórios agregados (L/T ou heartbeat)
ANATIX_RX_BUFFER = 32  # tamanho máx. de um comando vindo do PC
ANATIX_MAX_CHANNELS = 32  # métricas com every + estados + seções
ANATIX_MAX_VARS = 32  # variáveis distintas em put() (ATP)
ANATIX_MAX_SCHEMA = 32  # variáveis declaradas (ATP)
ANATIX_MAX_META = 8  # metadados (ATP)
ANATIX_MAX_PACKET = 1024  # maior pacote ATP montado
ANATIX_TELEMETRY_HZ = 10  # lotes de telemetria por segundo (ATP)
ANATIX_BANDWIDTH = 4000  # bytes/s máximos de telemetria (ajustável)
ANATIX_BATTERY_MS = 1000  # período da métrica automática de bateria (0 = off)

# Resultados de sessão e níveis de evento do ATP.
SUCCESS = "success"
FAILURE = "failure"
PARTIAL = "partial"
NOT_EVALUATED = "not_evaluated"
_RESULTS = (SUCCESS, FAILURE, PARTIAL, NOT_EVALUATED)
LEVELS = ("info", "state", "warning", "error", "decision", "action", "success", "marker")

_V1 = 0
_ATP = 1
_INF = float("inf")
_HEX = "0123456789ABCDEF"


def _board_name():
    try:
        from pybricks import version

        return str(version[0])
    except Exception:
        return "pybricks"


def _clean(text):
    """Nomes do v1 não podem ter vírgulas nem quebras de linha."""
    s = str(text)
    if "," in s or "\n" in s or "\r" in s or "*" in s:
        s = s.replace(",", "_").replace("\n", " ").replace("\r", " ").replace("*", "_")
    return s


def _jstr(text):
    """Texto como string JSON."""
    s = str(text)
    special = '"' in s or "\\" in s
    if not special:
        for c in s:
            if ord(c) < 32:
                special = True
                break
    if not special:
        return '"' + s + '"'
    out = []
    for c in s:
        o = ord(c)
        if c == '"' or c == "\\":
            out.append("\\" + c)
        elif o < 32:
            out.append("\\u%04x" % o)
        else:
            out.append(c)
    return '"' + "".join(out) + '"'


def _jval(v):
    """Valor como JSON: número, true/false, texto ou null (não finito)."""
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    if isinstance(v, float):
        if v != v or v == _INF or v == -_INF:
            return "null"
        return "%.3f" % v
    if isinstance(v, int):
        return str(v)
    return _jstr(v)


class _Scope:
    """Context manager reutilizável: `with anx.scope("pid"): ...`"""

    def __init__(self, anx, name):
        self._anx = anx
        self._name = name

    def __enter__(self):
        self._anx.section_begin(self._name)
        return self

    def __exit__(self, exc_type, exc, tb):
        self._anx.section_end(self._name)
        return False


class _NullScope:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


_NULL_SCOPE = _NullScope()


def _nop(*args, **kwargs):
    return None


class Anatix:
    def __init__(self, device_id=None, hub=None):
        self._clock = StopWatch()
        self._started = False
        self._off = False
        self._hub = hub
        self._robot_name = _clean(device_id) if device_id else "robo"
        self._require_handshake = True
        self._connected = False
        self._mode = _V1
        self._last_ping = 0
        self._last_report = 0
        self._report_ms = ANATIX_REPORT_MS
        self._last_battery = 0
        self._battery_ms = ANATIX_BATTERY_MS

        # Limite de banda (balde de fichas)
        self._bw = ANATIX_BANDWIDTH
        self._tokens = ANATIX_BANDWIDTH / 4
        self._last_refill = 0
        self._bw_peak = 0

        # Estatísticas do loop
        self._last_loop_us = None
        self._loop_sum_us = 0
        self._loop_max_us = 0
        self._loop_count = 0
        self._drops = 0

        # Canais
        self._every = {}  # nome -> último envio (ms)
        self._states = {}  # máquina -> último estado enviado
        self._sections = {}  # nome -> [inicio_us, soma_us, max_us, contagem]
        self._scopes = {}  # nome -> _Scope (reaproveitado)
        self._channels_full = False

        # ATP
        self._seq = 0
        self._pkt_ms = 0
        self._hz = ANATIX_TELEMETRY_HZ
        self._last_tel = 0
        self._vals = {}  # chave -> valor mais recente
        self._jkeys = {}  # chave -> chave já em JSON
        self._order = []  # ordem de criação das chaves
        self._dirty = {}  # chaves alteradas desde o último envio
        self._due = []  # chaves do lote atual
        self._rr = 0  # rodízio do lote
        self._decl = []  # [(chave, rótulo, unidade, grupo, tipo)]
        self._meta = []  # [[chave, valor]]
        self._hb_due = False
        self._hb = None
        self._vars_full = False
        self._jname = _jstr(self._robot_name)

        # Sessão
        self._sid = None
        self._sess_name = None
        self._sess_start = 0
        self._sess_samples = 0
        self._sess_events = 0
        self._sess_count = 0
        self._sess_nonce = None

        # Recepção
        self._rx = bytearray()
        self._rx_overflow = False
        self._line_handler = None
        self._poll = None

    # ------------------------------------------------------------------
    # Relógios
    # ------------------------------------------------------------------
    def _ms(self):
        return self._clock.time()

    def _us(self):
        if ticks_us is not None:
            return ticks_us()
        return self._clock.time() * 1000

    def _us_diff(self, end, start):
        if ticks_diff is not None:
            return ticks_diff(end, start)
        return end - start

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------
    def begin(self, robot_name=None, hub=None, require_handshake=True, enabled=True):
        """Inicia o Anatix.

        robot_name        nome mostrado no computador (deviceId)
        hub               objeto do hub (PrimeHub(), TechnicHub()...). Opcional:
                          habilita a métrica automática da bateria.
        require_handshake False = transmite sempre, no protocolo v1 (útil no
                          terminal do Pybricks Code, sem o aplicativo).
        enabled           False = desliga tudo (versão de competição).
        """
        if not enabled:
            self._disable()
            return
        if robot_name:
            self._robot_name = _clean(robot_name)
            self._jname = _jstr(self._robot_name)
        if hub is not None:
            self._hub = hub
        if self._hub is not None and self._battery_ms:
            self.declare("hub.battery", "Bateria do hub", unit="V", group="Hub")
        self._require_handshake = require_handshake
        self._started = True
        self._connected = False
        self._setup_input()
        if not require_handshake:
            self._connect(_V1)

    def connect(self, require_handshake=True):
        """Igual a begin(), com o nome e o hub passados em Anatix(...)."""
        self.begin(None, None, require_handshake)

    def _disable(self):
        self._off = True
        for name in (
            "update",
            "value",
            "event",
            "state",
            "section_begin",
            "section_end",
            "log",
            "put",
            "send",
            "start_session",
            "end_session",
            "emit",
            "info",
            "warning",
            "error",
            "decision",
            "action",
            "success",
            "marker",
            "declare",
            "metadata",
            "flush",
        ):
            setattr(self, name, _nop)
        self.scope = lambda name: _NULL_SCOPE
        self.connected = lambda: False
        self.in_session = lambda: False

    def _setup_input(self):
        if read_input_byte is not None:
            return
        try:
            import uselect

            self._poll = uselect.poll()
            self._poll.register(stdin)
        except Exception:
            self._poll = None

    def _read_byte(self):
        if read_input_byte is not None:
            return read_input_byte()
        if self._poll is not None and self._poll.poll(0):
            c = stdin.read(1)
            if c:
                return ord(c) if isinstance(c, str) else c[0]
        return None

    def _connect(self, mode):
        now = self._ms()
        self._connected = True
        self._mode = mode
        self._last_ping = now
        self._last_report = now
        self._last_battery = 0
        self._last_refill = now
        self._tokens = self._bw / 4
        self._bw_peak = 0
        self._loop_sum_us = self._loop_max_us = self._loop_count = 0
        self._drops = 0
        # Força reenvio dos estados e zera seções / limites de frequência.
        for k in self._states:
            self._states[k] = None
        for s in self._sections.values():
            s[1] = s[2] = s[3] = 0
        for k in self._every:
            self._every[k] = None
        if mode == _ATP:
            self._seq = 0
            self._last_tel = now
            self._due = []
            self._hb_due = False
            for k in self._order:
                self._dirty[k] = True
            self._atp_hello()
            self._atp_schema(None)
            self._atp_meta(None)
        else:
            self._send_hello()

    def connected(self):
        """True enquanto o computador estiver ouvindo."""
        return self._connected

    def protocol(self):
        """"atp", "v1" ou None (desconectado)."""
        if not self._connected:
            return None
        return "atp" if self._mode == _ATP else "v1"

    def update(self):
        """Chamar 1x por volta do loop: lê comandos do PC, mede o loop e
        envia a telemetria e os relatórios periódicos."""
        if not self._started:
            return

        # 1) Comandos vindos do computador (limitado para não travar)
        for _ in range(64):
            b = self._read_byte()
            if b is None:
                break
            if b == 13:
                continue
            if b == 10:
                if self._rx and not self._rx_overflow:
                    self._handle_line(bytes(self._rx).decode())
                self._rx = bytearray()
                self._rx_overflow = False
            elif len(self._rx) < ANATIX_RX_BUFFER - 1:
                self._rx.append(b)
            else:
                self._rx_overflow = True  # linha longa demais: descarta

        # 2) Tempo de loop
        now_us = self._us()
        if self._last_loop_us is not None:
            d = self._us_diff(now_us, self._last_loop_us)
            self._loop_sum_us += d
            if d > self._loop_max_us:
                self._loop_max_us = d
            self._loop_count += 1
        self._last_loop_us = now_us

        if not self._connected:
            return
        now = self._ms()

        # 3) Aplicativo fechado / conexão perdida
        if self._require_handshake and now - self._last_ping > ANATIX_TIMEOUT_MS:
            self._connected = False
            return

        # 4) Bateria automática
        if self._hub is not None and self._battery_ms:
            if not self._last_battery or now - self._last_battery >= self._battery_ms:
                self._last_battery = now or 1
                try:
                    v = self._hub.battery.voltage() / 1000
                    if self._mode == _ATP:
                        self._put("hub.battery", v)
                    else:
                        self._send_value("hub_bateria_v", v)
                except Exception:
                    self._battery_ms = 0

        # 5) Telemetria e relatórios
        if self._mode == _ATP:
            self._atp_update(now)
        elif now - self._last_report >= self._report_ms:
            self._send_reports(now)

    async def keep_alive(self, period_ms=20):
        """Coroutine para usar com multitask(): mantém o Anatix vivo em
        programas sem loop (ex.: missões com robot.straight()).
        Os relatórios de loop passam a medir a frequência desta tarefa."""
        while True:
            self.update()
            await wait(period_ms)

    def _handle_line(self, line):
        atp = line.startswith("ATP ")
        if not atp and not line.startswith("ANX "):
            if self._line_handler:
                self._line_handler(line)
            return
        cmd = line[4:].strip()
        mode = _ATP if atp else _V1
        if cmd == "PING" or cmd.startswith("PING "):
            self._last_ping = self._ms()
            if not self._connected or self._mode != mode:
                self._connect(mode)
            if atp:
                self._atp_pong(_to_int(cmd[5:]) if len(cmd) > 5 else None)
            return
        if not self._connected or self._mode != mode:
            return
        if cmd == "HELLO":
            if atp:
                self._atp_hello()
                self._atp_schema(None)
                self._atp_meta(None)
            else:
                self._send_hello()
        elif cmd == "STOP":
            self._connected = False
        elif cmd.startswith("RATE "):
            ms = _to_int(cmd[5:])
            if ms is not None and 20 <= ms <= 10000:
                self._report_ms = ms
        elif cmd.startswith("HZ ") and atp:
            hz = _to_int(cmd[3:])
            if hz is not None and 1 <= hz <= 100:
                self._hz = hz
        elif cmd == "RESET":
            self._loop_sum_us = self._loop_max_us = self._loop_count = 0
            self._drops = 0
            self._bw_peak = 0
            for s in self._sections.values():
                s[1] = s[2] = s[3] = 0
        elif cmd.startswith("BW "):  # extensão Pybricks
            bw = _to_int(cmd[3:])
            if bw is not None and 200 <= bw <= 100000:
                self.set_bandwidth(bw)

    def set_line_handler(self, handler):
        """Recebe as linhas do stdin que não são comandos do Anatix."""
        self._line_handler = handler

    def set_report_period(self, ms):
        """Período dos relatórios de loop/tempos (v1) ou do heartbeat (ATP)."""
        self._report_ms = ms if ms > 0 else 1

    def set_telemetry_rate(self, hz):
        """Lotes de telemetria por segundo no ATP (1 a 100)."""
        self._hz = max(1, min(100, int(hz)))

    def set_bandwidth(self, bytes_per_s):
        """Banda máxima da telemetria. Bluetooth: ~4000; USB: ~16000."""
        self._bw = max(200, int(bytes_per_s))
        self._tokens = min(self._tokens, self._bw / 4)

    def set_battery_period(self, ms):
        """Período da métrica automática de bateria (0 desliga)."""
        self._battery_ms = int(ms)

    def flush(self):
        """Compatibilidade com a versão Arduino: no Pybricks cada pacote já
        sai inteiro, então não há fila para esvaziar."""
        return None

    # ------------------------------------------------------------------
    # Banda
    # ------------------------------------------------------------------
    def _take(self, n, force):
        """Desconta n bytes do balde de fichas. False = sem banda agora."""
        now = self._ms()
        elapsed = now - self._last_refill
        if elapsed > 0:
            self._last_refill = now
            cap = self._bw / 4
            self._tokens = min(cap, self._tokens + elapsed * self._bw / 1000)
        if not force and self._tokens < n:
            return False
        self._tokens -= n
        used = self._bw / 4 - self._tokens
        if used > self._bw_peak:
            self._bw_peak = used
        return True

    def _available(self):
        self._take(0, True)
        return self._tokens

    # ------------------------------------------------------------------
    # Protocolo v1: montagem de frames
    # ------------------------------------------------------------------
    def _emit(self, kind, fields, force=False):
        """Monta e envia um frame v1. fields já vem começando com ','.
        force=False: descarta se a banda estiver esgotada."""
        if not self._connected or self._mode != _V1:
            return False
        now = self._ms()
        body = "ANX," + kind + "," + str(now) + fields
        ck = 0
        for b in body.encode():
            ck ^= b
        line = "$" + body + "*" + _HEX[ck >> 4] + _HEX[ck & 15] + "\n"
        if not self._take(len(line), force):
            if self._drops < 0xFFFF:
                self._drops += 1
            return False
        stdout.write(line)
        return True

    def _send_hello(self):
        self._emit(
            "H",
            ","
            + str(ANATIX_PROTOCOL_VERSION)
            + ","
            + self._robot_name
            + ","
            + _board_name()
            + ","
            + str(self._report_ms),
            True,
        )

    def _loop_stats(self, now):
        elapsed = now - self._last_report
        self._last_report = now
        if elapsed <= 0:
            elapsed = 1
        count = self._loop_count
        hz = count * 1000 // elapsed
        avg = self._loop_sum_us // count if count else 0
        mx = self._loop_max_us
        self._loop_sum_us = self._loop_max_us = self._loop_count = 0
        return hz, avg, mx

    def _send_reports(self, now):
        hz, avg, mx = self._loop_stats(now)
        ram = _mem_free() if _mem_free is not None else -1
        if self._emit("L", ",%d,%d,%d,%d,%d" % (hz, avg, mx, ram, self._drops)):
            self._drops = 0

        for name, s in self._sections.items():
            if s[3] == 0:
                continue
            self._emit("T", ",%s,%d,%d,%d" % (name, s[3], s[1] // s[3], s[2]))
            s[1] = s[2] = s[3] = 0

    def _channel_ok(self):
        total = len(self._every) + len(self._states) + len(self._sections)
        if total < ANATIX_MAX_CHANNELS:
            return True
        if not self._channels_full and self._connected:
            self._channels_full = True
            self.log("anatix: canais esgotados, aumente ANATIX_MAX_CHANNELS")
        return False

    def _send_value(self, name, v):
        if isinstance(v, float):
            if v != v:
                txt = "nan"
            elif v == _INF:
                txt = "inf"
            elif v == -_INF:
                txt = "-inf"
            else:
                txt = "%.3f" % v
        else:
            txt = str(int(v))
        self._emit("V", "," + name + "," + txt)

    # ------------------------------------------------------------------
    # ATP: pacotes
    # ------------------------------------------------------------------
    def _env(self, kind):
        s = '{"protocol":"' + ANATIX_ATP_VERSION + '","type":"' + kind + '","deviceId":' + self._jname
        if self._sid:
            s += ',"sessionId":"' + self._sid + '"'
        return s + ',"sequence":' + str(self._seq) + ',"timestamp":' + str(self._pkt_ms)

    def _atp_send(self, kind, body, force=False):
        """Envia {envelope + body}. force=False: sem banda, descarta (a
        lacuna em "sequence" mostra a perda)."""
        if not self._connected or self._mode != _ATP:
            return False
        self._pkt_ms = self._ms()
        line = self._env(kind) + body + "}\n"
        if not self._take(len(line), force):
            self._seq += 1
            if self._drops < 0xFFFF:
                self._drops += 1
            return False
        self._seq += 1
        stdout.write(line)
        return True

    def _atp_hello(self):
        self._atp_send(
            "hello",
            ',"sdk":"anatix-pybricks/'
            + ANATIX_SDK_VERSION
            + '","board":'
            + _jstr(_board_name())
            + ',"heartbeatMs":'
            + str(self._report_ms)
            + ',"telemetryHz":'
            + str(self._hz)
            + ',"buffer":'
            + str(ANATIX_MAX_PACKET)
            + ',"session":'
            + (_jstr(self._sess_name) if self._sid else "null"),
            True,
        )

    def _atp_schema(self, only):
        items = []
        for d in self._decl:
            if only is not None and d[0] != only:
                continue
            s = '{"key":' + _jstr(d[0]) + ',"label":' + _jstr(d[1] or d[0]) + ',"type":"' + d[4] + '"'
            if d[2]:
                s += ',"unit":' + _jstr(d[2])
            if d[3]:
                s += ',"group":' + _jstr(d[3])
            items.append(s + "}")
        if items:
            self._atp_send("schema", ',"variables":[' + ",".join(items) + "]", True)

    def _atp_meta(self, only):
        items = []
        for k, v in self._meta:
            if only is None or k == only:
                items.append(_jstr(k) + ":" + _jstr(v))
        if items:
            self._atp_send("metadata", ',"data":{' + ",".join(items) + "}", True)

    def _atp_pong(self, ident):
        self._atp_send("pong", ',"id":' + (str(ident) if ident is not None and ident >= 0 else "null"), True)

    def _atp_event(self, level, name, message, value):
        if self._sid:
            self._sess_events += 1
        body = ',"level":"' + level + '"'
        if name is not None:
            body += ',"name":' + _jstr(name)
        if message is not None:
            body += ',"message":' + _jstr(message)
        if value is not None:
            body += ',"value":' + _jval(value)
        self._atp_send("event", body, True)

    def _atp_update(self, now):
        # Heartbeat tem prioridade: enquanto ele não sai, a telemetria espera.
        if now - self._last_report >= self._report_ms:
            if self._hb_due and self._drops < 0xFFFF:
                self._drops += 1  # o anterior nem chegou a sair
            hz, avg, mx = self._loop_stats(now)
            ram = _mem_free() if _mem_free is not None else -1
            self._hb = (hz, avg, mx, ram, self._drops)
            self._hb_due = True
        if self._hb_due:
            self._atp_heartbeat()

        if now - self._last_tel >= 1000 // self._hz:
            self._last_tel = now
            if self._due and self._drops < 0xFFFF:
                self._drops += 1  # o lote anterior não saiu inteiro
            due = [k for k in self._order if k in self._dirty]
            if due:
                r = self._rr % len(due)
                due = due[r:] + due[:r]
            self._due = due
        if self._due and not self._hb_due:
            self._flush_telemetry()

    def _atp_heartbeat(self):
        hz, avg, mx, ram, drops = self._hb
        cap = self._bw / 4
        body = (
            ',"loop":{"hz":%d,"avgUs":%d,"maxUs":%d},"ram":%d,"drops":%d,'
            '"buffer":{"used":%d,"peak":%d,"size":%d}'
            % (hz, avg, mx, ram, drops, int(max(0, cap - self._tokens)), int(self._bw_peak), int(cap))
        )
        self._pkt_ms = self._ms()
        avail = min(self._available(), ANATIX_MAX_PACKET)
        size = len(self._env("heartbeat")) + len(body) + 2
        if size > avail:
            if size > cap:  # nunca vai caber: desiste
                self._seq += 1
                self._hb_due = False
                if self._drops < 0xFFFF:
                    self._drops += 1
            return  # sem banda agora: tenta na próxima volta
        # Seções: as que couberem agora; as demais seguem acumulando.
        parts = []
        sent = []
        extra = 14  # ,"sections":{}
        for name, s in self._sections.items():
            if s[3] == 0:
                continue
            p = '%s:{"count":%d,"avgUs":%d,"maxUs":%d}' % (_jstr(name), s[3], s[1] // s[3], s[2])
            if size + extra + len(p) + 1 > avail:
                continue
            parts.append(p)
            sent.append(s)
            extra += len(p) + 1
        if parts:
            body += ',"sections":{' + ",".join(parts) + "}"
        if self._atp_send("heartbeat", body):
            self._hb_due = False
            self._drops = self._drops - drops if self._drops > drops else 0
            self._bw_peak = max(0, cap - self._tokens)
            for s in sent:
                s[1] = s[2] = s[3] = 0

    def _flush_telemetry(self):
        """Envia o lote em quantos pacotes a banda permitir agora; o resto
        sai nas próximas voltas (rodízio: ninguém fica sempre de fora)."""
        while self._due:
            self._pkt_ms = self._ms()
            head = self._env("telemetry") + ',"data":{'
            budget = min(self._available(), ANATIX_MAX_PACKET) - len(head) - 3
            parts = []
            used = 0
            taken = 0
            for k in self._due:
                p = self._jkeys[k] + ":" + _jval(self._vals[k])
                n = len(p) + (1 if parts else 0)
                if used + n > budget:
                    if not parts and len(head) + n + 3 > min(self._bw / 4, ANATIX_MAX_PACKET):
                        taken += 1  # nem sozinha cabe: desiste desta variável
                        self._dirty.pop(k, None)
                        if self._drops < 0xFFFF:
                            self._drops += 1
                        continue
                    break
                parts.append(p)
                used += n
                taken += 1
            done = self._due[:taken]
            if not parts:
                self._due = self._due[taken:]
                if self._due:
                    return  # sem banda agora
                continue
            if not self._atp_send("telemetry", ',"data":{' + ",".join(parts) + "}"):
                return
            if self._sid:
                self._sess_samples += 1
            for k in done:
                self._dirty.pop(k, None)
            self._due = self._due[taken:]
            self._rr += taken

    # ------------------------------------------------------------------
    # API pública: variáveis
    # ------------------------------------------------------------------
    def _put(self, key, v):
        if key not in self._vals:
            if len(self._order) >= ANATIX_MAX_VARS:
                if not self._vars_full:
                    self._vars_full = True
                    self.log("anatix: variaveis esgotadas, aumente ANATIX_MAX_VARS")
                return
            self._order.append(key)
            self._jkeys[key] = _jstr(key)
        self._vals[key] = v
        self._dirty[key] = True

    def put(self, key, v):
        """Guarda o valor mais recente de uma variável (número, bool ou
        texto). No ATP, update() envia as alteradas em lotes; no v1,
        números viram frames V e textos frames S (só quando mudam)."""
        if not self._connected:
            return
        if self._mode == _ATP:
            self._put(key, v)
        elif isinstance(v, str):
            if self._states.get(key) != v:
                if self._emit("S", "," + _clean(key) + "," + _clean(v), True):
                    if key in self._states or self._channel_ok():
                        self._states[key] = v
        elif v is True or v is False:
            self._send_value(_clean(key), 1 if v else 0)
        else:
            self._send_value(_clean(key), v)

    def send(self, data):
        """Várias variáveis de uma vez: anx.send({"a": 1, "b": 2.5})."""
        if not self._connected:
            return
        for k in data:
            self.put(k, data[k])

    def value(self, name, v, every=0):
        """Métrica numérica (API clássica). every > 0 limita a 1 envio a cada
        `every` ms. No ATP é igual a put()."""
        if not self._connected:
            return
        if every:
            if name in self._every:
                last = self._every[name]
                if last and self._ms() - last < every:
                    return
                self._every[name] = self._ms() or 1
            elif self._channel_ok():
                self._every[name] = self._ms() or 1
            # sem canal livre: envia sem limite (como na versão Arduino)
        if self._mode == _ATP:
            self._put(name, v)
        else:
            self._send_value(name, v)

    # ------------------------------------------------------------------
    # API pública: eventos e estados
    # ------------------------------------------------------------------
    def emit(self, level, message=None, name=None, value=None):
        """Evento com nível: info, state, warning, error, decision, action,
        success ou marker. No v1 vira frame E (nome + número) ou M (texto)."""
        if not self._connected:
            return
        if level not in LEVELS:
            level = "info"
        if self._mode == _ATP:
            self._atp_event(level, name, message, value)
            return
        if self._sid:
            self._sess_events += 1
        if name is not None and message is None and not isinstance(value, str):
            self._emit("E", "," + _clean(name) + "," + str(int(value or 0)))
            return
        txt = "[" + level + "] "
        if name is not None:
            txt += str(name) + (": " if message is not None or value is not None else "")
        if message is not None:
            txt += str(message)
        if value is not None:
            txt += " " + str(value)
        self.log(txt)

    def info(self, message, name=None, value=None):
        self.emit("info", message, name, value)

    def warning(self, message, name=None, value=None):
        self.emit("warning", message, name, value)

    def error(self, message, name=None, value=None):
        self.emit("error", message, name, value)

    def decision(self, message, name=None, value=None):
        self.emit("decision", message, name, value)

    def action(self, message, name=None, value=None):
        self.emit("action", message, name, value)

    def success(self, message, name=None, value=None):
        self.emit("success", message, name, value)

    def marker(self, message, name=None, value=None):
        self.emit("marker", message, name, value)

    def event(self, name, data=0):
        """Evento pontual.

        anx.event("obstaculo", 18)         nome + número (nível info)
        anx.event("info", "Curva pronta")  nível + mensagem (ATP)
        """
        if not self._connected:
            return
        if name in LEVELS and isinstance(data, str):
            self.emit(name, data)
            return
        if self._mode == _ATP:
            self._atp_event("info", name, None, int(data))
            return
        if self._sid:
            self._sess_events += 1
        self._emit("E", "," + name + "," + str(int(data)))

    def state(self, machine, st):
        """Estado de uma máquina de estados. Só envia quando muda.
        No ATP: evento "state" + variável de texto com o nome da máquina."""
        if not self._connected:
            return
        known = machine in self._states
        if known and self._states[machine] == st:
            return
        if self._mode == _ATP:
            if known or self._channel_ok():
                self._states[machine] = st
            self._atp_event("state", machine, None, str(st))
            self._put(machine, str(st))
            return
        if self._emit("S", "," + machine + "," + _clean(st), True):
            if known or self._channel_ok():
                self._states[machine] = st

    def log(self, msg):
        """Mensagem de texto livre (pode ter vírgulas). No ATP: evento info."""
        if not self._connected:
            return
        s = str(msg)
        if self._mode == _ATP:
            self._atp_event("info", None, s, None)
            return
        if "\n" in s or "\r" in s:
            s = s.replace("\n", " ").replace("\r", " ")
        self._emit("M", "," + s, True)

    # ------------------------------------------------------------------
    # API pública: sessões, schema e metadados
    # ------------------------------------------------------------------
    def start_session(self, name):
        """Inicia uma sessão (modo Automático do Session Recorder): os
        pacotes passam a levar o sessionId até end_session()."""
        if self._sid:
            self.end_session(NOT_EVALUATED)
        if self._sess_nonce is None:
            n = _randbits(16) if _randbits is not None else self._us()
            self._sess_nonce = (n ^ self._ms()) & 0xFFFF or 1
        self._sess_count += 1
        self._sid = "%04X-%d" % (self._sess_nonce, self._sess_count)
        self._sess_name = str(name)
        self._sess_start = self._ms()
        self._sess_samples = 0
        self._sess_events = 0
        if not self._connected:
            return
        if self._mode == _ATP:
            for k in self._order:
                self._dirty[k] = True  # a sessão começa com todos os valores
            self._atp_send("session_start", ',"name":' + _jstr(self._sess_name), True)
        else:
            self._emit("M", ",[sessao] inicio " + _clean(self._sess_name), True)

    def end_session(self, result=NOT_EVALUATED):
        """Encerra a sessão: success, failure, partial ou not_evaluated."""
        if not self._sid:
            return
        if result not in _RESULTS:
            result = NOT_EVALUATED
        if self._connected and self._mode == _ATP:
            # os últimos valores entram na sessão
            extra = [k for k in self._order if k in self._dirty and k not in self._due]
            self._due = self._due + extra
            if not self._hb_due:
                self._flush_telemetry()
            self._atp_send(
                "session_end",
                ',"result":"%s","duration":%d,"samples":%d,"events":%d'
                % (result, self._ms() - self._sess_start, self._sess_samples, self._sess_events),
                True,
            )
        elif self._connected:
            self._emit("M", ",[sessao] fim " + result, True)
        self._sid = None
        self._sess_name = None

    def in_session(self):
        return self._sid is not None

    def session_id(self):
        return self._sid or ""

    def declare(self, key, label=None, unit=None, group=None, type="number"):
        """Declara uma variável para o Anatix montar o dashboard sozinho.
        type: "number", "boolean" ou "string"."""
        if type not in ("number", "boolean", "string"):
            type = "number"
        d = (key, label, unit, group, type)
        for i, x in enumerate(self._decl):
            if x[0] == key:
                self._decl[i] = d
                break
        else:
            if len(self._decl) >= ANATIX_MAX_SCHEMA:
                self.log("anatix: schema cheio, aumente ANATIX_MAX_SCHEMA")
                return
            self._decl.append(d)
        if self._connected and self._mode == _ATP:
            self._atp_schema(key)

    def metadata(self, key, value):
        """Metadado da execução: codeVersion, robotVersion, competition,
        profile ou qualquer outro par chave/texto."""
        for m in self._meta:
            if m[0] == key:
                m[1] = str(value)
                break
        else:
            if len(self._meta) >= ANATIX_MAX_META:
                self.log("anatix: metadados cheios, aumente ANATIX_MAX_META")
                return
            self._meta.append([key, str(value)])
        if self._connected and self._mode == _ATP:
            self._atp_meta(key)

    # ------------------------------------------------------------------
    # API pública: tempos
    # ------------------------------------------------------------------
    def section_begin(self, name):
        if not self._connected:
            return
        s = self._sections.get(name)
        if s is None:
            if not self._channel_ok():
                return
            s = [0, 0, 0, 0]
            self._sections[name] = s
        s[0] = self._us() or 1

    def section_end(self, name):
        if not self._connected:
            return
        now = self._us()
        s = self._sections.get(name)
        if s is None or not s[0]:
            return
        d = self._us_diff(now, s[0])
        s[0] = 0
        s[1] += d
        if d > s[2]:
            s[2] = d
        if s[3] < 0xFFFF:
            s[3] += 1

    def scope(self, name):
        """`with anx.scope("pid"): ...` cronometra o bloco."""
        sc = self._scopes.get(name)
        if sc is None:
            sc = _Scope(self, name)
            self._scopes[name] = sc
        return sc


def _to_int(text):
    try:
        return int(text.strip())
    except (ValueError, AttributeError):
        return None


# Objeto global, como o `Anatix` da versão Arduino.
anx = Anatix()
