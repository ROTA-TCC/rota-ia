# Rotas IA — Backend

Backend modular para descoberta de pontos de interesse (POIs) e roteamento urbano em São Paulo.
Substitui o script monolítico de Colab por um **monolito modular** executável em qualquer
container, com contrato HTTP versionado e GeoJSON.

## O que está implementado

- **POIs** (`GET /api/v1/pois`): Overpass com múltiplos hosts, retry com backoff, circuit
  breaker por host, cache TTL com *single-flight* e fallback explícito.
- **Rotas** (`POST /api/v1/routes`): A* sobre grafo NetworkX local com heurística haversine;
  fallback automático para OSRM quando o grafo não cobre os pontos.
- **Modelo** (`GET /api/v1/model`): carregamento real de metadados do checkpoint PyTorch;
  inferência exposta apenas via `register_predictor()` (sem fingir um modelo).
- **Operação**: liveness/readiness, logs JSON correlacionados por `x-request-id`, erros
  padronizados, configuração por ambiente e testes automatizados.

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

## API

| Método | Rota | Descrição |
| --- | --- | --- |
| `GET` | `/health` | Liveness; não depende de serviços externos. |
| `GET` | `/ready` | Readiness + estado de grafo/modelo. |
| `GET` | `/api/v1/pois` | POIs em um raio, retorno GeoJSON. |
| `POST` | `/api/v1/routes` | Rota entre dois pontos, retorno GeoJSON. |
| `GET` | `/api/v1/model` | Metadados do checkpoint. |
| `GET` | `/api/v1/debug/overpass` | Diagnóstico por host (requer `ROTAS_DEBUG=true`). |
| `GET` | `/api/v1/debug/state` | Snapshot interno (requer `ROTAS_DEBUG=true`). |
| `POST` | `/api/v1/route` | Alias legado, fora do OpenAPI. |

### POIs

```bash
curl "http://localhost:8000/api/v1/pois?lat=-23.5614&lon=-46.6559&radius_m=1500&categories=cafe,park"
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
        "tags": { "amenity": "cafe", "name": "Café Floresta" }
      }
    }
  ],
  "meta": {
    "center": { "lat": -23.5614, "lon": -46.6559 },
    "radius_m": 1500,
    "categories": ["cafe", "park"],
    "source": "overpass",
    "count": 1,
    "elapsed_ms": 412.7
  }
}
```

`source` informa a procedência: `overpass` ou `fallback`. O frontend deve exibir um aviso
discreto quando for `fallback`.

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

Campos aceitos: `profile` (`bike|foot|car`) e o alias `user_profile`; `poi_id` e
`poi_category` são ecoados em `meta` para uso futuro pelo frontend.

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
| `ROTAS_GRAPH_DOWNLOAD_ON_MISSING` | `true` | Desligue em produção se o cache é montado. |
| `ROTAS_ROUTING_MAX_SNAP_M` | `500` | Acima disso, A* cede lugar ao OSRM. |
| `ROTAS_OSRM_BASE_URL` | demo público | Use instância própria em produção. |
| `ROTAS_OSRM_PUBLIC_DEMO` | `true` | Adiciona aviso explícito na resposta. |

## Testes e qualidade

```bash
pytest        # 21 testes, sem rede
ruff check app tests
```

Os testes cobrem health, fallback de POIs, contrato GeoJSON, A* com grafo sintético, fallback
OSRM, alias legado, circuit breaker, retry entre hosts, single-flight do cache e parsing de
configuração por ambiente.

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
  deixa isso explícito.
- O grafo local cobre um raio de 800 m por padrão. Aumente `ROTAS_GRAPH_RADIUS_M` ou aponte
  `ROTAS_GRAPH_CACHE_PATH` para um grafo maior.
- O modelo carrega metadados; a arquitetura de inferência deve ser conectada via
  `ModelService.register_predictor()`.

## Migração do backend.py

| Antes | Depois |
| --- | --- |
| `GET /pois` | `GET /api/v1/pois` |
| `POST /route` | `POST /api/v1/routes` (alias `/api/v1/route` mantido) |
| `GET /health` | `GET /health` (inalterado) |
| `GET /debug/overpass` | `GET /api/v1/debug/overpass` (com `ROTAS_DEBUG=true`) |
| `geometry: [[lat, lon]]` | `geometry.coordinates: [[lon, lat]]` |
| Erro como `detail` | Envelope `{"error": {...}}` |
