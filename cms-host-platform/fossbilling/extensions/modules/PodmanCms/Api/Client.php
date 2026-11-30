<?php

/**
 * API client du module PodmanCms : proxy authentifié vers le Control Plane
 * avec une clé scope=client (allowed_tenant_id = tenant du service FOSSBilling).
 * Le navigateur ne voit jamais la clé globale scope=billing.
 */

class PodmanCms_Api_Client extends Api_Handler
{
    private function call(string $method, string $path, ?array $body = null): array
    {
        $client = $this->getClient();
        $account = $this->getService($client);
        $tenant = (string)$account->getUsername();

        $cfg  = $this->di['config'];
        $base = rtrim((string)($cfg['podman_cms']['api_url'] ?? 'https://api.' . ($cfg['url'] ?? '')), '/');
        $key  = (string)($cfg['podman_cms']['client_key'] ?? '');

        $ch = curl_init($base . '/api/v1' . str_replace('{tenant}', $tenant, $path));
        curl_setopt_array($ch, [
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_CUSTOMREQUEST  => $method,
            CURLOPT_HTTPHEADER     => [
                'Authorization: Bearer ' . $key,
                'Content-Type: application/json',
            ],
            CURLOPT_TIMEOUT        => 60,
        ]);
        if ($body !== null) {
            curl_setopt($ch, CURLOPT_POSTFIELDS, json_encode($body));
        }
        $raw  = curl_exec($ch);
        $code = curl_getinfo($ch, CURLINFO_HTTP_CODE);
        curl_close($ch);
        if ($raw === false || $code >= 400) {
            throw new Exception('Control Plane: HTTP ' . $code, $code >= 400 ? $code : 500);
        }
        return json_decode((string)$raw, true) ?: [];
    }

    private function getService(Client $client): Account
    {
        $service = $this->di['db']->getExistingModelById('Account', (int)$this->getRequest()->get('id'));
        if (!$service || $service->client_id != $client->id) {
            throw new Exception('Service introuvable', 404);
        }
        return $service;
    }

    /** Fiche service : URL, identifiants, jauges RAM/disque en direct. */
    public function get_service(): array
    {
        $client = $this->getClient();
        $account = $this->getService($client);
        $tenant  = (string)$account->getUsername();
        return array_merge(
            $this->call('GET', '/tenants/{tenant}'),
            ['metrics' => $this->call('GET', '/tenants/{tenant}/metrics')]
        );
    }

    /** Liste des domaines attachés. */
    public function get_domains(): array
    {
        $this->getClient();
        return $this->call('GET', '/tenants/{tenant}/domains');
    }

    /** Attache/vérifie un domaine personnalisé. */
    public function post_domain(): array
    {
        $this->getClient();
        $hostname = (string)$this->getRequest()->get('hostname', '');
        return $this->call('POST', '/tenants/{tenant}/domains', [
            'hostname'        => $hostname,
            'set_as_primary'  => (bool)$this->getRequest()->get('set_as_primary', false),
        ]);
    }

    /** Supprime un domaine personnalisé. */
    public function delete_domain(): array
    {
        $this->getClient();
        $id = (int)$this->getRequest()->get('domain_id');
        return $this->call('DELETE', '/tenants/{tenant}/domains/' . $id);
    }

    /** Déclenche une sauvegarde manuelle. */
    public function post_backup(): array
    {
        $this->getClient();
        return $this->call('POST', '/tenants/{tenant}/backups', null);
    }

    /** Historique des snapshots. */
    public function get_backups(): array
    {
        $this->getClient();
        return $this->call('GET', '/tenants/{tenant}/backups');
    }
}
