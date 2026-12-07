# Frontend: responsabilidades e integração

Este documento define a fronteira entre o frontend e a API. A regra central:

> O frontend é especialista em **interação e apresentação**. O backend é especialista em
> **geoespaço, resiliência e domínio**. Nenhum dos dois invade o outro.

## Quem faz o quê

| Responsabilidade | Frontend | Backend |
| --- | --- | --- |
| Renderizar mapa, marcadores e linha da rota | ✅ | ❌ |
| Capturar clique, geolocalização e formulário | ✅ | ❌ |
| Estado da UI (abas, loading, painéis, filtros) | ✅ | ❌ |
| Validar entrada para feedback imediato | ✅ (espelho) | ✅ (fonte da verdade) |
| Chamar Overpass, OSRM ou PyTorch | ❌ | ✅ |
| Guardar segredos, tokens de serviço, chaves | ❌ | ✅ |
| Decidir fallback, cache, retry e circuit breaker | ❌ | ✅ |
| Calcular rota, distância, duração, snap de grafo | ❌ | ✅ |
| Classificar POI e aplicar regra de categoria | ❌ | ✅ |
| Formatar GeoJSON para camadas do mapa | ✅ | ❌ (entrega GeoJSON puro) |
| Acessibilidade, i18n, responsividade | ✅ | ❌ |
| Rate limit, WAF, TLS | ❌ | ✅ (edge para o global; piso por cliente na API) |

O frontend **pode** fazer validação otimista (ex.: latitude entre -90 e 90) para UX, mas a API
sempre revalida. O frontend **não** deve reproduzir regra de negócio: se a categoria mudar, a
mudança é no backend e o contrato é versionado.

## Como a comunicação funciona

```text
[Mapa/UI] --fetch--> /api/v1/pois | /api/v1/routes
                           │
                           ├── sucesso: GeoJSON + meta/properties
                           └── erro: {"error": {code, message, details}}
```

- **Mesmo domínio.** Em produção, o edge (Caddy/Cloudflare/ingress) serve o build estático e
  faz proxy de `/api/*` para o FastAPI. Isso elimina CORS e mantém o backend fora da internet
  pública. Em desenvolvimento, `ROTAS_CORS_ORIGINS` libera apenas a origem do dev server.
- **Contrato versionado.** Use `/api/v1`; não hardcode caminhos sem versão.
- **GeoJSON é `[lon, lat]`.** Erro clássico: passar `[lat, lon]` para `map.addSource` e ver a
  rota no oceano. Sempre leia `geometry.coordinates` como `[longitude, latitude]`.
- **Proveniência é parte do contrato.** `meta.source === "fallback"`, `meta.warnings` e
  `properties.warnings` devem ser exibidos; o frontend não deve esconder degradação.
- **Paginação e cache são explícitos.** Use `limit`/`offset`, leia `meta.total`/`meta.count`
  e respeite `x-cache`/`cache-control`; não invente um TTL no cliente.

## BFF: quando usar

**Não** crie um BFF separado só porque existe um frontend. Para este projeto:

- **SPA (Vite/React/Vue):** o edge resolve same-origin. O frontend chama `/api/v1` direto.
- **Next.js/Remix:** os route handlers do framework podem ser um **BFF fino** — sessão,
  cookies httpOnly, agregação de chamadas e rate limit por usuário. Eles não recalculam rota
  nem reimplementam POIs; apenas orquestram a API.
- **BFF dedicado (serviço próprio):** só quando houver múltiplos clientes (web + mobile),
  autenticação com sessão server-side, agregação de várias APIs internas ou necessidade de
  esconder topologia interna. Aí ele é um serviço com contrato próprio, não um proxy genérico.

Sinais de que você **não** precisa de BFF: um cliente, sem login, sem agregação, com edge
fazendo TLS/compressão/cache. Adicionar BFF nesse cenário duplica deploy e latência.

## Cliente TypeScript tipado

Gere os tipos a partir do OpenAPI para evitar drift:

```bash
npx openapi-typescript http://localhost:8000/openapi.json -o src/api/schema.d.ts
```

Exemplo de cliente com cancelamento, erro tipado e URLSearchParams:

