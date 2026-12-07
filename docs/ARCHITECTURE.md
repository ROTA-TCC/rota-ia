# Arquitetura

## Objetivo

Evoluir o protótipo de Colab para um backend que possa ser operado, testado e evoluído sem
reescrita: baixo acoplamento internamente, contrato estável externamente e nenhuma dependência
de notebook, thread de daemon ou túnel.

## Princípios

1. **Monolito modular antes de microsserviços.** Um processo, fronteiras claras. Extrair um
   módulo depois é barato; coordenar três serviços cedo não é.
2. **A camada HTTP é burra.** `api` e `router` traduzem HTTP ⇄ domínio. Regra de negócio mora
   em `service`.
3. **Infraestrutura é substituível.** Overpass, OSRM, grafo e checkpoint ficam atrás de
   adaptadores com interfaces pequenas.
4. **Falha parcial é estado normal.** Grafo, modelo e Overpass são opcionais por design; a API
   degrada com `warnings`/`meta.source` em vez de derrubar.
5. **Contrato explícito.** Versionamento em `/api/v1`, modelos Pydantic como resposta,
   GeoJSON para mapas e envelope único de erro.
6. **Observabilidade desde o início.** Log JSON, `x-request-id`, `server-timing`, health e
   readiness.

## Visão de componentes

```mermaid
flowchart LR
    B[Navegador / Frontend] -->|HTTPS| E[Caddy / Cloudflare]
    E -->|/api/v1/*| A[FastAPI]
    E -->|estáticos| S[Build do frontend]

    subgraph A[Monolito modular]
        H[api: routers, deps]
        P[pois: service]
        R[routing: service]
        M[model: service]
        C[core: config, state, erros, logs]
        SH[shared: geo, cache, breaker]
        H --> P
        H --> R
        H --> M
        P --> SH
        R --> SH
    end

    P --> O[(Overpass)]
    R --> G[(Grafo NetworkX)]
    R --> OS[(OSRM)]
    M --> CK[(Checkpoint PyTorch)]
```

## Regra de dependência

| Camada | Pode importar | Não pode |
| --- | --- | --- |
| `api` | `core`, `schemas`, `service` | `infrastructure` diretamente |
| `modules/*/service` | `core`, `shared`, `schemas`, `infrastructure` | FastAPI, `Request` |
| `modules/*/infrastructure` | `core`, `shared`, SDKs externos | `api`, `service` |
| `shared` | biblioteca padrão | qualquer módulo de domínio |
| `core` | biblioteca padrão, `shared` | `api`, `modules` |

O `AppState` é criado uma única vez no `lifespan` e injetado por `Depends(get_state)`.
Nenhum endpoint instancia cliente HTTP, abre arquivo ou baixa grafo.

## Fluxo de uma requisição

### POIs

1. `GET /api/v1/pois` valida query e categorias.
2. `PoiService` valida raio e monta a query Overpass.
3. `OverpassClient` consulta o cache TTL; se houver *miss*, tenta hosts na ordem.
4. Cada host tem circuit breaker, timeout e retry com backoff exponencial + jitter.
5. Elementos (`node`/`way`/`relation`, via `nwr`) são normalizados: classificação por tag,
   coordenada (`lat/lon` ou `center`), distância haversine e deduplicação por `tipo/id`.
6. Se todos os hosts falharem, o fallback estático entra **e** `meta.source = "fallback"`,
   com aviso em `meta.warnings`. Resposta 200 do Overpass com `remark` é tratada como falha
   (não como “nenhum POI”) e não é cacheada.
7. Resposta é uma `FeatureCollection` GeoJSON ordenada por distância, paginada por
   `limit`/`offset`, com `meta.cached`/`meta.cache_ttl_s` e headers `x-cache`/`cache-control`.
8. `POST /api/v1/pois/along-route` segue o mesmo pipeline, mas consulta o corredor da
   `LineString` em blocos e ordena por deslocamento na rota.

