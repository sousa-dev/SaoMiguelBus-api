"""The town-to-town pages the website publishes.

Chosen from what riders search for most and from the trips visitors make, and
each pair has direct buses. Not every combination on purpose: hundreds of
near-empty pages would teach search engines to ignore the good ones. A pair
whose buses stop running answers 404 and leaves the sitemap by itself.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Town:
    slug: str
    name: str   # the village name exactly as the stops spell it


TOWNS = {town.slug: town for town in (
    Town('agua-de-pau', 'Água de Pau'),
    Town('agua-d-alto', "Água d'Alto"),
    Town('arrifes', 'Arrifes'),
    Town('cabouco', 'Cabouco'),
    Town('calhetas', 'Calhetas'),
    Town('candelaria', 'Candelária'),
    Town('capelas', 'Capelas'),
    Town('covoada', 'Covoada'),
    Town('faja-de-baixo', 'Fajã de Baixo'),
    Town('faja-de-cima', 'Fajã de Cima'),
    Town('fenais-da-luz', 'Fenais da Luz'),
    Town('feteiras', 'Feteiras'),
    Town('furnas', 'Furnas'),
    Town('ginetes', 'Ginetes'),
    Town('lagoa', 'Lagoa'),
    Town('livramento', 'Livramento'),
    Town('lomba-da-maia', 'Lomba da Maia'),
    Town('maia', 'Maia'),
    Town('mosteiros', 'Mosteiros'),
    Town('nordeste', 'Vila do Nordeste'),
    Town('pico-da-pedra', 'Pico da Pedra'),
    Town('ponta-delgada', 'Ponta Delgada'),
    Town('ponta-garca', 'Ponta Garça'),
    Town('porto-formoso', 'Porto Formoso'),
    Town('povoacao', 'Povoação'),
    Town('rabo-de-peixe', 'Rabo de Peixe'),
    Town('relva', 'Relva'),
    Town('ribeira-grande', 'Ribeira Grande'),
    Town('ribeira-quente', 'Ribeira Quente'),
    Town('ribeirinha', 'Ribeirinha'),
    Town('sao-roque', 'São Roque'),
    Town('sao-vicente-ferreira', 'São Vicente Ferreira'),
    Town('sete-cidades', 'Sete Cidades'),
    Town('vila-franca-do-campo', 'Vila Franca do Campo'),
)}

_LINKS = {
    'ponta-delgada': (
        'furnas', 'ribeira-grande', 'vila-franca-do-campo', 'sete-cidades', 'mosteiros',
        'nordeste', 'povoacao', 'ribeira-quente', 'lagoa', 'rabo-de-peixe', 'capelas',
        'livramento', 'sao-roque', 'relva', 'arrifes', 'pico-da-pedra', 'faja-de-cima',
        'faja-de-baixo', 'agua-de-pau', 'agua-d-alto', 'covoada', 'cabouco', 'feteiras',
        'candelaria', 'ginetes', 'calhetas', 'sao-vicente-ferreira', 'fenais-da-luz',
        'ponta-garca', 'maia', 'lomba-da-maia', 'porto-formoso', 'ribeirinha',
    ),
    'ribeira-grande': (
        'furnas', 'nordeste', 'rabo-de-peixe', 'ribeirinha', 'pico-da-pedra', 'maia',
        'porto-formoso', 'calhetas', 'lagoa',
    ),
    'vila-franca-do-campo': (
        'furnas', 'povoacao', 'ribeira-quente', 'ponta-garca', 'lagoa', 'agua-de-pau',
    ),
    'furnas': ('povoacao', 'ribeira-quente', 'lagoa'),
    'povoacao': ('ribeira-quente',),
    'lagoa': ('agua-de-pau',),
}

# Both directions of every link, in the order above.
PAIRS: tuple[tuple[Town, Town], ...] = tuple(
    pair
    for start, ends in _LINKS.items()
    for end in ends
    for pair in ((TOWNS[start], TOWNS[end]), (TOWNS[end], TOWNS[start]))
)
_PAIR_SET = frozenset(PAIRS)


def find_pair(start: str, end: str) -> tuple[Town, Town] | None:
    pair = (TOWNS.get(start), TOWNS.get(end))
    return pair if pair in _PAIR_SET else None


def pairs_from(town: Town) -> list[tuple[Town, Town]]:
    return [pair for pair in PAIRS if pair[0] is town]
