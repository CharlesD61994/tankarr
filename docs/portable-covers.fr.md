# Couvertures anglaises et CBZ portables

Sur la branche `feature/portable-covers`, l’automatisation est facultative et désactivée au départ. Une couverture anglaise et un ISBN identifient une édition de référence. Ils ne certifient ni le texte, ni les droits, ni la traduction des chapitres. Voir le [bilan de l’audit](audit-portable-covers.fr.md), le [rapport de provenance](official-translations.fr.md), les [essais publics](portable-covers-essais.fr.md) et le [déploiement Coolify](coolify-portable.fr.md).

Voir aussi les [changements de la phase 3](phase-3.fr.md) et les [cartes exactes pour séries en cours](cartes-portables.fr.md).

## Premier essai

1. Ouvrir **Official volume covers · English** sur la fiche de série. Choisir le format attendu. Laisser le titre vide pour employer le titre de la bibliothèque et ses alias. Si nécessaire, préciser le titre anglais et l’éditeur pour toute la série. Enregistrer avec **Save settings**.
2. Conserver Google Books et Open Library. Les contrôles sous **Global cover settings** concernent toutes les séries. Le choix d’éditeur global sert de préférence obligatoire en l’absence d’un éditeur de série. Il peut donc bloquer les autres maisons. Les catalogues reçoivent le titre et le numéro ou l’ISBN. Ne les activer que pour des usages et images autorisés.
3. Dans **Without a verified embedded cover**, toucher le numéro du tome à vérifier. Autre accès par le menu du livre **⋯ → Choose cover…**. Le livre doit être un CBZ géré unique. Les copies adoptées en lecture seule sont exclues.
4. Laisser l’ISBN vide. **Find official cover automatically** cherche une édition vérifiable. **Search and choose cover** affiche aussi les résultats incertains et les notices sans image. Ouvrir la miniature pour voir l’original. En cas d’ambiguïté, vérifier l’ISBN chez l’éditeur, puis utiliser **Copy ISBN to reference**, **Save reference** et relancer. Une saisie vide retire la référence manuelle et la découverte en cache. Les données déjà inscrites dans les métadonnées peuvent encore servir. **Select** est une dérogation manuelle pour une image, sans certification de l’édition.
5. **Embed covers directly in CBZ** commande l’intégration automatique et celle des sélections. Sans cette option, le poster est enregistré séparément. **Embed cover in CBZ** intègre l’original déjà conservé. Avec **Upload image**, cocher **Also embed the original image in the CBZ** avant **Save cover** pour enregistrer l’affiche puis intégrer son original. Si la seconde étape échoue, l’affiche peut déjà être enregistrée. Pour les anciennes affiches dépourvues d’original et les GIF ou AVIF, fournir un JPEG, PNG ou WebP fixe. Le JPG produit pour le lecteur reste une copie normalisée à 1000 × 1500 avec marges.
6. Examiner la miniature **First page**. **Keep and approve existing cover** conserve tous les octets du CBZ et enregistre une décision manuelle liée à son empreinte. Cette validation suffit pour sortir du compteur de couvertures à traiter. Elle ne constitue pas une preuve éditoriale. Si la page est déjà bonne, cette option évite une recherche réseau et tout déplacement de signet.
7. Une image identique ou très proche est comparée aux données de l’édition. Les éventuels conflits de série, langue, tome ou ISBN imposent une vérification. Une même couverture améliorée peut remplacer la première page, avec l’ancienne conservée comme entrée non lisible par les lecteurs d’images, `Tankarr.original-page`. Les autres images et leur ordre restent intacts. Éviter les outils ZIP qui effacent les commentaires ou les entrées inconnues.
8. **Restore original cover** retire la page ajoutée, rétablit les index et conserve le poster distinct. Si le lecteur doit reprendre la première page du livre, utiliser ensuite **Remove custom cover** et vérifier les choix épinglés côté lecteur. Une restauration ne revient pas sur les mises à jour bibliographiques du livre. La restauration intégrale à l’octet près nécessite une sauvegarde.

## Automatisation et limites

