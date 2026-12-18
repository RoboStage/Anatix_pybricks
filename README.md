# Anatix para Pybricks

**Telemetria em tempo real para robôs LEGO.** Coloque algumas linhas no programa do Pybricks, conecte por
**Bluetooth** ou **cabo USB** e veja sensores, giro, estados das missões e tempos de execução enquanto o robô
roda na mesa. Cada saída pode virar uma **sessão** gravada, para reproduzir e comparar depois.

É a versão em Python do [Anatix para Arduino](https://github.com/ohthias/Anatix_C), feita para a **FLL** e para
qualquer robô com [Pybricks](https://pybricks.com). As duas versões falam os mesmos protocolos — o **Anatix Telemetry Protocol (ATP 1.0)** e o protocolo de texto
v1 — e são analisadas no mesmo lugar: o **LabTest do [RoboStage](https://robostage.com.br/anatix)**.

```python
from pybricks.hubs import PrimeHub
from anatix import anx

hub = PrimeHub()
anx.begin("MeuRobo", hub)

while True:
    anx.put("gyro.heading", hub.imu.heading())
    anx.update()
```

---

- [Por que usar](#por-que-usar)
- [Compatibilidade](#compatibilidade)
- [Começo rápido](#começo-rápido)
- [Exemplos](#exemplos)
- [Referência da API](#referência-da-api)
- [Onde ver os dados](#onde-ver-os-dados)
- [Desempenho e limites](#desempenho-e-limites)
- [Problemas comuns](#problemas-comuns)
- [Protocolo](#protocolo)
- [Para quem vem do Arduino](#para-quem-vem-do-arduino)
- [Estrutura e testes](#estrutura-e-testes)

## Por que usar

Quando uma missão falha, quase sempre falta saber **o que o robô estava medindo e decidindo naquele instante**.
O Anatix responde isso com dados:

| Pergunta | Chamada |
|---|---|
| Quanto o giroscópio marcava antes de errar o giro? | `anx.put("gyro.heading", ...)` |
| Em que missão o robô estava quando travou? | `anx.state("auto.state", "m03")` |
| Quanto tempo cada missão leva na rodada de 2:30? | `with anx.scope("m03"):` |
| Quando ele terminou a missão ou perdeu a linha? | `anx.success("m03 concluída")`, `anx.warning("linha perdida")` |
| A mudança no código melhorou a saída? | `anx.start_session("Saída azul")` … `anx.end_session(anatix.SUCCESS)` e o Compare do Anatix |
| O loop está lento? A bateria está caindo? A conexão perdeu dados? | automático (loops/s, tempo de loop, RAM, bateria, sequência dos pacotes) |

E sem atrapalhar o robô:

- **Sem conexão, sem custo.** Nada é transmitido até o computador pedir (`ATP PING` ou `ANX PING`). Se a
  conexão cair, a telemetria desliga sozinha em 2 s.
- **Nunca trava o loop.** Há um limite de banda; o que passar dele é descartado e contado, nunca enfileirado.
- **Some no torneio.** `anx.begin(..., enabled=False)` troca todas as chamadas por funções vazias.
- **Funciona em programas sem loop**, como as missões da FLL, com `anx.keep_alive()` e `multitask()`.

## Compatibilidade

| Hub | Bluetooth | Cabo USB |
|---|:---:|:---:|
| SPIKE Prime | ✅ | ✅ ¹ |
| SPIKE Essential | ✅ | ✅ ¹ |
| MINDSTORMS Robot Inventor | ✅ | ✅ ¹ |
| Technic Hub, City Hub, Move Hub | ✅ | — |

- Firmware **Pybricks 3.3 ou mais novo** (o Anatix usa `read_input_byte` e `multitask`).
- ¹ O USB precisa de um firmware Pybricks com USB habilitado. Na versão 4.0 estável ele foi desligado
  temporariamente; está nas versões beta. O Bluetooth funciona em todos os casos.
- No computador: **Chrome ou Edge** (Web Bluetooth e WebUSB não existem no Firefox nem no Safari), ou
  Python 3.10+ para o cliente de terminal.

## Começo rápido

**1. Instale o firmware Pybricks** no hub, se ainda não tiver: [code.pybricks.com](https://code.pybricks.com) →
⚙️ → *Install Pybricks Firmware*.

**2. Adicione a biblioteca ao projeto.** No Pybricks Code, crie um arquivo chamado **`anatix`** e cole nele o
conteúdo de [`anatix.py`](anatix.py). Ele fica ao lado do seu programa, como qualquer outro arquivo do projeto.

**3. Marque o seu código:**

```python
from pybricks.hubs import PrimeHub
from anatix import anx

hub = PrimeHub()
anx.begin("MeuRobo", hub)       # com o hub, a bateria é enviada sozinha

while True:
    anx.put("gyro.heading", hub.imu.heading())   # vai no próximo lote de telemetria
    anx.update()                # obrigatório, 1x por volta do loop
```

**4. Envie o programa e feche a conexão do Pybricks Code.** O hub aceita um aplicativo por vez.

**5. Conecte e analise.** No RoboStage, abra **LabTest → Anatix**, crie um laboratório **LEGO com Pybricks**,
clique em **Bluetooth** (ou **Cabo USB**) e depois em **Iniciar programa**. Cada execução do programa vira uma
sessão gravada, com gráficos, mapas e tabelas.

> Sem conta no RoboStage? Use o painel local [`host/anatix_web.html`](#painel-local-no-navegador) ou o
> [cliente de terminal](#cliente-de-terminal-python).

## Exemplos

Os três estão em [`examples/`](examples) e rodam em um SPIKE Prime (ajuste as portas do seu robô).

### Missões da FLL (sem loop)

Programas de FLL costumam ser uma sequência de movimentos. Como `robo.straight(500)` bloqueia, ninguém chamaria
`anx.update()`. A solução é rodar `anx.keep_alive()` **em paralelo**, com a multitarefa do Pybricks:

```python
from pybricks.tools import multitask, run_task, wait
import anatix
from anatix import anx

anx.begin("Robo-FLL", hub)
anx.metadata("codeVersion", "saida-azul-v4")

async def saida():
    anx.start_session("Saída azul")         # vira uma sessão no Anatix
    anx.state("auto.state", "m01")
    with anx.scope("m01"):                  # tempo da missão inteira
        await robo.straight(500)
        await robo.turn(90)
    anx.success("m01 concluída")
    anx.end_session(anatix.SUCCESS)

async def sensores():                       # telemetria contínua, opcional
    while True:
        anx.put("gyro.heading", hub.imu.heading())
        anx.put("drive.distance", robo.distance())
        await wait(50)

async def principal():
    await multitask(saida(), sensores(), anx.keep_alive(), race=True)

run_task(principal())
```

Arquivo completo, com schema, erro angular e resultado da sessão:
[`examples/missoes_fll.py`](examples/missoes_fll.py).

### Seguidor de linha com PID

O mesmo exemplo da versão Arduino, com dois sensores de cor, ultrassônico e `DriveBase`:
[`examples/seguidor_de_linha.py`](examples/seguidor_de_linha.py).

```python
while True:
    anx.update()

    with anx.scope("leitura_cor"):
        esq, dir = sensor_esq.reflection(), sensor_dir.reflection()

    with anx.scope("pid"):
        erro = esq - dir
        correcao = KP * erro + KD * (erro - erro_anterior)
        erro_anterior = erro

    anx.value("pid_erro", erro)
    anx.value("pid_correcao", correcao)
    anx.value("motor_esq_graus_s", motor_esq.speed(), every=100)
    robo.drive(VELOCIDADE_BASE, correcao)
```

### Básico

IMU, botões, estado, tempo de um bloco e log: [`examples/basico.py`](examples/basico.py).

## Referência da API

Tudo passa pelo objeto global `anx`, importado com `from anatix import anx`.

### Ciclo de vida

| Chamada | O que faz |
|---|---|
| `anx.begin(nome, hub=None, require_handshake=True, enabled=True)` | Inicia o Anatix. `hub` habilita a bateria automática (`hub.battery` no ATP, `hub_bateria_v` no v1). `require_handshake=False` transmite sempre, no v1 (útil no terminal do Pybricks Code). `enabled=False` desliga tudo. |
| `Anatix(device_id=..., hub=...)` + `.connect()` | Forma da proposta de SDK do Anatix: o mesmo que `begin()`. |
| `anx.update()` | Lê comandos do computador, mede o loop e envia os relatórios. Chame **uma vez por volta do loop**. |
| `await anx.keep_alive(period_ms=20)` | Coroutine que chama `update()` periodicamente. Use com `multitask()` em programas sem loop. |
| `anx.connected()` | `True` enquanto o computador estiver ouvindo. |
| `anx.protocol()` | `"atp"`, `"v1"` ou `None`: o protocolo que o computador escolheu. |

### Variáveis

| Chamada | O que envia |
|---|---|
| `anx.put(chave, v)` | Guarda o valor mais recente: número, `True`/`False` ou texto. `update()` envia as alteradas em lotes, na frequência de telemetria (10 por segundo). `nan` e `inf` viram `null`. |
| `anx.send({"a": 1, "b": 2.5})` | Várias variáveis de uma vez. |
| `anx.value(nome, v)` / `anx.value(nome, v, every=ms)` | API clássica. No ATP é igual a `put`; `every` limita a 1 envio a cada `ms`. |

Use os nomes dos **perfis de telemetria** do Anatix quando fizer sentido (`gyro.heading`, `gyro.target`,
`gyro.error`, `drive.velocity`, `sensor.left`, `pid.output`, `auto.state`…): o dashboard do perfil já sabe onde
pôr cada um.

### Eventos e estados

| Chamada | Nível na Event Timeline |
|---|---|
| `anx.info(msg)` · `anx.warning(msg)` · `anx.error(msg)` | `info`, `warning`, `error` |
| `anx.decision(msg)` · `anx.action(msg)` · `anx.success(msg)` · `anx.marker(msg)` | `decision`, `action`, `success`, `marker` |
| `anx.emit(nivel, mensagem, name=None, value=None)` | qualquer nível; todos os atalhos acima também aceitam `name=` e `value=` |
| `anx.event("info", "Curva concluída")` | nível + mensagem, como na proposta de SDK |
| `anx.event(nome)` / `anx.event(nome, n)` | API clássica: `info`, com nome e inteiro |
| `anx.state(maquina, estado)` | `state`, **só quando muda** (e de novo ao reconectar); também vira a variável de texto `maquina` |
| `anx.log(texto)` | `info`, com o texto em `message` |

### Sessões

```python
anx.start_session("Teste de navegação")   # os pacotes passam a levar o sessionId
...
anx.end_session(anatix.SUCCESS)           # SUCCESS, FAILURE, PARTIAL ou NOT_EVALUATED (padrão)
```

Uma sessão iniciada pelo robô é o modo de gravação **Automático** do Session Recorder: o Anatix grava do início ao
fim e guarda resultado, duração, amostras e eventos. `anx.in_session()` e `anx.session_id()` informam a sessão
atual. Nos modos Manual, Por duração e Por tentativa (LabTest) quem decide é o computador.

### Schema e metadados

```python
anx.declare("gyro.heading", "Orientação", unit="deg", group="Navigation")
anx.declare("auto.state", "Missão", type="string", group="Autonomous")   # "number", "boolean" ou "string"
anx.metadata("codeVersion", "saida-azul-v4")    # versão do código
anx.metadata("robotVersion", "garra-nova")      # configuração mecânica
anx.metadata("profile", "navigation")           # perfil de telemetria
```

Opcional: variáveis não declaradas aparecem do mesmo jeito; a declaração dá nome, unidade, tipo e grupo de antemão.

### Tempos

| Chamada | O que envia |
|---|---|
| `with anx.scope(nome):` | Cronometra o bloco. O computador recebe execuções, tempo médio e pior tempo. |
| `anx.section_begin(nome)` / `anx.section_end(nome)` | Idem, manual, para trechos que não cabem em um bloco. |

### Ajustes

| Chamada | Padrão | O que faz |
|---|---|---|
| `anx.set_report_period(ms)` | 250 | Período do heartbeat (ATP) ou dos relatórios de loop e tempos (v1). |
| `anx.set_telemetry_rate(hz)` | 10 | Lotes de telemetria por segundo no ATP (1 a 100). |
| `anx.set_bandwidth(bytes_por_s)` | 4000 | Banda máxima da telemetria. O RoboStage ajusta sozinho (Bluetooth 4000, USB 16000). |
| `anx.set_battery_period(ms)` | 1000 | Período da bateria automática (0 desliga). |
| `anx.set_line_handler(funcao)` | — | Recebe as linhas do stdin que não são do Anatix, para quem também lê comandos pelo terminal. |

As constantes no topo de [`anatix.py`](anatix.py) (`ANATIX_TIMEOUT_MS`, `ANATIX_MAX_CHANNELS`, `ANATIX_RX_BUFFER`…)
podem ser editadas para casos especiais.

### Enviado automaticamente

A cada 250 ms, sem nenhuma linha a mais (o *heartbeat* no ATP): **loops por segundo**, tempo médio e pior tempo
do loop, tempos das seções, **RAM livre** (se o firmware tiver `gc`), quantos pacotes foram **descartados** e o uso
da banda. Com o `hub` no `begin()`, também a **tensão da bateria** a cada 1 s.

No ATP, cada pacote tem um número de sequência que conta também os descartados: o Anatix sabe exatamente quando
faltou dado e mostra a lacuna no gráfico, em vez de ligar os pontos.

### Regras

- Nomes sem vírgulas e sem quebras de linha (`"pid.erro"`, não `"pid, erro"`).
- Uma seção não pode ser aninhada nela mesma.
- Até 32 canais (métricas com `every`, estados e seções). Métricas sem `every` não ocupam canal.

## Onde ver os dados

### RoboStage · LabTest (recomendado)

O caminho mais completo: conexão por Bluetooth ou USB direto no navegador, sessões gravadas por execução do
programa, gráficos, mapa XY, mapa de calor, tabelas e exportação.

- Guia da versão Pybricks: [robostage.com.br/fll/anatix](https://robostage.com.br/fll/anatix)
- As duas versões do Anatix: [robostage.com.br/anatix](https://robostage.com.br/anatix)

### Painel local no navegador

[`host/anatix_web.html`](host/anatix_web.html) é um arquivo único, sem instalação e sem conta. Abra no Chrome ou
Edge do computador. Se o navegador bloquear o arquivo local, sirva a pasta:

```bash
cd host
python -m http.server 8000      # e abra http://localhost:8000/anatix_web.html
```

1. Clique em **Bluetooth** ou **Cabo USB** e escolha o hub.
2. Inicie o programa pelo botão do hub ou em **▶ Iniciar**. O painel manda `ATP PING` sozinho (e, se o robô usar
   uma versão antiga da biblioteca, passa para `ANX PING` depois de 3 s).
3. Clique nas métricas para pô-las no gráfico. **CSV** baixa tudo o que chegou.

O cartão **Robô** mostra o protocolo, a sessão em andamento, a **latência** (medida pelo `pong`) e os pacotes
**perdidos** (lacunas na sequência, que também aparecem como buracos no gráfico).

### Cliente de terminal (Python)

```bash
pip install pybricksdev
python host/anatix_host.py --ble                          # primeiro hub Pybricks
python host/anatix_host.py --ble "Meu Hub" --csv corrida.csv
python host/anatix_host.py --usb --programa meu_robo.py   # envia, inicia e mostra
python host/anatix_host.py --ble --sessoes sessoes.jsonl  # grava cada sessão do robô
```

| Opção | O que faz |
|---|---|
| `--ble [NOME]` / `--usb` | Meio de conexão (com `--ble`, o nome do hub é opcional). |
| `--programa ARQ.py` | Envia e inicia o programa. Deixe o `anatix.py` na mesma pasta. |
| `--csv ARQ.csv` | Grava métricas, eventos, estados e loop. |
| `--sessoes ARQ.jsonl` | Grava cada sessão (do `start_session` ao `end_session`) numa linha JSON, com todos os pacotes, metadados, schema e a saúde da conexão — o formato *Anatix Session* para importar depois. |
| `--rate MS` / `--hz N` / `--banda B` | Período do heartbeat, lotes de telemetria por segundo e banda. |
| `--v1` | Usa o protocolo antigo (`$ANX`). |

A tela mostra uma linha **CONEXÃO** com latência, frequência real da telemetria, pacotes perdidos e duplicados e
descartes no robô.

### Sem aplicativo nenhum

No terminal do Pybricks Code, digite `ATP PING 1` (ou `ANX PING`) e as mensagens começam a chegar (elas param 2 s
depois do último PING). Ou use `anx.begin("Robo", require_handshake=False)` para transmitir sempre (protocolo v1).

## Desempenho e limites

- **Banda.** O `print` do Pybricks pode esperar quando o link está cheio. Para o loop nunca travar, a biblioteca
  usa um balde de fichas: 4000 bytes/s por padrão. Um lote ATP com 5 variáveis tem ~200 bytes, então 10 lotes/s
  usam metade disso. Se os **descartes** subirem, diminua `set_telemetry_rate()` ou o número de variáveis, ou
  conecte por USB.
- **Tempo.** As medições usam `utime.ticks_us()` quando o firmware oferece; senão, a resolução cai para 1 ms
  (as médias continuam boas, mas trechos muito curtos podem aparecer como 0).
- **Memória.** Cerca de 40 KB de código-fonte com os dois protocolos (comentários e docstrings não vão para o
  hub); o Pybricks compila para bytecode ao enviar. Os canais são limitados
  para o uso de RAM não crescer sem controle.

## Problemas comuns

| Sintoma | O que fazer |
|---|---|
| O hub não aparece na lista do Bluetooth | Feche o Pybricks Code (ou desconecte o hub nele). O hub aceita um aplicativo por vez. Confira se ele está ligado e com Pybricks. |
| Conecta, mas fica em "aguardando o Anatix" | O programa precisa estar rodando e chamar `anx.update()` (ou ter `anx.keep_alive()` no `multitask`). Confira o `from anatix import anx` e o `anx.begin()`. |
| `ImportError: no module named 'anatix'` | O arquivo no Pybricks Code precisa se chamar exatamente `anatix`, no mesmo projeto. |
| O cabo USB não aparece | O firmware precisa ter USB habilitado (versões beta do 4.x). No Windows, o driver também precisa ser WinUSB. Use o Bluetooth. |
| "Sem dados do robô" no meio da execução | O loop parou de chamar `anx.update()` (um `wait` longo, um movimento sem `await`) ou o programa travou. |
| Contador de descartes alto | Diminua `set_telemetry_rate()`, use menos variáveis por loop ou conecte por USB. |
| O painel mostra "v1" em vez de "ATP 1.0" | O `anatix.py` do hub é anterior à 0.2.0: copie a versão nova para o projeto. |

## Protocolo

Os mesmos dois protocolos da versão Arduino; quem escolhe é o computador, pelo primeiro comando:

| | **ATP 1.0** (`ATP PING <id>`) | **v1** (`ANX PING`) |
|---|---|---|
| Formato | JSON, um pacote por linha | texto com checksum |
| Especificação | [`docs/ATP.md`](docs/ATP.md) | [`docs/PROTOCOLO.md`](docs/PROTOCOLO.md) |

```json
{"protocol":"atp/1.0","type":"telemetry","deviceId":"Robo-FLL","sessionId":"3E91-1","sequence":142,"timestamp":2840,"data":{"gyro.heading":87.5,"auto.state":"m01"}}
```

O transporte é o stdout/stdin do Pybricks, levado pelo protocolo Pybricks por Bluetooth (GATT) ou USB (bulk),
igual para os dois protocolos: veja [`docs/PROTOCOLO.md`](docs/PROTOCOLO.md#transporte-no-pybricks).

## Para quem vem do Arduino

| Arduino | Pybricks |
|---|---|
| `ANX_BEGIN(Serial, "nome")` | `anx.begin("nome", hub)` |
| `ANX_UPDATE()` | `anx.update()` ou `await anx.keep_alive()` |
| `ANX_VALUE(nome, v)` | `anx.value(nome, v)` |
| `ANX_VALUE_EVERY(nome, v, ms)` | `anx.value(nome, v, every=ms)` |
| `ANX_EVENT(nome)` / `ANX_EVENT_DATA(nome, n)` | `anx.event(nome)` / `anx.event(nome, n)` |
| `ANX_STATE(maquina, estado)` | `anx.state(maquina, estado)` |
| `ANX_SCOPE(nome)` | `with anx.scope(nome):` |
| `ANX_SECTION_BEGIN/END(nome)` | `anx.section_begin(nome)` / `anx.section_end(nome)` |
| `ANX_LOG(texto)` | `anx.log(texto)` |
| `ANX_PUT(chave, v)` | `anx.put(chave, v)` |
| `ANX_SESSION_START(nome)` / `ANX_SESSION_END(r)` | `anx.start_session(nome)` / `anx.end_session(r)` |
| `ANX_WARNING(msg)`, `ANX_SUCCESS(msg)`… | `anx.warning(msg)`, `anx.success(msg)`… |
| `ANX_DECLARE(chave, rótulo, unidade, grupo)` | `anx.declare(chave, rótulo, unit=..., group=...)` |
| `ANX_META(chave, valor)` | `anx.metadata(chave, valor)` |
| `#define ANATIX_DISABLE` | `anx.begin(..., enabled=False)` |
| `Anatix.setReportPeriod(ms)` | `anx.set_report_period(ms)` |
| `Anatix.setTelemetryRate(hz)` | `anx.set_telemetry_rate(hz)` |
| `Anatix.setLineHandler(f)` | `anx.set_line_handler(f)` |

## Estrutura e testes

```
├── anatix.py                  biblioteca que roda no hub
├── examples/
│   ├── basico.py              IMU, botões, estado, seção, log
│   ├── seguidor_de_linha.py   PID + ultrassônico
│   └── missoes_fll.py         missões com await, sessão por saída, perfil Navigation
├── host/
│   ├── anatix_web.html        painel local: Bluetooth (Web Bluetooth) ou cabo (WebUSB)
│   ├── anatix_host.py         cliente de terminal (pybricksdev), com CSV e sessões
│   └── anatix_protocol.py     leitor dos protocolos e saúde da conexão em Python
├── docs/ATP.md                Anatix Telemetry Protocol 1.0
├── docs/PROTOCOLO.md          protocolo v1 + transporte Pybricks
├── tests/test_anatix.py       testes do protocolo v1 no PC, com o Pybricks simulado
├── tests/test_atp.py          testes do ATP, da saúde da conexão e do cliente de terminal
└── CHANGELOG.md
```

```bash
python tests/test_anatix.py
python tests/test_atp.py
```

Os testes rodam a biblioteca no PC com um Pybricks simulado. `test_anatix.py`: handshake, frames e checksums,
limite de frequência, estados, seções, limite de banda, timeout, `RATE`/`STOP`, `enabled=False` e compatibilidade
com o exemplo oficial do protocolo v1. `test_atp.py`: pacotes ATP, lotes de telemetria, eventos com nível, sessões,
schema e metadados, banda curta (descartes e rodízio), troca entre ATP e v1, a API da proposta de SDK, a saúde da
conexão e o cliente de terminal lendo a saída real da biblioteca.