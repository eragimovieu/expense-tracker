#!/usr/bin/env bash
# One-time Azure setup for the expense tracker (steps 2-7 and 9 of the A2
# deployment guide). Run it once in Azure Cloud Shell (Bash), after choosing
# the Azure for Students subscription:
#
#   az login                     # not needed in Cloud Shell
#   az account list -o table
#   az account set --subscription "<the active Azure for Students ID>"
#   curl -fsSLO https://raw.githubusercontent.com/eragimovieu/expense-tracker/<branch>/infra/setup.sh
#   bash setup.sh
#
# It is safe to run again if something fails halfway: every step checks what
# already exists. No password is printed or written to a file. The database
# passwords go straight into GitHub secrets (with the gh CLI).
# After this script, only the deploy workflow changes anything on Azure.
set -euo pipefail

REPO="eragimovieu/expense-tracker"
PROFESSORS=("amartini@faculty.ie.edu" "bserra@faculty.ie.edu")
SERVICES=(expenses budgets)

step() { printf '\n=== %s\n' "$*"; }
# Letters, digits and a dash: meets the SQL password rules and needs no URL-encoding.
new_password() { echo "Aa1-$(openssl rand -hex 16)"; }

az config set extension.use_dynamic_install=yes_without_prompt --only-show-errors >/dev/null

# --- names (A2 §7: everything starts with the prefix) ------------------------
EMAIL=$(az account show --query user.name -o tsv)
STUDENT=$(echo "${STUDENT:-${EMAIL%@*}}" | tr '[:upper:]' '[:lower:]')
PREFIX=$(echo "$STUDENT" | tr '.' '-')
RG="rg-$PREFIX"
SQL_SERVER="$PREFIX-sql"
ENV_NAME="$PREFIX-env"
IDENTITY="$PREFIX-github"
SUBSCRIPTION_ID=$(az account show --query id -o tsv)
TENANT_ID=$(az account show --query tenantId -o tsv)

step "Subscription: $(az account show --query name -o tsv) ($SUBSCRIPTION_ID)"
echo "Student: $STUDENT   prefix: $PREFIX   resource group: $RG"

# --- step 1: region ----------------------------------------------------------
mapfile -t REGIONS < <(az policy assignment list \
  --query "[].parameters.listOfAllowedLocations.value[]" -o tsv | sort -u)
if [ -z "${REGION:-}" ]; then
  [ "${#REGIONS[@]}" -gt 0 ] || { echo "No allowed regions found; run again with REGION=<region>"; exit 1; }
  REGION=${REGIONS[0]}
fi
echo "Allowed regions: ${REGIONS[*]:-unknown}   using: $REGION"

# --- step 2: providers and resource group ------------------------------------
step "Registering resource providers (can take a few minutes)"
for ns in Microsoft.App Microsoft.OperationalInsights Microsoft.Sql Microsoft.Storage Microsoft.ManagedIdentity; do
  az provider register --namespace "$ns" --wait -o none
done
az group create -n "$RG" -l "$REGION" -o none
RG_ID=$(az group show -n "$RG" --query id -o tsv)

# --- step 3: storage static website for the UI -------------------------------
step "Storage account for the UI"
BASE="$(echo "$PREFIX" | tr -d '-')ui"
STORAGE=""
for name in "$BASE" "${BASE}1" "${BASE}2" "${BASE}3"; do
  if az storage account show -n "$name" -g "$RG" -o none 2>/dev/null; then STORAGE=$name; break; fi
  if [ "$(az storage account check-name -n "$name" --query nameAvailable -o tsv)" = "true" ]; then
    az storage account create -n "$name" -g "$RG" -l "$REGION" --sku Standard_LRS \
      --kind StorageV2 --min-tls-version TLS1_2 -o none
    STORAGE=$name; break
  fi
done
[ -n "$STORAGE" ] || { echo "No free storage account name"; exit 1; }
KEY=$(az storage account keys list -n "$STORAGE" -g "$RG" --query "[0].value" -o tsv)
az storage blob service-properties update --account-name "$STORAGE" --account-key "$KEY" \
  --static-website --index-document index.html --404-document index.html -o none
