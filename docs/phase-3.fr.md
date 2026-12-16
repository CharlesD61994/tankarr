# Tankarr Portable Covers · Phase 3

Branche `feature/portable-covers` du [fork](https://github.com/CharlesD61994/tankarr). Le Dockerfile conserve le correctif TypeScript de `a872fdb`. La [PR nº 1](https://github.com/CharlesD61994/tankarr/pull/1) cible le même fork. Ne pas fusionner pour déployer la branche.

**Décision de déploiement** — Essai isolé recommandé avec copies de quelques CBZ et sauvegarde vérifiée. L’accès Internet des catalogues, les droits de l’hôte et le comportement de Komga, Komic et Kavita sur cette installation restent à valider. Aucune opération sur le VPS n’a été exécutée pendant cet audit.

## Diagnostic

| Symptôme | Cause établie et correction |
|---|---|
| Provider unavailable | Le client refusait toute redirection. Internet Archive était absent de la liste autorisée. Le message masquait la distinction entre quota, notice et image. Désormais, chaque destination du parcours Open Library est contrôlée avant la requête HTTPS, avec un maximum de quatre redirections. Les routes de métadonnées ne suivent aucune redirection. |
| Quota Google et notice Open Library disponible | Le refus de Google n’empêche pas de traiter une édition admissible d’Open Library. Les pauses 429 utilisent les secondes ou la date HTTP de Retry-After et persistent en SQLite. L’échec d’un catalogue n’annule pas un résultat validé. Des notices contradictoires imposent une revue. |
| Échec d’intégration | Le bouton appelait directement la récupération du poster et de l’original. L’absence d’un fichier levait une erreur masquée par un message commun à plusieurs pannes. Une recherche ou une notice seule ne crée pas d’original. La commande exige maintenant une sélection ou un téléversement disponible. Contrôle de l’original sous /config/cover-originals, de l’empreinte quand elle existe et du CBZ unique géré. Les erreurs de permissions, ZIP, intégrité, métadonnées ou cache sont distinguées. La cause précise sur le VPS ne peut pas être attribuée sans son état local. |
| Not checked | L’ancien compteur lisait le dernier état et la preuve Tankarr. Une page d’origine sans marque n’avait pas de preuve. La fiche du tome lit maintenant la première image réelle et les indices FrontCover. Les approbations manuelles et les vérifications automatiques sont distinctes et sortent du compteur. Le résumé ne décode pas toute la collection à chaque ouverture. |
| Couverture absente après Wanted | Le lot appelait déjà BookAssembler et son traitement de couverture, sous condition des deux réglages. Il ignorait les séries classées en chapitres. Une interruption entre l’import et la tentative pouvait aussi laisser le tome sans historique. Rattrapage des tomes assemblés non contrôlés, quatre à la fois, si les options sont actives. Les observations de Naruto ne suffisent pas à départager ces causes sur le VPS. |
| Berserk limité aux chapitres | La stratégie automatique privilégiait les chapitres pour les séries en cours. La présentation pouvait revenir aux chapitres même avec une carte, le lot exigeait la forme volumes et la page cachait les livres pendant la publication. Une surcharge de gestion s’applique maintenant après la stratégie. Les fichiers de tomes gérés restent visibles. |
| Attente du cycle Wanted | Les écritures d’import déclenchent désormais un événement SQLite durable et regroupé par série. Une tâche dédiée consulte la file toutes les cinq secondes après démarrage sûr, avec rattrapage toutes les dix minutes et quatre tentatives par passage. Les imports en cours, le verrou de mutation, la vérification du plan et la protection du tome actif empêchent les traitements concurrents. Il n’y a pas de délai maximal garanti pendant les gros lots. |

Voir les [22 recherches et le diagnostic Naruto](catalogues-phase-3.fr.md), le [mode d’emploi des couvertures](portable-covers.fr.md), les [cartes exactes, l’assemblage et Berserk](cartes-portables.fr.md) et le [rapport sur les traductions](official-translations.fr.md).

### Critères de conservation

La référence catalogue doit correspondre au titre, au numéro, à la langue, à l’édition, à l’éditeur et à l’ISBN vérifié. Pour la découverte auprès d’un seul fournisseur, préciser l’éditeur anglais et obtenir une notice datée concordante par une deuxième recherche par ISBN. Les conflits restent bloquants. La conversion d’un ISBN-10 contrôle aussi sa clé.

Une comparaison d’octets, une empreinte perceptuelle, le rapport d’aspect et un écart sur miniature couleur permettent de repérer des versions redimensionnées ou recompressées. Une proximité seule ne certifie aucune édition. Pour reconnaître une variante non identique, le numéro et le GTIN du ComicInfo doivent aussi correspondre. En présence d’un autre FrontCover, d’une discordance ou d’une ambiguïté, vérifier visuellement. Une première page non marquée et différente peut être une page narrative. Elle reste intégralement dans le CBZ lors d’un ajout. Une image hors format ou trop grande pour l’analyse n’est pas certifiée. L’OCR disponible aide au signalement des filigranes et ne détermine jamais la langue d’une traduction.

Les seuils restent à 800 × 1200, 1200 × 1800 et 1600 × 2400. Aucun agrandissement de la page intégrée. L’original remplacé est sauvegardé dans l’archive sans extension d’image. Le marqueur contrôlé par SHA-256 et les attributs de page permettent la restauration. Le calcul de l’empreinte logique relit cette page originale. Une réécriture passe par une archive temporaire vérifiée, un journal persistant et le mécanisme de récupération existant. Les fichiers d’affiche restent privés.

## Déploiement Coolify sur le VPS

### Préparer sans déplacer les chapitres

**Le dossier /srv/mangas reste la bibliothèque privée de Tankarr**, avec ses chapitres, ses CBZ assemblés et ses identités. Le nouveau montage est une bibliothèque de lecture indépendante. Cela évite de changer les centaines de chemins existants en SQLite et d’imposer un nouveau téléchargement. Un montage /staging isolé des racines autorisées aurait contourné des contrôles de confinement, de réorganisation et de restauration. Il n’est pas nécessaire ici.

| Hôte Linux | Tankarr | Komga après validation |
|---|---|---|
| /srv/tankarr/config | /config en lecture-écriture | aucun |
| /srv/tankarr/import | /import, conserver les droits actuels | aucun |
| /srv/mangas | /library en lecture-écriture | aucun |
| /srv/mangas-published | /published en lecture-écriture | /mangas en lecture seule |

Ne pas imbriquer les répertoires. Utiliser un dossier vide, dédié à cette instance, sur stockage local supportant liens physiques, fsync et renommage atomique. Ne pas pointer /published vers une autre bibliothèque ou un alias du même montage. Comparer les UID et GID effectifs des deux conteneurs. Les exemples supposent un groupe commun pouvant lire et traverser les répertoires.

```sh
docker ps --format '{{.Names}}  {{.Image}}'
df -h /srv/mangas /srv/tankarr
df -i /srv/mangas
du -sh /srv/mangas /srv/tankarr/config
stat -c '%u:%g %a %n' /srv/mangas /srv/tankarr/config /srv/tankarr/import
# Exemple si Tankarr tourne sous 1000:1000 et si Komga appartient au groupe 1000
sudo install -d -o 1000 -g 1000 -m 0750 /srv/mangas-published
sudo find /srv/mangas-published -mindepth 1 -maxdepth 1 -print
```

Le dernier contrôle doit être vide avant la première activation. Corriger uniquement les droits nécessaires sur le nouveau dossier. Ne pas changer récursivement les droits des mangas en production.

### Sauvegarder avant le changement

Suspendre téléchargements, lots et scans. Noter le SHA réellement déployé, l’image, les variables, les identités et les montages actuels. Sauvegarder les secrets séparément. Arrêter Tankarr depuis Coolify, sans supprimer de volume. Pour le premier essai, utiliser des copies indépendantes. Dans un shell administrateur avec un espace suffisant, y compris pour les archives de chapitres, procéder ainsi.

```sh
set -eu
umask 077
backup="/srv/backups/tankarr-$(date -u +%Y%m%dT%H%M%SZ)"
install -d -m 0700 "$backup"
tar --acls --xattrs --numeric-owner -C /srv -cpf "$backup/data.tar" \
  tankarr/config tankarr/import mangas mangas-published
(cd "$backup" && sha256sum data.tar > SHA256SUMS && sha256sum -c SHA256SUMS)
tar -tf "$backup/data.tar" | head -20
printf '%s\n' "$backup"
```

Copier hors du VPS puis tester l’extraction sur un emplacement distinct. Inclure les montages externes supplémentaires si votre configuration en dépend. Conserver les marqueurs cachés des deux racines et la configuration SQLite ensemble. Ne jamais faire tourner simultanément deux Tankarr sur les mêmes volumes.

### Construire la branche directement

1. Dans Coolify choisir le dépôt **CharlesD61994/tankarr**, branche **feature/portable-covers**, mode **Dockerfile**, racine du dépôt, fichier **/Dockerfile**, port interne **8787**. Garder les commandes de l’image. Sélectionner le SHA vérifié dans la PR. Utiliser une seule réplique et désactiver le chevauchement des déploiements. Vérifier les webhooks avant les mises à jour.
2. Conserver les trois montages historiques et ajouter le quatrième. Ne pas encore modifier le montage de production du lecteur. Pour un essai réellement isolé, employer des copies et un serveur de test ou laisser les connexions aux services externes désactivées.
3. Conserver l’authentification, les sources et les paramètres Suwayomi de l’installation. Voici les valeurs de départ quand les identifiants de groupe correspondent. Les options enregistrées dans SQLite peuvent primer sur les valeurs initiales.

```dotenv
PUID=1000
PGID=1000
UMASK=027
TANKARR_HOST=0.0.0.0
TANKARR_PORT=8787
TANKARR_DATA_DIR=/config
TANKARR_IMPORT_DIR=/import
TANKARR_LIBRARY_DIR=/library
TANKARR_PUBLICATION_DIR=/published
TANKARR_ASSEMBLE_BOOKS_AUTOMATICALLY=false
TANKARR_READER_KIND=tankarr
TANKARR_KOMGA_LINK_ENABLED=false
```

Les deux nouvelles variables sont **TANKARR_PUBLICATION_DIR** et **TANKARR_GOOGLE_BOOKS_API_KEY**. Cette dernière est facultative, à saisir uniquement en secret d’exécution Coolify avec restriction à Books API. Elle ne lève aucun quota. Un environnement sans clé utilise les accès publics. Ne jamais publier une sortie d’environnement ou les journaux complets des clients HTTP.

Pour Suwayomi externe, conserver les alias et identifiants existants. Exemple si le nom réseau est suwayomi.

```dotenv
TANKARR_SUWAYOMI_ENABLED=true
TANKARR_SUWAYOMI_MODE=external
TANKARR_SUWAYOMI_URL=http://suwayomi:4567
TANKARR_SUWAYOMI_LANGUAGE=en
```

Le [guide de base](coolify-portable.fr.md) détaille les dépendances de construction, certificats, secrets, accès et mises à jour. Le démarrage utilise le contrôle GET /api/ready toutes les 30 s avec un délai de 5 s, 20 s de grâce et trois échecs admis. Conserver l’authentification derrière le proxy HTTPS. Aucune nouvelle dépendance lourde et aucun besoin de compilation locale.

### Équivalent Docker Compose

Extrait autonome pour construire depuis GitHub sur un hôte Docker avec BuildKit. Coolify peut utiliser directement le Dockerfile et les mêmes variables et montages. Ne pas lancer ce service en parallèle du service existant. Le fichier privé `tankarr.env` doit contenir les variables ci-dessus, vos secrets et votre configuration d’authentification. Si les services communiquent par alias, les connecter au réseau privé commun déjà utilisé dans Coolify.

```yaml
services:
  tankarr:
    build:
      context: https://github.com/CharlesD61994/tankarr.git#feature/portable-covers
      dockerfile: Dockerfile
    restart: unless-stopped
    env_file: ./tankarr.env
    expose: ["8787"]
    volumes:
      - /srv/tankarr/config:/config
      - /srv/tankarr/import:/import
      - /srv/mangas:/library
      - /srv/mangas-published:/published
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://127.0.0.1:8787/api/ready"]
      interval: 30s
      timeout: 5s
      start_period: 20s
      retries: 3
```

### Migrer sur décision explicite

1. Vérifier le démarrage depuis le terminal Tankarr avec `curl -fsS http://127.0.0.1:8787/api/ready`. Vérifier que les séries, les sources, l’import JSON et les tomes précédents sont présents. Laisser l’assemblage automatique et les lots désactivés pendant la revue initiale.
2. Choisir dans **Settings → General → Book management and library publication** la présentation voulue et **Volumes only** comme publication de base. Enregistrer. Pour Berserk choisir les deux surcharges hybrides selon le [guide des cartes](cartes-portables.fr.md). Les chapitres temporaires restent privés, y compris les anciens chapitres non attribués. Les nouveautés exigent une fin explicite.
3. **Preview reader library** liste les écritures, les fichiers privés et les retraits envisagés. Corriger les collisions, identités de stockage ou empreintes manquantes. Puis **Confirm reader publication** active la projection. Un changement du plan exige un nouvel aperçu. Une fois activée, les futurs imports et changements de réglage sont répercutés automatiquement.
4. Tankarr valide le CBZ source et son SHA, écrit une copie temporaire indépendante et vérifie son empreinte avant publication. Les chemins relatifs restent identiques. SQLite garde un inventaire et une intention récupérable par fichier. Un fichier étranger ou modifié bloque son remplacement. Les retraits gérés vont dans `.tankarr-retired/*.retired`. Les JPG externes, fichiers adoptés, autres langues et formats non CBZ ne sont pas projetés. Cette approche consomme une copie supplémentaire des ouvrages publiés. Elle évite le partage d’un même fichier modifiable entre les deux racines.
5. Vérifier avec les commandes ci-dessous. Au premier passage, contrôler particulièrement Naruto 1 et 2. Utiliser **Keep and approve existing cover** si les premières pages sont bien celles attendues. Le nombre de pages doit rester à 183 et 202 pour ces deux fichiers si la seule opération est l’approbation.

```sh
find /srv/mangas-published -type f -iname '*.cbz' | sort | head -30
find /srv/mangas-published -type f -iname '*.cbz' | wc -l
book="$(find /srv/mangas-published -type f -iname '*.cbz' -print -quit)"
test -n "$book"
unzip -t "$book"
unzip -Z1 "$book" | head -8
unzip -p "$book" ComicInfo.xml
sha256sum "$book" "/srv/mangas/${book#/srv/mangas-published/}"
```

6. Après validation, remplacer uniquement le montage des mangas dans Komga. Garder l’identifiant de la bibliothèque existante et la racine interne si elle est déjà /mangas. Ne jamais indexer les deux dossiers à la fois. Ne pas vider la corbeille Komga avant de contrôler les identifiants, la pagination et les signets sur Komic. Un regroupement de chapitres change les livres et peut perdre leur progression externe. Aucun transfert automatique entre identifiants Komga n’est garanti.

```yaml
volumes:
  - /srv/mangas-published:/mangas:ro
```

7. Une fois la bibliothèque cible prête, l’intégration facultative réutilise les réglages Komga de Tankarr. Exemple avec le nom réseau komga, en adaptant l’URL externe et l’identifiant. Saisir la clé comme secret Coolify **TANKARR_KOMGA_API_KEY**. Pour une authentification Basic, utiliser le mode basic et les secrets **TANKARR_KOMGA_USERNAME** et **TANKARR_KOMGA_PASSWORD**. Activer **Request a grouped Komga scan after publication** dans General. Les notifications de publication sont regroupées et espacées d’au moins une minute. Une panne laisse le scan en attente. Les tâches périodiques historiques du lecteur restent indépendantes. Ne pas modifier sa base.

```dotenv
TANKARR_READER_KIND=komga
TANKARR_KOMGA_LINK_ENABLED=true
TANKARR_KOMGA_URL=https://komga.example.org
TANKARR_KOMGA_INTERNAL_URL=http://komga:25600
TANKARR_KOMGA_LIBRARY_ID=REMPLACER_PAR_ID_EXISTANT
TANKARR_KOMGA_AUTH_METHOD=api_key
```

8. Tester l’accès aux deux catalogues depuis le conteneur. Autoriser www.googleapis.com, books.google.com, books.googleusercontent.com, openlibrary.org, covers.openlibrary.org, archive.org et les miroirs nécessaires sous us.archive.org. Respecter Retry-After. Pour un contrôle initial sans clé et sans suivre aveuglément la redirection, utiliser les commandes suivantes.

```sh
curl -sS -D - -o /dev/null 'https://www.googleapis.com/books/v1/volumes?q=isbn:9781569319000'
curl -sS -D - -o /dev/null 'https://openlibrary.org/api/books?bibkeys=ISBN:9781569319000&format=json&jscmd=details'
curl -sS -D - -o /dev/null 'https://covers.openlibrary.org/b/isbn/9781569319000-L.jpg?default=false'
```

Vérifier la fin de chaîne et les dimensions avec **Search and choose cover** dans Tankarr. Configurer le titre anglais, l’éditeur et le type d’édition. Enregistrer **Automatically find official volume covers**, **Apply during assembly**, **Embed covers directly in CBZ**, puis les relances si désirées. Réactiver séparément l’assemblage automatique. Tester un tome témoin et un redémarrage avant un lot.

### Ressources et retour arrière

Sur le VPS partagé, commencer par un lot restreint. Surveiller `docker stats --no-stream`, `df -h /srv` et `du -sh /srv/mangas /srv/mangas-published /srv/tankarr/config`. Prévoir les CBZ de travail, les originaux, la corbeille de Tankarr, la copie des CBZ publiés et la quarantaine du lecteur. L’activation peut prendre du temps et bloque les autres mutations pendant les copies. Une interruption peut laisser des fichiers temporaires non lisibles comme CBZ. Ne jamais purger les dossiers de récupération ou de quarantaine avant sauvegarde et vérification. Aucune mesure de charge en conditions Contabo n’a été effectuée.

Pour revenir en arrière, arrêter Tankarr, suspendre les scans et rétablir le montage initial /srv/mangas:/mangas:ro dans Komga. Réappliquer les variables et le SHA antérieurs dans Coolify. Si les fichiers ont changé depuis la sauvegarde, conserver les deux états et restaurer ensemble les données et SQLite. Exemple en shell administrateur avec la variable backup déjà définie et les services arrêtés.

```sh
set -eu
(cd "$backup" && sha256sum -c SHA256SUMS)
restore="$(mktemp -d /srv/tankarr-restore.XXXXXXXX)"
tar --acls --xattrs --numeric-owner -C "$restore" -xpf "$backup/data.tar"
ls -la "$restore/tankarr/config" "$restore/mangas"
```

Repointer les montages Coolify vers les répertoires extraits correspondants et redéployer l’ancienne image. Contrôler les marqueurs, les empreintes et la disponibilité avant de reprendre les téléchargements. Le seul retour au montage initial réexpose les chapitres historiques. Pour une mise à jour amont, créer une branche d’intégration issue de la branche personnalisée, récupérer les changements amont, contrôler les conflits Dockerfile, cartes et archives, puis relancer les tests et un déploiement de test. Garder main intacte.

## Validation et inventaire

### Exécutions du 15 décembre 2026 dans Cloud

| Vérification | Résultat et périmètre |
|---|---|
| Python 3.13 | Première exécution complète avec trois échecs, corrigés sans désactiver de test. Deuxième exécution complète avec 3 378 réussites, 204 avertissements, aucune erreur en 268,86 s. Les trois échecs concernaient la version de la preuve et la déclaration des paramètres. |
| Catalogues et Suwayomi | 80 réussites lors de la reprise ciblée finale, dont un test ajouté après la collecte de la suite complète pour la sonde limitée aux métadonnées. Ces résultats recoupent la suite complète. |
| Frontend | 204 tests Vitest dans 36 fichiers. TypeScript et compilation Vite réussis. Le contrôle des chaînes existantes a vérifié 1 757 entrées. Les nouveaux libellés spécifiques au fork restent en anglais. |
| Playwright | 49 scénarios Chromium réussis. Un premier passage avait révélé une clé React dupliquée. Les contrôles mobiles incluent 360 × 640 pour la carte et 390 × 844 puis 360 × 480 pour les couvertures. Le navigateur utilise des données de test, avec des réponses simulées pour la publication et les couvertures. Aucun iPhone physique. |
| Ruff | Analyse et format vérifiés sur le backend, les tests, les contributions et le programme de diagnostic. |
| Docker | Construction locale BuildKit avec le trousseau de certification Cloud monté par secret, version TypeScript 7.0.2. Image locale de 1 603 015 422 octets. Conteneur isolé sans réseau externe, contrôle des montages en écriture et de la présence des nouvelles tables. Réponses ready avant et après redémarrage. Valeur hybride de test persistante et PRAGMA quick_check à ok. |
| Ressources | Le processus Tankarr seul a rapporté 105 696 Kio de mémoire résidente sur une instance vide après 12 secondes. Les statistiques Docker globales ont varié entre 2,4 et 3,893 Gio dans Cloud. Ces chiffres ne constituent pas un dimensionnement de production. |
| Catalogues publics | Les 22 cas ont rencontré le proxy 403 sur les deux hôtes. La chaîne de redirection est vérifiée en simulation seulement. |
| Disque et serveurs | Les opérations ZIP et SQLite, les collisions, les reprises, le transfert de copies et les approbations ont été testés localement avec des fichiers synthétiques. Les pannes et les appels Komga ont été simulés. Aucun chapitre récupéré. Aucun test de charge sur la collection, de déploiement Coolify, de progression Komic ou de lecture Kavita réelle. |

Les mesures correspondent à différentes étapes de la branche. Les suites ciblées ne s’ajoutent pas aux résultats des suites complètes. La référence historique de 3 533 tests ne concerne pas le même inventaire. Les essais n’établissent pas de certification d’une édition par un éditeur.

### Fichiers modifiés par domaine

- Réseau et couvertures dans `tankarr/cover_search.py`, `tankarr/cover_routes.py`, `tankarr/existing_cover.py`, `tankarr/portable.py` et `tankarr/service.py`. Les mécanismes existants de journalisation, de ComicInfo, de restauration et de rafraîchissement sont réutilisés.
- Découpage et assemblage dans `tankarr/book_map.py`, `tankarr/models.py`, `tankarr/operator_map.py`, `tankarr/providers/suwayomi.py`, `tankarr/series_units.py`, `tankarr/assemble.py`, `tankarr/assembly_batch.py` et `tankarr/assembly_provenance.py`.
- File et publication dans `tankarr/publication.py`, `tankarr/app.py`, `tankarr/database.py`, `tankarr/config.py`, `.env.sample` et `docker-compose.yml`. Les tables additives `book_event` et `reader_file` et leurs déclencheurs s’installent à l’initialisation. Les préférences sont enregistrées dans la table des réglages.
- Interface dans `frontend/src/components/{ChapterMapEditor,PortableCovers,PublicationControls,SeriesUnitGroups}.tsx`, `frontend/src/pages/{SeriesPage,SettingsPage}.tsx`, `frontend/src/types.ts` et `frontend/src/styles.css`.
- Tests dans `tests/test_{book_map,cover_network,portable,publication,suwayomi}.py`, `frontend/src/components/{ChapterMapEditor,SeriesUnitGroups}.test.tsx` et `frontend/e2e/mobile.spec.ts`.
- Guides dans `README.md`, `docs/configuration.md`, `docs/{cartes-portables,catalogues-phase-3,coolify-portable,phase-3,portable-covers}.fr.md` et `docs/examples/exact-book-map.json`.
