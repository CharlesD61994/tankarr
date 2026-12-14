# Audit de Tankarr Portable Covers, phase 2

L’audit compare la première implémentation `8d5cc6f` au socle `1f4577c` et aux correctifs de la branche `feature/portable-covers`. Le moteur d’acquisition et le [rapport sur les traductions](official-translations.fr.md) sont conservés.

## Constats et correctifs

| Constat de départ | Modification | Vérification |
|---|---|---|
| Le filtre exigeait déjà l’ISBN et ne validait que le standard. La recherche Open Library mélangeait résultats d’œuvre et choix d’image. | Notices d’édition individuelles, ISBN-13 contrôlé, recoupement, alias, dates et formats. Réutilisation par tome et profil. | Deux fournisseurs simulés, éditeur contradictoire, homonymes de format, mauvais numéros, langues, dates et clés de contrôle. |
| Les images absentes ou trop petites pouvaient masquer un second ISBN. | Valider les références avant de classer les images. Conserver les preuves sans image. | Conflit sans image et nouvel accès après redémarrage. |
| La seule indisponibilité de Tesseract, les aplats ou les proportions pouvaient exclure une illustration. | Séparer avertissements et défauts bloquants. Garder la priorité à l’édition. | Image minimaliste, image uniforme, seuils et incohérences visuelles. |
| La recherche pouvait s’étendre à des liens non fiables ou consommer des ressources disproportionnées si de nouveaux fournisseurs étaient ajoutés. | Autoriser explicitement les hôtes, contrôler les clés de notices, refuser les redirections, plafonner les réponses, les images et le cache. | URLs et identifiants hostiles, redirection, pause HTTP 429, fournisseur indisponible. |
| La reprise de lot ne survivait pas au redémarrage, effaçait le cache global et ne couvrait pas l’assemblage. | Planification SQLite bornée avec relecture du livre et des options. Séparation entre absence et décision humaine. | Reprise après fermeture des connexions, délai minimal et nombre maximal de tentatives. |
| Le remplacement pouvait laisser un CBZ nouveau et un ancien SHA après coupure. Les liens de secours n’étaient pas rattachés au livre. | Journal durable, contrôles d’identité, liens de sauvegarde, décision atomique dans SQLite, récupération avant réorganisation. | Interruption simulée des deux côtés du commit, JPG associé, reprise répétée et fichier externe inattendu. |
| La publication des métadonnées pouvait perdre le verrou sur annulation ou changer le SHA sans conserver la preuve d’intégration. | Attente du thread d’écriture sous verrou, journal pour les livres marqués, conservation du lien entre preuve et nouvelle empreinte. | Intégrations concurrentes avec actualisation et contrôle du SHA final. |
| Des types FrontCover pouvaient se cumuler. Deux noms de page zéro pouvaient se trier différemment suivant le lecteur. | Déplacer temporairement le type original et le restituer. Refuser la collision et les index invalides. | Signet XML, type, compte, ordre, CRC, absence de doublon et restauration. |
| Deux images originales différentes pouvaient générer la même affiche normalisée. | Nommer les nouveaux originaux par leur propre SHA-256 et contrôler le fichier lors de sa réutilisation. | Deux sources donnant le même JPG, modification de l’original, signet de lecture aller-retour. |
| Le résultat d’assemblage indiquait encore le nombre de pages avant insertion. Une deuxième synchronisation pouvait brouiller le statut local. | Mettre à jour les deux compteurs et limiter la notification du chemin au scan final. | Tests d’assemblage local, manuel, automatique, lot et déporté, avec et sans image. |
| L’interface n’expliquait pas l’origine de l’ISBN et ne distinguait pas clairement l’état du fichier. | Indicateurs par tome, accès direct, paramètres de relance, intégration à l’import. Correction d’une collision de clés React repérée pendant les essais. | React et scénario Chromium à 390 puis 360 px de largeur. |

## Portée des mesures

