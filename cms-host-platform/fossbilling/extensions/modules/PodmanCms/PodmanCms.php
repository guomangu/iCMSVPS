<?php

/**
 * Module espace client PodmanCms : proxy sécurisé vers le Control Plane.
 * Le navigateur client ne voit JAMAIS la clé API globale (scope billing) :
 * il passe par le contrôleur backend authentifié de ce module.
 */

class PodmanCms extends Module
{
    public function getApiClient(Client $client): PodmanCms_ClientApi
    {
        return new PodmanCms_ClientApi($client);
    }

    public function toApi($ Di $di, Client $client, ?int $id): array
    {
        $account = $this->getAccount($di, $client, $id);
        return [
            'tenant'  => (string)$account->getUsername(),
            'service' => $account->getTitle(),
        ];
    }

    private function getAccount(Di $di, Client $client, ?int $id): Account
    {
        $service = $di['db']->getExistingModelById('Account', $id);
        if (!$service || $service->client_id != $client->id) {
            throw new Exception('Service introuvable', 404);
        }
        return $service;
    }
}