- Activer **Automatically find official volume covers**, **Apply during assembly** et **Embed covers directly in CBZ**. Le réglage général d’assemblage des tomes complets est indépendant. Une carte de chapitres fiable et les chapitres disponibles restent indispensables. Une recherche infructueuse laisse le CBZ assemblé intact.
- Pour l’existant, activer **Enable batch processing**, enregistrer et lancer **Find all official volume covers**. Les volumes sont traités en série pour limiter les ressources. Les choix manuels et les affiches externes modifiées restent protégés. Une sélection automatique réussie est épinglée pour résister aux actualisations. Pour la remplacer, retirer explicitement le choix ou sélectionner manuellement une autre image.
- **Retry failed volumes** cible les échecs, absences et demandes de vérification. Les dix dernières exécutions sont affichées. La liste synthétique se fonde sur le dernier enregistrement lié au SHA du livre. Le dialogue contrôle en plus la marque et les octets de la page réelle. Les volumes de la première version sans preuve enregistrée peuvent apparaître à vérifier.
- La relance automatique concerne les absences, pannes et images indisponibles ou trop petites pendant l’assemblage ou les lots. Par défaut trois relances espacées de 24 h une fois activées, de 1 à 20 tentatives et de 1 à 720 heures. Les échéances survivent au redémarrage. Au plus un tome échu par minute, si le mode d’origine est encore actif et le livre inchangé. Un ISBN contradictoire requiert une décision humaine. Un lot interrompu n’est pas lui-même repris automatiquement.
- Les clés SQLite `covers.*` conservent les préférences, les preuves, les relances et les journaux. Aucun service de base de données supplémentaire. Les répertoires d’originaux et les affiches peuvent croître avec les sélections.

## Comment la sélection est décidée

**Édition d’abord.** Les titres de la bibliothèque, de la source et des métadonnées, dont MangaBaka, alimentent la comparaison. Trois titres distincts au maximum sont interrogés par fournisseur. Le numéro doit être explicite sous la forme Vol. ou Volume. Le titre normalisé doit correspondre exactement. Un sous-titre inconnu, une plage, une boîte ou une variante non reconnue demandent un contrôle humain. Les mentions omnibus, 2-in-1 à 9-in-1, collector, spéciale et deluxe sont distinguées du format standard. Elles ne déterminent pas le découpage des chapitres. Vérifier la carte de la série, notamment pour les éditions regroupées.

La langue doit être anglaise, l’éditeur concordant, les dates connues compatibles et la clé de contrôle ISBN-13 valide. Une maison anglaise courante peut être reconnue par une liste d’alias explicites. Une maison japonaise héritée des métadonnées générales n’est pas prise pour l’éditeur d’un tome anglais. Sans référence, les deux catalogues doivent normalement confirmer le même ISBN et la même édition, sans autre ISBN admissible. Si l’éditeur anglais a été précisé, une notice unique datée peut aussi être validée par une seconde recherche indépendante du titre, effectuée par ISBN auprès du même catalogue. La provenance reste alors celle d’une seule source. Un ISBN-10 valable peut être converti en ISBN-13. Un ISBN saisi, issu des métadonnées du tome ou déjà recoupé permet une vérification auprès d’un seul fournisseur. Les fiches sans image participent aux contrôles. La découverte est mémorisée avec ses sources même si la couverture manque. Un changement de profil invalide sa réutilisation. La concordance bibliographique ne prouve pas que la photo associée est authentique.

**Image ensuite.** Les deux dimensions doivent atteindre les seuils configurés. Par défaut 800 × 1200 au minimum, 1200 × 1800 recommandé, 1600 × 2400 idéal. Les images vides, très compressées ou signalées par leurs métadonnées de filigrane sont écartées de l’automatisation. Peu de détail, proportions inhabituelles, pixels répétés et indices OCR sont des avertissements. Le texte reconnu ne prouve ni la langue ni l’authenticité. Des images admissibles visuellement trop différentes exigent une revue. À édition validée égale, priorité au palier, à la surface, au détail puis à l’ordre configuré. Les octets ne sont ni agrandis, ni recadrés, ni recompressés dans le CBZ.