```ts
const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";

export type LatLon = { lat: number; lon: number };
export type PoiCategory = "cafe" | "restaurant" | "viewpoint" | "park";

export interface ApiErrorPayload {
  error: { code: string; message: string; details?: unknown };
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body) headers.set("Content-Type", "application/json");

  const response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (!response.ok) {
    let payload: ApiErrorPayload | undefined;
    try {
      payload = (await response.json()) as ApiErrorPayload;
    } catch {
      // resposta não-JSON: mantém status e texto
    }
    throw new ApiError(
      response.status,
      payload?.error.code ?? "unknown",
      payload?.error.message ?? response.statusText,
      payload?.error.details,
    );
  }
  return (await response.json()) as T;
}

export function searchPois(
  params: { center: LatLon; radiusM?: number; categories?: PoiCategory[] },
  signal?: AbortSignal,
) {
  const query = new URLSearchParams({
    lat: String(params.center.lat),
    lon: String(params.center.lon),
  });
  if (params.radiusM) query.set("radius_m", String(params.radiusM));
  for (const category of params.categories ?? []) {
    query.append("categories", category);
  }
  return request<GeoJSON.FeatureCollection<GeoJSON.Point>>(
    `/pois?${query.toString()}`,
    { signal },
  );
}

export function searchPoisAlongRoute(
  params: {
    route: GeoJSON.LineString;
    radiusM?: number;
    categories?: PoiCategory[];
    limit?: number;
    offset?: number;
  },
  signal?: AbortSignal,
) {
  return request<GeoJSON.FeatureCollection<GeoJSON.Point>>("/pois/along-route", {
    method: "POST",
    body: JSON.stringify({
      route: params.route,
      radius_m: params.radiusM,
      categories: params.categories,
      limit: params.limit,
      offset: params.offset,
    }),
    signal,
  });
}

export function createRoute(
  body: { start: LatLon; end: LatLon; profile: "bike" | "foot" | "car" },
  signal?: AbortSignal,
) {
  return request<GeoJSON.Feature<GeoJSON.LineString>>("/routes", {
    method: "POST",
    body: JSON.stringify(body),
    signal,
  });
}
```

> Os tipos de `meta`/`properties` vêm do `schema.d.ts` gerado; o exemplo acima usa `GeoJSON`
> para focar no transporte. Note que a resposta é um **superset** de GeoJSON: `meta` fica no
> topo do objeto (ex.: `route.meta.bbox`), não dentro de `properties`.

## Renderização no mapa (MapLibre/Leaflet)

```ts
// POIs
map.addSource("pois", { type: "geojson", data: poiCollection });
map.addLayer({
  id: "pois-circles",
  type: "circle",
  source: "pois",
  paint: {
    "circle-radius": 6,
    "circle-color": [
      "match",
      ["get", "category"],
      "cafe", "#b45309",
      "park", "#15803d",
      "viewpoint", "#7c3aed",
      "restaurant", "#be123c",
      "#334155",
    ],
    "circle-stroke-color": "#ffffff",
    "circle-stroke-width": 1,
  },
});

// Rota
map.addSource("route", { type: "geojson", data: routeFeature });
map.addLayer({
  id: "route-line",
  type: "line",
  source: "route",
  layout: { "line-join": "round", "line-cap": "round" },
  paint: { "line-color": "#2563eb", "line-width": 5 },
});

// bbox é top-level em meta e já vem em [minLon, minLat, maxLon, maxLat]
const [minLon, minLat, maxLon, maxLat] = routeFeature.meta.bbox;
map.fitBounds([[minLon, minLat], [maxLon, maxLat]], { padding: 48 });
```

### Ciclo recomendado

1. Usuário clica no mapa → estado `start`/`end`.
2. `AbortController` cancela a requisição anterior.
3. `POST /routes` → adiciona/atualiza a source `route`.
4. `meta.bbox` → `fitBounds` (não calcule bounds manualmente).
5. `properties.warnings` e `meta.source` → banner/nota na UI.
6. Para POIs: `moveend` → debounce 300–500 ms → `GET /pois` com o centro visível.

