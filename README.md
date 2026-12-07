# Rotas IA — Backend

Backend modular para descoberta de pontos de interesse (POIs) e roteamento urbano em São Paulo.
Substitui o script monolítico de Colab por um **monolito modular** executável em qualquer
container, com contrato HTTP versionado e GeoJSON.

## O que está implementado

- **POIs** (`GET /api/v1/pois`, `POST /api/v1/pois/along-route`): Overpass com múltiplos
  hosts, retry com backoff, circuit breaker por host, cache TTL com *single-flight*,
  paginação (`limit`/`offset`), headers de cache, `image_url` derivado de tags OSM e fallback
  explícito. O endpoint `along-route` busca POIs num corredor ao redor de uma `LineString`.
- **Rotas** (`POST /api/v1/routes`): A* sobre grafo NetworkX local com heurística haversine;
  fallback automático para OSRM quando o grafo não cobre os pontos.
- **Modelo** (`GET /api/v1/model`): carregamento real de metadados do checkpoint PyTorch;
  inferência exposta apenas via `register_predictor()` (sem fingir um modelo).
- **Operação**: liveness/readiness com capacidades explícitas, rate limit por cliente, logs
  JSON correlacionados por `x-request-id`, erros padronizados, configuração por ambiente e
  testes automatizados.

## Arquitetura em 30 segundos

```text
Navegador
   │  HTTPS (mesmo domínio)
   ▼
Caddy / Cloudflare  ──/api/v1/*──▶  FastAPI (monolito modular)
   │                                  ├── modules/pois   ──▶ Overpass
   └── estáticos (frontend)           ├── modules/routing ──▶ NetworkX | OSRM
                                      └── modules/model  ──▶ PyTorch
```

Regra de dependência: `api` → `modules/*/service` → `modules/*/infrastructure` → `shared/core`.
A camada HTTP não contém regra de negócio; serviços não conhecem FastAPI.

Detalhes e decisões: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
Responsabilidades do frontend e como integrar: [`docs/FRONTEND.md`](docs/FRONTEND.md).

## Estrutura

```text
app/
├── main.py                     # factory + lifespan (monta recursos e routers)
├── __main__.py                 # python -m app
├── api/
│   ├── deps.py                 # injeção do AppState
│   ├── health.py               # /health, /ready
│   ├── debug.py                # /api/v1/debug/* (apenas fora de produção)
│   └── v1/router.py            # versionamento e alias legado
├── core/                       # config, state, logging, erros, middleware
├── modules/
│   ├── pois/                   # router, service, schemas, infrastructure
│   ├── routing/                # router, service, schemas, infrastructure
│   └── model/                  # serviço de checkpoint
└── shared/                     # geo, cache, circuit breaker, schemas comuns
tests/
deploy/Caddyfile
scripts/dev_tunnel.py
```

## Rodando localmente

Requisitos: Python 3.11+ (recomendado 3.12).

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

- Swagger: <http://localhost:8000/docs>
- Health: <http://localhost:8000/health>
- Readiness: <http://localhost:8000/ready>

Para habilitar download do grafo com OSMnx:

```bash
pip install -e ".[graph]"
```

Sem OSMnx/grafo, `/routes` continua funcionando via OSRM.

Para carregar o checkpoint PyTorch em `ROTAS_CHECKPOINT_PATH`:

```bash
pip install -e ".[model]"
```

Sem PyTorch, o app sobe normalmente, mas `/api/v1/model` reporta o checkpoint como não carregado.
Com as dependências instaladas, o predictor da arquitetura RouteDiffusion é registrado no
startup e fica disponível via `ModelService.predict()`. O payload esperado é
`{x, edge_index, user_embed, seq_indices}` (tensores do grafo no mesmo espaço de índices do
`node_to_idx` do checkpoint), com `top_k` opcional.

## API

| Método | Rota | Descrição |
| --- | --- | --- |
| `GET` | `/health` | Liveness; não depende de serviços externos. |
| `GET` | `/ready` | Readiness + estado de grafo/modelo. |
| `GET` | `/api/v1/pois` | POIs em um raio, com paginação e cache explícito. |
| `POST` | `/api/v1/pois/along-route` | POIs num corredor ao longo de uma `LineString`. |
| `POST` | `/api/v1/routes` | Rota entre dois pontos, retorno GeoJSON. |
| `POST` | `/api/v1/routes/guided` | Rota guiada pelo modelo com gate de confiança e fallback. |
| `GET` | `/api/v1/model` | Metadados do checkpoint. |
| `POST` | `/api/v1/model/predict` | Próximo nó provável (requer predictor carregado). |
| `GET` | `/api/v1/debug/overpass` | Diagnóstico por host (só existe com `ROTAS_DEBUG=true`). |
| `GET` | `/api/v1/debug/state` | Snapshot interno (só existe com `ROTAS_DEBUG=true`). |
| `POST` | `/api/v1/route` | Alias legado, fora do OpenAPI. |