### Rotas

1. `POST /api/v1/routes` valida `start`, `end` e `profile`.
2. Pontos a menos de 1 m: linha reta, sem rede.
3. Se existe grafo: snap para o nó mais próximo; se o snap exceder
   `ROUTING_MAX_SNAP_M`, o A* é recusado e o OSRM assume.
4. A* usa `length` como peso e haversine como heurística (admissível).
5. Se não há grafo, não há caminho ou o snap é ruim: OSRM.
6. A resposta informa `properties.source` (`astar`, `osrm`, `straight_line`) e `warnings`.

## Resiliência

| Componente | Mecanismo |
| --- | --- |
| Overpass | múltiplos hosts, retry, backoff + jitter, circuit breaker, cache TTL, single-flight |
| POIs | fallback estático + proveniência explícita |
| Grafo | cache em disco validado; ausência/corrupção não derruba o app |
| Rotas | A* → OSRM → erro 502 com detalhe |
| Modelo | checkpoint inválido/ausente vira estado degradado |
| Rate limit | janela fixa por cliente em memória; headers e `retry-after` no 429 |
| Processo | health/readiness, logs correlacionados, shutdown fecha o cliente HTTP |

O cache é em memória e por processo. Com múltiplas réplicas, cada uma tem seu cache; se isso
se tornar um problema, troque `TTLCache` por Redis mantendo a interface do `OverpassClient`.

## Contrato HTTP

- Prefixo versionado: `/api/v1`.
- GeoJSON sempre em `[longitude, latitude]`.
- Erros sempre em `{"error": {"code", "message", "details"}}`.
- `meta` carrega proveniência/contexto; `properties` carrega o dado de domínio.
- Campos novos entram de forma aditiva; quebra de contrato exige `/api/v2`.

## Decisões (ADRs resumidos)

### Monolito modular, não microsserviços

O domínio é pequeno e o custo operacional de múltiplos deploys, redes e tracing não se paga.
As fronteiras já permitem extrair `model` (GPU) ou `routing` (OSRM próprio) quando houver
motivo real.

### Sem BFF dedicado por padrão

Um BFF separado faz sentido quando existem múltiplos clientes, autenticação com sessão
server-side ou necessidade de agregação de várias APIs. Para um único frontend, o **edge**
(Caddy/Cloudflare) já resolve same-origin, TLS, compressão e limites de taxa, e o frontend
consome `/api/v1` diretamente. A API mantém um piso de rate limit por cliente para quando é
exposta por túnel público, mas o limite global continua sendo responsabilidade do edge. Se o
frontend for Next.js/Remix, os route handlers do próprio framework podem atuar como BFF fino
— sem duplicar regra de negócio. Ver `FRONTEND.md`.

### GeoJSON em vez de arrays de pares

Elimina ambiguidade `lat/lon`, funciona direto em MapLibre/Leaflet e permite evoluir com
`properties` sem quebrar a geometria.

### Dependências opcionais

`osmnx` e `torch` não são obrigatórios para servir a API. Isso mantém a imagem pequena e o
startup previsível; quem precisa de A* local ou inferência instala o extra correspondente.

### Configuração por ambiente

`pydantic-settings` valida tudo no boot. Segredo não entra no código; o frontend nunca recebe
segredo. Em produção, docs/OpenAPI ficam desabilitados.

## Caminho de escala

1. **Réplicas stateless** atrás do edge; o grafo e o checkpoint vêm de volume/objeto.
2. **Cache compartilhado** (Redis) se o hit rate de POIs justificar.
3. **OSRM próprio** com perfil de bicicleta e dados atualizados.
4. **Modelo como serviço separado** apenas se precisar de GPU dedicada ou fila.
5. **Rate limit e WAF** no edge para o limite global; a API mantém apenas um piso por
   cliente (em memória) para exposição direta/túnel.
