# Tomes publiés et chapitres récents

## Reprendre une série en cours

Le statut de publication reste celui de l’œuvre. Le choix des sources et du format à télécharger reste celui des réglages d’acquisition. Dans **Settings → General → Book management and library publication**, puis sur la fiche si nécessaire, choisir séparément la présentation et le contenu du dossier du lecteur.

| Réglage | Effet |
|---|---|
| Management → Automatic | Suit la stratégie de Tankarr et le choix explicite historique. Une carte opérateur peut ouvrir la vue hybride d’une série en cours sans choix explicite. |
| Management → Volumes | Présente les groupes de tomes, même si le manga continue. |
| Management → Chapters | Gère la série par chapitre. Les tomes physiquement présents restent accessibles. |
| Management → Volumes + latest chapters | Sépare les tomes, les nouveautés reconnues et les chapitres restant à attribuer. |
| Reader library → Volumes only | Publie les CBZ de tomes gérés. Recommandé pour les séries terminées. |
| Reader library → Volumes + latest chapters | Ajoute les nouveautés confirmées par une borne explicite. |
| Reader library → Chapters only | Publie les chapitres individuels et suspend leur assemblage automatique. Les tomes existants ne sont pas découpés. |
| Reader library → Legacy / mixed | Reprend les deux types de CBZ gérés dans la langue préférée. |

L’héritage individuel est **Inherit global setting**. Une surcharge explicite remplace le réglage global. Enregistrer avec **Save library settings**. La séparation physique nécessite le [montage et l’activation du dossier de lecture](phase-3.fr.md). Ne jamais présenter le dossier privé à Komga si les chapitres temporaires doivent être cachés.

## Cas de Berserk

1. Laisser la série en cours. Mettre les deux listes sur **Volumes + latest chapters**. Pour une première vérification, suspendre l’assemblage automatique global avant d’importer une carte.
2. Ouvrir **Set book boundaries** et exporter le brouillon avec **Export map JSON**. Vérifier qu’il s’agit bien de la carte opérateur avant de s’en servir. **Source chapter IDs and aliases** donne les identifiants locaux, les titres, les numéros source et canoniques et la disponibilité. Aucun téléchargement n’est lancé par la consultation.
3. Vérifier le sommaire de chaque tome de l’édition retenue et le rapprocher des fichiers déjà enregistrés. Suwayomi fournit surtout un nombre et un titre. Tankarr normalise les décimaux et ne peut pas reconstruire un numéro préliminaire à partir d’un flottant. Un libellé alphabétique reçu est conservé côté source. Ne pas convertir arbitrairement les seize préliminaires signalés en décimales.
4. Utiliser des identifiants stables distincts pour les préliminaires, avec un alias exact ou le `release_id` de la ligne locale. Si la source affiche deux fois la même valeur, lier chaque chapitre à une ligne différente. Un identifiant manquant ou ambigu bloque l’assemblage. Si l’index ne contient aucune ligne correspondante, il faut retrouver une source autorisée ou importer le fichier local existant et relier son identifiant. La carte ne crée aucun fichier. Laisser `confirmed` à `false` tant que le sommaire ou la correspondance reste douteux.
5. Si le sommaire de votre édition confirme l’exclusion du chapitre 83, ajouter `"excluded": ["83"]` à la définition concernée. Le fichier d’origine reste dans la bibliothèque privée. Seuls les identifiants sélectionnés participent à l’assemblage. Une édition Deluxe doit avoir sa propre carte.
6. **Import map JSON → Preview changes**. Vérifier chaque liste, les avertissements, les extrémités et les chapitres exclus. **Confirm and save boundaries** remplace la carte opérateur complète. Un changement pendant la prévisualisation invalide la confirmation. Ne jamais importer un simple extrait en remplacement d’une carte complète.
7. Dans le menu **⋯ → Assemble book**, ou via **Assemble all covered books**, choisir **Preview assembly**. Relire les chapitres, pages et noms puis **Confirm assembly**. Le serveur revérifie les fichiers sur disque et les empreintes. Les fichiers sources reconnus comme doublons prouvés sont recyclés après validation locale du tome. En l’absence de preuve, ils restent privés. Aucun besoin de retélécharger les fichiers gérés en bon état.
8. Pour le prochain tome, mettre à jour la carte complète puis déplacer `latest_after` vers sa dernière limite vérifiée. Les chapitres déjà publiés et nouvellement rattachés restent accessibles en mode hybride pendant la préparation. Une fois le tome validé dans le dossier du lecteur, les copies devenues inutiles sont mises en quarantaine.