WEB_URL=$(az storage account show -n "$STORAGE" -g "$RG" --query primaryEndpoints.web -o tsv)
WEB_URL=${WEB_URL%/}
echo "UI address: $WEB_URL"

# --- step 4: SQL server and one free serverless database per service ---------
step "SQL server and databases (free offer)"
ADMIN_PASSWORD=$(new_password)   # only used in this script; reset it with az sql server update if needed

create_db() {
  local db="$PREFIX-$1-db"
  az sql db show -g "$RG" -s "$SQL_SERVER" -n "$db" -o none 2>/dev/null && return 0
  az sql db create -g "$RG" -s "$SQL_SERVER" -n "$db" \
    --edition GeneralPurpose --compute-model Serverless --family Gen5 \
    --min-capacity 0.5 --capacity 1 --backup-storage-redundancy Local \
    --use-free-limit true --free-limit-exhaustion-behavior AutoPause -o none
}

SQL_OK=""
for r in "$REGION" "${REGIONS[@]}"; do
  if az sql server show -g "$RG" -n "$SQL_SERVER" -o none 2>/dev/null; then
    az sql server update -g "$RG" -n "$SQL_SERVER" --admin-password "$ADMIN_PASSWORD" -o none
  else
    echo "Creating $SQL_SERVER in $r"
    az sql server create -g "$RG" -n "$SQL_SERVER" -l "$r" \
      --admin-user sqladmin --admin-password "$ADMIN_PASSWORD" -o none || continue
  fi
  if create_db expenses && create_db budgets; then SQL_OK=1; break; fi
  echo "The free offer isn't available in $r; removing the server and trying the next region"
  az sql server delete -g "$RG" -n "$SQL_SERVER" --yes -o none
done
[ -n "$SQL_OK" ] || { echo "Could not create the free databases in any allowed region"; exit 1; }

az sql server firewall-rule create -g "$RG" -s "$SQL_SERVER" -n AllowAzureServices \
  --start-ip-address 0.0.0.0 --end-ip-address 0.0.0.0 -o none 2>/dev/null || true

