from django.urls import path

from . import api_views, views

app_name = "studio"

urlpatterns = [
    # Pages
    path("", views.dashboard, name="dashboard"),
    path("projects/<str:project_id>/", views.project_detail, name="project"),
    path("hub/", views.hub_page, name="hub"),
    path("convert/", views.convert_page, name="convert"),
    path("import/", views.import_page, name="import"),
    path("diagnose/", views.diagnose_page, name="diagnose"),
    path("reference/", views.reference_page, name="reference"),
    path("settings/", views.settings_page, name="settings"),
    path("set-language/", views.set_language, name="set_language"),
    # Meta / health
    path("api/health/", api_views.health, name="api_health"),
    path("api/meta/", api_views.api_meta, name="api_meta"),
    path("api/hardware/", api_views.api_hardware, name="api_hardware"),
    path("api/taxonomy/", api_views.api_taxonomy, name="api_taxonomy"),
    path("api/taxonomy/reset/", api_views.api_taxonomy_reset, name="api_taxonomy_reset"),
    path("api/taxonomy/history/", api_views.api_taxonomy_history, name="api_taxonomy_history"),
    path("api/taxonomy/history/<str:snapshot_id>/", api_views.api_taxonomy_snapshot, name="api_taxonomy_snapshot"),
    path("api/taxonomy/history/<str:snapshot_id>/restore/", api_views.api_taxonomy_restore, name="api_taxonomy_restore"),
    # Settings / NSFW
    path("api/settings/", api_views.api_settings, name="api_settings"),
    path("api/settings/secrets/", api_views.api_provider_secrets, name="api_provider_secrets"),
    path("api/settings/secrets/clear/", api_views.api_provider_secret_clear, name="api_provider_secret_clear"),
    path("api/nsfw/disclaimer/", api_views.api_nsfw_disclaimer, name="api_nsfw_disclaimer"),
    path("api/nsfw/status/", api_views.api_nsfw_status, name="api_nsfw_status"),
    path("api/nsfw/ack/", api_views.api_nsfw_ack, name="api_nsfw_ack"),
    path("api/nsfw/reset/", api_views.api_nsfw_reset, name="api_nsfw_reset"),
    path("api/protections/reset/", api_views.api_reset_protections, name="api_reset_protections"),
    # Projects
    path("api/projects/", api_views.api_projects, name="api_projects"),
    path("api/projects/create/", api_views.api_project_create, name="api_project_create"),
    path("api/projects/<str:project_id>/", api_views.api_project_detail, name="api_project_detail"),
    path("api/projects/<str:project_id>/compile/", api_views.api_project_compile, name="api_project_compile"),
    path("api/projects/<str:project_id>/export/", api_views.api_project_export, name="api_project_export"),
    path("api/convert/", api_views.api_convert, name="api_convert"),
    path("api/import/parse/", api_views.api_import_parse, name="api_import_parse"),
    path("api/import/png/", api_views.api_import_png, name="api_import_png"),
    path("api/import/apply/", api_views.api_import_apply, name="api_import_apply"),
    path("api/diagnose/", api_views.api_diagnose, name="api_diagnose"),
    path("api/diagnostics/<str:image_id>/", api_views.api_diagnosis_get, name="api_diagnosis_get"),
    path("api/diagnostics/<str:image_id>/image/", api_views.api_diagnosis_image, name="api_diagnosis_image"),
    path("api/reference/analyze/", api_views.api_reference_analyze, name="api_reference_analyze"),
    path("api/reference/apply/", api_views.api_reference_apply, name="api_reference_apply"),
    # Hub / assets
    path("api/hub/providers/", api_views.api_hub_providers, name="api_hub_providers"),
    path("api/hub/search/", api_views.api_hub_search, name="api_hub_search"),
    path("api/hub/provider-download/", api_views.api_hub_provider_download, name="api_hub_provider_download"),
    path("api/hub/download/", api_views.api_hub_download, name="api_hub_download"),
    path("api/hub/downloads/", api_views.api_downloads, name="api_hub_downloads"),
    path("api/hub/downloads/<str:job_id>/", api_views.api_download_detail, name="api_hub_download_detail"),
    path("api/hub/downloads/<str:job_id>/pause/", api_views.api_download_pause, name="api_hub_download_pause"),
    path("api/hub/downloads/<str:job_id>/resume/", api_views.api_download_resume, name="api_hub_download_resume"),
    path("api/hub/downloads/<str:job_id>/cancel/", api_views.api_download_cancel, name="api_hub_download_cancel"),
    path("api/hub/downloads/<str:job_id>/retry/", api_views.api_download_retry, name="api_hub_download_retry"),
    path("api/hub/repo/", api_views.api_hub_repo, name="api_hub_repo"),
    path("api/hub/upload/", api_views.api_hub_upload, name="api_hub_upload"),
    path("api/hub/local/", api_views.api_hub_local, name="api_hub_local"),
    path("api/assets/", api_views.api_assets, name="api_assets"),
    path("api/assets/<str:asset_id>/", api_views.api_asset_detail, name="api_asset_detail"),
    path("api/assets/<str:asset_id>/profile/", api_views.api_asset_profile, name="api_asset_profile"),
    path("api/assets/<str:asset_id>/preview/", api_views.api_asset_preview, name="api_asset_preview"),
]
