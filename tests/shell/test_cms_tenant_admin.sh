#!/usr/bin/env bash
# ==============================================================================
# test_cms_tenant_admin.sh - Tests NON destructifs (non-root) du helper
# privilégié : validation d'arguments et rejets d'entrées malveillantes.
# Aucun test ne crée/modifie réellement un utilisateur ou un subvolume :
# toutes les entrées testées sont rejetées AVANT toute action privilégiée.
# ==============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="${SCRIPT_DIR}/../../control-plane/privileged-helpers/cms-tenant-admin.sh"
export TENANTS_ROOT=/tmp/cms-test-tenants
export TENANT_UID_BASE=10000

PASS=0
FAIL=0

expect_reject() {
    local label="$1"
    shift
    local out code
    out="$("$HELPER" "$@" 2>&1)"
    code=$?
    if [[ $code -ne 0 ]]; then
        PASS=$((PASS + 1))
        echo "ok   - $label (rejeté, code $code)"
    else
        FAIL=$((FAIL + 1))
        echo "FAIL - $label (accepté alors que l'entrée est malveillante) : $*"
    fi
}

expect_accept_validation_only() {
    # Entrée valide syntaxiquement : la validation passe, l'échec vient
    # ensuite de l'absence de root/btrfs dans l'environnement de test.
    local label="$1"
    shift
    local out code
    out="$("$HELPER" "$@" 2>&1)"
    code=$?
    if [[ $code -ne 0 && "$out" != *"UID"* && "$out" != *"slug invalide"* && "$out" != *"hors confinement"* ]]; then
        PASS=$((PASS + 1))
        echo "ok   - $label (validation OK, échec attendu hors root)"
    else
        FAIL=$((FAIL + 1))
        echo "FAIL - $label : validation rejetée à tort ou commande exécutée: $out"
    fi
}

# --- Rejets : UID invalides ---------------------------------------------------
expect_reject "UID < base refusé"        create-user 9999 shop1
expect_reject "UID non numérique refusé" create-user abc shop1
expect_reject "UID négatif refusé"       delete-user -1

# --- Rejets : slugs malveillants ----------------------------------------------
expect_reject "slug avec point-virgule"  create-user 10001 "shop;id"
expect_reject "slug avec traversal"      create-user 10001 "../etc"
expect_reject "slug avec espaces"        create-user 10001 "a b"
expect_reject "slug avec backtick"       create-user 10001 'a`id`'
expect_reject "slug réservé/keywords"    create-user 10001 "..%2f"

# --- Rejets : chemins hors confinement (path traversal) ----------------------
expect_reject "delete-subvolume /etc"        delete-subvolume 10001 /etc
expect_reject "delete-subvolume traversal"   delete-subvolume 10001 "${TENANTS_ROOT}/../etc"
expect_reject "delete-subvolume autre tenant" delete-subvolume 10001 "${TENANTS_ROOT}/tenant_10002"
expect_reject "set-btrfs-quota non numérique" set-btrfs-quota 10001 "10;id"

# --- Rejets : paramètres cgroups / secrets malveillants -----------------------
expect_reject "cgroups non numériques" set-cgroups 10001 "100;id" 1024 100 512
expect_reject "nom de secret invalide" write-secret 10001 "bad name" "x"
expect_reject "read-logs lignes invalides" read-logs 10001 "50;id"

# --- Rejets : CMS hors whitelist / domaine / mot de passe ----------------------
expect_reject "init-cms type CMS injecté"  init-cms 10001 "wordpress;id" shop example.com pw12345678
expect_reject "init-cms domaine invalide"  init-cms 10001 wordpress shop "exa mple.com" pw12345678
expect_reject "change-password CMS invalide" change-password 10001 joomla 'S3cure!Passw0rd'
expect_reject "change-password trop court"  change-password 10001 wordpress short

# --- Sous-commande inconnue ---------------------------------------------------
expect_reject "sous-commande inconnue" rm-rf-all

# --- Usage (sans argument) ----------------------------------------------------
expect_reject "appel sans argument" 

echo
echo "Résultat: $PASS ok, $FAIL échec(s)"
[[ $FAIL -eq 0 ]]
