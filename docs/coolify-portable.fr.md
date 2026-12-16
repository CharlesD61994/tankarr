# Déployer Tankarr Portable Covers avec Coolify

Utiliser une instance de test avec des copies privées des données. Les paramètres de couverture sont communs aux séries sauf le profil d’édition et les références par tome. Un lot peut réécrire de nombreux livres. Ne partager aucun volume en écriture entre deux instances de Tankarr.

Pour une installation existante avec une bibliothèque de lecture séparée, suivre en priorité la [procédure de phase 3](phase-3.fr.md). Autoriser aussi les chemins de couvertures Internet Archive décrits dans cette procédure.

## 1. Préparer le stockage Linux

Sur le VPS, vérifier les identifiants numériques du compte de service et du groupe qui lit les BD avec `id`. Exemple pour de **nouveaux** répertoires et un compte 1000:1000, à adapter sur le serveur.

```sh
sudo install -d -o 1000 -g 1000 -m 0750 /srv/tankarr-test/{config,library,import}
df -h /srv/tankarr-test
df -i /srv/tankarr-test
```

Monter les répertoires comme stockages persistants de type **Bind Mount**.

| Source sur le VPS | Destination | Accès |
|---|---|---|
| /srv/tankarr-test/config | /config | Lecture et écriture privées, SQLite, clés, images et configuration |
| /srv/tankarr-test/library | /library | Lecture, création, liens physiques, renommage et suppression pour Tankarr |
| /srv/tankarr-test/import | /import | Facultatif pour les imports locaux, selon la politique de déplacement |
| Dossiers existants des clients de téléchargement | /downloads et /usenet | Seulement si ces intégrations sont utilisées, chemins cohérents entre conteneurs |

Préférer ext4 ou XFS local. Ne pas mettre SQLite sur un partage réseau. Le script de démarrage ajuste le propriétaire de /config lorsqu’il démarre comme root, mais pas celui des livres. Conserver les deux fichiers cachés `.tankarr-library-id` pour une restauration. Si leur identité diverge, contrôler les montages avant de relancer. Ne pas les effacer pour forcer le démarrage.

## 2. Construire sur Coolify depuis GitHub

1. Dans le projet Coolify, ajouter une **Application** GitHub, publique ou via l’application GitHub autorisée sur le fork privé. Sélectionner **CharlesD61994/tankarr**, branche **feature/portable-covers**. Vérifier le SHA attendu dans les journaux de construction. Pour le premier essai désactiver le déploiement automatique à chaque push.
2. Choisir **Dockerfile** comme mode de construction. Racine du dépôt comme répertoire de base et contexte, fichier `/Dockerfile` à la racine. Garder la commande de démarrage et l’entrypoint fournis. Aucun artefact compilé localement à envoyer. L’argument de construction facultatif `TANKARR_COMMIT` permet d’afficher un SHA fixé dans System.
3. Autoriser depuis le constructeur les images Docker Hub Node, Eclipse Temurin et Python, les dépôts Debian, npm et PyPI. Le Dockerfile compile React/TypeScript avec Node 26, installe Python 3.14, Java 25, Tesseract et ses langues, Poppler, libarchive, unar, les polices et tini. Aucune base SQL externe. Laisser /tmp et /var/tmp accessibles en écriture.
4. Configurer le port HTTP interne **8787**, sans publication directe sur Internet. Dans Coolify, associer un domaine HTTPS avec le proxy inverse vers ce port. Utiliser de préférence la racine du domaine. Conserver l’authentification locale et des secrets longs. Garder une seule réplique et éviter un déploiement avec chevauchement des conteneurs. Arrêter l’ancien conteneur avant d’attacher ses volumes à une autre version.
5. Ajouter les montages et les variables ci-dessous, puis déployer. Vérifier l’état du conteneur et les journaux sans diffuser les identifiants. Le Dockerfile teste `GET /api/ready` toutes les 30 s, délai maximal 5 s, démarrage 20 s, trois échecs tolérés. Si Coolify impose son propre contrôle, reprendre cette route et augmenter la période de démarrage pour une grosse bibliothèque. `/api/health` confirme seulement que le serveur répond. Vérifier les deux depuis le terminal du conteneur avec `curl -fsS http://127.0.0.1:8787/api/ready` puis `curl -fsS http://127.0.0.1:8787/api/health`.

