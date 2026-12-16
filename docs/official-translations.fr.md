# Traductions anglaises et provenance

## Conclusion

Le connecteur Suwayomi actuel ne permet pas de certifier, chapitre par chapitre, qui a traduit le texte et quels droits de redistribution ont été accordés. Une couverture anglaise ou un ISBN identifie au mieux une édition de référence. Le contenu assemblé garde sa provenance. Aucun changement du moteur d’acquisition n’est inclus.

## Données reçues

Dans `tankarr/providers/suwayomi.py`, la requête GraphQL de chapitres demande notamment `scanlator`. La méthode `_parse_chapter` place cette chaîne facultative dans `groups`. Elle conserve `realUrl` dans `source_url`, la date, le nombre de pages, le numéro et le titre du chapitre. Elle construit `source_key` et `source_name` à partir de l’extension source. La langue vient du contexte d’appel. Un numéro de tome peut être déduit du nom. Aucun de ces champs ne contient une attestation de licence ou une preuve de traduction humaine.

Dans `tankarr/source_ranking.py`, `explicit_rank` attribue une position aux candidats pour les nouveautés ou le rattrapage. Les noms peuvent correspondre par préfixe. Un autre candidat peut être retenu. Un nom de groupe « Official » peut être recopié par un agrégateur.

## Filtrage strict envisageable

1. Configurer explicitement les connecteurs autorisés et les conditions d’accès par éditeur, territoire, période et usage. Distinguer lecture en ligne, téléchargement et redistribution. Une autorisation de lecture seule ne suffit pas pour créer un CBZ.
2. Exiger pour chaque chapitre un identifiant et une langue vérifiables auprès d’une source autorisée, une correspondance exacte avec la publication anglaise et une justification des droits pour l’usage demandé. Enregistrer source, date de contrôle et portée. Classer toute preuve absente ou contradictoire en attente.
3. Appliquer cette décision avant le classement, puis la revérifier à l’exécution, aux remplacements, aux relances et à l’assemblage de chapitres existants. En mode strict, conserver un chapitre manquant si aucun candidat ne passe. Exclure les traductions communautaires et les traitements automatiques, même en secours.
4. Tester les homonymes, changements de source, retraits de droits et chapitres mixtes. Sans données vérifiables, conserver une validation humaine documentée ou bloquer le chapitre. Respecter les mécanismes d’accès des plateformes.

En attendant, laisser la traduction automatique désactivée et contrôler manuellement la provenance avant acquisition. La priorité des sources seule ne garantit pas ce comportement.
