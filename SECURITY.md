# Politique de sécurité

## Signalement d'une vulnérabilité

Merci de **ne pas** ouvrir d'issue publique pour une vulnérabilité.

- Envoyez un e-mail au mainteneur du dépôt (`guomangu` sur GitHub) avec :
  - une description de la faille et son impact potentiel ;
  - les étapes de reproduction (PoC) si disponibles ;
  - la version / le commit concerné.
- Vous recevrez un accusé de réception sous 72 h et un correctif ou un plan
  de mitigation sera communiqué dans les meilleurs délais.

## Bonnes pratiques attendues des contributeurs

- Aucun secret (clé API, mot de passe, jeton, clé privée) ne doit être commité :
  le dépôt ne contient que des exemples vides (`.env.example`).
- Les scripts privilégiés (`control-plane/privileged-helpers/`) valident
  strictement leurs entrées (regex, `realpath` confinés, jamais de `eval`,
  `subprocess.run([...], shell=False)` côté Python).
- Les dépendances Python sont verrouillées (`uv.lock` / `requirements.lock`).
- Signalez aussi les mauvaises configurations par défaut (ports admin exposés,
  SELinux permissive, etc.).

## Surface d'attaque connue et assumée

- L'Admin API Caddy (`127.0.0.1:2019`), le Control Plane (`127.0.0.1:8000`),
  le MCP (`127.0.0.1:8001`), Backrest (`127.0.0.1:9898`) et Cockpit ne sont
  accessibles que via loopback, WireGuard ou SSH (voir `docs/ARCHITECTURE.md`).
