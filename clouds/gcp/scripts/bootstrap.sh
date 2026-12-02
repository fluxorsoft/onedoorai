#!/usr/bin/env bash
# Once per gateway project, by someone who owns it and the team projects: APIs, the Terraform state bucket, the image
# repository, and a keyless identity for GitHub Actions that only this repository's "gateway" environment can use.
#   PROJECT=... TEAM_PROJECTS="a b" GITHUB_REPO=owner/repo REGION=europe-west2 [CMEK=1] [VPC_SC_POLICY=accessPolicies/N] \
#     [REMOVE_OLD_BINDING=1] clouds/gcp/scripts/bootstrap.sh
# REMOVE_OLD_BINDING=1: when the provider moves to another repository, also remove the deployer's binding for the old one
# (off by default: the old binding is then left, inert, and the run says so)
set -euo pipefail
: "${PROJECT:?}" "${TEAM_PROJECTS:?}" "${GITHUB_REPO:?}" "${REGION:=europe-west2}" "${NAME:=llmgw}" "${REPO_LOCATION:=europe}"
: "${GITHUB_ENVIRONMENT=gateway}" # set it empty for none (private repositories on GitHub Free have no environments)
g() { gcloud --project="$PROJECT" --quiet "$@"; }
bind() { gcloud projects add-iam-policy-binding "$1" --quiet --member="serviceAccount:$deployer" --role="roles/$2" --condition=None --format=none; }

g services enable run.googleapis.com compute.googleapis.com sqladmin.googleapis.com redis.googleapis.com \
  secretmanager.googleapis.com modelarmor.googleapis.com artifactregistry.googleapis.com dns.googleapis.com \
  certificatemanager.googleapis.com logging.googleapis.com monitoring.googleapis.com bigquery.googleapis.com \
  iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com cloudscheduler.googleapis.com \
  networkconnectivity.googleapis.com cloudresourcemanager.googleapis.com serviceusage.googleapis.com iap.googleapis.com
g storage buckets describe "gs://$PROJECT-$NAME-tfstate" > /dev/null 2>&1 || {
  g storage buckets create "gs://$PROJECT-$NAME-tfstate" --location="$REGION" --uniform-bucket-level-access --public-access-prevention
  g storage buckets update "gs://$PROJECT-$NAME-tfstate" --versioning
}
g artifacts repositories describe "$NAME" --location="$REPO_LOCATION" > /dev/null 2>&1 ||
  g artifacts repositories create "$NAME" --location="$REPO_LOCATION" --repository-format=docker

# the dashboard (dashboard): IAP answers 412 "The IAP service account is not provisioned" until its service agent exists
# (live test 1.1.4); made here, once, like the other service agents
gcloud beta services identity create --service=iap.googleapis.com --project="$PROJECT" > /dev/null

# with your own encryption keys (cmek_keys), the service agents that use them must exist first
if [ "${CMEK:-0}" = 1 ]; then
  for s in sqladmin.googleapis.com secretmanager.googleapis.com; do gcloud beta services identity create --service="$s" --project="$PROJECT" > /dev/null; done
fi

deployer="$NAME-github@$PROJECT.iam.gserviceaccount.com"
g iam service-accounts describe "$deployer" > /dev/null 2>&1 || { g iam service-accounts create "$NAME-github" --display-name="GitHub Actions: deploys the gateway"; sleep 15; }
number="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
# with an environment: only jobs in it (its reviewers always apply); without one: only the repository's main branch,
# so anyone who can write to main can deploy
if [ -n "$GITHUB_ENVIRONMENT" ]; then
  condition="assertion.repository == '$GITHUB_REPO' && assertion.environment == '$GITHUB_ENVIRONMENT'"
else
  condition="assertion.repository == '$GITHUB_REPO' && assertion.ref == 'refs/heads/main'"
fi
g iam workload-identity-pools describe "$NAME-github" --location=global > /dev/null 2>&1 ||
  g iam workload-identity-pools create "$NAME-github" --location=global