### Readiness e capacidades

`GET /ready` responde `200` quando o processo HTTP está apto a atender. Grafo e modelo são
opcionais por design: `checks.graph_loaded`/`checks.model_loaded` mostram o estado real,
`capabilities` diz o que está disponível (`routes.engine`: `astar+osrm` ou `osrm`;
`guided_routes.degraded`) e `warnings` explica cada degradação. Ausência de grafo não derruba
o processo, mas também não é escondida.

### POIs

```bash
curl "http://localhost:8000/api/v1/pois?lat=-23.5614&lon=-46.6559&radius_m=1500&categories=cafe,park&limit=50"
```

```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "id": "node/1002",
      "geometry": { "type": "Point", "coordinates": [-46.6544, -23.5629] },
      "properties": {
        "name": "Café Floresta",
        "category": "cafe",
        "distance_m": 216.4,
        "image_url": null,
        "image_source": null,
        "route_offset_m": null,
        "tags": { "amenity": "cafe", "name": "Café Floresta" }
      }
    }
  ],
  "meta": {
    "center": { "lat": -23.5614, "lon": -46.6559 },
    "radius_m": 1500,
    "categories": ["cafe", "restaurant", "viewpoint", "park"],
    "source": "overpass",
    "count": 1,
    "total": 37,
    "limit": 100,
    "offset": 0,
    "cached": false,
    "cache_ttl_s": 299.8,
    "warnings": [],
    "elapsed_ms": 412.7
  }
}
```

`source` informa a procedência: `overpass` ou `fallback`. `meta.warnings` deve ser exibido
junto com `source == "fallback"`; uma falha do Overpass nunca vira “vazio silencioso”. O
`count` é o tamanho da página; `total` é o número de POIs antes de `limit`/`offset`.

Headers de resposta: `x-cache` (`HIT`/`MISS`), `cache-control` (`max-age` restante do TTL ou
`no-store` no fallback), `x-total-count` e, quando o rate limit está ativo,
`x-ratelimit-limit`, `x-ratelimit-remaining`, `x-ratelimit-reset` e `retry-after` no `429`.

`image_url` vem primeiro de `image`/`image:url` ou de `wikimedia_commons` (`File:...`). Se
não houver tag de imagem, o backend consulta a Wikipédia por um verbete geolocalizado
próximo e usa a thumbnail dele (timeout curto, cache e limite por resposta); nesse caso
`image_source="wikipedia_nearby"`. Sem nenhuma das opções, vem `null`; `image_source="osm"`
indica imagem da própria tag OSM.

#### POIs ao longo de uma rota

```bash
curl -X POST "http://localhost:8000/api/v1/pois/along-route" \
  -H "Content-Type: application/json" \
  -d '{
    "route": {"type": "LineString", "coordinates": [[-46.6602, -23.5608], [-46.6537, -23.5631]]},
    "radius_m": 250,
    "categories": ["cafe", "park"],
    "limit": 50,
    "offset": 0
  }'
```

Aceita `route` (ou o alias `geometry`), `radius_m`, `categories`, `limit` e `offset`. A
resposta é uma `FeatureCollection` com `meta.route_length_m`, `meta.bbox`, a mesma
proveniência/cache/paginação de `/pois`, e features ordenadas por `properties.route_offset_m`
(deslocamento desde o início da rota) e depois por `distance_m` até a rota.

### Rotas

```bash
curl -X POST "http://localhost:8000/api/v1/routes" \
  -H "Content-Type: application/json" \
  -d '{
    "start": {"lat": -23.5614, "lon": -46.6559},
    "end":   {"lat": -23.5520, "lon": -46.6400},
    "profile": "bike"
  }'
```

```json
{
  "type": "Feature",
  "geometry": {
    "type": "LineString",
    "coordinates": [[-46.6559, -23.5614], [-46.6400, -23.5520]]
  },
  "properties": {
    "source": "osrm",
    "distance_m": 2103.4,
    "duration_s": 504.2,
    "profile": "bike",
    "warnings": ["OSRM público: a qualidade/aderência ao perfil pode variar. ..."]
  },
  "meta": {
    "origin": { "lat": -23.5614, "lon": -46.6559 },
    "destination": { "lat": -23.5520, "lon": -46.6400 },
    "bbox": [-46.6559, -23.5614, -46.64, -23.552],
    "poi_id": null,
    "poi_category": null
  }
}
```