# Open the firewall to this Cloud Shell only while creating the users.
MY_IP=$(curl -fsS https://api.ipify.org)
az sql server firewall-rule create -g "$RG" -s "$SQL_SERVER" -n setup-cloudshell \
  --start-ip-address "$MY_IP" --end-ip-address "$MY_IP" -o none
trap 'az sql server firewall-rule delete -g "$RG" -s "$SQL_SERVER" -n setup-cloudshell -o none 2>/dev/null || true' EXIT

declare -A DB_PASSWORD
for svc in "${SERVICES[@]}"; do
  user="${svc}_app"
  DB_PASSWORD[$svc]=$(new_password)
  sql="IF USER_ID('$user') IS NULL CREATE USER $user WITH PASSWORD = '${DB_PASSWORD[$svc]}';
       ELSE ALTER USER $user WITH PASSWORD = '${DB_PASSWORD[$svc]}';
       ALTER ROLE db_ddladmin ADD MEMBER $user;
       ALTER ROLE db_datareader ADD MEMBER $user;
       ALTER ROLE db_datawriter ADD MEMBER $user;"
  echo "Creating the contained user $user in $PREFIX-$svc-db"
  for attempt in 1 2 3 4 5 6; do   # the firewall rule takes a moment to apply
    if sqlcmd -S "tcp:$SQL_SERVER.database.windows.net,1433" -d "$PREFIX-$svc-db" \
         -U sqladmin -P "$ADMIN_PASSWORD" -b -Q "$sql"; then break; fi
    [ "$attempt" = 6 ] && { echo "Could not create $user"; exit 1; }
    sleep 20
  done
done

# --- step 5: Container Apps environment and one app per service --------------
step "Container Apps environment (also creates the Log Analytics workspace)"
az containerapp env show -n "$ENV_NAME" -g "$RG" -o none 2>/dev/null || \
  az containerapp env create -n "$ENV_NAME" -g "$RG" -l "$REGION" -o none
for svc in "${SERVICES[@]}"; do
  app="$PREFIX-$svc"
  az containerapp show -n "$app" -g "$RG" -o none 2>/dev/null && continue
  echo "Creating $app with the placeholder image (the first deploy replaces it)"
  az containerapp create -n "$app" -g "$RG" --environment "$ENV_NAME" \
    --image mcr.microsoft.com/k8se/quickstart:latest \
    --ingress external --target-port 80 \
    --min-replicas 0 --max-replicas 1 --cpu 0.25 --memory 0.5Gi -o none
done

# --- step 6: the pipeline's identity (OIDC, no password) ---------------------
step "Managed identity for GitHub Actions"
az identity create -n "$IDENTITY" -g "$RG" -l "$REGION" -o none
CLIENT_ID=$(az identity show -n "$IDENTITY" -g "$RG" --query clientId -o tsv)
PRINCIPAL_ID=$(az identity show -n "$IDENTITY" -g "$RG" --query principalId -o tsv)
az role assignment create --assignee-object-id "$PRINCIPAL_ID" --assignee-principal-type ServicePrincipal \
  --role Contributor --scope "$RG_ID" -o none 2>/dev/null || true

OWNER=${REPO%/*}; NAME=${REPO#*/}
read -r OWNER_ID REPO_ID < <(curl -fsS "https://api.github.com/repos/$REPO" | jq -r '"\(.owner.id) \(.id)"')
# GitHub may send the subject with names or with numeric IDs: trust both, main only.
for subject in "repo:$OWNER/$NAME:ref:refs/heads/main" "repo:$OWNER@$OWNER_ID/$NAME@$REPO_ID:ref:refs/heads/main"; do
  cred="github-main-$(echo -n "$subject" | md5sum | cut -c1-8)"
  az identity federated-credential show -n "$cred" --identity-name "$IDENTITY" -g "$RG" -o none 2>/dev/null || \
    az identity federated-credential create -n "$cred" --identity-name "$IDENTITY" -g "$RG" \
      --issuer https://token.actions.githubusercontent.com --subject "$subject" \
      --audiences api://AzureADTokenExchange -o none
done

# --- step 9: read access for the professors ----------------------------------
step "Reader role for the professors"
for p in "${PROFESSORS[@]}"; do
  az role assignment create --assignee "$p" --role Reader --scope "$RG_ID" -o none 2>/dev/null \
    && echo "Reader: $p" || echo "WARNING: could not give Reader to $p (check the email, or do it in the portal)"
done

# --- step 7: GitHub secrets and variables ------------------------------------
step "GitHub secrets and variables for $REPO"
if ! gh auth status >/dev/null 2>&1; then
  echo "Log in to GitHub: copy the code shown, open https://github.com/login/device and paste it."
  gh auth login -h github.com -p https -w
fi
gh secret set AZURE_CLIENT_ID -R "$REPO" -b "$CLIENT_ID"
gh secret set AZURE_TENANT_ID -R "$REPO" -b "$TENANT_ID"
gh secret set AZURE_SUBSCRIPTION_ID -R "$REPO" -b "$SUBSCRIPTION_ID"
gh secret set EXPENSES_DB_PASSWORD -R "$REPO" -b "${DB_PASSWORD[expenses]}"
gh secret set BUDGETS_DB_PASSWORD -R "$REPO" -b "${DB_PASSWORD[budgets]}"
gh variable set PREFIX -R "$REPO" -b "$PREFIX"
gh variable set RESOURCE_GROUP -R "$REPO" -b "$RG"
gh variable set UI_STORAGE -R "$REPO" -b "$STORAGE"

step "Done. Paste this on your Mac, in the repo folder, to fill in system.yaml:"
echo "perl -pi -e 's/__STUDENT__/$STUDENT/g; s/__PREFIX__/$PREFIX/g; s/__STORAGE__/$STORAGE/g; s#__PUBLIC_URL__#$WEB_URL#g' system.yaml"
echo
echo "Live URL (after the first deploy): $WEB_URL"