Les contrôles réseau vers Dark Horse et les catalogues n’ont pas permis de vérifier les sommaires ou les identifiants locaux de Berserk. **Aucune carte de référence Berserk confirmée n’est fournie.** L’[exemple JSON](examples/exact-book-map.json) décrit une série fictive. Il ne doit pas être appliqué à Berserk ou à Naruto.

## Format JSON

Les anciens fichiers `{"boundaries":[{"volume":"1","first_chapter":"1"},{"volume":"2","first_chapter":"8"}]}` restent acceptés. Les bornes enregistrées avant la mise à jour restent inchangées. Pour une série en cours, vérifier particulièrement le dernier tome d’une ancienne carte avant de réactiver l’automatisation. Un nouvel enregistrement classique sans fin explicite verrouille l’assemblage du dernier tome en cours. Préférer le format étendu pour tout manga en cours.

L’objet racine contient `boundaries`. Pour l’API, envoyer le même objet avec `"mode":"replace"` sur `PUT /api/manga/{id}/chapter-map?dry_run=true`, puis remplacer la chaîne de requête par `?confirmation_snapshot=...` avec le même corps. L’interface gère les deux appels. Le format étendu est détecté par les champs supplémentaires d’une ligne. Ne pas mélanger des lignes anciennes et des lignes étendues sans compléter leurs limites.

| Champ par tome | Interprétation |
|---|---|
| `volume` | Chaîne numérique positive, ordre croissant, aucun doublon. |
| `edition` | `standard`, `omnibus`, `collector`, `deluxe` ou `special`. Une édition par carte. Vérifier également le profil Portable Covers. |
| `first_chapter`, `last_chapter` | Bornes inclusives. Les entiers manquants restent requis. Les décimaux connus de l’intervalle entrent dans le brouillon. L’export fige la liste. |
| `chapters` | Liste exacte ordonnée prioritaire sur les bornes. Une liste vide seule bloque le tome. Pour un bonus intercalé, le placer directement dans cette liste. |
| `preliminary`, `special` | Listes ajoutées avant et après `chapters`, sans répéter ces mêmes éléments dans la liste principale. |
| `id`, `aliases`, `release_id` | Chaque élément est une chaîne ou un objet avec ces champs. Identifiant local de publication prioritaire, sinon alias source ou titre exact, sinon numéro canonique. Les identifiants logiques acceptent lettres, chiffres, point, tiret et soulignement. |
| `excluded`, `outside` | Identifiants logiques exclus de la carte et de l’inférence des nouveautés. Utiliser le même ID que dans la liste, sans alias. Les sources restent gérées séparément. |
| `confirmed`, `published` | Booléens. Une définition étendue exige une confirmation explicite. Publication supposée acquise sauf `false`. Ne confirmer que des listes vérifiées. |
| `latest_after` | Mettre à `true` sur la dernière borne publiée connue. Seuls les chapitres entiers au-delà, avec une carte continue depuis le tome 1, sans blocage reconnu ni attribution contraire, peuvent être traités comme récents. |

Exemple pour une fin canonique à 700, à utiliser dans la définition complète vérifiée du tome concerné. Fixer `"last_chapter":"700"`, ajouter `"outside":["700.5"]`, et contrôler aussi toute liste `chapters` déjà présente puisqu’elle a priorité. Les chaînes `"0.1"` et `"0.10"` ont la même valeur numérique. Pour deux fichiers distincts, utiliser deux objets tels que `{"id":"opening-A","release_id":"example-1"}` et `{"id":"opening-B","release_id":"example-2"}` en remplaçant les exemples par les identifiants réels.

Le programme bloque les doublons de numéros canoniques ou de fichiers, les alias ambigus et les références inconnues. Il ne peut pas détecter à lui seul un préliminaire totalement absent des données et omis dans une liste pourtant déclarée complète. La vérification éditoriale reste indispensable. Les cartes numériques fiables continuent d’alimenter l’index classique. Les groupes complexes à identifiants textuels servent à la fiche et à l’assemblage. Leur couverture dans les anciens compteurs Wanted peut rester partielle.