**GeoJSON usa sempre `[longitude, latitude]`.** O payload antigo entregava `[lat, lon]`;
a mudança é intencional para compatibilidade com MapLibre/Leaflet/GeoJSON.

### Modelo

O endpoint de inferência só responde quando o checkpoint carregou e o predictor foi
registrado (`GET /api/v1/model` mostra `predictor_registered`):

```json
{
  "seq_node_ids": [100, 101, 102],
  "user_embed": [0.1, 0.2],
  "top_k": 5,
  "seed": 42
}
```

- A sequência é obrigatória: `seq_indices` (índices do checkpoint) ou `seq_node_ids`
  (IDs OSM, mapeados pelo `node_to_idx`).
- Com o grafo local carregado, `x` e `edge_index` são derivados automaticamente:
  `x = [grau/10, lat/-23.5, lon/-46.6, 1.0]` e arestas nos dois sentidos. Sem grafo, envie
  esses tensores explicitamente.
- `user_embed` é opcional: omitido, é amostrado aleatoriamente como no treino.
- `seed` é opcional e torna a amostragem da difusão reproduzível.
- A resposta é `{"top_indices": [[...]], "top_scores": [[...]], "warnings": [...]}`.

Campos aceitos: `profile` (`bike|foot|car`) e o alias `user_profile`; `poi_id` e
`poi_category` são ecoados em `meta` para uso futuro pelo frontend.

### Rota guiada pelo modelo

`POST /api/v1/routes/guided` usa o predictor como **propositor de waypoint**, nunca como
geometria final:

1. O A* calcula a rota base e a sequência inicial.
2. O modelo sugere os próximos nós (top-k).
3. Os candidatos são filtrados: precisam existir no grafo, avançar na direção do destino e
   respeitar `ROTAS_MODEL_MAX_DETOUR_RATIO` em relação à rota base.
4. O waypoint escolhido é reconectado por A* — a `LineString` final segue arestas reais do
   grafo, então continua correta no mapa.
5. Se o top-1 ficar abaixo de `ROTAS_MODEL_MIN_CONFIDENCE`, a rota base é retornada com aviso.

Com o checkpoint atual (distribuição quase uniforme), o gate rejeita as sugestões e a
resposta é a rota A*/OSRM com `warnings` explícitos.

### Erros

