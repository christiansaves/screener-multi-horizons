#!/bin/bash
# Double-cliquez sur ce fichier pour lancer le screener (Mac).
cd "$(dirname "$0")" || exit 1
clear
echo "============================================"
echo "  Screener multi-horizons"
echo "============================================"
echo
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  echo "Première utilisation : installation de « uv », l'outil qui installe"
  echo "Python et les bibliothèques nécessaires (1 à 2 minutes, une seule fois)."
  echo
  if ! curl -LsSf https://astral.sh/uv/install.sh | sh; then
    echo
    echo "L'installation a échoué. Vérifiez votre connexion internet puis relancez."
    read -r -n 1 -p "Appuyez sur une touche pour fermer."
    exit 1
  fi
  export PATH="$HOME/.local/bin:$PATH"
fi

echo
echo "Démarrage… la page s'ouvrira dans votre navigateur."
echo "Laissez cette fenêtre ouverte pendant l'utilisation ; fermez-la pour arrêter le screener."
echo

# Ouvre le navigateur quelques secondes après le démarrage du serveur
( sleep 6; open "http://localhost:8501" ) &

uv run --quiet --python 3.12 --with-requirements requirements.txt \
  streamlit run app.py --server.headless true --server.port 8501 --browser.gatherUsageStats false

echo
read -r -n 1 -p "Le screener s'est arrêté. Appuyez sur une touche pour fermer."
