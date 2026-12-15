# Essais publics du 2026-12-15 (UTC)

Google Books et Open Library, sans ISBN initial. Métadonnées seules. Aucun téléchargement d’image.

| Série | Édition visée | Éditeur attendu | Tome | ISBN recoupé | Image retenue | Validation / intervention | Requêtes |
|---|---|---|---|---|---|---|---|
| One Piece | standard | VIZ Media | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| One Piece | standard | VIZ Media | 105 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Naruto | standard | VIZ Media | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Naruto | standard | VIZ Media | 72 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Bleach | standard | VIZ Media | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Bleach | standard | VIZ Media | 74 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Dragon Ball | standard | VIZ Media | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Dragon Ball | standard | VIZ Media | 16 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Jujutsu Kaisen | standard | VIZ Media | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Jujutsu Kaisen | standard | VIZ Media | 25 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Chainsaw Man | standard | VIZ Media | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Chainsaw Man | standard | VIZ Media | 15 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Berserk | standard | Dark Horse Comics | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Berserk | standard | Dark Horse Comics | 41 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Vinland Saga | standard | Kodansha Comics | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Vinland Saga | standard | Kodansha Comics | 13 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Attack on Titan | standard | Kodansha Comics | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Attack on Titan | standard | Kodansha Comics | 34 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Frieren: Beyond Journey’s End | standard | VIZ Media | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Frieren: Beyond Journey’s End | standard | VIZ Media | 10 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| Berserk | deluxe | Dark Horse Comics | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |
| One Piece | omnibus | VIZ Media | 1 | — | — | catalogue inaccessible, à relancer | www.googleapis.com proxy 403, openlibrary.org proxy 403 |

Les deux passages du programme `tools/probe_portable_covers.py` ont produit la même matrice. Les refus proviennent du proxy avant accès aux catalogues. Ils ne renseignent ni sur les quotas du VPS, ni sur la présence effective des images. Aucun ISBN n’a pu être découvert et aucune dimension mesurée sur Internet. Relancer après autorisation réseau avant de conclure à une absence de couverture.

## Diagnostic de Naruto 1

| Origine de l’observation | Google Books | Open Library Books | Covers | Internet Archive | Dimensions |
|---|---|---|---|---|---|
| Conteneur Contabo, selon les informations transmises | HTTP 429 | HTTP 200 | HTTP 302 vers archive.org | Destination finale non vérifiée | Inconnues |
| Environnement Cloud, ISBN de référence 9781569319000 communiqué | Proxy 403 | Proxy 403 | Proxy 403 | Proxy 403 | Inconnues |
| Test local simulé, même ISBN | HTTP 429 et Retry-After | HTTP 200 | HTTP 302 | HTTP 302 vers un miroir puis HTTP 200 | 902 × 1300, image synthétique |

La requête vers le catalogue Dark Horse a également été refusée par le proxy. Le titre et la langue ne suffisent pas à reconstituer les sommaires de Berserk ou à déduire les numéros proposés par une extension Suwayomi.
