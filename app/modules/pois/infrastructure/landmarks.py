from __future__ import annotations

from dataclasses import dataclass

from app.shared.geo import haversine_m

LANDMARK_FALLBACK_RADIUS_M = 1500.0


@dataclass(frozen=True)
class Landmark:
    name: str
    lat: float
    lon: float
    image_url: str


# Fotos de referência para quando as tags OSM e a Wikipédia não têm imagem.
# Dados de localização inspirados em © OpenStreetMap contributors (ODbL).
# URLs diretas do thumbnail evitam depender de redirect no cliente de imagem.
LANDMARKS: tuple[Landmark, ...] = (
    Landmark(
        name="Avenida Paulista (MASP)",
        lat=-23.5614,
        lon=-46.6559,
        image_url=(
            "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/"
            "Vista_da_Avenida_Paulista_-_Sesc_Avenida_Paulista_por_"
            "Rodrigo_Tetsuo_Argenton_%281%29.jpg/960px-"
            "Vista_da_Avenida_Paulista_-_Sesc_Avenida_Paulista_por_"
            "Rodrigo_Tetsuo_Argenton_%281%29.jpg"
        ),
    ),
    Landmark(
        name="Avenida Paulista (Trianon)",
        lat=-23.5588,
        lon=-46.6615,
        image_url=(
            "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/75/"
            "Vista_a%C3%A9rea_de_la_Avenida_Paulista_de_S%C3%A3o_Paulo_05.jpg/960px-"
            "Vista_a%C3%A9rea_de_la_Avenida_Paulista_de_S%C3%A3o_Paulo_05.jpg"
        ),
    ),
)


def nearest_landmark_image(
    lat: float, lon: float, max_distance_m: float = LANDMARK_FALLBACK_RADIUS_M
) -> str | None:
    if not LANDMARKS:
        return None
    landmark = min(LANDMARKS, key=lambda item: haversine_m(lat, lon, item.lat, item.lon))
    if haversine_m(lat, lon, landmark.lat, landmark.lon) > max_distance_m:
        return None
    return landmark.image_url