Le Dockerfile utilise BuildKit. Sur un constructeur ordinaire, il utilise les autorités de certification intégrées. Si un proxy d’entreprise signe les connexions HTTPS, fournir le trousseau PEM approuvé comme secret **de construction** BuildKit nommé `build_ca` (équivalent Docker de `--secret id=build_ca,src=/chemin/ca-bundle.pem`). Il est monté uniquement pendant les installations npm et pip. Ne placer ni clé privée ni certificat dans le dépôt. Ce montage n’accorde aucun accès réseau supplémentaire à l’application.

## 3. Variables d’exécution

Exemple pour le premier démarrage avec le lecteur intégré. Saisir séparément **TANKARR_AUTH_USERNAME** et **TANKARR_AUTH_PASSWORD** comme secrets d’exécution dans Coolify, jamais comme arguments de construction. Adapter les UID et GID non nuls. Avec UMASK 027, donner au lecteur le groupe ou les ACL nécessaires. Les paramètres déjà enregistrés dans l’interface peuvent remplacer les valeurs initiales.

```dotenv
PUID=1000
PGID=1000
UMASK=027
TANKARR_HOST=0.0.0.0
TANKARR_PORT=8787
TANKARR_DATA_DIR=/config
TANKARR_LIBRARY_DIR=/library
TANKARR_IMPORT_DIR=/import
TANKARR_AUTH_METHOD=forms
TANKARR_AUTH_REQUIRED_FOR_LOCAL=true
TANKARR_READER_KIND=tankarr
TANKARR_KOMGA_LINK_ENABLED=false
TANKARR_SUWAYOMI_ENABLED=false
TANKARR_ASSEMBLE_BOOKS_AUTOMATICALLY=false
```

**Suwayomi.** Pour une instance déjà disponible sur le même réseau privé Docker, définir `TANKARR_SUWAYOMI_ENABLED=true`, `TANKARR_SUWAYOMI_MODE=external`, `TANKARR_SUWAYOMI_URL=http://suwayomi:4567` en adaptant l’alias réseau, `TANKARR_SUWAYOMI_LANGUAGE=en` et, si requis, les secrets `TANKARR_SUWAYOMI_USERNAME` et `TANKARR_SUWAYOMI_PASSWORD`. Sinon choisir `managed` avec le Java fourni et vérifier l’accès aux téléchargements officiels du serveur. Configurer uniquement les extensions et sources autorisées. Le port 4567 ne nécessite pas d’exposition publique. Le service de couvertures peut fonctionner sans Suwayomi.

**Komga et Komic.** Monter la même copie de bibliothèque dans Komga, de préférence en lecture seule, et créer une bibliothèque de test distincte. Raccorder les deux applications au même réseau privé. Configurer `TANKARR_READER_KIND=komga`, `TANKARR_KOMGA_LINK_ENABLED=true`, `TANKARR_KOMGA_URL` avec l’URL HTTPS joignable sur l’iPhone, `TANKARR_KOMGA_INTERNAL_URL=http://komga:25600` selon l’alias, `TANKARR_KOMGA_LIBRARY_ID` avec l’identifiant exact, `TANKARR_KOMGA_AUTH_METHOD=api_key` et le secret `TANKARR_KOMGA_API_KEY`. Vérifier la connexion, lancer une analyse puis une actualisation des métadonnées. Dans Komic, actualiser le serveur et contrôler le premier écran, le nombre de pages et un signet déjà présent. Si une affiche est épinglée côté Komga, vérifier son choix ou son cache depuis l’interface de Komga. Ne jamais ouvrir ni modifier sa base depuis Tankarr.