if current="$(g iam workload-identity-pools providers describe github --workload-identity-pool="$NAME-github" \
  --location=global --format='value(attributeCondition)' 2> /dev/null)"; then
  # the provider exists: it must trust exactly the one repository (and environment or branch) above. A run with another
  # GITHUB_REPO (a moved or renamed repository) or GITHUB_ENVIRONMENT replaces its condition; the new one is never wider.
  if [ "$current" != "$condition" ]; then
    echo "The identity provider trusted: $current" >&2
    echo "It now trusts only:           $condition" >&2
    g iam workload-identity-pools providers update-oidc github --workload-identity-pool="$NAME-github" --location=global \
      --attribute-condition="$condition" --format=none
    echo "Jobs of any other repository are refused from now on. The deployer's binding for another repository (by its" >&2
    echo "attribute.repository) is inert, as the provider refuses that repository's tokens; remove it when you wish." >&2
    old_repo="$(sed -n "s/^assertion\.repository == '\([^']*\)'.*/\1/p" <<< "$current")"
    if [ -n "$old_repo" ] && [ "$old_repo" != "$GITHUB_REPO" ]; then
      if [ "${REMOVE_OLD_BINDING:-0}" = 1 ]; then
        # opt in: the old repository's binding goes too (the provider already refuses its tokens; this removes the grant)
        if g iam service-accounts remove-iam-policy-binding "$deployer" --role=roles/iam.workloadIdentityUser --format=none \
          --member="principalSet://iam.googleapis.com/projects/$number/locations/global/workloadIdentityPools/$NAME-github/attribute.repository/$old_repo"; then
          echo "Removed the deployer's binding for $old_repo." >&2
        else
          echo "No binding for $old_repo was removed (there may be none)." >&2
        fi
      else
        # a later run no longer knows the old repository (the condition has moved), so the command is given here
        echo "To remove it (REMOVE_OLD_BINDING=1 does it while moving): gcloud iam service-accounts remove-iam-policy-binding" >&2
        echo "  $deployer --project=$PROJECT --role=roles/iam.workloadIdentityUser" >&2
        echo "  --member=principalSet://iam.googleapis.com/projects/$number/locations/global/workloadIdentityPools/$NAME-github/attribute.repository/$old_repo" >&2
      fi
    fi
  fi
else
  g iam workload-identity-pools providers create-oidc github --workload-identity-pool="$NAME-github" --location=global \
    --issuer-uri=https://token.actions.githubusercontent.com \
    --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" \
    --attribute-condition="$condition"
fi
# the provider accepts only this repository's jobs that run in the environment, so its protection rules always apply
g iam service-accounts add-iam-policy-binding "$deployer" --role=roles/iam.workloadIdentityUser --format=none \
  --member="principalSet://iam.googleapis.com/projects/$number/locations/global/workloadIdentityPools/$NAME-github/attribute.repository/$GITHUB_REPO"

for r in run.admin compute.admin cloudsql.admin redis.admin secretmanager.admin modelarmor.admin artifactregistry.admin \
  dns.admin certificatemanager.owner logging.admin monitoring.editor bigquery.admin iam.serviceAccountAdmin \
  iam.serviceAccountUser resourcemanager.projectIamAdmin storage.admin serviceusage.serviceUsageAdmin cloudscheduler.admin \
  servicedirectory.editor compute.networkAdmin iap.admin; do  # iap.admin: who may open the dashboard (dashboard.members)
  bind "$PROJECT" "$r"
done
for p in $TEAM_PROJECTS; do
  for r in run.admin compute.networkAdmin secretmanager.admin dns.admin iam.serviceAccountAdmin iam.serviceAccountUser \
    iam.roleAdmin resourcemanager.projectIamAdmin serviceusage.serviceUsageAdmin browser \
    bigquery.dataOwner; do  # bigquery.dataOwner: the team's own dataset when its words are kept (capture)
    bind "$p" "$r"
  done
done
if [ -n "${VPC_SC_POLICY:-}" ]; then  # the data perimeter (vpc_sc): the deployer edits perimeters in that policy only
  g services enable accesscontextmanager.googleapis.com
  gcloud access-context-manager policies add-iam-policy-binding "${VPC_SC_POLICY#accessPolicies/}" --quiet     --member="serviceAccount:$deployer" --role=roles/accesscontextmanager.policyEditor --format=none
fi
echo
if [ -n "$GITHUB_ENVIRONMENT" ]; then echo "Set these as variables of the repository's '$GITHUB_ENVIRONMENT' environment:"; else echo "Set these as variables of the repository:"; fi
echo "  GCP_PROJECT=$PROJECT"
echo "  GCP_IDENTITY=$deployer"
echo "  GCP_PROVIDER=projects/$number/locations/global/workloadIdentityPools/$NAME-github/providers/github"