Evite buscar POIs em `move` (dezenas de requisições por segundo) e evite disparar rota a cada
clique sem confirmar origem/destino.

## Estado e URL

A URL deve ser a fonte da verdade para um estado compartilhável:

```text
/?start=-23.5614,-46.6559&end=-23.5520,-46.6400&profile=bike&categories=cafe,park&radius=1500
```

- Parseie e valide os parâmetros; ignore/ corrija inválidos.
- Use `replaceState` durante arrasto e `pushState` ao confirmar uma busca.
- Em React, `TanStack Query` com chaves `["pois", center, radius, categories]` e
  `["route", start, end, profile]`; `staleTime` curto para POIs, infinito para rota até mudar
  os pontos.
- Não guarde GeoJSON gigante em estado global; mantenha na cache de queries e passe para o
  mapa por referência.

## Loading, vazio e erro

- **Loading:** skeleton no painel + spinner discreto no mapa; nunca bloqueie o mapa inteiro.
- **Vazio:** “Nenhum POI nessa área” com sugestão de aumentar o raio; não é erro.
- **Fallback:** `meta.source === "fallback"` → aviso “dados de demonstração” com timestamp.
- **Erro 400/422:** mostre `error.message` (já é acionável) perto do campo.
- **Erro 429:** respeite `retry-after`; diminua a frequência em vez de tentar em loop.
- **Erro 502/503:** “Serviço temporariamente indisponível”; ofereça “tentar novamente”.
- **Erro de rede:** diferencie offline de timeout.
- **Retry:** automático apenas para `GET` idempotente com backoff curto; para `POST /routes`,
  botão manual (evita tempestade de cálculos).

## Performance

- Debounce de mapa e cancelamento de requisições em voo.
- A API já devolve `x-cache`/`cache-control` por consulta; o edge pode reaproveitar o
  `max-age` em vez de definir um TTL próprio (e deve variar a chave pela query string).
- Não renderize milhares de marcadores DOM; use camada GeoJSON/cluster no mapa.
- Simplifique a linha apenas se necessário (o backend já entrega a geometria do provedor).
- Pré-carregue o grafo da rota? Não — o backend resolve; o frontend só desenha.
- Meça com `PerformanceObserver` e o header `server-timing` para separar latência de rede da
  latência do backend.

## Segurança

- Nunca coloque segredo, token de serviço ou URL interna no bundle.
- Autenticação, se existir, usa cookie `httpOnly` + `SameSite` via BFF/edge; não `localStorage`.
- Trate `properties.tags` como texto; nunca use `dangerouslySetInnerHTML`.
- Valide coordenadas e categorias antes de enviar (defesa em profundidade).
- Configure CSP, `Referrer-Policy` e `Permissions-Policy` no edge.
- Não exponha `/docs`, `/openapi.json` nem `/api/v1/debug/*` em produção (o backend já
  desabilita docs e debug por configuração).

## Acessibilidade

- O mapa precisa de alternativa textual: liste os POIs em ordem de distância com botão
  “centralizar”.
- `aria-live="polite"` para “carregando”, “rota calculada”, “nenhum resultado”.
- Controles de teclado para zoom, seleção de origem/destino e fechar painéis.
- Contraste mínimo 4.5:1; não dependa só de cor para categoria (use ícone/rótulo).
- Respeite `prefers-reduced-motion` em animações de câmera.

## Checklist de integração

- [ ] Consome `/api/v1` e trata o envelope `{"error": ...}`.
- [ ] Usa `[lon, lat]` do GeoJSON sem inverter.
- [ ] Exibe `meta.source` e `properties.warnings`.
- [ ] Cancela requisições antigas e faz debounce no mapa.
- [ ] URL reproduz o estado (start, end, profile, categorias, raio).
- [ ] Funciona sem JavaScript de mapa? Pelo menos lista textual.
- [ ] Tipos gerados do OpenAPI no CI (`openapi-typescript` + `git diff --exit-code`).
- [ ] Testes de contrato com MSW usando fixtures reais de `pois` e `routes`.
- [ ] Nenhum segredo, chamada a Overpass/OSRM ou cálculo de rota no cliente.