## 4. Activer et valider les couvertures

Autoriser en HTTPS sortant www.googleapis.com, books.google.com, books.googleusercontent.com, openlibrary.org et covers.openlibrary.org. Suivre le [guide des couvertures](portable-covers.fr.md). Sur une seule série test, valider le titre, l’éditeur et le format, garder les deux catalogues et tester d’abord un choix manuel sans lot. Activer ensuite les trois options de recherche automatique, application à l’assemblage et intégration au CBZ. Activer les relances si souhaité. Enfin, pour que Tankarr assemble lui-même les tomes complets, activer le réglage d’assemblage dans l’interface ou initialiser `TANKARR_ASSEMBLE_BOOKS_AUTOMATICALLY=true`. Les réglages de couverture sont conservés dans SQLite.

Contrôler un CBZ sur le VPS avec `unzip -t livre.cbz`, `unzip -Z1 livre.cbz`, `unzip -p livre.cbz ComicInfo.xml` et `sha256sum livre.cbz`. Vérifier la première image et les notes sans JPG externe dans une copie isolée. Tester une seconde intégration, une mise à jour des métadonnées, la restauration et le redémarrage. Activer les lots seulement après ces contrôles.

**Capacité.** Commencer avec 2 vCPU et 4 Gio de RAM disponibles pour un essai isolé, à ajuster avec `docker stats`. Il s’agit d’un dimensionnement de départ, pas d’une mesure du VPS. Prévoir une marge distincte pour la construction, Komga et Java. Ne pas faire coïncider gros lots, compilation et indexation. Surveiller l’espace avec `df -h` et `du -sh /srv/tankarr-test/*`. Compter le tome en préparation, une copie de réécriture dans la bibliothèque, les chapitres à la corbeille, les images originales non purgées et les sauvegardes. Le cache réseau ne borne pas la mémoire des pixels décodés ni celle de l’OCR.

## 5. Sauvegarde, retour en arrière et mises à jour

Suspendre téléchargements, lots et analyses. Arrêter Tankarr. Sauvegarder les secrets Coolify à part et noter l’image et le SHA en cours. Utiliser une destination privée hors de l’arborescence, puis copier la sauvegarde hors du VPS. Exemple dans un shell disposant des droits de lecture sur les volumes.

```sh
set -eu
umask 077
backup="/srv/backups/tankarr-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$backup"
cd "$backup"
tar -C /srv/tankarr-test -cpf config.tar config
tar -C /srv/tankarr-test -cpf library.tar library
sha256sum config.tar library.tar > SHA256SUMS
sha256sum -c SHA256SUMS
```

Une sauvegarde SQLite seule ne restaure ni les CBZ ni les originaux. Pour revenir en arrière, arrêter Tankarr, garder les données actuelles à part et, depuis la sauvegarde, restaurer dans une destination neuve. Adapter le chemin avant usage.

```sh
set -eu
sha256sum -c SHA256SUMS
mkdir /srv/tankarr-restore
tar -C /srv/tankarr-restore -xpf config.tar
tar -C /srv/tankarr-restore -xpf library.tar
```

Rattacher ces deux dossiers aux mêmes chemins internes dans Coolify, rétablir la version et les secrets correspondants, vérifier les permissions et la disponibilité avant de relancer les automatismes. Les modifications postérieures à la sauvegarde restent uniquement dans la copie mise à part.

Pour intégrer l’amont, créer une branche de test depuis `feature/portable-covers` dans le fork. Y intégrer `Renzodef/tankarr:main` après examen des changements, notamment les migrations SQLite, la publication CBZ et les API lecteurs. Exécuter les suites et tester l’image sur une copie. Ouvrir une PR vers **feature/portable-covers** dans le fork. Après revue, redéployer la révision retenue dans Coolify. Un nouveau déploiement seul ne synchronise pas l’amont.
