# Référentiel RGESN

Génération d'un tableau statique du référentiel général d'écoconception des services numériques.

## Publication avec GitHub Pages

Le workflow GitHub Actions génère `site/index.html`, le publie à chaque envoi
sur la branche `master`, et le régénère chaque lundi à 06:00 UTC.

Après avoir créé le dépôt GitHub et envoyé ces fichiers sur `master`, activez
**Settings → Pages → Build and deployment → Source: GitHub Actions**. Le lien
de publication apparaît ensuite dans l'exécution du workflow
« Publier le référentiel RGESN ».

## Génération locale

```bash
python3 -m pip install --requirement requirements.txt
python3 scrap.py --output site/index.html
```