**Catalogues.** [Google Books](https://developers.google.com/books/docs/v1/using) utilise les champs de volume et la plus grande image annoncée sur les hôtes autorisés. [Open Library Search](https://openlibrary.org/dev/docs/api/search) fournit des identifiants d’édition, suivis individuellement. La recherche [par ISBN](https://openlibrary.org/dev/docs/api/books) exige que la notice détaille cet ISBN. L’image [Covers](https://openlibrary.org/dev/docs/api/covers) est demandée en taille L par identifiant. Aucune couverture ou liste d’ISBN agrégée au niveau d’une œuvre n’est utilisée comme preuve. Les deux catalogues peuvent dépendre des mêmes données amont, présenter des notices incomplètes ou ne fournir qu’une miniature.

Les identifiants, alias et métadonnées de Tankarr restent utiles. Une image de série MangaBaka, AniList, Kitsu ou MyAnimeList ne relie pas l’image à un ISBN anglais précis. Les couvertures communautaires [MangaDex](https://api.mangadex.org/docs/) ne certifient pas l’éditeur. Aucune API de récupération d’originaux avec des droits adaptés n’a été confirmée ici pour VIZ Media, Kodansha, Yen Press ou Seven Seas. Leurs fiches peuvent servir à une confirmation manuelle. Aucun scraping, contournement ou nouveau connecteur d’acquisition. Pour reproduire la matrice depuis un environnement installé, lancer `.venv/bin/python tools/probe_portable_covers.py`. Ajouter `--authorized-images` uniquement si l’utilisation des images de l’échantillon est autorisée.

**Ressources et sécurité.** HTTPS vers les hôtes prévus uniquement. Quatre redirections au maximum sont permises pour les images Open Library, avec validation de chaque hôte et chemin. La pause imposée par HTTP 429 survit au redémarrage. Cache mémoire d’une heure, 64 Mio et 128 réponses au maximum. Départs espacés de 1,1 seconde, pause par hôte en cas de 429. Limites par réponse de 2 Mio pour les notices et 20 Mio pour une image, 30 mégapixels, six tentatives d’image maximum par recherche sous réserve du budget restant. Les recherches sont sérialisées. Les délais, quotas et filtres stricts peuvent limiter la couverture obtenue.

## Intégrité et lecteurs

Les commandes manuelles, les lots et le moniteur passent par `BookAssembler.assemble`. Le paquet est préparé localement ou accepté après contrôle du résultat du travailleur déporté. L’ajout intervient sur le serveur après publication et retrait des chapitres, avant le scan final. Un observateur du dossier peut voir momentanément le livre sans couverture.

L’entrée `000000.jpg`, PNG ou WebP doit précéder les images originales. Les noms ambigus sont refusés. La marque ZIP avec SHA-256 identifie la page ajoutée et mémorise les types FrontCover déplacés. Ne pas effacer les commentaires ZIP. La marque n’est pas une signature d’éditeur. Les pages originales restent dans l’ordre avec leurs octets. Le XML conserve les champs personnalisés, les notes de provenance et les signets. La première image a l’index 0 et le type FrontCover. Le SHA-256 de l’archive change. L’empreinte logique des pages de lecture exclut uniquement l’entrée marquée et vérifiée.

Avant le remplacement, le temporaire est relu, contrôlé par CRC, XML, SHA et marque. Les écritures sont synchronisées sur disque. Un journal SQLite référence les empreintes attendues et les liens de secours du CBZ et du JPG. Le nouvel état et la décision sont validés dans la même transaction. Au redémarrage, la récupération précède la réorganisation. Une version non validée est annulée, une version validée conservée. Une troisième empreinte inattendue bloque la reprise. Arrêter alors l’instance, conserver /config, les livres et tous les fichiers cachés, contrôler les montages et restaurer un instantané cohérent si nécessaire. Les anciens fichiers de secours sans journal de la phase 1 nécessitent un diagnostic manuel.

Le chemin et l’identifiant Tankarr sont conservés et le signet local est décalé d’une page. Komga reçoit les notifications habituelles. Le comportement de Komga, Komic, Kavita et des lecteurs indépendants dépend de leur ordre de tri, de leurs priorités entre affiche et première page, de leur cache et de leurs propres signets. Vérifier sur une copie. Aucune écriture directe dans leur base.


## Fournisseur éditorial facultatif : Penguin Random House (expérimental)

L'intégration utilise l'API Enhanced PRH par ISBN exact, puis le JPEG de grand
format natif du serveur d'images (sans paramètre d'agrandissement). Elle est
désactivée par défaut. Les mêmes contrôles de titre, langue, édition, ISBN et
qualité restent applicables ; aucune couverture n'est certifiée par la seule
présence d'un ISBN. L'API réelle n'a pas encore été validée avec une clé active.

1. Demander une clé personnelle sur https://developer.penguinrandomhouse.com/
   et vérifier que les modalités autorisent l'usage et la conservation souhaités.
2. Ajouter la variable secrète d'exécution `TANKARR_PRH_API_KEY` dans Coolify.
   Ne pas l'ajouter au dépôt, aux arguments de build ou aux journaux.
3. Redéployer puis choisir une combinaison de fournisseurs incluant
   Penguin Random House dans Official volume covers et enregistrer.
4. Tester un seul tome avec un ISBN vérifié avant un traitement en lot.

Sans ISBN connu, le fournisseur attend une correspondance unique issue des
autres catalogues. Sans clé, les fournisseurs historiques restent utilisables.
Les quotas, HTTPS, limites de taille et refus de redirection restent actifs.
Ne pas utiliser des clés publiques ou tierces. Une image accessible ne confère
pas de droit de redistribution.

Documentation : https://developer.penguinrandomhouse.com/docs/read/enhanced_prh_api/resources/Title
et https://developer.penguinrandomhouse.com/docs/read/enhanced_prh_api/concepts/Images .
Les flux Simon & Schuster nécessitent une autorisation adaptée : aucun scraper
n'est inclus.
