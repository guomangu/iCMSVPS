<?php

/**
 * Connecteur de provisioning FOSSBilling -> Control Plane cms-host-platform.
 *
 * Emplacement conforme à la convention FOSSBilling :
 *   library/Server/Manager/PodmanCms.php
 * (le module espace client vit dans modules/PodmanCms/).
 *
 * Mapping :
 *   testConnection()          -> GET  /api/v1/nodes
 *   createAccount()           -> POST /api/v1/tenants
 *   suspendAccount()          -> POST /api/v1/tenants/{id}/suspend
 *   unsuspendAccount()        -> POST /api/v1/tenants/{id}/unsuspend
 *   cancelAccount()           -> DELETE /api/v1/tenants/{id}?final_backup=true
 *   changeAccountPackage()    -> PATCH /api/v1/tenants/{id}/resources
 *   changeAccountPassword()   -> POST /api/v1/tenants/{id}/admin-password
 */

class Server_Manager_PodmanCms extends Server_Manager
{
    private string $apiBase;
    private string $apiKey;

    public function init(): void
    {
        $config = $this->server->getServerValues();
        $this->apiBase = rtrim((string)($config['api_url'] ?? 'https://api.' . ($_ENV['ROOT_DOMAIN'] ?? 'example.com')), '/');
        $this->apiKey = (string)($config['api_key'] ?? ($_ENV['FOSSBILLING_API_KEY'] ?? ''));
    }

    private function call(string $method, string $path, ?array $body = null): array
    {
        $ch = curl_init($this->apiBase . '/api/v1' . $path);
        curl_setopt_array($ch, [
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_CUSTOMREQUEST  => $method,
            CURLOPT_HTTPHEADER     => [
                'Authorization: Bearer ' . $this->apiKey,
                'Content-Type: application/json',
            ],
            CURLOPT_TIMEOUT        => 120,
        ]);
        if ($body !== null) {
            curl_setopt($ch, CURLOPT_POSTFIELDS, json_encode($body));
        }
        $raw  = curl_exec($ch);
        $code = curl_getinfo($ch, CURLINFO_HTTP_CODE);
        curl_close($ch);
        if ($raw === false || $code >= 400) {
            throw new Server_Manager_Exception('Control Plane: HTTP ' . $code . ' ' . $raw, $code);
        }
        return json_decode((string)$raw, true) ?: [];
    }

    private function tenantId(Account $account): string
    {
        return (string)($account->getUsername() ?: $account->getId());
    }

    public function testConnection(): bool
    {
        $this->call('GET', '/nodes');
        return true;
    }

    public function createAccount(Account $account): bool
    {
        $pkg = $account->getPackage();
        $this->call('POST', '/tenants', [
            'slug'               => $this->tenantId($account),
            'cms_type'           => $pkg->getConfigValue('cms_type', 'wordpress'),
            'cpu_quota_percent'  => (int)$pkg->getConfigValue('cpu_quota_percent', 100),
            'memory_max_mb'      => (int)$pkg->getConfigValue('memory_max_mb', 1024),
            'disk_quota_gb'      => (int)$pkg->getConfigValue('disk_quota_gb', 10),
        ]);
        return true;
    }

    public function suspendAccount(Account $account): bool
    {
        $this->call('POST', '/tenants/' . $this->tenantId($account) . '/suspend', ['reason' => 'facturation']);
        return true;
    }

    public function unsuspendAccount(Account $account): bool
    {
        $this->call('POST', '/tenants/' . $this->tenantId($account) . '/unsuspend');
        return true;
    }

    public function cancelAccount(Account $account): bool
    {
        $this->call('DELETE', '/tenants/' . $this->tenantId($account) . '?final_backup=true');
        return true;
    }

    public function changeAccountPackage(Account $account, Package $new): bool
    {
        $this->call('PATCH', '/tenants/' . $this->tenantId($account) . '/resources', [
            'cpu_quota_percent' => (int)$new->getConfigValue('cpu_quota_percent'),
            'memory_max_mb'     => (int)$new->getConfigValue('memory_max_mb'),
            'disk_quota_gb'     => (int)$new->getConfigValue('disk_quota_gb'),
        ]);
        return true;
    }

    public function changeAccountPassword(Account $account, string $newPassword): bool
    {
        $this->call('POST', '/tenants/' . $this->tenantId($account) . '/admin-password', [
            'new_password' => $newPassword,
        ]);
        return true;
    }
}
