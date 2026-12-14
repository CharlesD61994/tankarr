"""Read-only catalogue smoke test. No API server, library or chapters involved."""

import argparse
import asyncio
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from tankarr.cover_search import Catalogue, Edition, Options, best

SAMPLE = [
    ("One Piece", "VIZ Media", 1, 105),
    ("Naruto", "VIZ Media", 1, 72),
    ("Bleach", "VIZ Media", 1, 74),
    ("Dragon Ball", "VIZ Media", 1, 16),
    ("Jujutsu Kaisen", "VIZ Media", 1, 25),
    ("Chainsaw Man", "VIZ Media", 1, 15),
    ("Berserk", "Dark Horse Comics", 1, 41),
    ("Vinland Saga", "Kodansha Comics", 1, 13),
    ("Attack on Titan", "Kodansha Comics", 1, 34),
    ("Frieren: Beyond Journey’s End", "VIZ Media", 1, 10),
]


class Probe(Catalogue):
    def __init__(self, images):
        super().__init__()
        self.images = images
        self.observations = []

    async def fetch(self, url, params=None):
        host = urlsplit(url).hostname
        try:
            content = await super().fetch(url, params)
        except httpx.HTTPStatusError as exc:
            self.observations.append(f"{host} HTTP {exc.response.status_code}")
            raise
        except httpx.ProxyError as exc:
            self.observations.append(
                f"{host} proxy " + ("403" if "403" in str(exc) else "refus")
            )
            raise
        except (httpx.HTTPError, OSError, ValueError) as exc:
            self.observations.append(f"{host} {type(exc).__name__}")
            raise
        self.observations.append(f"{host} OK")
        return content

    async def records(self, *args):
        async for row in super().records(*args):
            if not self.images:
                row["url"] = ""
            yield row


async def main(images):
    cat = Probe(images)
    print("# Essais publics du " + datetime.now(UTC).date().isoformat() + " (UTC)\n")
    print(
        "Google Books et Open Library, sans ISBN initial. "
        + (
            "Images autorisées activées."
            if images
            else "Métadonnées seules. Aucun téléchargement d’image."
        )
        + "\n"
    )
    print(
        "| Série | Édition visée | Éditeur attendu | Tome | ISBN recoupé | Image retenue | Validation / intervention | Requêtes |"
    )
    print("|---|---|---|---|---|---|---|---|")
    cases = [(t, p, str(v), "standard") for t, p, a, b in SAMPLE for v in (a, b)]
    cases.extend(
        [
            ("Berserk", "Dark Horse Comics", "1", "deluxe"),
            ("One Piece", "VIZ Media", "1", "omnibus"),
        ]
    )
    for title, pub, vol, kind in cases:
        cat.observations.clear()
        try:
            rows, errors = await cat.search(
                [title], vol, Edition(publisher=pub, kind=kind), {}, Options()
            )
        except TimeoutError:
            rows, errors = [], ["timeout"]
            cat.observations.append("délai dépassé")
        chosen = best(rows)
        proof = next((r["isbn"] for r in rows if r["verified"]), None)
        image = (
            f"{chosen['provider']} {chosen['width']} × {chosen['height']}"
            if chosen
            else "—"
        )
        reason = (
            "validée, automatique"
            if chosen
            else "catalogue inaccessible, à relancer"
            if errors and not rows
            else "édition à confirmer manuellement"
            if not proof
            else "ISBN validé, image à vérifier"
        )
        print(
            "| "
            + " | ".join(
                [
                    title,
                    kind,
                    pub,
                    vol,
                    proof or "—",
                    image,
                    reason,
                    ", ".join(dict.fromkeys(cat.observations)),
                ]
            )
            + " |",
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--authorized-images",
        action="store_true",
        help="Only when you have permission to use the sample cover images",
    )
    asyncio.run(main(parser.parse_args().authorized_images))