Sur la machine Cloud, l’image Docker Linux amd64 construite avec BuildKit occupait 1 602 705 600 octets selon Docker. Un conteneur isolé sans réseau a répondu à la page d’accueil, à la santé et à la disponibilité. Le processus Tankarr sous UID 1000 occupait environ 104 Mio de mémoire résidente au repos, bibliothèque vide. Les compteurs globaux du démon rootless ne permettaient pas d’isoler la consommation CPU de l’application.

Dans cette image, un processus Python séparé a manipulé un CBZ synthétique de 96 692 897 octets contenant 180 images et un XML. La couverture JPEG de 1600 × 2400 a été ajoutée en 0,53 s, réintégrée en 0,47 s puis retirée en 0,35 s. Comptages 181, 181 puis 180. Les CRC, les octets des 180 images, les notes et le SHA du fichier ont été contrôlés à chaque étape. Pic de mémoire résidente du processus inférieur à 80 Mio. Mesure ponctuelle du traitement local avec un rappel de test, sans catalogue, OCR distant, SQLite ni synchronisation de lecteur. Les transactions sont exercées séparément dans les tests Python. Ces mesures ne prédisent pas les performances du VPS.

Une seconde construction a utilisé les fichiers de `git archive origin/feature/portable-covers` après récupération du commit `ebccbd1` depuis le fork. Le premier essai sans la chaîne de confiance du proxy Cloud échouait à la vérification TLS de PyPI. Le secret BuildKit facultatif `build_ca` a permis la vérification TLS de pip et npm, sans ajouter le certificat à l’image. Les deux constructions réussies ont utilisé ce montage. Coolify lui-même n’a pas été lancé.

Sur la seconde image, un volume synthétique de deux pages a été inscrit dans une bibliothèque de test. L’API authentifiée a enregistré un profil et un délai de relance de 36 h, reçu un JPEG de 1200 × 1800 puis intégré ses octets d’origine. Après redémarrage du conteneur, le profil, le délai, la page ajoutée et l’empreinte étaient toujours présents. La restauration par API a ramené le livre de trois à deux pages, avec un SHA-256 conforme à SQLite. Aucune bibliothèque existante n’a été montée.

Les [22 essais publics](portable-covers-essais.fr.md) ont été bloqués au proxy avant le retour des catalogues. Aucune statistique de disponibilité de couvertures anglaises ne peut en être déduite. Les résultats de recherche positifs des tests proviennent de données simulées. Aucun chapitre réel téléchargé. Aucune validation sur un serveur Komga, dans Komic, dans Kavita ni sur iPhone physique. La reprise est testée par injection d’erreurs et réouverture de la base, sans coupure électrique d’un VPS.

**Avis de mise en service.** Commencer par une copie privée sur [Coolify](coolify-portable.fr.md). Vérifier le réseau puis comparer les ISBN et les images aux fiches éditeurs d’au moins une édition standard et une édition spéciale. Confirmer le scan, les signets et la restauration dans les lecteurs avant tout déploiement généralisé. Une fiche bibliographique n’accorde pas de droits d’utilisation de l’image.

## Résultats du dernier passage

| Contrôle | Résultat |
|---|---|
| Python 3.13, pytest, avec écriture autorisée dans /var/tmp pour les sauvegardes | 3 346 réussis, 204 avertissements de dépréciation |
| Vitest avec Node 22 | 201 réussis dans 36 fichiers |
| Playwright avec Chromium, racine et sous-chemin | 48 réussis, dont le dialogue de couverture sur écran étroit avec réponses API simulées |
| Ruff, format, compilation TypeScript et Vite, contrôle i18n, validation de la configuration Compose | Réussis |
| Image Docker et API avec bibliothèque synthétique | Construction et démarrage réussis avec les conditions décrites ci-dessus |

Total de **3 595 tests réussis**, aucun échec. Les 58 tests Python de couverture et de portabilité sont inclus dans ce total. Les essais publics et les contrôles manuels Docker ne sont pas comptés. Les 3 533 tests du socle précédaient la phase 1. L’écart de 62 correspond aux ajouts cumulés des deux phases.
