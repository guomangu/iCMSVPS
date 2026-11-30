{# Espace client PodmanCms : fiche service, jauges, domaines, backups. #}
{% set service = admin.podman_cms_get_service | default({}) %}
{% set metrics = service.metrics | default({}) %}
<div class="widget">
  <h2>{{ service.slug | default(service.tenant) }} ({{ service.cms_type | default('') }})</h2>
  <p>URL : <a href="https://{{ service.default_subdomain }}" target="_blank" rel="noopener">https://{{ service.default_subdomain }}</a></p>
  <p>Identifiant admin : {{ service.admin_username | default('admin') }} (mot de passe fourni à la commande)</p>
  {% if 'change_password' in service.capabilities | default([]) %}
  <form method="post" action="{{ 'podman_cms/change_password' | alink }}">
    <input type="password" name="new_password" placeholder="Nouveau mot de passe admin" required minlength="12">
    <button type="submit">Changer le mot de passe admin</button>
  </form>
  {% endif %}

  <h3>Consommation</h3>
  <ul>
    <li>CPU : {{ metrics.limits.cpu_quota_percent | default(0) }} % alloués</li>
    <li>RAM : {{ metrics.limits.memory_max_mb | default(0) }} Mo alloués
      (courant : {{ (metrics.usage.disk_used_gb | default(0)) }} / disque {{ metrics.limits.disk_quota_gb | default(0) }} Go)</li>
  </ul>

  <h3>Domaines personnalisés</h3>
  <form method="post" action="{{ 'podman_cms/domain' | alink }}">
    <input type="text" name="hostname" placeholder="www.mon-site.fr" required>
    <label><input type="checkbox" name="set_as_primary" value="1"> Définir comme principal</label>
    <button type="submit">Ajouter</button>
  </form>
  <p>Pointez un enregistrement <code>A</code> vers l'IP du serveur, ou un
  <code>CNAME</code> vers <code>{{ service.default_subdomain }}</code>, puis
  validez la vérification DNS.</p>

  <h3>Sauvegardes</h3>
  <form method="post" action="{{ 'podman_cms/backup' | alink }}">
    <button type="submit">Sauvegarder maintenant</button>
  </form>
  <ul>
    {% for b in admin.podman_cms_get_backups | default([]) %}
      <li>#{{ b.snapshot_id }} — {{ b.status }} — {{ b.created_at }}</li>
    {% endfor %}
  </ul>
</div>