Todo erro segue o mesmo envelope:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Categoria inválida: 'cine'. Válidas: cafe, restaurant, viewpoint, park.",
    "details": null
  }
}
```

Códigos HTTP: `400` validação de domínio, `404` recurso oculto, `422` schema/query inválidos,
`502` upstream indisponível, `503` serviço sem condição de responder, `500` inesperado.

## Configuração

Tudo via `ROTAS_*` em `.env` (veja [`.env.example`](.env.example)). Destaques:

| Variável | Default | Nota |
| --- | --- | --- |
| `ROTAS_ENVIRONMENT` | `development` | Em `production`, docs ficam desabilitados. |
| `ROTAS_DEBUG` | `false` | Habilita `/api/v1/debug/*`. |
| `ROTAS_CORS_ORIGINS` | vazio | Prefira mesmo domínio via proxy. CSV ou JSON. |
| `ROTAS_OVERPASS_HOSTS` | 4 hosts públicos | Ordem = preferência. |
| `ROTAS_OVERPASS_CACHE_TTL_S` | `300` | `0` desliga o cache. |
| `ROTAS_POI_MAX_RADIUS_M` | `5000` | Validação retorna 400 acima disso. |
| `ROTAS_POI_DEFAULT_CATEGORIES` | `cafe,restaurant,viewpoint,park` | Usadas quando `categories` é omitido. |
| `ROTAS_POI_DEFAULT_LIMIT` | `100` | Features por página quando `limit` é omitido. |
| `ROTAS_POI_MAX_LIMIT` | `500` | Validação retorna 400 acima disso. |
| `ROTAS_POI_SEARCH_TIMEOUT_S` | `6` | Orçamento total do Overpass por busca; ao estourar, usa fallback com warning. `0` desliga. |
| `ROTAS_POI_IMAGE_ENRICHMENT_ENABLED` | `true` | Completa `image_url` ausente com foto próxima do Commons. |
| `ROTAS_POI_IMAGE_ENRICHMENT_MAX` | `8` | Máximo de POIs enriquecidos por resposta. |
| `ROTAS_POI_IMAGE_TIMEOUT_S` | `1.5` | Timeout de cada consulta à Wikipédia (falha aberta). |
| `ROTAS_POI_IMAGE_BUDGET_S` | `2.5` | Orçamento total do enriquecimento de imagens por resposta. |
| `ROTAS_POI_IMAGE_SEARCH_RADIUS_M` | `500` | Raio da busca de fotos próximas. |
| `ROTAS_POI_ALONG_ROUTE_MAX_RADIUS_M` | `1000` | Meia-largura máxima do corredor. |
| `ROTAS_POI_ALONG_ROUTE_MAX_LENGTH_M` | `50000` | Comprimento máximo da rota aceita. |
| `ROTAS_RATE_LIMIT_ENABLED` | `true` | Piso em memória por réplica; o edge pode limitar antes. |
| `ROTAS_RATE_LIMIT_REQUESTS` | `120` | Requisições por janela e por cliente. |
| `ROTAS_RATE_LIMIT_WINDOW_S` | `60` | Tamanho da janela. |
| `ROTAS_RATE_LIMIT_TRUST_FORWARDED_FOR` | `true` | Use só atrás de proxy/túnel confiável. |
| `ROTAS_GRAPH_DOWNLOAD_ON_MISSING` | `true` | Desligue em produção se o cache é montado. |
| `ROTAS_ROUTING_MAX_SNAP_M` | `500` | Acima disso, A* cede lugar ao OSRM. |
| `ROTAS_OSRM_BASE_URL` | demo público | Use instância própria em produção. |
| `ROTAS_OSRM_PUBLIC_DEMO` | `true` | Adiciona aviso explícito na resposta. |

## Testes e qualidade

```bash
pytest        # sem rede
ruff check app tests
```

Os testes cobrem health/readiness, fallback e filtro de categorias de POIs, paginação, cache
com TTL, corredor ao longo de rota, rate limit, contrato GeoJSON, A* com grafo sintético,
fallback OSRM, alias legado, circuit breaker, retry entre hosts, single-flight do cache e
parsing de configuração por ambiente.

## Docker (portátil)

```bash
docker compose up --build
# frontend estático + API em http://localhost:8080
```

- `api`: imagem enxuta, usuário não-root, healthcheck, volume `rotas_data`.
- `edge`: Caddy serve `frontend/dist` e faz proxy de `/api/*` para a API no mesmo domínio.
- Para baixar o grafo dentro do container: `docker compose build --build-arg INSTALL_GRAPH=true`
  e `ROTAS_GRAPH_DOWNLOAD_ON_MISSING=true`.

O mesmo artefato roda em qualquer runtime de containers; não há dependência de notebook,
thread de daemon ou túnel para a aplicação subir.

## Túnel (somente desenvolvimento)

```bash
python scripts/dev_tunnel.py --port 8000
```

O processo da API não conhece o túnel. Em produção, a exposição é responsabilidade do edge
(Caddy/Cloudflare/ingress), com TLS e limites de taxa.

## Limitações conhecidas

- O OSRM público não garante o perfil `bike`; por isso a resposta inclui `warnings`.
  Para qualidade real, opere uma instância OSRM com o perfil desejado.
- O fallback de POIs é estático e só entra quando **todos** os hosts falham; `meta.source`
  e `meta.warnings` deixam isso explícito.
- O rate limit é em memória e por réplica. Com várias réplicas, configure o limite global no
  edge (Caddy/Cloudflare) ou troque por um backend compartilhado.
- O grafo local cobre um raio de 800 m por padrão. Aumente `ROTAS_GRAPH_RADIUS_M` ou aponte
  `ROTAS_GRAPH_CACHE_PATH` para um grafo maior. Sem grafo (ou sem `osmnx`), `/ready` reporta
  `graph_loaded: false` e `capabilities.routes.engine: "osrm"`; `/routes` segue via OSRM,
  `/routes/guided` retorna a rota base com `warnings` e `/model/predict` exige `x` e
  `edge_index` explícitos.
- O modelo carrega o checkpoint e registra o predictor RouteDiffusion. Com o grafo local,
  `x`, `edge_index` e a sequência por ID OSM são derivados pelo app; sem grafo, esses
  tensores devem ser enviados na requisição.

## Migração do backend.py

| Antes | Depois |
| --- | --- |
| `GET /pois` | `GET /api/v1/pois` |
| `POST /route` | `POST /api/v1/routes` (alias `/api/v1/route` mantido) |
| `GET /health` | `GET /health` (inalterado) |
| `GET /debug/overpass` | `GET /api/v1/debug/overpass` (com `ROTAS_DEBUG=true`) |
| `geometry: [[lat, lon]]` | `geometry.coordinates: [[lon, lat]]` |
| Erro como `detail` | Envelope `{"error": {...}}` |
