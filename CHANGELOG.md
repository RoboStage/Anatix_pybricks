# Changelog

## 0.2.0

Anatix v1.1: suporte ao **Anatix Telemetry Protocol (ATP 1.0)**, mantendo o protocolo v1.

- **ATP 1.0** ([docs/ATP.md](docs/ATP.md)), igual ao da versão Arduino 0.2.0: `hello`, `schema`, `metadata`,
  `telemetry`, `event`, `session_start`, `session_end`, `heartbeat` e `pong`, com `sequence` contando também os
  pacotes descartados.
- Negociação pelo computador: `ATP PING <id>` liga o ATP, `ANX PING` mantém o v1. Programas da 0.1.0 funcionam
  sem mudança.
- `anx.put()` / `anx.send({...})`: variáveis numéricas, booleanas e de texto em lotes, com frequência configurável
  (`ATP HZ`, `set_telemetry_rate`) e rodízio quando a banda é curta.
- Sessões: `start_session`, `end_session(SUCCESS | FAILURE | PARTIAL | NOT_EVALUATED)`, `in_session`, `session_id`.
- Eventos com nível: `info`, `warning`, `error`, `decision`, `action`, `success`, `marker`, `emit` e
  `event("info", "mensagem")`, como na proposta de SDK.
- Schema (`declare`) e metadados (`metadata`); bateria automática como `hub.battery` (V), já declarada.
- Heartbeat com prioridade sobre a telemetria: loop, seções, RAM, descartes e uso da banda.
- `Anatix(device_id=..., hub=...)` + `connect()`, como na proposta de SDK; `protocol()`; `flush()`.
- `host/anatix_protocol.py`: leitura do ATP e `ConnectionHealth` (latência pelo pong, perdas, duplicados,
  reinício do robô, silêncio).
- Cliente de terminal: ATP por padrão (`--v1` para o antigo), linha de saúde da conexão, `--hz` e `--sessoes`
  (grava cada sessão em JSON Lines).
- Painel web: ATP com volta automática para o v1, latência, pacotes perdidos (lacunas no gráfico), sessão,
  unidades do schema e eventos com nível.
- Exemplo `missoes_fll.py` com sessão por saída e variáveis do perfil Navigation.
- `tests/test_atp.py`.

## 0.1.0

Primeira versão para Pybricks, a partir do Anatix para Arduino 0.1.0.

- Biblioteca `anatix.py` para o hub com a mesma API (métricas, `every=`, eventos, estados, seções, logs).
- `with anx.scope(...)`, `anx.keep_alive()` para multitarefa e `enabled=False` para a competição.
- Métrica automática `hub_bateria_v` e relatórios de loop, RAM livre e descartes.
- Limite de banda com descarte (não trava o loop) e comando de extensão `ANX BW`.
- Painel web com Bluetooth (Web Bluetooth) e cabo USB (WebUSB), gráfico, tempos, estados, eventos, console e CSV.
- Cliente de terminal em Python (pybricksdev), por BLE ou USB, com gravação em CSV.
- Protocolo v1 compatível com a versão Arduino ([docs/PROTOCOLO.md](docs/PROTOCOLO.md)).
