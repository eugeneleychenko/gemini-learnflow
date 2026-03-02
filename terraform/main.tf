###############################################################################
# LearnFlow — Terraform Config for Google Cloud Run Deployment
#
# What this creates:
#   - Artifact Registry repo for the container image
#   - Cloud Run service (min 1 instance to avoid cold starts in demos)
#   - GCS bucket for generated images
#   - Secret Manager secret for GEMINI_API_KEY
#   - IAM bindings for public access + service account
#
# Usage:
#   cd terraform
#   terraform init
#   terraform apply -var="project_id=<your-gcp-project>"
#
# Adapted from Mythweaver — same structure, learnflow naming.
###############################################################################

terraform {
  required_version = ">= 1.6"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }
}

# ---------------------------------------------------------------------------
# Variables
# ---------------------------------------------------------------------------

variable "project_id" {
  description = "GCP project ID"
  type        = string
}

variable "region" {
  description = "GCP region for Cloud Run and Artifact Registry"
  type        = string
  default     = "us-central1"
}

variable "image_tag" {
  description = "Container image tag to deploy"
  type        = string
  default     = "latest"
}

variable "gemini_api_key" {
  description = "Gemini API key (stored in Secret Manager)"
  type        = string
  sensitive   = true
  default     = ""   # Override via TF_VAR_gemini_api_key env var
}

# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------

provider "google" {
  project = var.project_id
  region  = var.region
}

# ---------------------------------------------------------------------------
# Locals
# ---------------------------------------------------------------------------

locals {
  service_name = "learnflow"
  image_repo   = "us-docker.pkg.dev/${var.project_id}/learnflow/app"
  image_full   = "${local.image_repo}:${var.image_tag}"
}

# ---------------------------------------------------------------------------
# Enable APIs
# ---------------------------------------------------------------------------

resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "storage.googleapis.com",
    "secretmanager.googleapis.com",
  ])
  service            = each.key
  disable_on_destroy = false
}

# ---------------------------------------------------------------------------
# Artifact Registry
# ---------------------------------------------------------------------------

resource "google_artifact_registry_repository" "learnflow" {
  depends_on    = [google_project_service.apis]
  location      = var.region
  repository_id = "learnflow"
  description   = "LearnFlow container images"
  format        = "DOCKER"
}

# ---------------------------------------------------------------------------
# Cloud Storage — generated images
# ---------------------------------------------------------------------------

resource "google_storage_bucket" "images" {
  depends_on                  = [google_project_service.apis]
  name                        = "${var.project_id}-learnflow-images"
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = false

  # Auto-delete images older than 30 days to control costs
  lifecycle_rule {
    condition { age = 30 }
    action    { type = "Delete" }
  }

  cors {
    origin          = ["*"]
    method          = ["GET"]
    response_header = ["Content-Type"]
    max_age_seconds = 3600
  }
}

# Make images bucket publicly readable
resource "google_storage_bucket_iam_member" "public_images" {
  bucket = google_storage_bucket.images.name
  role   = "roles/storage.objectViewer"
  member = "allUsers"
}

# ---------------------------------------------------------------------------
# Secret Manager — Gemini API key
# ---------------------------------------------------------------------------

resource "google_secret_manager_secret" "gemini_key" {
  depends_on = [google_project_service.apis]
  secret_id  = "learnflow-gemini-api-key"
  replication { auto {} }
}

resource "google_secret_manager_secret_version" "gemini_key_v1" {
  count       = var.gemini_api_key != "" ? 1 : 0
  secret      = google_secret_manager_secret.gemini_key.id
  secret_data = var.gemini_api_key
}

# ---------------------------------------------------------------------------
# Service Account for Cloud Run
# ---------------------------------------------------------------------------

resource "google_service_account" "learnflow_sa" {
  account_id   = "learnflow-sa"
  display_name = "LearnFlow Cloud Run SA"
}

resource "google_project_iam_member" "sa_storage" {
  project = var.project_id
  role    = "roles/storage.objectAdmin"
  member  = "serviceAccount:${google_service_account.learnflow_sa.email}"
}

resource "google_secret_manager_secret_iam_member" "sa_secret" {
  secret_id = google_secret_manager_secret.gemini_key.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.learnflow_sa.email}"
}

# ---------------------------------------------------------------------------
# Cloud Run Service
# ---------------------------------------------------------------------------

resource "google_cloud_run_v2_service" "learnflow" {
  depends_on = [
    google_artifact_registry_repository.learnflow,
    google_project_service.apis,
  ]

  name     = local.service_name
  location = var.region

  template {
    service_account = google_service_account.learnflow_sa.email

    scaling {
      min_instance_count = 1   # Avoid cold starts in demos
      max_instance_count = 10
    }

    containers {
      image = local.image_full

      resources {
        limits = {
          cpu    = "2"
          memory = "2Gi"
        }
        startup_cpu_boost = true
      }

      # ── Environment variables ──────────────────────────────
      env {
        name  = "GCS_BUCKET"
        value = google_storage_bucket.images.name
      }

      env {
        name  = "IMAGE_BASE_URL"
        value = "https://storage.googleapis.com/${google_storage_bucket.images.name}"
      }

      # Gemini API key from Secret Manager
      env {
        name = "GEMINI_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.gemini_key.secret_id
            version = "latest"
          }
        }
      }

      # ── Health checks ──────────────────────────────────────
      startup_probe {
        http_get { path = "/health" }
        initial_delay_seconds = 5
        period_seconds        = 5
        failure_threshold     = 10
      }

      liveness_probe {
        http_get { path = "/health" }
        period_seconds    = 30
        failure_threshold = 3
      }
    }
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }
}

# Make Cloud Run service publicly accessible
resource "google_cloud_run_v2_service_iam_member" "public_access" {
  name     = google_cloud_run_v2_service.learnflow.name
  location = google_cloud_run_v2_service.learnflow.location
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# ---------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------

output "service_url" {
  description = "Public URL of the LearnFlow Cloud Run service"
  value       = google_cloud_run_v2_service.learnflow.uri
}

output "image_bucket" {
  description = "GCS bucket for generated images"
  value       = google_storage_bucket.images.name
}

output "artifact_registry" {
  description = "Full image path for pushing new versions"
  value       = local.image_repo
}
