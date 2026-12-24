from __future__ import annotations

import base64
import ast
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import types
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import quote

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command, load_command_class
from django.test import Client, SimpleTestCase, override_settings
from PIL import Image
import requests

from .services.assets import asset_path, get_asset, load_catalog
from .services.compiler import compile_project, resolve_recipe
from .services.conversion import convert_prompt
from .services.download_manager import (
    STALE_CANCEL_SECONDS,
    STALE_DOWNLOAD_SECONDS,
    DownloadManager,
    get_download_manager,
    reset_download_manager,
)
from .services.exporter import export_project_zip
from .services.hub import _open_download as hub_open_download
from .services.hub import download_url, resolve_provider_download, resolve_share_url, search_provider
from .services.pages import compile_page_plan
from .services.parser import parse_prompt
from .services.repositories import (
    _cached_tool,
    build_repository_command,
    repository_tool_status,
)
from .services.safety import DISCLAIMER_VERSION, EXTREME_DISCLAIMER_VERSION, NSFW_COOKIE, validate_safety
from .services.settings_store import load_settings, provider_credentials, save_provider_secrets, save_settings
from .services.storage import ensure_dirs, new_project, read_json, write_json
from .services.taxonomy import reset_taxonomy, save_taxonomy, taxonomy_history
from .services.tunnel import detect_environment, exposure_report, open_in_browser


class StudioTestBase(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(cls.temp.name)
        cls.override = override_settings(
            STUDIO_DATA_DIR=root,
            STUDIO_CONFIG_DIR=root / "config",
            STUDIO_PROJECTS_DIR=root / "projects",
            STUDIO_ASSETS_DIR=root / "assets",
            STUDIO_DOWNLOADS_DIR=root / "downloads",
            STUDIO_THUMBS_DIR=root / "thumbnails",
            STUDIO_REFERENCE_DIR=root / "references",
            STUDIO_DIAGNOSTICS_DIR=root / "diagnostics",
            STUDIO_TMP_DIR=root / "tmp",
            STUDIO_EXPORT_DIR=root / "exports",
            STUDIO_PAGE_RENDERS_DIR=root / "page_renders",
        )
        cls.override.enable()
        ensure_dirs()
        cls.client = Client()

    @classmethod
    def tearDownClass(cls):
        cls.override.disable()
        cls.temp.cleanup()
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        reset_download_manager()
        reset_taxonomy()
        for path in (
            settings.STUDIO_PROJECTS_DIR,
            settings.STUDIO_CONFIG_DIR,
            settings.STUDIO_ASSETS_DIR,
            settings.STUDIO_DOWNLOADS_DIR,
            settings.STUDIO_REFERENCE_DIR,
            settings.STUDIO_DIAGNOSTICS_DIR,
            settings.STUDIO_TMP_DIR,
            settings.STUDIO_EXPORT_DIR,
            settings.STUDIO_PAGE_RENDERS_DIR,
        ):
            if path.exists():
                shutil.rmtree(path)
        ensure_dirs()
        # Keep the download tests deterministic even on a workstation with
        # aria2c/wget/gdown installed; external engines have their own tests.
        save_settings({"download_engine": "requests"})
        self.client = Client()
        self.client.cookies.clear()

    def post_json(self, path: str, data: dict, **extra):
        return self.client.post(path, data=json.dumps(data), content_type="application/json", **extra)

    def put_json(self, path: str, data: dict, **extra):
        return self.client.put(path, data=json.dumps(data), content_type="application/json", **extra)

    def create_project(self, **overrides) -> dict:
        payload = {"title": "Test project", "profile": "sdxl_illustrious"}
        payload.update(overrides)
        response = self.post_json("/api/projects/create/", payload)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["project"]

    def ack_nsfw(self):
        response = self.post_json("/api/nsfw/ack/", {"age_confirmed": True, "risk_confirmed": True})
        self.assertEqual(response.status_code, 200, response.content)


class StudioFoundationTests(StudioTestBase):
    def test_no_database_and_no_login(self):
        installed = set(settings.INSTALLED_APPS)
        for forbidden in (
            "django.contrib.admin",
            "django.contrib.auth",
            "django.contrib.contenttypes",
            "django.contrib.sessions",
            "django.contrib.messages",
        ):
            self.assertNotIn(forbidden, installed)
        self.assertFalse(any(item for item in installed if "auth" in item.lower()))

    def test_pages_render(self):
        for path in ("/", "/hub/", "/convert/", "/import/", "/describe/", "/diagnose/", "/settings/"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, f"{path}: {response.content[:500]!r}")
        response = self.client.get("/")
        self.assertIn(b"SD Prompter Studio", response.content)

    def test_dashboard_explains_runtime_storage_in_notebooks(self):
        environment = {
            "COLAB_GPU": "",
            "COLAB_TPU_ADDR": "",
            "KAGGLE_KERNEL_RUN_TYPE": "",
            "LIGHTNING_APP_STATE_URL": "",
            "LIGHTNING_STUDIO": "",
        }
        with patch.dict(os.environ, {**environment, "COLAB_RELEASE_TAG": "test"}):
            colab_page = self.client.get("/")
            self.assertContains(colab_page, "runtime del cuaderno")
            self.assertContains(colab_page, "aparte de tu computadora")
        with patch.dict(os.environ, {**environment, "LIGHTNING_STUDIO": "1"}):
            lightning_page = self.client.get("/")
            self.assertContains(lightning_page, "disco de este Lightning Studio")

    def test_photoswipe_cdn_and_gallery_helper_present(self):
        response = self.client.get("/")
        self.assertContains(response, "photoswipe@5.4.4")
        self.assertContains(response, "photoswipe-lightbox.umd.min.js")
        studio_js = (Path(settings.BASE_DIR) / "studio" / "static" / "studio" / "studio.js").read_text(encoding="utf-8")
        self.assertIn("openGallery", studio_js)
        self.assertIn("data-pswp-src", studio_js)

    def test_health(self):
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["database"])
        self.assertFalse(data["login"])
        self.assertTrue(data["ok"])
        self.assertIn("hardware", data)

    def test_meta_contains_profiles_interfaces_and_taxonomy(self):
        data = self.client.get("/api/meta/").json()
        self.assertTrue(data["ok"])
        ids = {profile["id"] for profile in data["profiles"]}
        self.assertIn("sdxl_noobai", ids)
        self.assertIn("anima", ids)
        self.assertIn("a1111", {interface["id"] for interface in data["interfaces"]})
        self.assertIn("scene", data["taxonomy"]["scope"])


class ProjectExcelTests(StudioTestBase):
    def test_project_compile_and_export(self):
        project = self.create_project()
        project["scene"]["options"] = ["quality_high", "style_anime", "light_soft"]
        project["raw_positive"] = "blue eyes, long hair"
        project["negative"] = "text, watermark"
        project["raw_negative"] = "extra limbs"
        project["use_break"] = True
        response = self.put_json(f"/api/projects/{project['id']}/", project)
        self.assertEqual(response.status_code, 200, response.content)
        project = response.json()["project"]

        response = self.post_json(f"/api/projects/{project['id']}/compile/", {"project": project})
        self.assertEqual(response.status_code, 200, response.content)
        compiled = response.json()
        self.assertFalse(compiled["blocked"])
        self.assertIn("masterpiece", compiled["positive"])
        self.assertIn("anime style", compiled["positive"])
        self.assertIn("text, watermark", compiled["negative"])
        self.assertIn("BREAK", compiled["positive"])
        self.assertIn("tokenizer", compiled["tokens"]["method"])

        export = self.client.get(f"/api/projects/{project['id']}/export/")
        self.assertEqual(export.status_code, 200)
        self.assertEqual(export["Content-Type"], "application/zip")
        archive = zipfile.ZipFile(io.BytesIO(export.content))
        names = set(archive.namelist())
        self.assertTrue({"prompt.txt", "negative.txt", "recipe.json", "settings.txt", "manifest.json", "report.md", "project.json"} <= names)
        self.assertIn(b"anime style", archive.read("prompt.txt"))

    def test_project_page_embeds_editor_payload(self):
        project = self.create_project()
        response = self.client.get(f"/projects/{project['id']}/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "project-data")
        self.assertContains(response, "taxonomy-data")
        self.assertContains(response, "project.js")

    def test_compile_respects_profile_weight_cap(self):
        project = self.create_project(profile="sdxl_illustrious")
        project["scene"]["options"] = ["style_anime"]
        project["weights"] = {"scene:style_anime": 2.0}
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"])
        self.assertIn("(anime style:1.6)", compiled["positive"])
        self.assertIn("weight_clamped", {item["code"] for item in compiled["diagnostics"]})

    def test_quality_selection_is_single_valued(self):
        project = self.create_project()
        project["scene"]["options"] = ["quality_low"]
        compiled = compile_project(project)
        self.assertNotIn("masterpiece", compiled["positive"])
        project["scene"]["options"] = ["quality_standard"]
        compiled = compile_project(project)
        self.assertIn("masterpiece", compiled["positive"])


class ProfileOverrideTests(StudioTestBase):
    def test_builtin_profiles_use_the_maximum_token_budget(self):
        from .services.profiles import profile_list

        self.assertEqual({row["token_limit"] for row in profile_list()}, {16000})

    def test_project_profile_overrides_affect_compilation(self):
        project = self.create_project(profile="sdxl_illustrious")
        response = self.put_json(
            f"/api/projects/{project['id']}/",
            {
                "profile": "sdxl_illustrious",
                "scene": {"options": ["style_anime"]},
                "weights": {"scene:style_anime": 2.0},
                "profile_overrides": {
                    "dialect": "tags",
                    "quality_tags": ["override quality"],
                    "negative_defaults": ["override negative"],
                    "nl_quality": "override nl quality",
                    "token_limit": 20,
                    "weight_min": 0.8,
                    "weight_max": 1.3,
                    "artist_prefix": "@",
                },
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        saved = response.json()["project"]
        self.assertEqual(saved["profile_overrides"]["token_limit"], 20)
        compiled = compile_project(saved)
        self.assertFalse(compiled["blocked"])
        self.assertIn("override quality", compiled["positive"])
        self.assertIn("(anime style:1.3)", compiled["positive"])
        self.assertIn("override negative", compiled["negative"])
        self.assertEqual(compiled["tokens"]["limit"], 20)
        self.assertTrue(compiled["tokens"]["over"])
        self.assertIn("weight_clamped", {item["code"] for item in compiled["diagnostics"]})

    def test_profile_override_validation(self):
        project = self.create_project(profile="sdxl_illustrious")
        bad_range = self.put_json(
            f"/api/projects/{project['id']}/",
            {"profile_overrides": {"weight_min": 2.0, "weight_max": 1.0}},
        )
        self.assertEqual(bad_range.status_code, 400, bad_range.content)
        self.assertIn("weight_min", bad_range.json()["error"])
        unknown = self.put_json(
            f"/api/projects/{project['id']}/",
            {"profile_overrides": {"not_a_field": True}},
        )
        self.assertEqual(unknown.status_code, 400, unknown.content)
        self.assertIn("not_a_field", unknown.json()["error"])

    def test_invalid_stored_overrides_fall_back_with_warning(self):
        project = new_project("Bad overrides")
        project["profile_overrides"] = {"weight_min": 9, "weight_max": 1}
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"])
        self.assertIn("profile_overrides_invalid", {item["code"] for item in compiled["diagnostics"]})
        self.assertTrue(compiled["positive"])


class CheckpointProfileTests(StudioTestBase):
    def _upload_checkpoint(self, filename: str = "my_checkpoint.safetensors", name: str = "My Checkpoint") -> dict:
        upload = SimpleUploadedFile(filename, b"fake-model", content_type="application/octet-stream")
        response = self.client.post(
            "/api/hub/upload/",
            {"file": upload, "asset_type": "checkpoint", "name": name},
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["asset"]

    def test_checkpoint_profile_overrides_apply_by_matching_checkpoint(self):
        asset = self._upload_checkpoint()
        response = self.put_json(
            f"/api/assets/{asset['id']}/profile/",
            {
                "profile_overrides": {
                    "quality_tags": ["checkpoint quality"],
                    "negative_defaults": ["checkpoint negative"],
                    "token_limit": 33,
                    "weight_min": 0.8,
                    "weight_max": 1.4,
                }
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["asset"]["profile_overrides"]["token_limit"], 33)
        asset_state = self.client.get(f"/api/assets/{asset['id']}/profile/")
        self.assertEqual(asset_state.status_code, 200)
        self.assertEqual(asset_state.json()["profile_overrides"]["quality_tags"], ["checkpoint quality"])

        project = self.create_project(profile="sdxl_illustrious")
        project["recipe"]["checkpoint"] = "My Checkpoint"
        project["scene"]["options"] = ["style_anime"]
        project["weights"] = {"scene:style_anime": 2.0}
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"])
        self.assertIn("checkpoint quality", compiled["positive"])
        self.assertIn("(anime style:1.4)", compiled["positive"])
        self.assertIn("checkpoint negative", compiled["negative"])
        self.assertEqual(compiled["tokens"]["limit"], 33)
        self.assertIn("checkpoint_profile_applied", {item["code"] for item in compiled["diagnostics"]})

    def test_project_overrides_take_precedence_over_checkpoint(self):
        asset = self._upload_checkpoint(filename="priority.safetensors", name="Priority Checkpoint")
        self.put_json(
            f"/api/assets/{asset['id']}/profile/",
            {"profile_overrides": {"quality_tags": ["asset quality"], "token_limit": 33}},
        )
        project = self.create_project(profile="sdxl_illustrious")
        project["recipe"]["checkpoint"] = "priority.safetensors"
        project["profile_overrides"] = {"quality_tags": ["project quality"], "token_limit": 20}
        compiled = compile_project(project)
        self.assertIn("project quality", compiled["positive"])
        self.assertNotIn("asset quality", compiled["positive"])
        self.assertEqual(compiled["tokens"]["limit"], 20)

    def test_asset_profile_endpoint_rejects_non_checkpoint(self):
        upload = SimpleUploadedFile("some-lora.safetensors", b"fake-lora", content_type="application/octet-stream")
        response = self.client.post(
            "/api/hub/upload/",
            {"file": upload, "asset_type": "lora", "name": "Some LoRA"},
        )
        asset = response.json()["asset"]
        rejected = self.put_json(
            f"/api/assets/{asset['id']}/profile/",
            {"profile_overrides": {"quality_tags": ["x"]}},
        )
        self.assertEqual(rejected.status_code, 400, rejected.content)
        self.assertIn("checkpoint", rejected.json()["error"])


class CheckpointRecipeDefaultsTests(StudioTestBase):
    def _upload_checkpoint(self, filename: str, name: str = "", content: bytes = b"fake-model") -> dict:
        upload = SimpleUploadedFile(filename, content, content_type="application/octet-stream")
        response = self.client.post(
            "/api/hub/upload/",
            {"file": upload, "asset_type": "checkpoint", "name": name},
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["asset"]

    def test_noobai_branch_detection_and_auto_fill(self):
        vpred = self._upload_checkpoint("noobaiXLVpred1.0.safetensors", content=b"vpred-model")
        self.assertEqual(vpred["prediction_variant"], "vpred")
        self.assertEqual(vpred["recommended_profile"], "sdxl_noobai")
        self.assertEqual(vpred["recipe_defaults"]["prediction"], "v_pred")
        self.assertLess(vpred["recipe_defaults"]["cfg"], 5.0)
        epsilon = self._upload_checkpoint("NoobAI-XL 1.1.safetensors", content=b"epsilon-model")
        self.assertEqual(epsilon["prediction_variant"], "epsilon")
        self.assertEqual(epsilon["recipe_defaults"]["prediction"], "epsilon")
        self.assertGreater(epsilon["recipe_defaults"]["cfg"], 5.0)
        unknown = self._upload_checkpoint("some-other-model.safetensors", content=b"plain-model")
        self.assertEqual(unknown["prediction_variant"], "")
        self.assertEqual(unknown["recommended_profile"], "")
        self.assertEqual(unknown["recipe_defaults"], {})

    def test_other_sdxl_subprofiles_receive_recipe_defaults(self):
        pony = self._upload_checkpoint("Pony Diffusion V6 XL.safetensors", content=b"pony-model")
        self.assertEqual(pony["recommended_profile"], "sdxl_pony")
        self.assertEqual(pony["recipe_defaults"]["steps"], 30)
        self.assertEqual(pony["recipe_defaults"]["sampler"], "euler_a")
        self.assertEqual(pony["recipe_defaults"]["cfg"], 7.0)
        self.assertNotIn("prediction", pony["recipe_defaults"])
        illustrious_v2 = self._upload_checkpoint("Illustrious XL v2.0.safetensors", content=b"illustrious-v2-model")
        self.assertEqual(illustrious_v2["recommended_profile"], "sdxl_illustrious_v2")
        self.assertEqual(illustrious_v2["recipe_defaults"]["steps"], 28)
        illustrious = self._upload_checkpoint("Illustrious XL 0.1.safetensors", content=b"illustrious-model")
        self.assertEqual(illustrious["recommended_profile"], "sdxl_illustrious")
        self.assertEqual(illustrious["recipe_defaults"]["steps"], 28)
        anima_turbo = self._upload_checkpoint("Anima Turbo.safetensors", content=b"anima-turbo-model")
        self.assertEqual(anima_turbo["recommended_profile"], "anima_turbo")
        self.assertEqual(anima_turbo["recipe_defaults"]["steps"], 12)
        anima_aesthetic = self._upload_checkpoint("Anima Aesthetic.safetensors", content=b"anima-aesthetic-model")
        self.assertEqual(anima_aesthetic["recommended_profile"], "anima_aesthetic")
        anima_base = self._upload_checkpoint("Anima.safetensors", content=b"anima-base-model")
        self.assertEqual(anima_base["recommended_profile"], "anima")
        animations = self._upload_checkpoint("Animagine XL 4.0.safetensors", content=b"animagine-model")
        self.assertEqual(animations["recommended_profile"], "sdxl_animagine")
        self.assertEqual(animations["recipe_defaults"]["sampler"], "euler_a")
        project = self.create_project(profile="sdxl_pony")
        project["recipe"]["checkpoint"] = "Pony Diffusion V6 XL.safetensors"
        recipe = resolve_recipe(project)
        self.assertEqual(recipe["steps"], 30)
        self.assertEqual(recipe["defaults_applied"]["steps"], "checkpoint:Pony Diffusion V6 XL.safetensors")

    def test_recipe_defaults_applied_with_provenance_and_explicit_wins(self):
        self._upload_checkpoint("noobaiXLVpred1.0.safetensors")
        project = self.create_project(profile="sdxl_noobai")
        project["recipe"]["checkpoint"] = "noobaiXLVpred1.0.safetensors"
        recipe = resolve_recipe(project)
        self.assertEqual(recipe["prediction"], "v_pred")
        self.assertEqual(recipe["sampler"], "euler_a")
        self.assertEqual(recipe["steps"], 28)
        self.assertIn("defaults_applied", recipe)
        self.assertEqual(recipe["defaults_applied"]["sampler"], "checkpoint:noobaiXLVpred1.0.safetensors")
        project["recipe"]["steps"] = 12
        project["recipe"]["cfg"] = 2.5
        recipe2 = resolve_recipe(project)
        self.assertEqual(recipe2["steps"], 12)
        self.assertEqual(recipe2["cfg"], 2.5)
        self.assertNotIn("steps", recipe2["defaults_applied"])

    def test_compile_reports_variant_and_recommended_profile(self):
        self._upload_checkpoint("NoobAI-XL 1.1.safetensors")
        project = self.create_project(profile="sdxl_illustrious")
        project["recipe"]["checkpoint"] = "NoobAI-XL 1.1.safetensors"
        compiled = compile_project(project)
        codes = {item["code"] for item in compiled["diagnostics"]}
        self.assertIn("checkpoint_prediction_variant", codes)
        self.assertIn("checkpoint_recommended_profile", codes)

    def test_profile_endpoint_roundtrip_and_sanitization(self):
        asset = self._upload_checkpoint("plain-model.safetensors")
        response = self.put_json(
            f"/api/assets/{asset['id']}/profile/",
            {
                "prediction_variant": "vpred",
                "recommended_profile": "sdxl_noobai",
                "recipe_defaults": {"sampler": "dpmpp_2m", "scheduler": "karras", "steps": 20, "cfg": 5.5, "prediction": "v_pred"},
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["prediction_variant"], "vpred")
        self.assertEqual(data["recommended_profile"], "sdxl_noobai")
        self.assertEqual(data["recipe_defaults"]["steps"], 20)
        self.assertEqual(data["recipe_defaults"]["cfg"], 5.5)
        response2 = self.put_json(
            f"/api/assets/{asset['id']}/profile/",
            {"prediction_variant": "bogus", "recommended_profile": "bogus", "recipe_defaults": {"steps": 9999, "cfg": -3, "sampler": "x" * 200}},
        )
        data2 = response2.json()
        self.assertEqual(data2["prediction_variant"], "")
        self.assertEqual(data2["recommended_profile"], "")
        self.assertEqual(data2["recipe_defaults"], {"sampler": "x" * 40})

    def test_export_includes_prediction_and_defaults_report(self):
        self._upload_checkpoint("noobaiXLVpred1.0.safetensors")
        project = self.create_project(profile="sdxl_noobai")
        project["recipe"]["checkpoint"] = "noobaiXLVpred1.0.safetensors"
        data, _filename = export_project_zip(project)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            settings_text = archive.read("settings.txt").decode("utf-8")
            report_text = archive.read("report.md").decode("utf-8")
            recipe = json.loads(archive.read("recipe.json").decode("utf-8"))
        self.assertIn("Prediction: v_pred", settings_text)
        self.assertIn("defaults_applied", recipe)
        self.assertIn("NoobAI-XL rama vpred", report_text)

    def _safetensors_bytes(self, metadata: dict) -> bytes:
        header = {"__metadata__": metadata}
        raw = json.dumps(header).encode("utf-8")
        return struct.pack("<Q", len(raw)) + raw

    def test_noobai_branch_detected_from_safetensors_metadata(self):
        content = self._safetensors_bytes(
            {"modelspec.title": "NoobAI-XL V-Pred 1.0", "ss_base_model_version": "SDXL 1.0"}
        )
        upload = SimpleUploadedFile("mystery-checkpoint.safetensors", content, content_type="application/octet-stream")
        response = self.client.post("/api/hub/upload/", {"file": upload, "asset_type": "checkpoint", "name": ""})
        self.assertEqual(response.status_code, 200, response.content)
        asset = response.json()["asset"]
        self.assertEqual(asset["prediction_variant"], "vpred")
        self.assertEqual(asset["recommended_profile"], "sdxl_noobai")
        self.assertEqual(asset["recipe_defaults"]["prediction"], "v_pred")

    def test_noobai_metadata_wins_over_filename(self):
        content = self._safetensors_bytes({"modelspec.title": "NoobAI-XL epsilon 1.1"})
        upload = SimpleUploadedFile("noobaiXLVpred1.0.safetensors", content, content_type="application/octet-stream")
        response = self.client.post("/api/hub/upload/", {"file": upload, "asset_type": "checkpoint", "name": ""})
        self.assertEqual(response.status_code, 200, response.content)
        asset = response.json()["asset"]
        self.assertEqual(asset["prediction_variant"], "epsilon")
        self.assertEqual(asset["recipe_defaults"]["prediction"], "epsilon")


class PagePlannerTests(StudioTestBase):
    def _project_with_pages(self) -> tuple[dict, dict]:
        project = self.create_project(title="Comic plan")
        character = {
            "id": "c1",
            "name": "Hero",
            "gender": "female",
            "age_class": "adult",
            "options": ["hair_blue"],
        }
        pages = [
            {
                "id": "pg1",
                "title": "Page A",
                "reading_order": "rtl",
                "layout": "two_columns",
                "panels": [
                    {
                        "id": "pn1",
                        "x": 0,
                        "y": 0,
                        "width": 0.5,
                        "height": 1,
                        "prompt": "in a forest",
                        "environment": "sunny",
                        "characters": ["c1"],
                    },
                    {
                        "id": "pn2",
                        "x": 0.5,
                        "y": 0,
                        "width": 0.5,
                        "height": 1,
                        "prompt": "a castle",
                        "dialogue": "Hello",
                        "caption": "Once upon a time",
                        "characters": [],
                    },
                ],
            }
        ]
        response = self.put_json(
            f"/api/projects/{project['id']}/",
            {"characters": [character], "pages": pages},
        )
        self.assertEqual(response.status_code, 200, response.content)
        return project, response.json()["project"]

    def test_pages_are_normalized_and_panel_prompts_use_characters(self):
        _, project = self._project_with_pages()
        self.assertEqual(len(project["pages"]), 1)
        self.assertEqual(project["pages"][0]["reading_order"], "rtl")
        self.assertEqual(len(project["pages"][0]["panels"]), 2)
        plan = compile_page_plan(project)
        self.assertEqual(plan["page_count"], 1)
        self.assertEqual(plan["panel_count"], 2)
        first = plan["pages"][0]["panels"][0]
        second = plan["pages"][0]["panels"][1]
        self.assertIn("blue hair", first["compiled"]["positive"])
        self.assertIn("in a forest", first["compiled"]["positive"])
        self.assertIn("a castle", second["compiled"]["positive"])
        self.assertNotIn("blue hair", second["compiled"]["positive"])
        self.assertEqual(second["dialogue"], "Hello")
        self.assertEqual(second["caption"], "Once upon a time")
        self.assertEqual(first["characters"][0]["name"], "Hero")

    def test_page_plan_is_included_in_export_zip(self):
        project, saved = self._project_with_pages()
        response = self.client.get(f"/api/projects/{project['id']}/export/")
        self.assertEqual(response.status_code, 200, response.content)
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        names = set(archive.namelist())
        self.assertIn("pages.json", names)
        self.assertIn("pages/page-01-panel-01.txt", names)
        self.assertIn("pages/page-01-panel-02.txt", names)
        self.assertIn("pages/page-01.png", names)
        png_bytes = archive.read("pages/page-01.png")
        self.assertEqual(png_bytes[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn("pages/page-01-wireframe.svg", names)
        self.assertIn(b"<svg", archive.read("pages/page-01-wireframe.svg"))
        self.assertIn(b"blue hair", archive.read("pages/page-01-panel-01.txt"))
        self.assertIn(b"a castle", archive.read("pages/page-01-panel-02.txt"))
        manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(manifest["page_plan"]["pages"], 1)
        self.assertEqual(manifest["page_plan"]["panels"], 2)
        self.assertEqual(manifest["page_plan"]["prompts"], 2)
        self.assertEqual(manifest["page_plan"]["wireframes"], 1)
        self.assertEqual(manifest["page_plan"]["renders"], 1)
        self.assertEqual(len(saved["pages"]), 1)

    def test_blocked_panel_blocks_export(self):
        project = self.create_project(title="Blocked page")
        self.ack_nsfw()
        response = self.put_json(
            f"/api/projects/{project['id']}/",
            {
                "content_mode": "nsfw",
                "content_rating": "explicit",
                "characters": [
                    {
                        "id": "c1",
                        "name": "Adult",
                        "gender": "female",
                        "age_class": "adult",
                        "options": [],
                    }
                ],
                "pages": [
                    {
                        "id": "pg1",
                        "title": "Blocked",
                        "reading_order": "ltr",
                        "panels": [
                            {
                                "id": "pn1",
                                "x": 0,
                                "y": 0,
                                "width": 1,
                                "height": 1,
                                "prompt": "child",
                                "characters": ["c1"],
                            }
                        ],
                    }
                ],
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        saved = response.json()["project"]
        plan = compile_page_plan(saved)
        self.assertEqual(plan["blocked_panel_count"], 1)
        export = self.client.get(f"/api/projects/{project['id']}/export/")
        self.assertEqual(export.status_code, 409, export.content)
        self.assertEqual(export.json()["code"], "export_blocked")


class PageRenderTests(StudioTestBase):
    def _project_with_pages(self) -> tuple[dict, dict]:
        return PagePlannerTests._project_with_pages(self)

    def _png_bytes(self, color=(200, 30, 30), size=(64, 64)) -> bytes:
        buffer = io.BytesIO()
        Image.new("RGB", size, color).save(buffer, format="PNG")
        return buffer.getvalue()

    def _encode_png(self, color=(200, 30, 30), size=(64, 64)) -> str:
        return base64.b64encode(self._png_bytes(color, size)).decode("ascii")

    @staticmethod
    def _json_response(data, status=200):
        response = Mock(status_code=status)
        response.json.return_value = data
        return response

    def test_page_render_settings_availability_and_ui_controls(self):
        from .services.page_render import page_render_availability

        save_settings({"page_render_backend": "bogus", "a1111_url": "not-a-url"})
        prefs = load_settings()
        self.assertEqual(prefs["page_render_backend"], "disabled")
        self.assertEqual(prefs["a1111_url"], "")
        project, _ = self._project_with_pages()
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertContains(page, 'data-page-render-available="false"')
        self.assertContains(page, "El render final de páginas está desactivado")

        save_settings({"page_render_backend": "a1111", "a1111_url": "http://127.0.0.1:7860/"})
        info = page_render_availability()
        self.assertTrue(info["available"])
        self.assertEqual(info["backend"], "a1111")
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertContains(page, 'data-page-render-available="true"')
        self.assertContains(page, "El render final de páginas está configurado")
        self.assertContains(page, 'data-page-render-label="A1111/Forge WebUI API"')
        save_settings({"page_render_backend": "comfyui"})
        missing_comfy = page_render_availability()
        self.assertFalse(missing_comfy["available"])
        self.assertIn("ComfyUI", missing_comfy["reason"])
        save_settings({"page_render_backend": "comfyui", "comfyui_url": "http://127.0.0.1:8188/"})
        comfy = page_render_availability()
        self.assertTrue(comfy["available"])
        self.assertEqual(comfy["backend_label"], "ComfyUI API")
        save_settings({"page_render_backend": "swarmui"})
        missing_swarm = page_render_availability()
        self.assertFalse(missing_swarm["available"])
        self.assertIn("SwarmUI", missing_swarm["reason"])
        save_settings({"page_render_backend": "swarmui", "swarmui_url": "http://127.0.0.1:7801/"})
        swarm = page_render_availability()
        self.assertTrue(swarm["available"])
        self.assertEqual(swarm["backend_label"], "SwarmUI API")
        settings_page = self.client.get("/settings/")
        self.assertContains(settings_page, 'id="settings-page-render-backend"')
        self.assertContains(settings_page, 'id="settings-a1111-url"')
        self.assertContains(settings_page, 'id="settings-comfyui-url"')
        self.assertContains(settings_page, 'value="comfyui"')
        self.assertContains(settings_page, 'value="swarmui"')
        project_js = Path(settings.BASE_DIR, "studio", "static", "studio", "project.js").read_text(encoding="utf-8")
        for marker in ("renderPage", "data-render-page", "pageRender", "pageRenderResultHtml", "pageRenderBackendLabel"):
            self.assertIn(marker, project_js)

    def test_page_render_service_sends_prompts_and_composes_final_png(self):
        from .services.page_render import load_page_render, render_page_image

        project, _ = self._project_with_pages()
        response = self.put_json(
            f"/api/projects/{project['id']}/",
            {
                "recipe": {
                    "checkpoint": "C:\\models\\comic.safetensors",
                    "sampler": "DPM++ 2M",
                    "scheduler": "Karras",
                    "steps": 30,
                    "cfg": 5.5,
                    "seed": 1234,
                    "vae": "Automatic",
                }
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        saved = response.json()["project"]
        save_settings({"page_render_backend": "a1111", "a1111_url": "http://127.0.0.1:7860/"})
        backend_response = Mock(status_code=200)
        backend_response.json.return_value = {"images": [self._encode_png()]}
        with patch("studio.services.page_render.requests.post", return_value=backend_response) as fake_post:
            result = render_page_image(saved, "pg1", preferences=load_settings(), width=600, height=800)
        self.assertEqual(fake_post.call_count, 2)
        first_args, first_kwargs = fake_post.call_args_list[0]
        first_payload = first_kwargs["json"]
        second_payload = fake_post.call_args_list[1].kwargs["json"]
        self.assertEqual(first_args[0], "http://127.0.0.1:7860/sdapi/v1/txt2img")
        self.assertIn("blue hair", first_payload["prompt"])
        self.assertIn("in a forest", first_payload["prompt"])
        self.assertNotIn("blue hair", second_payload["prompt"])
        self.assertIn("a castle", second_payload["prompt"])
        self.assertEqual(first_payload["steps"], 30)
        self.assertEqual(first_payload["cfg_scale"], 5.5)
        self.assertEqual(first_payload["sampler_name"], "DPM++ 2M")
        self.assertEqual(first_payload["scheduler"], "Karras")
        self.assertEqual(first_payload["seed"], 1234)
        self.assertEqual(first_payload["override_settings"]["sd_model_checkpoint"], "comic")
        self.assertNotIn("sd_vae", first_payload["override_settings"])
        self.assertEqual(first_payload["width"] % 8, 0)
        self.assertEqual(first_payload["height"] % 8, 0)
        self.assertGreaterEqual(min(first_payload["width"], first_payload["height"]), 256)
        self.assertLessEqual(max(first_payload["width"], first_payload["height"]), 1024)
        self.assertEqual(result["panel_count"], 2)
        self.assertIn("/pages/renders/", result["image_url"])
        metadata, image_path = load_page_render(saved["id"], result["render_id"])
        self.assertEqual(metadata["page_id"], "pg1")
        self.assertEqual(len(metadata["panels"]), 2)
        final_image = Image.open(image_path).convert("RGB")
        self.assertEqual(final_image.size, (600, 800))
        self.assertEqual(final_image.getpixel((98, 162)), (200, 30, 30))

    def test_page_render_comfyui_api_backend(self):
        from .services.page_render import render_page_image

        project, _ = self._project_with_pages()
        updated = self.put_json(
            f"/api/projects/{project['id']}/",
            {
                "recipe": {
                    "checkpoint": "comic.safetensors",
                    "sampler": "euler",
                    "scheduler": "karras",
                    "steps": 25,
                    "cfg": 6,
                    "seed": 7,
                    "controlnet": "should-not-be-used",
                }
            },
        )
        self.assertEqual(updated.status_code, 200, updated.content)
        saved = updated.json()["project"]
        save_settings({"page_render_backend": "comfyui", "comfyui_url": "http://127.0.0.1:8188/"})
        png_bytes = self._png_bytes()
        submitted: list[str] = []

        def post_side_effect(url, **kwargs):
            self.assertTrue(url.endswith("/prompt"))
            prompt_id = f"pid-{len(submitted) + 1}"
            submitted.append(prompt_id)
            return self._json_response({"prompt_id": prompt_id})

        def get_side_effect(url, **kwargs):
            if "/history/" in url:
                prompt_id = url.rsplit("/", 1)[-1]
                return self._json_response(
                    {
                        prompt_id: {
                            "status": {"completed": True, "status_str": "success"},
                            "outputs": {"9": {"images": [{"filename": f"{prompt_id}.png", "subfolder": "", "type": "output"}]}},
                        }
                    }
                )
            if url.endswith("/view"):
                response = Mock(status_code=200)
                response.content = png_bytes
                return response
            raise AssertionError(url)

        with patch("studio.services.page_render.requests.post", side_effect=post_side_effect) as fake_post, patch(
            "studio.services.page_render.requests.get", side_effect=get_side_effect
        ) as fake_get:
            result = render_page_image(saved, "pg1", preferences=load_settings(), width=600, height=800)
        self.assertEqual(fake_post.call_count, 2)
        self.assertGreaterEqual(fake_get.call_count, 4)
        self.assertEqual(submitted, ["pid-1", "pid-2"])
        first_payload = fake_post.call_args_list[0].kwargs["json"]
        workflow = first_payload["prompt"]
        self.assertIn("client_id", first_payload)
        self.assertEqual(workflow["4"]["class_type"], "CheckpointLoaderSimple")
        self.assertEqual(workflow["4"]["inputs"]["ckpt_name"], "comic.safetensors")
        self.assertIn("blue hair", workflow["6"]["inputs"]["text"])
        self.assertIn("in a forest", workflow["6"]["inputs"]["text"])
        self.assertIn("worst quality", workflow["7"]["inputs"]["text"])
        self.assertEqual(workflow["5"]["inputs"]["width"] % 8, 0)
        self.assertEqual(workflow["5"]["inputs"]["height"] % 8, 0)
        self.assertNotIn("ControlNetLoader", {node["class_type"] for node in workflow.values()})
        self.assertEqual(result["backend"], "comfyui")
        self.assertEqual(result["backend_label"], "ComfyUI API")
        self.assertEqual(result["panel_count"], 2)
        self.assertTrue(any("plantilla estándar" in warning for warning in result["warnings"]))

    def test_page_render_swarmui_api_backend(self):
        from .services.page_render import render_page_image

        project, _ = self._project_with_pages()
        updated = self.put_json(
            f"/api/projects/{project['id']}/",
            {
                "recipe": {
                    "checkpoint": "comic.safetensors",
                    "sampler": "Euler a",
                    "scheduler": "Karras",
                    "steps": 25,
                    "cfg": 6.5,
                    "seed": 7,
                    "vae": "Automatic",
                }
            },
        )
        self.assertEqual(updated.status_code, 200, updated.content)
        saved = updated.json()["project"]
        save_settings({"page_render_backend": "swarmui", "swarmui_url": "http://127.0.0.1:7801/"})
        save_provider_secrets({"swarmui_token": "tok123"})
        png_bytes = self._png_bytes()

        def post_side_effect(url, **kwargs):
            if url.endswith("/API/GetNewSession"):
                return self._json_response({"session_id": "sess-1"})
            if url.endswith("/API/GenerateText2Image"):
                return self._json_response({"images": ["View/local/raw/out.png"]})
            raise AssertionError(url)

        def get_side_effect(url, **kwargs):
            self.assertTrue(url.endswith("/View/local/raw/out.png"))
            response = Mock(status_code=200)
            response.content = png_bytes
            return response

        with patch("studio.services.page_render.requests.post", side_effect=post_side_effect) as fake_post, patch(
            "studio.services.page_render.requests.get", side_effect=get_side_effect
        ):
            result = render_page_image(saved, "pg1", preferences=load_settings(), width=600, height=800)
        generate_calls = [call for call in fake_post.call_args_list if call.args[0].endswith("/API/GenerateText2Image")]
        self.assertEqual(len(generate_calls), 2)
        payload = generate_calls[0].kwargs["json"]
        self.assertEqual(payload["session_id"], "sess-1")
        self.assertEqual(payload["images"], 1)
        self.assertIn("blue hair", payload["prompt"])
        self.assertIn("worst quality", payload["negativeprompt"])
        self.assertEqual(payload["model"], "comic.safetensors")
        self.assertEqual(payload["steps"], 25)
        self.assertEqual(payload["cfgscale"], 6.5)
        self.assertEqual(payload["seed"], 7)
        self.assertEqual(payload["sampler"], "Euler a")
        self.assertEqual(payload["scheduler"], "Karras")
        self.assertNotIn("vae", payload)
        self.assertEqual(generate_calls[0].kwargs.get("cookies"), {"swarm_token": "tok123"})
        self.assertEqual(result["backend"], "swarmui")
        self.assertEqual(result["backend_label"], "SwarmUI API")
        self.assertEqual(result["panel_count"], 2)

    def test_page_render_surfaces_backend_http_error(self):
        from .services.page_render import render_page_image

        _, project = self._project_with_pages()
        save_settings({"page_render_backend": "a1111", "a1111_url": "http://127.0.0.1:7860/"})
        backend_response = Mock(status_code=404)
        backend_response.text = "missing"
        with patch("studio.services.page_render.requests.post", return_value=backend_response):
            with self.assertRaisesRegex(ValueError, "404"):
                render_page_image(project, "pg1", preferences=load_settings(), width=600, height=800)

    def test_page_render_api_requires_backend_and_serves_image(self):
        project, _ = self._project_with_pages()
        disabled = self.post_json(f"/api/projects/{project['id']}/pages/render/", {"page_id": "pg1"})
        self.assertEqual(disabled.status_code, 400, disabled.content)
        self.assertIn("render", disabled.json()["error"].lower())
        save_settings({"page_render_backend": "a1111", "a1111_url": "http://127.0.0.1:7860/"})
        backend_response = Mock(status_code=200)
        backend_response.json.return_value = {"images": [self._encode_png()]}
        with patch("studio.services.page_render.requests.post", return_value=backend_response):
            response = self.post_json(f"/api/projects/{project['id']}/pages/render/", {"page_id": "pg1"})
        self.assertEqual(response.status_code, 200, response.content)
        render = response.json()["render"]
        fetched = self.client.get(render["image_url"])
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched["Content-Type"], "image/png")
        image_bytes = b"".join(fetched.streaming_content)
        self.assertTrue(image_bytes.startswith(b"\x89PNG"))
        fetched.close()
        download = self.client.get(render["download_url"])
        self.assertEqual(download.status_code, 200)
        self.assertIn("attachment", download["Content-Disposition"])
        download.close()
        listing = self.client.get(f"/api/projects/{project['id']}/pages/renders/")
        self.assertEqual(listing.status_code, 200, listing.content)
        renders = listing.json()["renders"]
        self.assertEqual(renders[0]["render_id"], render["render_id"])
        self.assertEqual(renders[0]["image_url"], render["image_url"])
        missing = self.post_json(f"/api/projects/{project['id']}/pages/render/", {})
        self.assertEqual(missing.status_code, 400, missing.content)

        from .services.storage import load_project, save_project

        stored = load_project(project["id"])
        stored["content_mode"] = "nsfw"
        save_project(stored)
        gated = self.post_json(f"/api/projects/{project['id']}/pages/render/", {"page_id": "pg1"})
        self.assertEqual(gated.status_code, 403, gated.content)
        self.assertEqual(gated.json()["code"], "nsfw_gate_required")

    def test_page_render_api_uses_unsaved_project_candidate(self):
        from copy import deepcopy

        project, saved = self._project_with_pages()
        save_settings({"page_render_backend": "a1111", "a1111_url": "http://127.0.0.1:7860/"})
        pages = deepcopy(saved["pages"])
        pages[0]["panels"][0]["prompt"] = "unsaved forest marker"
        backend_response = Mock(status_code=200)
        backend_response.json.return_value = {"images": [self._encode_png()]}
        with patch("studio.services.page_render.requests.post", return_value=backend_response) as fake_post:
            response = self.post_json(
                f"/api/projects/{project['id']}/pages/render/",
                {"page_id": "pg1", "project": {"pages": pages}},
            )
        self.assertEqual(response.status_code, 200, response.content)
        first_payload = fake_post.call_args_list[0].kwargs["json"]
        self.assertIn("unsaved forest marker", first_payload["prompt"])
        stored = self.client.get(f"/api/projects/{project['id']}/").json()["project"]
        self.assertEqual(stored["pages"][0]["panels"][0]["prompt"], "in a forest")

    def test_page_render_refuses_blocked_panels_before_calling_backend(self):
        from .services.page_render import render_page_image

        preferences = {
            "page_render_backend": "a1111",
            "a1111_url": "http://127.0.0.1:7860/",
            "language": "es",
        }
        plan = {
            "pages": [
                {
                    "id": "pg1",
                    "title": "Blocked page",
                    "panels": [{"index": 1, "compiled": {"blocked": True, "positive": "", "negative": ""}}],
                }
            ]
        }
        with patch("studio.services.page_render.compile_page_plan", return_value=plan), patch(
            "studio.services.page_render.requests.post"
        ) as fake_post:
            with self.assertRaisesRegex(ValueError, "bloqueados"):
                render_page_image({"id": "p1"}, "pg1", preferences=preferences)
        fake_post.assert_not_called()


class RegionalPromptingTests(StudioTestBase):
    def _project_with_regions(self) -> tuple[dict, dict]:
        project = self.create_project(title="Regional plan")
        response = self.put_json(
            f"/api/projects/{project['id']}/",
            {
                "characters": [
                    {
                        "id": "c1",
                        "name": "Hero",
                        "gender": "female",
                        "age_class": "adult",
                        "options": ["hair_blue"],
                    }
                ],
                "regions": [
                    {
                        "id": "rg1",
                        "name": "Left",
                        "x": 0,
                        "y": 0,
                        "width": 0.5,
                        "height": 1,
                        "weight": 1.2,
                        "prompt": "forest",
                        "negative": "blur",
                        "characters": ["c1"],
                    },
                    {
                        "id": "rg2",
                        "name": "Right",
                        "x": 0.5,
                        "y": 0,
                        "width": 0.5,
                        "height": 0.5,
                        "weight": 1.0,
                        "prompt": "castle",
                        "characters": [],
                    },
                ],
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        return project, response.json()["project"]

    def test_regions_export_plan_mask_and_a1111_adapter(self):
        project, saved = self._project_with_regions()
        self.assertEqual(saved["regions"][0]["weight"], 1.2)
        self.assertEqual(saved["regions"][0]["name"], "Left")
        response = self.client.get(f"/api/projects/{project['id']}/export/")
        self.assertEqual(response.status_code, 200, response.content)
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        names = set(archive.namelist())
        self.assertIn("regions.json", names)
        self.assertIn("regions/regional_mask.png", names)
        self.assertIn("regions/a1111_regional_prompter.json", names)
        self.assertIn("regions/a1111_prompt.txt", names)
        plan = json.loads(archive.read("regions.json"))
        self.assertEqual(plan["format"], "sd-prompter-studio-region-plan")
        self.assertEqual(len(plan["regions"]), 2)
        self.assertEqual(plan["regions"][0]["color"], "#804040")
        self.assertEqual(plan["regions"][1]["color"], "#408080")
        self.assertEqual(plan["regions"][0]["characters"][0]["name"], "Hero")
        adapter = json.loads(archive.read("regions/a1111_regional_prompter.json"))
        self.assertEqual(adapter["adapter"], "a1111-forge-regional-prompter")
        self.assertEqual(adapter["status"], "experimental")
        self.assertIn("(forest:1.2)", adapter["prompt"])
        self.assertIn("castle", adapter["prompt"])
        self.assertIn("BREAK", adapter["prompt"])
        args = adapter["alwayson_scripts"]["Regional Prompter"]["args"]
        self.assertTrue(args[0])
        self.assertEqual(args[2], "Mask")
        self.assertTrue(args[8])
        self.assertEqual(args[16], "regions/regional_mask.png")
        mask = Image.open(io.BytesIO(archive.read("regions/regional_mask.png"))).convert("RGB")
        width = plan["mask_dimensions"]["width"]
        height = plan["mask_dimensions"]["height"]
        self.assertEqual(mask.size, (width, height))
        self.assertEqual(mask.getpixel((int(width * 0.25), int(height * 0.5))), (128, 64, 64))
        self.assertEqual(mask.getpixel((int(width * 0.75), int(height * 0.25))), (64, 128, 128))
        self.assertEqual(mask.getpixel((int(width * 0.75), int(height * 0.75))), (255, 255, 255))
        # Matrix mode (experimental alternative for Regional Prompter).
        self.assertIn("regions/a1111_matrix.json", names)
        self.assertIn("regions/a1111_matrix_prompt.txt", names)
        matrix = json.loads(archive.read("regions/a1111_matrix.json"))
        self.assertEqual(matrix["mode"], "Matrix")
        self.assertEqual(matrix["grid"], [[0, 1]])
        self.assertIn("ADDCOL", matrix["prompt"])
        self.assertIn("forest", matrix["prompt"])
        self.assertIn("castle", matrix["prompt"])
        matrix_args = matrix["alwayson_scripts"]["Regional Prompter"]["args"]
        self.assertEqual(matrix_args[2], "Matrix")
        manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(manifest["regional_prompting"]["matrix"], "regions/a1111_matrix.json")

    def test_forge_couple_export_advanced_and_mask(self):
        project, saved = self._project_with_regions()
        saved.setdefault("recipe", {})["regional_backend"] = "forge_couple"
        updated = self.put_json(f"/api/projects/{project['id']}/", saved)
        self.assertEqual(updated.status_code, 200, updated.content)
        response = self.client.get(f"/api/projects/{project['id']}/export/")
        self.assertEqual(response.status_code, 200, response.content)
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        names = set(archive.namelist())
        self.assertIn("regions/forge_couple.json", names)
        self.assertIn("regions/forge_couple_mask.json", names)
        self.assertIn("regions/forge_couple_prompt.txt", names)
        self.assertIn("regions/forge_couple_mask_01.png", names)
        plan = json.loads(archive.read("regions.json"))
        self.assertEqual(plan["backend"], "forge_couple")
        self.assertEqual(plan["adapter"]["file"], "regions/forge_couple.json")
        manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(manifest["regional_prompting"]["backend"], "forge_couple")
        self.assertEqual(manifest["regional_prompting"]["adapter"], "regions/forge_couple.json")
        self.assertEqual(manifest["regional_prompting"]["prompt_file"], "regions/forge_couple_prompt.txt")
        forge = json.loads(archive.read("regions/forge_couple.json"))
        self.assertEqual(forge["adapter"], "a1111-forge-couple")
        self.assertEqual(forge["mode"], "Advanced")
        self.assertEqual(forge["args"][:3], [True, True, "Advanced"])
        self.assertEqual(forge["alwayson_scripts"]["forge couple"]["args"], forge["args"])
        self.assertEqual(len(forge["prompt_lines"]), 3)
        self.assertEqual(len(forge["mapping"]), 3)
        self.assertEqual(forge["mapping"][0], [0.0, 1.0, 0.0, 1.0, 1.0])
        self.assertEqual(forge["mapping"][1][4], 1.2)
        self.assertEqual(forge["mapping"][2][4], 1.0)
        prompt_txt = archive.read("regions/forge_couple_prompt.txt").decode("utf-8").strip().splitlines()
        self.assertEqual(prompt_txt, forge["prompt_lines"])
        forge_mask = json.loads(archive.read("regions/forge_couple_mask.json"))
        self.assertEqual(forge_mask["mode"], "Mask")
        self.assertEqual(forge_mask["args"][:3], [True, True, "Mask"])
        self.assertEqual(forge_mask["args"][5], "First Line")
        self.assertEqual(len(forge_mask["args"][7]), 2)
        self.assertEqual(forge_mask["alwayson_scripts"]["forge couple"]["args"], forge_mask["args"])
        mask = Image.open(io.BytesIO(archive.read("regions/forge_couple_mask_01.png"))).convert("L")
        self.assertEqual(mask.size, (plan["mask_dimensions"]["width"], plan["mask_dimensions"]["height"]))
        self.assertEqual(mask.getpixel((int(mask.width * 0.25), int(mask.height * 0.25))), 255)
        self.assertEqual(mask.getpixel((int(mask.width * 0.75), int(mask.height * 0.75))), 0)
        saved["recipe"]["regional_backend"] = "forge_couple_mask"
        updated_mask = self.put_json(f"/api/projects/{project['id']}/", saved)
        self.assertEqual(updated_mask.status_code, 200, updated_mask.content)
        mask_response = self.client.get(f"/api/projects/{project['id']}/export/")
        mask_archive = zipfile.ZipFile(io.BytesIO(mask_response.content))
        mask_plan = json.loads(mask_archive.read("regions.json"))
        mask_manifest = json.loads(mask_archive.read("manifest.json"))
        self.assertEqual(mask_plan["adapter"]["file"], "regions/forge_couple_mask.json")
        self.assertEqual(mask_manifest["regional_prompting"]["adapter"], "regions/forge_couple_mask.json")
        self.assertEqual(mask_manifest["regional_prompting"]["backend"], "forge_couple_mask")

    def test_swarmui_region_backend_export(self):
        project, saved = self._project_with_regions()
        saved.setdefault("recipe", {})["regional_backend"] = "swarmui_region"
        updated = self.put_json(f"/api/projects/{project['id']}/", saved)
        self.assertEqual(updated.status_code, 200, updated.content)
        response = self.client.get(f"/api/projects/{project['id']}/export/")
        self.assertEqual(response.status_code, 200, response.content)
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        names = set(archive.namelist())
        self.assertIn("regions/swarmui_prompt.txt", names)
        self.assertIn("regions/swarmui_negative.txt", names)
        prompt = archive.read("regions/swarmui_prompt.txt").decode("utf-8")
        self.assertIn("<region:0,0,0.5,1,1.2> forest", prompt)
        self.assertIn("<region:0.5,0,0.5,0.5,1> castle", prompt)
        self.assertNotIn("(forest:1.2)", prompt)
        plan = json.loads(archive.read("regions.json"))
        self.assertEqual(plan["backend"], "swarmui_region")
        self.assertEqual(plan["adapter"]["file"], "regions/swarmui_prompt.txt")
        self.assertEqual(plan["adapter"]["type"], "swarmui-region-syntax")
        self.assertTrue(any("SwarmUI" in warning and "negativos por región" in warning for warning in plan["warnings"]))
        manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(manifest["regional_prompting"]["backend"], "swarmui_region")
        self.assertEqual(manifest["regional_prompting"]["adapter"], "regions/swarmui_prompt.txt")
        self.assertEqual(manifest["regional_prompting"]["prompt_file"], "regions/swarmui_prompt.txt")

    def test_latent_couple_backend_export(self):
        project, saved = self._project_with_regions()
        saved.setdefault("recipe", {})["regional_backend"] = "latent_couple"
        updated = self.put_json(f"/api/projects/{project['id']}/", saved)
        self.assertEqual(updated.status_code, 200, updated.content)
        response = self.client.get(f"/api/projects/{project['id']}/export/")
        self.assertEqual(response.status_code, 200, response.content)
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        names = set(archive.namelist())
        self.assertIn("regions/latent_couple.json", names)
        self.assertIn("regions/latent_couple_prompt.txt", names)
        self.assertIn("regions/latent_couple_negative.txt", names)
        plan = json.loads(archive.read("regions.json"))
        self.assertEqual(plan["backend"], "latent_couple")
        self.assertEqual(plan["adapter"]["file"], "regions/latent_couple.json")
        self.assertEqual(plan["adapter"]["type"], "a1111-latent-couple")
        adapter = json.loads(archive.read("regions/latent_couple.json"))
        self.assertEqual(adapter["adapter"], "a1111-latent-couple")
        self.assertIn("AND", adapter["prompt"])
        self.assertEqual(len(adapter["prompt_chunks"]), 3)
        self.assertEqual(adapter["prompt_chunks"][1:], ["forest", "castle"])
        self.assertEqual(adapter["divisions"], "100:100,100:100,100:100")
        self.assertEqual(adapter["positions"], "0-100:0-100,0-100:0-50,0-50:50-100")
        self.assertEqual(adapter["weights"], "0.2,1,1")
        args = adapter["alwayson_scripts"]["Latent Couple extension"]["args"]
        self.assertEqual(args[:4], [True, "100:100,100:100,100:100", "0-100:0-100,0-100:0-50,0-50:50-100", "0.2,1,1"])
        self.assertEqual(args[4], adapter["end_at_step"])
        self.assertTrue(any("Latent Couple: la región 'Left'" in warning for warning in plan["warnings"]))
        self.assertTrue(any("Latent Couple no admite negativos" in warning for warning in plan["warnings"]))
        prompt = archive.read("regions/latent_couple_prompt.txt").decode("utf-8")
        self.assertIn("forest", prompt)
        self.assertNotIn("blur", prompt)
        self.assertEqual(
            archive.read("regions/latent_couple_negative.txt").decode("utf-8").strip(),
            plan["negative_prompt"],
        )
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertContains(page, 'value="latent_couple"')

    def test_regional_prompter_matrix_primary_backend(self):
        project, saved = self._project_with_regions()
        saved.setdefault("recipe", {})["regional_backend"] = "regional_prompter_matrix"
        updated = self.put_json(f"/api/projects/{project['id']}/", saved)
        self.assertEqual(updated.status_code, 200, updated.content)
        response = self.client.get(f"/api/projects/{project['id']}/export/")
        self.assertEqual(response.status_code, 200, response.content)
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        plan = json.loads(archive.read("regions.json"))
        manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(plan["backend"], "regional_prompter_matrix")
        self.assertEqual(plan["adapter"]["file"], "regions/a1111_matrix.json")
        self.assertEqual(plan["adapter"]["mode"], "Matrix")
        self.assertEqual(manifest["regional_prompting"]["adapter"], "regions/a1111_matrix.json")
        self.assertEqual(manifest["regional_prompting"]["prompt_file"], "regions/a1111_matrix_prompt.txt")
        self.assertIn("regions/a1111_matrix.json", archive.namelist())
        self.assertIn("regions/a1111_regional_prompter.json", archive.namelist())
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertContains(page, 'value="regional_prompter_matrix"')

    def test_matrix_layout_clusters_columns_and_rows(self):
        from .services.regions import _matrix_layout, _matrix_prompt

        regions = [
            {"x": 0.0, "y": 0.0, "width": 0.45, "height": 0.45},   # left-top
            {"x": 0.0, "y": 0.5, "width": 0.45, "height": 0.45},   # left-bottom
            {"x": 0.55, "y": 0.0, "width": 0.45, "height": 0.9},   # right
        ]
        grid = _matrix_layout(regions)
        self.assertEqual(grid, [[0, 2], [1, None]])
        prompt = _matrix_prompt("", ["A", "B", "C"], grid)
        self.assertIn("A ADDCOL C", prompt)
        self.assertIn("B ADDCOL", prompt)
        self.assertIn("ADDROW", prompt)

    def test_editor_renders_regions_on_silhouette(self):
        project, _saved = self._project_with_regions()
        response = self.client.get(f"/projects/{project['id']}/")
        self.assertEqual(response.status_code, 200, response.content)
        content = response.content.decode("utf-8")
        self.assertIn('id="silhouette-regions"', content)
        self.assertIn('id="silhouette-region-mode"', content)
        self.assertIn("project.draw_region", content)

    def test_regions_are_normalized(self):
        project = self.create_project()
        response = self.put_json(
            f"/api/projects/{project['id']}/",
            {
                "regions": [
                    {
                        "id": "rg1",
                        "x": 0.9,
                        "y": 0.8,
                        "width": 0.5,
                        "height": 0.5,
                        "weight": 9,
                        "characters": ["c1", "c1", "c2"],
                    }
                ]
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        region = response.json()["project"]["regions"][0]
        self.assertEqual(region["width"], 0.1)
        self.assertEqual(region["height"], 0.2)
        self.assertEqual(region["weight"], 3.0)
        self.assertEqual(region["characters"], ["c1", "c2"])
        self.assertEqual(region["name"], "Región 1")

    def test_blocked_region_blocks_export(self):
        project = self.create_project(title="Blocked region")
        self.ack_nsfw()
        response = self.put_json(
            f"/api/projects/{project['id']}/",
            {
                "content_mode": "nsfw",
                "content_rating": "explicit",
                "characters": [
                    {
                        "id": "c1",
                        "name": "Adult",
                        "gender": "female",
                        "age_class": "adult",
                        "options": [],
                    }
                ],
                "regions": [
                    {
                        "id": "rg1",
                        "name": "Bad region",
                        "x": 0,
                        "y": 0,
                        "width": 1,
                        "height": 1,
                        "prompt": "child",
                        "characters": ["c1"],
                    }
                ],
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        export = self.client.get(f"/api/projects/{project['id']}/export/")
        self.assertEqual(export.status_code, 409, export.content)
        self.assertEqual(export.json()["code"], "export_blocked")


class PackagingTests(StudioTestBase):
    def test_doctor_reports_environment_without_database(self):
        output = io.StringIO()
        call_command("studio_doctor", "--json", stdout=output)
        report = json.loads(output.getvalue())
        self.assertEqual(report["database"], "none")
        self.assertFalse(report["login_required"])
        self.assertTrue(report["data_dir_writable"])
        self.assertTrue(report["optional_modules"]["WhiteNoise"])
        self.assertIn("mercurial", report["repository_clients"])

    def test_whitenoise_serves_collected_static_in_production_mode(self):
        static_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, static_root, True)
        with override_settings(DEBUG=False, SECURE_SSL_REDIRECT=False, STATIC_ROOT=Path(static_root)):
            from studio.management.commands.studio_serve import _ensure_static_assets

            _ensure_static_assets(io.StringIO())
            self.assertTrue((Path(static_root) / "studio/studio.css").is_file())
            self.assertTrue((Path(static_root) / "studio/dashboard.js").is_file())
            self.assertTrue((Path(static_root) / "studio/project.js").is_file())
            page = self.client.get("/")
            self.assertContains(page, 'href="/static/studio/studio.css"')
            self.assertContains(page, 'src="/static/studio/dashboard.js"')
            project = new_project("Static assets")
            project_page = self.client.get(f"/projects/{project['id']}/")
            self.assertContains(project_page, 'href="/static/studio/studio.css"')
            self.assertContains(project_page, 'src="/static/studio/project.js"')
            for path in ("/static/studio/studio.css", "/static/studio/dashboard.js", "/static/studio/project.js"):
                with self.subTest(path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 200)
                    content = b"".join(response.streaming_content)
                    self.assertTrue(content)
                    response.close()


class SafetyTests(StudioTestBase):
    def test_sexual_minor_content_is_blocked(self):
        project = new_project("Safety")
        project["content_mode"] = "nsfw"
        project["content_rating"] = "explicit"
        project["characters"] = [
            {
                "id": "c1",
                "name": "Child character",
                "gender": "female",
                "age_class": "minor",
                "identity": "",
                "raw_tags": "",
                "options": [],
            }
        ]
        diagnostics = validate_safety(project)
        self.assertTrue(any(item["severity"] == "error" for item in diagnostics))
        compiled = compile_project(project)
        self.assertTrue(compiled["blocked"])
        self.assertEqual(compiled["positive"], "")
        self.assertIn("compile_blocked", {item["code"] for item in compiled["diagnostics"]})

    def test_unknown_age_is_blocked_in_sexual_content(self):
        project = new_project("Safety unknown")
        project["content_mode"] = "nsfw"
        project["characters"] = [{"id": "c1", "name": "Unknown", "gender": "other", "age_class": "unknown", "options": []}]
        self.assertTrue(compile_project(project)["blocked"])

    def test_adult_sexual_content_passes_hard_rule(self):
        project = new_project("Adult")
        project["content_mode"] = "nsfw"
        project["content_rating"] = "explicit"
        project["characters"] = [{"id": "c1", "name": "Adult", "gender": "female", "age_class": "adult", "options": ["age_adult", "eyes_blue"]}]
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"])
        self.assertTrue(compiled["positive"])

    def test_nsfw_compile_requires_age_gate(self):
        project = self.create_project()
        project["content_mode"] = "nsfw"
        project["characters"] = [{"id": "c1", "name": "Adult", "gender": "female", "age_class": "adult", "options": []}]
        self.ack_nsfw()
        response = self.put_json(f"/api/projects/{project['id']}/", project)
        self.assertEqual(response.status_code, 200, response.content)
        stored = response.json()["project"]
        self.client.cookies.clear()
        response = self.post_json(f"/api/projects/{stored['id']}/compile/", {"project": stored})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "nsfw_gate_required")
        # The project page must not expose the editor payload without the gate either.
        page = self.client.get(f"/projects/{stored['id']}/")
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "project-data")
        self.assertContains(page, "gate-hero")
        self.assertContains(page, "data-open-nsfw-gate")

    def test_nsfw_ack_cookie_works(self):
        response = self.client.get("/api/nsfw/status/")
        self.assertFalse(response.json()["ack"])
        self.ack_nsfw()
        response = self.client.get("/api/nsfw/status/")
        self.assertTrue(response.json()["ack"])
        self.assertEqual(response.json()["version"], DISCLAIMER_VERSION)
        self.assertTrue(self.client.cookies.get(NSFW_COOKIE))


class ConversionTests(StudioTestBase):
    def test_anima_swarm_to_illustrious_a1111(self):
        result = convert_prompt(
            positive="masterpiece, best quality, score_7, @foo, (chibi:2), blue eyes, <break>, detailed background",
            negative="worst quality, score_1, blurry",
            source_profile_id="anima",
            target_profile_id="sdxl_illustrious",
            source_ui_id="swarmui",
            target_ui_id="a1111",
        )
        self.assertIn("masterpiece", result["positive"])
        self.assertIn("(chibi:1.6)", result["positive"])
        self.assertIn("BREAK", result["positive"])
        self.assertIn("foo", result["positive"])
        self.assertNotIn("score_7", result["positive"])
        self.assertIn("blurry", result["negative"])
        self.assertNotIn("score_1", result["negative"])
        self.assertTrue(any(item["code"] == "weight_clamped" for item in result["diagnostics"]))
        self.assertTrue(result["diff"]["weights_adjusted"])
        # Two source segments must survive as two target segments.
        self.assertEqual(len(result["positive_segments"]), 2)

    def test_flux_target_has_no_negative(self):
        result = convert_prompt(
            positive="a cinematic portrait, soft light",
            negative="blurry",
            source_profile_id="sdxl",
            target_profile_id="flux",
            source_ui_id="a1111",
            target_ui_id="a1111",
        )
        self.assertEqual(result["negative"], "")
        self.assertTrue(any(item["code"] == "negative_unsupported" for item in result["diagnostics"]))
        self.assertEqual(result["positive_segments"], [result["positive"]])

    def test_parser_reads_weights(self):
        tokens = parse_prompt("masterpiece, (chibi:1.4), <lora:detail:0.8>, embedding:badhand", "a1111")
        self.assertTrue(any(token.text == "chibi" and abs(token.weight - 1.4) < 1e-6 for token in tokens))
        self.assertTrue(any(token.kind == "lora" and token.name == "detail" for token in tokens))
        self.assertTrue(any(token.kind == "embedding" and token.name == "badhand" for token in tokens))


class ApiTests(StudioTestBase):
    def test_settings_disabling_a_protection_requires_risk_ack(self):
        response = self.put_json("/api/settings/", {"blur_thumbnails": False})
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["code"], "nsfw_disclaimer_required")
        self.ack_nsfw()
        response = self.put_json("/api/settings/", {"blur_thumbnails": False})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["settings"]["blur_thumbnails"])
        # Reset restores the protective defaults and clears the ack.
        response = self.client.post("/api/protections/reset/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["settings"]["blur_thumbnails"])
        self.assertFalse(self.client.get("/api/nsfw/status/").json()["ack"])

    def test_provider_tokens_are_never_returned(self):
        self.ack_nsfw()
        response = self.post_json("/api/settings/secrets/", {"civitai_api_key": "secret-value-123"})
        self.assertEqual(response.status_code, 200)
        settings_response = self.client.get("/api/settings/").json()
        self.assertTrue(settings_response["secret_presence"]["civitai"])
        self.assertNotIn("secret-value-123", json.dumps(settings_response))

    def test_asset_upload_and_catalog(self):
        upload = SimpleUploadedFile("test-lora.safetensors", b"not-a-real-model", content_type="application/octet-stream")
        response = self.client.post(
            "/api/hub/upload/",
            {"file": upload, "asset_type": "lora", "name": "Test LoRA", "license": "test"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["asset"]["type"], "lora")
        self.assertNotIn("stored_path", data["asset"])
        self.assertNotIn("metadata", data["asset"])
        assets = self.client.get("/api/assets/").json()
        self.assertEqual(assets["count"], 1)
        self.assertNotIn("stored_path", assets["assets"][0])

    def test_adult_asset_preview_requires_gate(self):
        buffer = io.BytesIO()
        Image.new("RGB", (64, 64), (150, 80, 120)).save(buffer, format="PNG")
        preview = SimpleUploadedFile("preview.png", buffer.getvalue(), content_type="image/png")
        model = SimpleUploadedFile("adult-lora.safetensors", b"model", content_type="application/octet-stream")
        response = self.client.post(
            "/api/hub/upload/",
            {"file": model, "preview": preview, "asset_type": "lora", "name": "Adult test", "adult": "1"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        asset = response.json()["asset"]
        self.assertIn("nsfw", asset.get("content_flags", []))
        preview_url = f"/api/assets/{asset['id']}/preview/"
        blocked = self.client.get(preview_url)
        self.assertEqual(blocked.status_code, 403)
        self.ack_nsfw()
        image = self.client.get(preview_url)
        self.assertEqual(image.status_code, 200)
        self.assertTrue(b"".join(image.streaming_content))
        image.close()

    def test_import_infotext(self):
        text = "masterpiece, 1girl, blue eyes\nNegative prompt: lowres, bad hands\nSteps: 20, Sampler: Euler a, CFG scale: 7, Seed: 123, Size: 512x512"
        response = self.post_json("/api/import/parse/", {"text": text, "text_is_infotext": True, "source_ui": "a1111"})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertIn("masterpiece", data["positive"])
        self.assertIn("lowres", data["negative"])
        self.assertEqual(data["settings"].get("steps"), "20")
        self.assertEqual(data["settings"].get("sampler"), "Euler a")
        self.assertTrue(data["is_infotext"])

    def test_import_swarmui_json_metadata_from_text_and_png(self):
        from PIL import PngImagePlugin

        metadata = {
            "sui_image_params": {
                "prompt": "masterpiece, 1girl, smile, long hair",
                "negativeprompt": "lowres, bad hands",
                "model": "OfficialStableDiffusion/sd_xl_base_1.0",
                "seed": "123",
                "steps": "20",
                "cfgscale": "7.0",
                "width": 1024,
                "height": 1024,
                "sampler": "euler",
                "scheduler": "normal",
                "swarm_version": "0.9.3.1",
            },
            "sui_extra_data": {
                "date": "2025-01-25",
                "prep_time": "1.0 sec",
                "generation_time": "4.84 sec",
            },
            "sui_models": [
                {
                    "name": "OfficialStableDiffusion/sd_xl_base_1.0.safetensors",
                    "param": "model",
                    "hash": "0x" + "a" * 64,
                }
            ],
        }
        text = json.dumps(metadata)
        response = self.post_json("/api/import/parse/", {"text": text, "source_ui": "a1111"})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["source_ui"], "swarmui")
        self.assertEqual(data["metadata_format"], "swarmui")
        self.assertEqual(data["positive"], "masterpiece, 1girl, smile, long hair")
        self.assertEqual(data["negative"], "lowres, bad hands")
        self.assertEqual(data["settings"]["steps"], "20")
        self.assertEqual(data["settings"]["cfg_scale"], "7.0")
        self.assertEqual(data["settings"]["width"], 1024)
        self.assertEqual(data["settings"]["extra"]["generation_time"], "4.84 sec")
        self.assertEqual(
            data["settings"]["models"],
            ["OfficialStableDiffusion/sd_xl_base_1.0.safetensors"],
        )
        self.assertIn("swarmui_metadata", {item["code"] for item in data["diagnostics"]})
        self.assertTrue(data["is_infotext"])

        png_info = PngImagePlugin.PngInfo()
        png_info.add_text("parameters", text)
        buffer = io.BytesIO()
        Image.new("RGB", (32, 32), (120, 100, 80)).save(buffer, format="PNG", pnginfo=png_info)
        upload = SimpleUploadedFile("swarmui.png", buffer.getvalue(), content_type="image/png")
        response = self.client.post("/api/import/png/", {"file": upload})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["source_ui"], "swarmui")
        self.assertEqual(data["positive"], "masterpiece, 1girl, smile, long hair")
        self.assertEqual(data["negative"], "lowres, bad hands")
        self.assertEqual(data["settings"]["seed"], "123")
        self.assertTrue(data["metadata"]["has_swarmui_metadata"])
        self.assertEqual(data["metadata"]["metadata_format"], "swarmui")
        self.assertEqual(data["metadata"]["swarmui_metadata"]["sui_image_params"]["model"], "OfficialStableDiffusion/sd_xl_base_1.0")

    def test_diagnose_upload(self):
        buffer = io.BytesIO()
        Image.new("RGB", (128, 128), (128, 80, 80)).save(buffer, format="PNG")
        upload = SimpleUploadedFile("test.png", buffer.getvalue(), content_type="image/png")
        response = self.client.post("/api/diagnose/", {"image": upload})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["diagnosis"]
        self.assertEqual(data["technical"]["width"], 128)
        self.assertTrue(data["findings"])
        image = self.client.get(data["image_url"])
        self.assertEqual(image.status_code, 200)
        # Consume/close streaming responses so Windows releases the temp file
        # before the next test resets the data directory.
        self.assertTrue(b"".join(image.streaming_content))
        image.close()


class RepositoryTests(StudioTestBase):
    def test_provider_registry_includes_mercurial_and_svn_not_mercury(self):
        data = self.client.get("/api/hub/providers/").json()
        ids = {provider["id"] for provider in data["providers"]}
        self.assertIn("mercurial", ids)
        self.assertIn("svn", ids)
        self.assertNotIn("mercury", ids)
        self.assertEqual(set(data["repo_tools"]), {"mercurial", "svn"})
        status = repository_tool_status()
        self.assertIn("available", status["mercurial"])
        self.assertIn("available", status["svn"])

    def test_repository_command_builders(self):
        with patch(
            "studio.services.repositories._cached_tool",
            return_value={"available": True, "command": ["svn"], "version": "svn test"},
        ):
            command, env = build_repository_command("svn", "https://example.test/repo", "42", Path("dest"))
            self.assertIn("export", command)
            self.assertIn("--ignore-externals", command)
            self.assertIn("42", command)
            self.assertIn("https://example.test/repo", command)
            self.assertEqual(env["LC_ALL"], "C")
        with patch(
            "studio.services.repositories._cached_tool",
            return_value={"available": True, "command": ["hg"], "version": "hg test"},
        ):
            command, env = build_repository_command("mercurial", "https://example.test/repo", "tip", Path("dest"))
            self.assertIn("clone", command)
            self.assertIn("-u", command)
            self.assertIn("tip", command)
            self.assertEqual(env["HGPLAIN"], "1")

    def test_local_repository_url_is_blocked(self):
        response = self.post_json(
            "/api/hub/repo/",
            {"provider": "mercurial", "url": "http://127.0.0.1:8765/repo", "asset_type": "auto"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["ok"], False)

    def test_fetch_mercurial_repository_end_to_end(self):
        tool = _cached_tool("mercurial")
        if not tool.get("available"):
            self.skipTest("Mercurial no está instalado en este entorno.")
        repo_cmd = list(tool["command"])
        env = os.environ.copy()
        env["HGPLAIN"] = "1"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as source_dir:
            source = Path(source_dir) / "repo"
            subprocess.run(repo_cmd + ["init", str(source)], check=True, capture_output=True, env=env)
            models = source / "models"
            models.mkdir()
            (models / "my_lora.safetensors").write_bytes(b"fake model bytes")
            (source / "README.md").write_text("# test repository", encoding="utf-8")
            subprocess.run(repo_cmd + ["-R", str(source), "add"], check=True, capture_output=True, env=env)
            subprocess.run(
                repo_cmd + ["-R", str(source), "commit", "-u", "tester", "-m", "initial model"],
                check=True,
                capture_output=True,
                env=env,
            )
            with patch("studio.services.repositories.validate_repository_url", side_effect=lambda _provider, value: value):
                response = self.post_json(
                    "/api/hub/repo/",
                    {
                        "provider": "mercurial",
                        "url": str(source),
                        "asset_type": "lora",
                        "name": "Repo import",
                    },
                )
            self.assertEqual(response.status_code, 200, response.content)
            data = response.json()
            self.assertEqual(data["imported_count"], 1)
            self.assertEqual(data["created_count"], 1)
            self.assertGreaterEqual(data["skipped_non_assets"], 1)
            imported = data["imported"][0]
            self.assertEqual(imported["type"], "lora")
            self.assertTrue(imported["created"])
            catalog = load_catalog()
            asset = next(item for item in catalog if item["id"] == imported["id"])
            self.assertEqual(asset["provider"], "mercurial")
            self.assertEqual(asset["metadata"]["repository"]["path"], "models/my_lora.safetensors")
            self.assertEqual(asset["metadata"]["repository"]["provider"], "mercurial")


class _FakeDownloadResponse:
    def __init__(self, body: bytes, *, status: int, headers: dict, url: str, delay: float = 0.0):
        self._body = body
        self.status_code = status
        self.headers = headers
        self.url = url
        self._delay = delay

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def iter_content(self, chunk_size: int = 65536):
        step = 16 * 1024
        for offset in range(0, len(self._body), step):
            if self._delay:
                time.sleep(self._delay)
            yield self._body[offset : offset + step]


class _FakeDownloadStore:
    def __init__(self, data: bytes, *, filename: str = "my_lora.safetensors", delay: float = 0.0, etag: str = '"etag-1"'):
        self.data = data
        self.filename = filename
        self.delay = delay
        self.etag = etag
        self.requests: list[dict] = []

    def open(self, url: str, headers: dict | None = None):
        request_headers = dict(headers or {})
        self.requests.append(request_headers)
        offset = 0
        range_header = request_headers.get("Range") or ""
        match = re.match(r"bytes=(\d+)-", range_header)
        if match:
            offset = int(match.group(1))
        body = self.data[offset:]
        status = 206 if offset > 0 else 200
        response_headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(body)),
            "Content-Disposition": f'attachment; filename="{self.filename}"',
            "ETag": self.etag,
        }
        if offset > 0:
            response_headers["Content-Range"] = f"bytes {offset}-{len(self.data) - 1}/{len(self.data)}"
        return _FakeDownloadResponse(body, status=status, headers=response_headers, url=url, delay=self.delay)


class DownloadQueueTests(StudioTestBase):
    def _make_manager(self) -> DownloadManager:
        manager = DownloadManager(str(settings.STUDIO_DATA_DIR))
        self.addCleanup(manager.shutdown)
        return manager

    def test_pause_resume_uses_range_and_registers_asset(self):
        data = (b"0123456789abcdef" * 65536)  # 1 MiB
        store = _FakeDownloadStore(data, delay=0.01)
        manager = self._make_manager()
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            job = manager.enqueue(
                "https://example.test/my_lora.safetensors",
                asset_type="lora",
                display_name="Paused LoRA",
            )
            job_id = job["id"]
            deadline = time.monotonic() + 5
            snapshot = job
            while time.monotonic() < deadline:
                snapshot = manager.get_job(job_id)
                if snapshot["status"] in {"error", "done"}:
                    break
                if snapshot["status"] == "downloading" and snapshot["bytes_done"] >= 16 * 1024:
                    break
                time.sleep(0.005)
            self.assertEqual(snapshot["status"], "downloading", snapshot)
            manager.pause(job_id)
            paused = manager.wait_for_job(job_id, timeout=5, outcome_statuses={"paused", "done", "error"})
            self.assertEqual(paused["status"], "paused", paused)
            self.assertGreater(paused["bytes_done"], 0)
            self.assertLess(paused["bytes_done"], len(data))
            self.assertEqual(len(store.requests), 1)
            self.assertNotIn("Range", store.requests[0])
            manager.resume(job_id)
            finished = manager.wait_for_job(job_id, timeout=15)
            self.assertEqual(finished["status"], "done", finished)
            self.assertGreaterEqual(len(store.requests), 2)
            self.assertIn("Range", store.requests[-1])
            self.assertEqual(store.requests[-1].get("If-Range"), '"etag-1"')
            self.assertEqual(finished["asset_name"], "Paused LoRA")
            asset = get_asset(finished["asset_id"])
            self.assertIsNotNone(asset)
            path = asset_path(asset)
            self.assertIsNotNone(path)
            self.assertEqual(path.read_bytes(), data)

    def test_cancel_and_retry(self):
        data = b"x" * (512 * 1024)
        store = _FakeDownloadStore(data, delay=0.01)
        manager = self._make_manager()
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            job = manager.enqueue("https://example.test/cancel.safetensors", asset_type="lora")
            job_id = job["id"]
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                snapshot = manager.get_job(job_id)
                if snapshot["status"] in {"error", "done"}:
                    break
                if snapshot["bytes_done"] > 0:
                    break
                time.sleep(0.005)
            self.assertEqual(snapshot["status"], "downloading", snapshot)
            manager.cancel(job_id)
            canceled = manager.wait_for_job(job_id, timeout=5, outcome_statuses={"canceled", "done", "error"})
            self.assertEqual(canceled["status"], "canceled", canceled)
            self.assertEqual(canceled["bytes_done"], 0)
            manager.retry(job_id)
            finished = manager.wait_for_job(job_id, timeout=15)
            self.assertEqual(finished["status"], "done", finished)
            asset = get_asset(finished["asset_id"])
            self.assertEqual(asset_path(asset).read_bytes(), data)

    def test_queue_api_requires_gate_for_adult_and_completes(self):
        blocked = self.post_json(
            "/api/hub/downloads/",
            {"url": "https://example.test/adult.safetensors", "asset_type": "lora", "adult": True},
        )
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json()["code"], "nsfw_gate_required")
        data = b"z" * (128 * 1024)
        store = _FakeDownloadStore(data, filename="api_download.safetensors")
        self.addCleanup(reset_download_manager)
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            created = self.post_json(
                "/api/hub/downloads/",
                {"url": "https://example.test/api_download.safetensors", "asset_type": "lora", "name": "API download"},
            )
            self.assertEqual(created.status_code, 201, created.content)
            job_id = created.json()["job"]["id"]
            manager = get_download_manager()
            finished = manager.wait_for_job(job_id, timeout=15)
            self.assertEqual(finished["status"], "done", finished)
            listed = self.client.get("/api/hub/downloads/").json()
            self.assertEqual(listed["ok"], True)
            self.assertEqual(listed["count"], 1)
            self.assertEqual(listed["jobs"][0]["status"], "done")
            self.assertTrue(listed["jobs"][0]["asset_id"])
            self.assertEqual(listed["jobs"][0]["url"], "https://example.test/api_download.safetensors")


class DownloadQueueWorkerModeTests(StudioTestBase):
    """STUDIO_QUEUE_MODE=worker: the web side manages state, a separate worker
    process performs the downloads via the persisted ``control`` signals."""

    def _web_manager(self) -> DownloadManager:
        manager = DownloadManager(str(settings.STUDIO_DATA_DIR), threaded=False, external_controls=True)
        self.addCleanup(manager.shutdown)
        return manager

    def _worker_manager(self) -> DownloadManager:
        worker = DownloadManager(str(settings.STUDIO_DATA_DIR), threaded=True, external_controls=True)
        self.addCleanup(worker.shutdown)
        return worker

    def _enqueue_via_web(self, web: DownloadManager, url: str, store) -> dict:
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            return web.enqueue(url, asset_type="lora")

    def test_web_mode_manages_state_without_downloading(self):
        store = _FakeDownloadStore(b"payload" * 1024)
        manager = self._web_manager()
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            job = manager.enqueue("https://example.test/queued.safetensors", asset_type="lora")
            time.sleep(0.3)
            snapshot = manager.get_job(job["id"])
            self.assertEqual(snapshot["status"], "queued", snapshot)
            self.assertEqual(store.requests, [])
            manager.pause(job["id"])
            self.assertEqual(manager.get_job(job["id"])["status"], "paused")
            manager.resume(job["id"])
            self.assertEqual(manager.get_job(job["id"])["status"], "queued")
            manager.cancel(job["id"])
            self.assertEqual(manager.get_job(job["id"])["status"], "canceled")
            self.assertEqual(store.requests, [])

    def test_worker_processes_jobs_enqueued_by_web(self):
        data = b"w" * (64 * 1024)
        store = _FakeDownloadStore(data, filename="worker_dl.safetensors")
        web = self._web_manager()
        worker = self._worker_manager()
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            job = web.enqueue("https://example.test/worker_dl.safetensors", asset_type="lora")
            worker.refresh_external_state()
            finished = worker.wait_for_job(job["id"], timeout=15)
        self.assertEqual(finished["status"], "done", finished)
        self.assertTrue(finished["asset_name"])
        self.assertTrue(finished["asset_id"])
        asset = get_asset(finished["asset_id"])
        self.assertEqual(asset_path(asset).read_bytes(), data)
        listed = []
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            listed = web.list_jobs()
            if listed:
                break
            time.sleep(0.05)
        self.assertTrue(listed, "El manager web no adoptó el trabajo terminado por el worker")
        self.assertEqual(listed[0]["status"], "done")
        self.assertEqual(listed[0]["asset_id"], finished["asset_id"])

    def test_worker_persist_keeps_web_jobs_not_yet_adopted(self):
        data = b"q" * (64 * 1024)
        store = _FakeDownloadStore(data)
        web = self._web_manager()
        worker = self._worker_manager()
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            job1 = web.enqueue("https://example.test/merge_one.safetensors", asset_type="lora")
            worker.refresh_external_state()
            done = worker.wait_for_job(job1["id"], timeout=15)
            self.assertEqual(done["status"], "done", done)
            job2 = web.enqueue("https://example.test/merge_two.safetensors", asset_type="lora")
            # A stale worker snapshot must merge with the queue instead of dropping job2.
            worker._persist_locked(force=True)
            raw = json.loads(worker.queue_path.read_text(encoding="utf-8"))
            self.assertIn(job2["id"], {item["id"] for item in raw["jobs"]})
            worker.refresh_external_state()
            finished = worker.wait_for_job(job2["id"], timeout=15)
            self.assertEqual(finished["status"], "done", finished)

    def test_web_pause_cancel_and_resume_reach_the_worker(self):
        data = b"0123456789abcdef" * 65536  # 1 MiB
        store = _FakeDownloadStore(data, delay=0.01)
        web = self._web_manager()
        worker = self._worker_manager()
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            job = web.enqueue("https://example.test/ctrl.safetensors", asset_type="lora")
            deadline = time.monotonic() + 5
            snapshot = None
            while time.monotonic() < deadline:
                worker.refresh_external_state()
                snapshot = worker.get_job(job["id"])
                if snapshot["status"] in {"done", "error"}:
                    break
                if snapshot["status"] == "downloading" and snapshot["bytes_done"] >= 16 * 1024:
                    break
                time.sleep(0.01)
            self.assertEqual(snapshot["status"], "downloading", snapshot)
            paused = web.pause(job["id"])
            self.assertEqual(paused["status"], "downloading", paused)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                worker.refresh_external_state()
                snapshot = worker.get_job(job["id"])
                if snapshot["status"] == "paused":
                    break
                time.sleep(0.01)
            self.assertEqual(snapshot["status"], "paused", snapshot)
            self.assertGreater(snapshot["bytes_done"], 0)
            web.resume(job["id"])
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                worker.refresh_external_state()
                snapshot = worker.get_job(job["id"])
                if snapshot["status"] in {"done", "error"}:
                    break
                time.sleep(0.02)
            self.assertEqual(snapshot["status"], "done", snapshot)

            store2 = _FakeDownloadStore(b"y" * (512 * 1024), delay=0.01)
            with patch("studio.services.download_manager._open_download", side_effect=store2.open):
                job2 = web.enqueue("https://example.test/ctrl2.safetensors", asset_type="lora")
                deadline = time.monotonic() + 5
                snapshot2 = None
                while time.monotonic() < deadline:
                    worker.refresh_external_state()
                    snapshot2 = worker.get_job(job2["id"])
                    if snapshot2["status"] in {"done", "error"}:
                        break
                    if snapshot2["bytes_done"] > 0:
                        break
                    time.sleep(0.01)
                self.assertEqual(snapshot2["status"], "downloading", snapshot2)
                web.cancel(job2["id"])
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    worker.refresh_external_state()
                    snapshot2 = worker.get_job(job2["id"])
                    if snapshot2["status"] == "canceled":
                        break
                    time.sleep(0.01)
            self.assertEqual(snapshot2["status"], "canceled", snapshot2)
            self.assertEqual(snapshot2["bytes_done"], 0)

    def _write_stale_job_state(self, job_id: str, *, status: str, control: str, age_seconds: int) -> None:
        queue_path = settings.STUDIO_DOWNLOADS_DIR / "queue.json"
        raw = read_json(queue_path, {"jobs": []})
        for item in raw["jobs"]:
            if item["id"] == job_id:
                item["status"] = status
                item["control"] = control
                item["updated_at"] = (
                    datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
                ).isoformat(timespec="seconds")
        write_json(queue_path, raw)

    def test_stale_downloading_job_recovers_as_interrupted(self):
        web = self._web_manager()
        store = _FakeDownloadStore(b"stale" * 1024)
        job = self._enqueue_via_web(web, "https://example.test/stale.safetensors", store)
        self._write_stale_job_state(
            job["id"], status="downloading", control="", age_seconds=STALE_DOWNLOAD_SECONDS + 60
        )
        listed = web.list_jobs()
        self.assertEqual(listed[0]["status"], "interrupted", listed)
        self.assertIn("worker", listed[0]["error"].lower())

    def test_stale_cancel_request_recovers_as_canceled(self):
        web = self._web_manager()
        store = _FakeDownloadStore(b"cancel" * 1024)
        job = self._enqueue_via_web(web, "https://example.test/stale-cancel.safetensors", store)
        self._write_stale_job_state(
            job["id"], status="cancelling", control="cancel", age_seconds=STALE_CANCEL_SECONDS + 60
        )
        listed = web.list_jobs()
        self.assertEqual(listed[0]["status"], "canceled", listed)
        self.assertEqual(listed[0]["bytes_done"], 0)

    def test_queue_mode_setting_selects_manager(self):
        with override_settings(STUDIO_QUEUE_MODE="worker"):
            reset_download_manager()
            manager = get_download_manager()
            self.addCleanup(manager.shutdown)
            self.assertFalse(manager.threaded)
            self.assertTrue(manager.external_controls)
        reset_download_manager()
        manager = get_download_manager()
        self.addCleanup(manager.shutdown)
        self.assertTrue(manager.threaded)
        self.assertFalse(manager.external_controls)

    def test_queue_worker_command_once_processes_jobs(self):
        data = b"z" * (32 * 1024)
        store = _FakeDownloadStore(data, filename="cmd_dl.safetensors")
        web = self._web_manager()
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            job = web.enqueue("https://example.test/cmd_dl.safetensors", asset_type="lora")
            call_command("studio_queue_worker", "--once", poll=0.05)
        listed = web.list_jobs()
        self.assertEqual(listed[0]["id"], job["id"])
        self.assertEqual(listed[0]["status"], "done", listed)
        asset = get_asset(listed[0]["asset_id"])
        self.assertEqual(asset_path(asset).read_bytes(), data)


class HubProviderDownloadTests(StudioTestBase):
    def _response(self, payload=None, *, status=200):
        response = Mock()
        response.status_code = status
        response.headers = {}
        response.json.return_value = payload if payload is not None else {}
        if status >= 400:
            response.raise_for_status.side_effect = Exception(f"HTTP {status}")
        return response

    def test_civitai_resolve_uses_first_version_file_and_flags_adult(self):
        payload = {
            "name": "Cool Model",
            "nsfw": True,
            "modelVersions": [
                {
                    "name": "v1",
                    "files": [
                        {"name": "cool.safetensors", "downloadUrl": "https://civitai.com/api/download/models/1?token=a"},
                        {"name": "cool2.safetensors", "downloadUrl": "https://civitai.com/api/download/models/2"},
                    ],
                }
            ],
        }
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)):
            resolved = resolve_provider_download("civitai", {"id": "123"})
        self.assertEqual(resolved["url"], "https://civitai.com/api/download/models/1?token=a")
        self.assertTrue(resolved["adult"])
        self.assertEqual(resolved["filename"], "cool.safetensors")
        self.assertIn("Cool Model", resolved["display_name"])
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)):
            second = resolve_provider_download("civitai", "123", file_index=1)
        self.assertEqual(second["url"], "https://civitai.com/api/download/models/2")

    def test_civitai_without_download_url_raises_clear_error(self):
        payload = {"name": "M", "nsfw": False, "modelVersions": [{"name": "v", "files": [{"name": "m.safetensors", "downloadUrl": ""}]}]}
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)):
            with self.assertRaisesRegex(ValueError, "API key"):
                resolve_provider_download("civitai", "1")

    def test_civitai_resolve_selects_version_and_file_by_hint(self):
        payload = {
            "name": "Multi",
            "nsfw": False,
            "modelVersions": [
                {"id": 11, "name": "v1", "files": [{"name": "v1-fp16.safetensors", "downloadUrl": "https://civitai.com/api/download/models/11"}]},
                {
                    "id": 12,
                    "name": "v2",
                    "files": [
                        {"name": "v2-fp32.safetensors", "downloadUrl": "https://civitai.com/api/download/models/12a"},
                        {"name": "v2-fp16.safetensors", "downloadUrl": "https://civitai.com/api/download/models/12b"},
                    ],
                },
            ],
        }
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)):
            by_version = resolve_provider_download("civitai", "7", version_id="12")
        self.assertEqual(by_version["url"], "https://civitai.com/api/download/models/12a")
        self.assertIn("v2", by_version["display_name"])
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)):
            by_hint = resolve_provider_download("civitai", "7", version_id="12", filename_hint="fp16")
        self.assertEqual(by_hint["url"], "https://civitai.com/api/download/models/12b")
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)):
            by_index = resolve_provider_download("civitai", "7", version_id="12", file_index=1)
        self.assertEqual(by_index["url"], "https://civitai.com/api/download/models/12b")

    def test_civitai_search_returns_versions_and_files(self):
        payload = {
            "items": [
                {
                    "id": 3,
                    "name": "Modelo",
                    "type": "Checkpoint",
                    "nsfw": False,
                    "creator": {"username": "autor"},
                    "modelVersions": [
                        {"id": 31, "name": "v1", "files": [{"name": "a.safetensors", "downloadUrl": "x"}]},
                        {"id": 32, "name": "v2", "files": [{"name": "b.safetensors", "downloadUrl": "y"}]},
                    ],
                }
            ],
            "metadata": {"totalItems": 1},
        }
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)):
            result = search_provider("civitai", "modelo")
        self.assertEqual(len(result["results"]), 1)
        versions = result["results"][0]["versions"]
        self.assertEqual([version["id"] for version in versions], ["31", "32"])
        self.assertEqual(versions[1]["files"], ["b.safetensors"])

    def test_provider_download_endpoint_passes_version_and_file(self):
        store = _FakeDownloadStore(b"x" * 1024, filename="m.safetensors")
        with patch("studio.api_views.resolve_provider_download", return_value={
            "provider": "civitai",
            "url": "https://civitai.com/api/download/models/9",
            "filename": "m.safetensors",
            "display_name": "M — v2",
            "license": "",
            "adult": False,
        }) as resolver, patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            response = self.post_json(
                "/api/hub/provider-download/",
                {"provider": "civitai", "reference": "3", "version_id": "32", "file_index": 1},
            )
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(resolver.call_args.kwargs["version_id"], "32")
            self.assertEqual(resolver.call_args.kwargs["file_index"], 1)
            manager = get_download_manager()
            finished = manager.wait_for_job(response.json()["job"]["id"], timeout=15)
        self.assertEqual(finished["status"], "done", finished)

    def test_huggingface_resolve_picks_model_file_license_and_token(self):
        save_provider_secrets({"huggingface_token": "hf_test"})
        payload = {
            "id": "org/repo",
            "siblings": [{"rfilename": "config.json"}, {"rfilename": "sub/model.safetensors"}],
            "cardData": {"license": "openrail++"},
            "tags": ["diffusers"],
        }
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)) as getter:
            resolved = resolve_provider_download("huggingface", "org/repo")
        expected_url = f"https://huggingface.co/org/repo/resolve/main/{quote('sub/model.safetensors', safe='')}"
        self.assertEqual(resolved["url"], expected_url)
        self.assertEqual(resolved["filename"], "model.safetensors")
        self.assertEqual(resolved["license"], "openrail++")
        self.assertFalse(resolved["adult"])
        headers = getter.call_args.kwargs.get("headers") or {}
        self.assertEqual(headers.get("Authorization"), "Bearer hf_test")

    def test_huggingface_without_model_files_raises(self):
        payload = {"id": "org/repo", "siblings": [{"rfilename": "config.json"}], "cardData": {}}
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)):
            with self.assertRaisesRegex(ValueError, "reconocibles"):
                resolve_provider_download("huggingface", "org/repo")

    def test_github_resolve_picks_release_model_asset_and_license(self):
        releases = [
            {"assets": [{"name": "notes.md", "url": "https://api.github.com/repos/o/r/releases/assets/9"}]},
            {"assets": [{"name": "v2.safetensors", "url": "https://api.github.com/repos/o/r/releases/assets/42"}]},
        ]
        repo = {"license": {"spdx_id": "MIT"}}

        def fake_get(url, **kwargs):
            if "/releases" in url:
                return self._response(releases)
            return self._response(repo)

        with patch("studio.services.hub.requests.get", side_effect=fake_get):
            resolved = resolve_provider_download("github", "org/repo")
        self.assertEqual(resolved["url"], "https://api.github.com/repos/o/r/releases/assets/42")
        self.assertEqual(resolved["filename"], "v2.safetensors")
        self.assertEqual(resolved["license"], "MIT")
        self.assertFalse(resolved["adult"])

    def test_github_resolve_hint_selects_named_asset(self):
        releases = [
            {
                "assets": [
                    {"name": "v1.safetensors", "url": "https://api.github.com/repos/o/r/releases/assets/1"},
                    {"name": "v2-fp16.safetensors", "url": "https://api.github.com/repos/o/r/releases/assets/2"},
                ]
            }
        ]

        def fake_get(url, **kwargs):
            if "/releases" in url:
                return self._response(releases)
            return self._response({"license": {"spdx_id": "Apache-2.0"}})

        with patch("studio.services.hub.requests.get", side_effect=fake_get):
            resolved = resolve_provider_download("github", "org/repo", filename_hint="fp16")
        self.assertEqual(resolved["url"], "https://api.github.com/repos/o/r/releases/assets/2")

    def test_internetarchive_resolve_picks_model_file_and_license(self):
        payload = {
            "metadata": {"title": "Archive Model", "licenseurl": "https://creativecommons.org/licenses/by/4.0/"},
            "files": [
                {"name": "item_files.xml"},
                {"name": "item_meta.xml"},
                {"name": "weights/model.safetensors"},
            ],
        }
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)):
            resolved = resolve_provider_download("internetarchive", "arch-id")
        self.assertEqual(
            resolved["url"],
            f"https://archive.org/download/arch-id/{quote('weights/model.safetensors', safe='')}",
        )
        self.assertEqual(resolved["filename"], "model.safetensors")
        self.assertEqual(resolved["license"], "https://creativecommons.org/licenses/by/4.0/")

    def test_open_download_attaches_provider_auth_and_accept(self):
        save_provider_secrets({"huggingface_token": "hf_test", "github_token": "gh_test"})

        class FakeStream:
            def __init__(self, url, content_type="application/octet-stream"):
                self.status_code = 200
                self.headers = {"Content-Type": content_type}
                self.url = url
                self._closed = False

            def iter_content(self, chunk_size=65536):
                return iter([b"data"])

            def close(self):
                self._closed = True

            def raise_for_status(self):
                return None

            @property
            def text(self):
                return ""

        class FakeSession:
            def __init__(self):
                self.calls = []

            def get(self, url, **kwargs):
                self.calls.append((url, kwargs.get("headers") or {}))
                content_type = "application/octet-stream"
                return FakeStream(url, content_type)

            def close(self):
                pass

        session = FakeSession()
        with patch("studio.services.hub._validate_download_url", return_value=None), patch(
            "studio.services.hub.requests.Session", return_value=session
        ):
            response = hub_open_download("https://huggingface.co/org/repo/resolve/main/model.safetensors", headers={"Range": "bytes=0-"})
            self.assertEqual(response.status_code, 200)
            first_headers = session.calls[0][1]
            self.assertEqual(first_headers.get("Authorization"), "Bearer hf_test")
            self.assertEqual(first_headers.get("Range"), "bytes=0-")
            response2 = hub_open_download("https://api.github.com/repos/o/r/releases/assets/1")
            self.assertEqual(response2.status_code, 200)
            github_headers = session.calls[-1][1]
            self.assertEqual(github_headers.get("Authorization"), "Bearer gh_test")
            self.assertEqual(github_headers.get("Accept"), "application/octet-stream")

    def test_provider_download_endpoint_enqueues_and_completes(self):
        payload = {
            "id": "org/repo",
            "siblings": [{"rfilename": "model.safetensors"}],
            "cardData": {"license": "apache-2.0"},
            "tags": [],
        }
        data = b"p" * (48 * 1024)
        store = _FakeDownloadStore(data, filename="model.safetensors")
        self.addCleanup(reset_download_manager)
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)), patch(
            "studio.services.download_manager._validate_download_url", return_value=None
        ), patch("studio.services.download_manager._open_download", side_effect=store.open):
            response = self.post_json(
                "/api/hub/provider-download/",
                {"provider": "huggingface", "reference": "org/repo"},
            )
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(response.json()["resolved"]["license"], "apache-2.0")
            job_id = response.json()["job"]["id"]
            manager = get_download_manager()
            finished = manager.wait_for_job(job_id, timeout=15)
        self.assertEqual(finished["status"], "done", finished)
        asset = get_asset(finished["asset_id"])
        self.assertEqual(asset["provider"], "huggingface")
        self.assertEqual(asset["license"], "apache-2.0")

    def test_provider_download_endpoint_adult_requires_gate(self):
        payload = {
            "name": "NSFW Model",
            "nsfw": True,
            "modelVersions": [{"name": "v", "files": [{"name": "m.safetensors", "downloadUrl": "https://civitai.com/api/download/models/7"}]}],
        }
        with patch("studio.services.hub.requests.get", return_value=self._response(payload)):
            blocked = self.post_json(
                "/api/hub/provider-download/",
                {"provider": "civitai", "reference": "7"},
            )
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json()["code"], "nsfw_gate_required")

    def test_hub_page_renders_provider_token_field(self):
        page = self.client.get("/hub/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "provider-token-input")
        self.assertContains(page, "provider-token-toggle")
        self.assertContains(page, 'type="password"', count=1)

    def test_resolve_share_url_drive_and_dropbox(self):
        drive_id = "1AbCdEfGhIjKlMnOpQrStUv"
        self.assertEqual(
            resolve_share_url(f"https://drive.google.com/file/d/{drive_id}/view"),
            f"https://drive.google.com/uc?export=download&id={drive_id}",
        )
        self.assertEqual(
            resolve_share_url(f"https://docs.google.com/uc?id={drive_id}&export=download"),
            f"https://drive.google.com/uc?export=download&id={drive_id}",
        )
        self.assertEqual(
            resolve_share_url(f"https://drive.google.com/open?id={drive_id}"),
            f"https://drive.google.com/uc?export=download&id={drive_id}",
        )
        self.assertEqual(
            resolve_share_url("https://www.dropbox.com/s/abc123/model.safetensors?dl=0"),
            "https://dl.dropboxusercontent.com/s/abc123/model.safetensors?dl=0",
        )
        self.assertEqual(
            resolve_share_url("https://dropbox.com/scl/fi/x/y.safetensors?dl=0"),
            "https://dl.dropboxusercontent.com/scl/fi/x/y.safetensors?dl=0",
        )
        self.assertEqual(
            resolve_share_url("https://example.com/model.safetensors"),
            "https://example.com/model.safetensors",
        )
        self.assertEqual(
            resolve_share_url("https://www.dropbox.com/home/Files"),
            "https://www.dropbox.com/home/Files",
        )

    def test_download_url_resolves_drive_share_link(self):
        captured = []

        class RecordingStore(_FakeDownloadStore):
            def open(self, url, headers=None):
                captured.append(url)
                return super().open(url, headers)

        store = RecordingStore(b"model-bytes" * 1024, filename="model.safetensors")
        with patch("studio.services.hub._validate_download_url", return_value=None), patch(
            "studio.services.hub._open_download", side_effect=store.open
        ):
            result = download_url("https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUv/view", asset_type="lora")
        self.assertEqual(captured, ["https://drive.google.com/uc?export=download&id=1AbCdEfGhIjKlMnOpQrStUv"])
        self.assertTrue(result["asset"]["id"])

    def test_queue_enqueue_resolves_dropbox_share_link(self):
        store = _FakeDownloadStore(b"x" * 1024, filename="drop.safetensors")
        manager = DownloadManager(str(settings.STUDIO_DATA_DIR))
        self.addCleanup(manager.shutdown)
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            job = manager.enqueue("https://www.dropbox.com/s/abc/model.safetensors?dl=0", asset_type="lora")
            internal = manager.jobs[job["id"]]
            self.assertEqual(internal["url"], "https://dl.dropboxusercontent.com/s/abc/model.safetensors?dl=0")
            finished = manager.wait_for_job(job["id"], timeout=15)
            self.assertEqual(finished["status"], "done", finished)
        self.assertTrue(store.requests)
        self.assertNotIn("Range", store.requests[0])

    def test_open_download_follows_drive_confirm_page(self):
        from .services.hub import _append_query

        class FakeResponse:
            def __init__(self, status, headers, body, url):
                self.status_code = status
                self.headers = headers
                self._body = body
                self.url = url
                self._closed = False

            @property
            def text(self):
                return self._body

            def close(self):
                self._closed = True

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise Exception(f"HTTP {self.status_code}")

        class FakeSession:
            def __init__(self, responses):
                self.responses = list(responses)
                self.calls = []

            def get(self, url, **kwargs):
                self.calls.append(url)
                return self.responses.pop(0)

            def close(self):
                pass

        base = "https://drive.google.com/uc?export=download&id=1AbCdEfGhIjKlMnOpQrStUv"
        session = FakeSession(
            [
                FakeResponse(200, {"Content-Type": "text/html"}, f'<a href="{base}&confirm=t">Download</a>', base),
                FakeResponse(200, {"Content-Type": "application/octet-stream", "Content-Disposition": 'attachment; filename="m.safetensors"'}, b"", base),
            ]
        )
        with patch("studio.services.hub._validate_download_url", return_value=None), patch(
            "studio.services.hub.requests.Session", return_value=session
        ):
            response = hub_open_download(base)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(session.calls), 2)
            self.assertIn("confirm=", session.calls[1])
            self.assertIn("id=1AbCdEfGhIjKlMnOpQrStUv", session.calls[1])
            self.assertEqual(_append_query(base, {"confirm": "t"}), base + "&confirm=t")

    def test_civitai_token_roundtrip_via_secrets_api(self):
        saved = self.post_json("/api/settings/secrets/", {"civitai_api_key": "civ_123"})
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertTrue(saved.json()["secret_presence"]["civitai"])
        self.assertEqual(provider_credentials().get("civitai_api_key"), "civ_123")
        presence = self.client.get("/api/settings/").json()
        self.assertTrue(presence["secret_presence"]["civitai"])
        cleared = self.post_json("/api/settings/secrets/clear/", {"provider": "civitai"})
        self.assertEqual(cleared.status_code, 200, cleared.content)
        self.assertFalse(cleared.json()["secret_presence"]["civitai"])
        self.assertEqual(provider_credentials().get("civitai_api_key"), "")


class AssetsServerSideTests(StudioTestBase):
    def _upload(self, filename: str, name: str = "", content: bytes = b"x") -> dict:
        upload = SimpleUploadedFile(filename, content, content_type="application/octet-stream")
        response = self.client.post(
            "/api/hub/upload/",
            {"file": upload, "asset_type": "lora", "name": name},
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["asset"]

    def test_assets_endpoint_server_side_paging_search_and_order(self):
        for index in range(25):
            self._upload(f"model-{index:02d}.safetensors", name=f"Model {index:02d}", content=f"content-{index}".encode())
        response = self.client.get("/api/assets/", {"draw": 1, "start": 0, "length": 10})
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual(payload["draw"], 1)
        self.assertEqual(payload["recordsTotal"], 25)
        self.assertEqual(payload["recordsFiltered"], 25)
        self.assertEqual(len(payload["data"]), 10)
        names = [item["name"] for item in payload["data"]]
        self.assertEqual(names, sorted(names))
        self.assertNotIn("stored_path", payload["data"][0])
        self.assertNotIn("metadata", payload["data"][0])
        page3 = self.client.get("/api/assets/", {"draw": 2, "start": 20, "length": 10}).json()
        self.assertEqual(len(page3["data"]), 5)
        searched = self.client.get(
            "/api/assets/", {"draw": 3, "start": 0, "length": 10, "search[value]": "model-03"}
        ).json()
        self.assertEqual(searched["recordsTotal"], 25)
        self.assertEqual(searched["recordsFiltered"], 1)
        self.assertEqual(searched["data"][0]["name"], "Model 03")
        desc = self.client.get(
            "/api/assets/",
            {"draw": 4, "start": 0, "length": 5, "order[0][column]": 1, "order[0][dir]": "desc"},
        ).json()
        desc_names = [item["name"] for item in desc["data"]]
        self.assertEqual(desc_names, sorted(desc_names, reverse=True))
        by_size = self.client.get(
            "/api/assets/",
            {"draw": 5, "start": 0, "length": 5, "order[0][column]": 3, "order[0][dir]": "asc"},
        ).json()
        sizes = [item["size"] for item in by_size["data"]]
        self.assertEqual(sizes, sorted(sizes))
        legacy = self.client.get("/api/assets/").json()
        self.assertTrue(legacy["ok"])
        self.assertEqual(legacy["count"], 25)


class LauncherAndUpdateTests(StudioTestBase):
    def test_tunnel_detects_environments(self):
        from studio.services.console_ui import detect_environment as ui_detect_environment
        from studio.services.tunnel import proxy_url

        with patch.dict(
            os.environ,
            {
                "COLAB_GPU": "",
                "COLAB_TPU_ADDR": "",
                "COLAB_RELEASE_TAG": "",
                "KAGGLE_KERNEL_RUN_TYPE": "InteractiveSession",
                "KAGGLE_URL_BASE": "",
                "LIGHTNING_APP_STATE_URL": "",
                "LIGHTNING_STUDIO": "",
                "LIGHTNING_CLOUD_PROJECT_ID": "",
            },
            clear=False,
        ):
            self.assertEqual(detect_environment(), "kaggle")
            self.assertEqual(ui_detect_environment(), "kaggle")
        with patch.dict(
            os.environ,
            {
                "COLAB_GPU": "",
                "COLAB_TPU_ADDR": "",
                "COLAB_RELEASE_TAG": "",
                "KAGGLE_KERNEL_RUN_TYPE": "",
                "KAGGLE_URL_BASE": "https://www.kaggle.com",
                "LIGHTNING_APP_STATE_URL": "",
                "LIGHTNING_STUDIO": "",
                "LIGHTNING_CLOUD_PROJECT_ID": "",
            },
            clear=False,
        ):
            self.assertEqual(detect_environment(), "kaggle")
            self.assertEqual(ui_detect_environment(), "kaggle")
        with patch.dict(
            os.environ,
            {
                "COLAB_GPU": "",
                "COLAB_TPU_ADDR": "",
                "COLAB_RELEASE_TAG": "2026.12",
                "KAGGLE_KERNEL_RUN_TYPE": "",
                "KAGGLE_URL_BASE": "",
                "LIGHTNING_APP_STATE_URL": "",
                "LIGHTNING_STUDIO": "",
                "LIGHTNING_CLOUD_PROJECT_ID": "",
            },
            clear=False,
        ):
            self.assertEqual(detect_environment(), "colab")
            self.assertEqual(ui_detect_environment(), "colab")
        with patch.dict(os.environ, {"COLAB_GPU": "1", "KAGGLE_KERNEL_RUN_TYPE": "", "KAGGLE_URL_BASE": ""}, clear=False):
            self.assertEqual(detect_environment(), "colab")
            self.assertEqual(ui_detect_environment(), "colab")
        with patch.dict(
            os.environ,
            {
                "COLAB_GPU": "",
                "COLAB_RELEASE_TAG": "",
                "KAGGLE_KERNEL_RUN_TYPE": "",
                "KAGGLE_URL_BASE": "",
                "LIGHTNING_APP_STATE_URL": "https://app.lightning.ai/x",
                "LIGHTNING_STUDIO": "",
                "LIGHTNING_CLOUD_PROJECT_ID": "",
                "STUDIO_PROXY_URL": "",
            },
            clear=False,
        ):
            self.assertEqual(detect_environment(), "lightning")
            self.assertEqual(ui_detect_environment(), "lightning")
            self.assertEqual(proxy_url(8000), "https://app.lightning.ai/x")
        with patch.dict(
            os.environ,
            {
                "COLAB_GPU": "",
                "COLAB_RELEASE_TAG": "",
                "KAGGLE_KERNEL_RUN_TYPE": "",
                "KAGGLE_URL_BASE": "",
                "LIGHTNING_APP_STATE_URL": "not-a-url",
                "LIGHTNING_STUDIO": "",
                "LIGHTNING_CLOUD_PROJECT_ID": "",
                "STUDIO_PROXY_URL": "",
            },
            clear=False,
        ):
            self.assertEqual(proxy_url(8000), "")
        with patch.dict(
            os.environ,
            {
                "COLAB_GPU": "",
                "COLAB_RELEASE_TAG": "",
                "KAGGLE_KERNEL_RUN_TYPE": "",
                "KAGGLE_URL_BASE": "",
                "LIGHTNING_APP_STATE_URL": "",
                "LIGHTNING_STUDIO": "1",
                "LIGHTNING_CLOUD_PROJECT_ID": "",
            },
            clear=False,
        ):
            self.assertEqual(detect_environment(), "lightning")
            self.assertEqual(ui_detect_environment(), "lightning")
        with patch.dict(
            os.environ,
            {
                "COLAB_GPU": "",
                "COLAB_RELEASE_TAG": "",
                "KAGGLE_KERNEL_RUN_TYPE": "",
                "KAGGLE_URL_BASE": "",
                "LIGHTNING_APP_STATE_URL": "",
                "LIGHTNING_STUDIO": "",
                "LIGHTNING_CLOUD_PROJECT_ID": "",
                "STUDIO_PROXY_URL": "",
            },
            clear=False,
        ):
            self.assertEqual(detect_environment(), "local")
            self.assertEqual(ui_detect_environment(), "local")

    def test_open_in_browser_local_and_disabled(self):
        with patch.dict(os.environ, {"STUDIO_OPEN_BROWSER": "1"}, clear=False), patch(
            "studio.services.tunnel.webbrowser.open", return_value=True
        ) as opener:
            self.assertTrue(open_in_browser("http://127.0.0.1:8000/"))
            self.assertTrue(opener.called)
        with patch.dict(os.environ, {"STUDIO_OPEN_BROWSER": "0"}, clear=False), patch(
            "studio.services.tunnel.webbrowser.open"
        ) as opener:
            self.assertFalse(open_in_browser("http://127.0.0.1:8000/"))
            self.assertFalse(opener.called)

    def test_exposure_report_local_without_tunnel_and_kaggle_with_tunnel(self):
        with patch.dict(
            os.environ,
            {
                "STUDIO_OPEN_BROWSER": "0",
                "STUDIO_PROXY_URL": "",
                "STUDIO_TUNNEL": "",
                "STUDIO_TUNNELS": "",
                "COLAB_RELEASE_TAG": "",
                "COLAB_GPU": "",
                "COLAB_TPU_ADDR": "",
                "KAGGLE_KERNEL_RUN_TYPE": "",
                "LIGHTNING_APP_STATE_URL": "",
            },
            clear=False,
        ):
            report = exposure_report(8123)
            self.assertEqual(report["environment"], "local")
            self.assertEqual(report["primary_kind"], "local")
            self.assertEqual(report["public_url"], "http://127.0.0.1:8123/")
            self.assertIsNone(report["tunnel_process"])
        with patch.dict(
            os.environ,
            {
                "KAGGLE_KERNEL_RUN_TYPE": "x",
                "STUDIO_OPEN_BROWSER": "0",
                "STUDIO_PROXY_URL": "",
                "STUDIO_TUNNEL": "",
                "STUDIO_TUNNELS": "",
                "COLAB_RELEASE_TAG": "",
            },
            clear=False,
        ), patch(
            "studio.services.tunnel._start_single_tunnel",
            return_value=("https://abc.trycloudflare.com", None, ""),
        ):
            report = exposure_report(8123)
            self.assertEqual(report["environment"], "kaggle")
            self.assertEqual(report["primary_kind"], "cloudflared")
            self.assertEqual(report["public_url"], "https://abc.trycloudflare.com")
        with patch.dict(
            os.environ,
            {
                "COLAB_GPU": "",
                "COLAB_TPU_ADDR": "",
                "COLAB_RELEASE_TAG": "2026.12",
                "KAGGLE_KERNEL_RUN_TYPE": "",
                "LIGHTNING_APP_STATE_URL": "",
                "STUDIO_OPEN_BROWSER": "0",
                "STUDIO_TUNNEL": "",
                "STUDIO_TUNNELS": "",
                "STUDIO_PROXY_URL": "https://abcd.colab.example/",
            },
            clear=False,
        ):
            report = exposure_report(8123)
            self.assertEqual(report["environment"], "colab")
            self.assertEqual(report["proxy_url"], "https://abcd.colab.example/")
            self.assertEqual(report["primary_kind"], "proxy")
            self.assertEqual(report["public_url"], "https://abcd.colab.example/")

    def test_exposure_report_starts_all_tunnels_and_prefers_gradio(self):
        env = {
            "COLAB_GPU": "",
            "COLAB_TPU_ADDR": "",
            "COLAB_RELEASE_TAG": "2026.12",
            "KAGGLE_KERNEL_RUN_TYPE": "",
            "LIGHTNING_APP_STATE_URL": "",
            "STUDIO_OPEN_BROWSER": "0",
            "STUDIO_PROXY_URL": "https://proxy.example/",
            "STUDIO_TUNNEL": "",
            "STUDIO_TUNNELS": "",
        }
        urls = {
            "gradio": "https://gradio.example/",
            "pinggy": "https://pinggy.example/",
            "cloudflared": "https://cloud.example/",
        }

        def fake_tunnel(kind, _port):
            value = urls.get(kind, "")
            return value, (f"handle-{kind}" if value else None), ("" if value else "falló")

        with patch.dict(os.environ, env, clear=False), patch(
            "studio.services.tunnel._start_single_tunnel", side_effect=fake_tunnel
        ):
            report = exposure_report(
                8123,
                tunnel_kinds=["gradio", "pinggy", "cloudflared"],
                primary_tunnel="gradio",
            )
        self.assertEqual(report["tunnel_urls"], urls)
        self.assertEqual(report["primary_kind"], "gradio")
        self.assertEqual(report["primary_url"], "https://gradio.example/")
        self.assertEqual(report["public_url"], "https://gradio.example/")
        self.assertEqual(report["proxy_url"], "https://proxy.example/")
        self.assertEqual(report["tunnel_errors"], {})
        self.assertIn("gradio", report["tunnel_handles"])

        def failing_gradio(kind, _port):
            if kind == "gradio":
                return "", None, "Gradio caído"
            value = urls.get(kind, "")
            return value, (f"handle-{kind}" if value else None), ""

        with patch.dict(os.environ, env, clear=False), patch(
            "studio.services.tunnel._start_single_tunnel", side_effect=failing_gradio
        ):
            report = exposure_report(
                8123,
                tunnel_kinds=["gradio", "pinggy", "cloudflared"],
                primary_tunnel="gradio",
            )
        self.assertEqual(report["primary_kind"], "pinggy")
        self.assertEqual(report["public_url"], "https://pinggy.example/")
        self.assertEqual(report["tunnel_errors"].get("gradio"), "Gradio caído")
        self.assertNotIn("gradio", report["tunnel_urls"])

    def test_studio_update_dry_run_reports_state(self):
        output = io.StringIO()
        call_command("studio_update", "--dry-run", stdout=output)
        text = output.getvalue()
        self.assertIn("SD Prompter Studio — actualización", text)
        self.assertIn("al día", text)

    def test_studio_start_registers_options(self):
        command = load_command_class("studio", "studio_start")
        parser = command.create_parser("manage.py", "studio_start")
        destinations = {action.dest for action in parser._actions}
        for expected in ("bind", "port", "no_browser", "open_browser", "tunnel", "tunnels", "primary_tunnel"):
            self.assertIn(expected, destinations)

    def test_studio_serve_registers_parent_watchdog_option(self):
        command = load_command_class("studio", "studio_serve")
        parser = command.create_parser("manage.py", "studio_serve")
        destinations = {action.dest for action in parser._actions}
        for expected in ("bind", "port", "parent_pid", "tunnel", "tunnels", "primary_tunnel", "open_browser", "no_browser"):
            self.assertIn(expected, destinations)

    def test_studio_secrets_saves_from_environment(self):
        with patch.dict(os.environ, {"STUDIO_CIVITAI_KEY": "civ-key", "STUDIO_HUGGINGFACE_TOKEN": "hf-key"}, clear=False):
            output = io.StringIO()
            call_command("studio_secrets", stdout=output)
            self.assertIn("civitai: guardado", output.getvalue())
        credentials = provider_credentials()
        self.assertEqual(credentials["civitai_api_key"], "civ-key")
        self.assertEqual(credentials["huggingface_token"], "hf-key")
        self.assertNotIn("civ-key", output.getvalue())

    def test_studio_fetch_downloads_and_registers(self):
        fake_result = {"asset": {"id": "asset-1", "type": "checkpoint", "name": "model.safetensors"}, "created": True}
        with patch("studio.services.hub.download_url", return_value=fake_result) as download:
            output = io.StringIO()
            call_command("studio_fetch", "--url", "https://example.test/models/model.safetensors", stdout=output)
            self.assertEqual(download.call_args.args[0], "https://example.test/models/model.safetensors")
            self.assertEqual(download.call_args.kwargs["asset_type"], "checkpoint")
            self.assertIn("Componente incorporado", output.getvalue())

    def test_requirements_extra_file_exists(self):
        path = settings.BASE_DIR / "requirements-extra.txt"
        self.assertTrue(path.is_file())
        content = path.read_text(encoding="utf-8")
        self.assertIn("torch", content)
        self.assertIn("gradio==", content)
        self.assertIn("zstandard", content)

    def test_prepare_public_tunnels_selects_available_providers(self):
        from .services.tunnel_bootstrap import prepare_public_tunnels

        class UI:
            def __init__(self):
                self.infos = []
                self.warnings = []

            def info(self, message):
                self.infos.append(message)

            def warning(self, message):
                self.warnings.append(message)

            def run(self, *args, **kwargs):
                raise AssertionError("No se debía instalar Gradio en esta prueba.")

        ui = UI()
        key = Mock()
        key.is_file.return_value = True
        with patch.dict(os.environ, {}, clear=False), patch(
            "studio.services.tunnel_bootstrap.importlib.util.find_spec", return_value=object()
        ), patch("studio.services.tunnel_bootstrap.shutil.which", return_value="/usr/bin/ssh-keygen"), patch(
            "studio.services.tunnel_bootstrap._tunnel_binary", return_value="/usr/bin/cloudflared"
        ), patch("studio.services.tunnel_bootstrap._pinggy_key_path", return_value=key):
            tunnels = prepare_public_tunnels(ui, python="/usr/bin/python3")
            self.assertEqual(tunnels, ["gradio", "pinggy", "cloudflared"])
            self.assertIn("STUDIO_CLOUDFLARED_BIN", os.environ)
            self.assertEqual(ui.warnings, [])
            for name in ("STUDIO_TUNNEL", "STUDIO_TUNNELS", "STUDIO_PRIMARY_TUNNEL"):
                self.assertNotIn(name, os.environ)

    def test_studio_serve_collects_staticfiles_in_production_mode(self):
        from django.core.management.base import CommandError

        from studio.management.commands.studio_serve import _ensure_static_assets

        static_root = Path(settings.STUDIO_DATA_DIR) / "static-collect-test"
        with override_settings(DEBUG=False, STATIC_ROOT=static_root), patch(
            "studio.management.commands.studio_serve.call_command"
        ) as collect:
            _ensure_static_assets(io.StringIO())
        collect.assert_called_once_with("collectstatic", interactive=False, verbosity=0)

        with override_settings(DEBUG=True), patch(
            "studio.management.commands.studio_serve.call_command"
        ) as collect:
            _ensure_static_assets(io.StringIO())
        collect.assert_not_called()

        with override_settings(DEBUG=False, STATIC_ROOT=static_root), patch(
            "studio.management.commands.studio_serve.call_command",
            side_effect=RuntimeError("sin permisos"),
        ):
            with self.assertRaises(CommandError):
                _ensure_static_assets(io.StringIO())

        studio_static = static_root / "studio"
        studio_static.mkdir(parents=True, exist_ok=True)
        (studio_static / "studio.css").write_text("body{}", encoding="utf-8")
        with override_settings(DEBUG=False, STATIC_ROOT=static_root), patch(
            "studio.management.commands.studio_serve.call_command",
            side_effect=RuntimeError("sin permisos"),
        ):
            with self.assertRaises(CommandError):
                _ensure_static_assets(io.StringIO())

        (studio_static / "studio.js").write_text("void 0;", encoding="utf-8")
        output = io.StringIO()
        with override_settings(DEBUG=False, STATIC_ROOT=static_root), patch(
            "studio.management.commands.studio_serve.call_command",
            side_effect=RuntimeError("sin permisos"),
        ):
            _ensure_static_assets(output)
        self.assertIn("Aviso: no se pudieron actualizar los estáticos", output.getvalue())

    def test_trust_exposed_origins_covers_generated_tunnels(self):
        from studio.management.commands.studio_serve import _trust_exposed_origins

        report = {
            "local_url": "http://127.0.0.1:8000/",
            "proxy_url": "https://proxy.example/",
            "tunnel_urls": {
                "gradio": "https://abc.gradio.live/",
                "pinggy": "https://abc.pinggy-free.link/",
                "cloudflared": "https://abc.trycloudflare.com/",
            },
        }
        with override_settings(
            ALLOWED_HOSTS=["127.0.0.1"],
            CSRF_TRUSTED_ORIGINS=["https://proxy.example"],
        ), patch.dict(os.environ, {}, clear=False):
            _trust_exposed_origins(report)
            self.assertIn("abc.gradio.live", settings.ALLOWED_HOSTS)
            self.assertIn("abc.pinggy-free.link", settings.ALLOWED_HOSTS)
            self.assertIn("abc.trycloudflare.com", settings.ALLOWED_HOSTS)
            self.assertIn("https://abc.gradio.live", settings.CSRF_TRUSTED_ORIGINS)
            self.assertIn("https://abc.pinggy-free.link", settings.CSRF_TRUSTED_ORIGINS)
            self.assertIn("https://abc.trycloudflare.com", settings.CSRF_TRUSTED_ORIGINS)
            self.assertIn("https://proxy.example", settings.CSRF_TRUSTED_ORIGINS)

    def test_project_creation_works_through_trusted_https_tunnel_origin(self):
        from studio.management.commands.studio_serve import _trust_exposed_origins

        report = {
            "local_url": "http://127.0.0.1:8000/",
            "proxy_url": "",
            "tunnel_urls": {"gradio": "https://abc.gradio.live/"},
        }
        with override_settings(
            DEBUG=False,
            ALLOWED_HOSTS=["127.0.0.1"],
            CSRF_TRUSTED_ORIGINS=[],
            SECURE_SSL_REDIRECT=False,
        ), patch.dict(os.environ, {}, clear=False):
            _trust_exposed_origins(report)
            client = Client(enforce_csrf_checks=True)
            page = client.get("/", secure=True, HTTP_HOST="abc.gradio.live")
            self.assertEqual(page.status_code, 200)
            csrf_token = client.cookies["csrftoken"].value
            response = client.post(
                "/api/projects/create/",
                data=json.dumps({"title": "Notebook project", "profile": "sdxl_illustrious"}),
                content_type="application/json",
                secure=True,
                HTTP_HOST="abc.gradio.live",
                HTTP_ORIGIN="https://abc.gradio.live",
                HTTP_X_CSRFTOKEN=csrf_token,
            )
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(response.json()["project"]["title"], "Notebook project")

    def test_open_in_browser_force_in_cloud(self):
        with patch.dict(os.environ, {"KAGGLE_KERNEL_RUN_TYPE": "x", "STUDIO_OPEN_BROWSER": "1"}, clear=False), patch(
            "studio.services.tunnel.webbrowser.open", return_value=True
        ) as opener:
            self.assertTrue(open_in_browser("https://abc.trycloudflare.com", force=True))
            self.assertTrue(opener.called)
            self.assertFalse(open_in_browser("https://abc.trycloudflare.com"))
            self.assertEqual(opener.call_count, 1)

    def test_notebooks_present_and_valid(self):
        for name in ("colab", "kaggle", "lightning"):
            path = settings.BASE_DIR / "notebooks" / f"{name}.ipynb"
            self.assertTrue(path.is_file(), path)
            notebook = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(notebook.get("nbformat"), 4)
            cells = notebook["cells"]
            sources = " ".join("".join(cell.get("source", [])) for cell in cells)
            code_cells = [cell for cell in cells if cell.get("cell_type") == "code"]
            code_sources = "\n".join("".join(cell.get("source", [])) for cell in code_cells)
            code_by_cell = ["".join(cell.get("source", [])) for cell in code_cells]
            self.assertGreaterEqual(len(code_cells), 6)
            for cell in code_cells:
                source = "".join(cell.get("source", []))
                ast.parse(source)
                self.assertTrue(
                    any(marker in source for marker in ("ConsoleUI", "widget_form", "_clone_render")),
                    f"{name}: celda sin panel de estado/progreso",
                )
            self.assertIn("barra de progreso", sources.lower())
            self.assertIn("Consola", sources)
            self.assertIn("studio_start", code_sources)
            self.assertIn("--open-browser", code_sources)
            self.assertIn("install_steps", code_sources)
            self.assertIn("update_steps", code_sources)
            self.assertIn("studio_secrets", code_sources)
            self.assertIn("Instalador", code_sources)
            self.assertIn("Actualizar", code_sources)
            self.assertIn("prepare_public_tunnels", code_sources)
            self.assertIn("--tunnels", code_sources)
            self.assertIn("--primary-tunnel", code_sources)
            self.assertIn("studio_llm", code_sources)
            self.assertIn("--prepare", code_sources)
            self.assertNotIn("<details", code_sources)
            if name in {"colab", "kaggle"}:
                self.assertNotIn("getpass", code_sources)
                self.assertIn("COMPONENT_URLS", code_sources)
                self.assertIn("#@param", code_sources)
                for cell in code_cells:
                    source = "".join(cell.get("source", [])).lstrip()
                    self.assertTrue(source.startswith("#@title"), f"{name}: celda sin título de formulario")
                if name == "colab":
                    for source in code_by_cell:
                        self.assertIn('{ display-mode: "form" }', source.splitlines()[0])
                config_cells = [
                    source
                    for source in code_by_cell
                    if source.lstrip().startswith("#@title 3) Configurar entorno")
                ]
                self.assertEqual(len(config_cells), 1)
                self.assertIn("#@param", config_cells[0])
                self.assertIn("DATA_DIR", config_cells[0])
                self.assertIn("OPTIMIZE_RESOURCES", config_cells[0])
                self.assertIn("RESOURCE_PROFILE", config_cells[0])
                self.assertIn("studio_optimize", config_cells[0])
                clone_cells = [
                    source
                    for source in code_by_cell
                    if source.lstrip().startswith("#@title 0) Clonar repositorio")
                ]
                self.assertEqual(len(clone_cells), 1)
                self.assertIn('REPO_BRANCH = "main" #@param', clone_cells[0])
                for clone_line in clone_cells[0].splitlines():
                    if clone_line.startswith(("REPO =", "PROJECT_DIR =")):
                        self.assertNotIn("#@param", clone_line)
                install_cells = [
                    source
                    for source in code_by_cell
                    if source.lstrip().startswith("#@title 1) Instalador")
                ]
                self.assertEqual(len(install_cells), 1)
                self.assertIn('CIVITAI_API_KEY = "" #@param', install_cells[0])
                self.assertIn('HUGGINGFACE_TOKEN = "" #@param', install_cells[0])
                self.assertIn("studio_secrets", install_cells[0])
                update_cells = [
                    source
                    for source in code_by_cell
                    if source.lstrip().startswith("#@title 2) Actualizar")
                ]
                self.assertEqual(len(update_cells), 1)
                self.assertIn("(opcional)", update_cells[0].splitlines()[0])
                llm_cells = [
                    source
                    for source in code_by_cell
                    if source.lstrip().startswith("#@title 4) LLM local en la nube (Ollama)")
                ]
                self.assertEqual(len(llm_cells), 1)
                self.assertIn("ENABLE_CLOUD_LLM = True #@param", llm_cells[0])
                self.assertIn('LLM_MODEL = "qwen2.5:7b" #@param', llm_cells[0])
                self.assertIn("studio_llm", llm_cells[0])
                self.assertIn("--prepare", llm_cells[0])
                start_cells = [
                    source
                    for source in code_by_cell
                    if source.lstrip().startswith("#@title 5) Túneles y arrancar SD Prompter Studio")
                ]
                self.assertEqual(len(start_cells), 1)
                self.assertNotIn("#@title 4) Túnel cloudflared", code_sources)
                self.assertNotIn("#@title 4) Túneles y arrancar SD Prompter Studio", code_sources)
                for field in ("ENABLE_GRADIO", "ENABLE_PINGGY", "ENABLE_CLOUDFLARE"):
                    self.assertIn(f"{field} = True #@param", start_cells[0])
                for marker in ("prepare_public_tunnels", "--tunnels", "--primary-tunnel", "gradio"):
                    self.assertIn(marker, start_cells[0])
                if name == "colab":
                    self.assertIn("STUDIO_PROXY_URL", start_cells[0])
                    self.assertIn("proxyPort", start_cells[0])
                    self.assertIn("STUDIO_CSRF_TRUSTED_ORIGINS", start_cells[0])
            else:
                self.assertIn("ipywidgets", code_sources)
                self.assertIn("widget_form", code_sources)
                self.assertIn("component_urls", code_sources)
                self.assertGreaterEqual(code_sources.count("widget_form("), 3)
                self.assertIn("Tokens opcionales", code_sources)
                config_cells = [source for source in code_by_cell if "Configurar entorno" in source]
                self.assertEqual(len(config_cells), 1)
                self.assertIn("widget_form(", config_cells[0])
                self.assertIn('"data_dir"', config_cells[0])
                self.assertIn("optimize_resources", config_cells[0])
                self.assertIn("studio_optimize", config_cells[0])
                llm_cells = [source for source in code_by_cell if "5) LLM local en la nube (Ollama)" in source]
                self.assertEqual(len(llm_cells), 1)
                self.assertIn("studio_llm", llm_cells[0])
                self.assertIn("--prepare", llm_cells[0])
                self.assertIn('"enable_cloud_llm"', llm_cells[0])
                start_cells = [source for source in code_by_cell if "6) Arrancar SD Prompter Studio" in source]
                self.assertEqual(len(start_cells), 1)
                for field in ("enable_gradio", "enable_pinggy", "enable_cloudflare"):
                    self.assertIn(f'"{field}"', start_cells[0])
                self.assertIn("prepare_public_tunnels", start_cells[0])
                self.assertIn("--primary-tunnel", start_cells[0])


class ConsoleUISetupTests(StudioTestBase):
    def test_console_ui_cli_progress_warnings_errors(self):
        from .services.console_ui import ConsoleCommandError, ConsoleUI

        buffer = io.StringIO()
        ui = ConsoleUI("Prueba", notebook=False, stream=buffer, total=2)
        with ui.phase("Fase uno"):
            ui.run([sys.executable, "-c", "print('aviso: demo'); print('ERROR: demo')"], check=False)
        with ui.phase("Fase dos"):
            ui.info("fin")
        result = ui.finish("Hecho")
        text = buffer.getvalue()
        self.assertIn("Fase 1/2", text)
        self.assertIn("Fase 2/2", text)
        self.assertIn("Avisos detectados: 1", text)
        self.assertIn("Errores detectados: 1", text)
        self.assertEqual(result["state"], "error")
        self.assertFalse(result["ok"])

        failing = ConsoleUI("Fallo", notebook=False, stream=io.StringIO(), total=1)
        with self.assertRaises(ConsoleCommandError):
            failing.run([sys.executable, "-c", "import sys; print('ERROR: boom'); sys.exit(3)"], check=True)
        self.assertTrue(failing.errors)

        marker = ConsoleUI("Arranque", notebook=False, stream=io.StringIO(), total=1)
        marker.run(
            [
                sys.executable,
                "-c",
                "print('Generando túneles...'); print('SD Prompter Studio'); "
                "print('  Túnel (Gradio): https://gradio.example/')",
            ],
            check=False,
        )
        self.assertEqual(marker.current, "Servidor en ejecución")
        self.assertEqual(marker.public_urls.get("gradio"), "https://gradio.example/")

    def test_console_ui_panel_progress_and_escaping(self):
        from .services.console_ui import ConsoleUI

        ui = ConsoleUI("Celda", notebook=False, stream=io.StringIO(), total=1)
        with ui.phase("Preparar"):
            pass
        self.assertEqual(ui.percent, 100.0)
        ui.set_total(4)
        self.assertAlmostEqual(ui.percent, 25.0)
        ui.warning("aviso de prueba")
        ui.info("línea <b>")
        ui.console_line("  Interno: http://127.0.0.1:8000/")
        ui.console_line("  Proxy:   https://proxy.example/")
        ui.console_line("  Túnel (Gradio):   https://gradio.example/")
        ui.console_line("  Túnel (Pinggy):   https://pinggy.example/")
        ui.console_line("  Túnel (Cloudflare):   https://cloudflare.example/")
        ui.console_line("  Principal: https://gradio.example/ (Gradio)")
        markup = ui.panel_html()
        self.assertIn("Celda", markup)
        self.assertIn("Consola", markup)
        self.assertNotIn("<details", markup)
        self.assertIn("Avisos: 1", markup)
        self.assertIn("25%", markup)
        self.assertIn("&lt;b&gt;", markup)
        self.assertIn("URL principal (Gradio)", markup)
        self.assertIn("URL pública (Proxy)", markup)
        self.assertIn("https://proxy.example/", markup)
        self.assertIn("URL pública (Pinggy)", markup)
        self.assertIn("URL pública (Cloudflare)", markup)
        self.assertIn("URL interna (VM)", markup)
        self.assertEqual(ui.primary_url, "https://gradio.example/")
        self.assertEqual(ui.primary_label, "Gradio")
        self.assertEqual(ui.public_urls.get("proxy"), "https://proxy.example/")
        self.assertEqual(ui.public_urls.get("gradio"), "https://gradio.example/")
        self.assertEqual(ui.public_urls.get("pinggy"), "https://pinggy.example/")
        self.assertEqual(ui.public_urls.get("cloudflare"), "https://cloudflare.example/")
        self.assertEqual(ui.public_urls.get("internal"), "http://127.0.0.1:8000/")
        self.assertIn('role="status"', markup)

    def test_setup_steps_build_platform_independent_plans(self):
        from .services.console_ui import ConsoleUI
        from .services.setup_steps import (
            component_steps,
            dependency_steps,
            parse_component_urls,
            parse_package_specs,
            update_steps,
        )

        root = Path(settings.BASE_DIR)
        self.assertEqual(
            parse_package_specs("onnxruntime, numpy\n# comentario\nfoo==1.2"),
            [["onnxruntime"], ["numpy"], ["foo==1.2"]],
        )
        urls = parse_component_urls("https://a.test/a.safetensors?x=1,2; https://b.test/b.safetensors")
        self.assertEqual(urls, ["https://a.test/a.safetensors?x=1,2", "https://b.test/b.safetensors"])
        steps = dependency_steps(
            python=sys.executable, root=root, upgrade_pip=False, extras=False, extra_packages="numpy"
        )
        self.assertEqual(len(steps), 2)
        self.assertTrue(any("requirements.txt" in " ".join(step.command or []) for step in steps))
        self.assertTrue(any((step.command or [])[-1:] == ["numpy"] for step in steps))
        self.assertTrue(all(step.env and "PIP_CACHE_DIR" in step.env for step in steps))
        components = component_steps(python=sys.executable, root=root, component_urls=urls)
        self.assertEqual(len(components), 2)
        self.assertIn("studio_fetch", " ".join(components[0].command or []))

        buffer = io.StringIO()
        ui = ConsoleUI("Actualizar temp", notebook=False, stream=buffer, total=1)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "studio.services.setup_steps._git_checkout",
            return_value=(shutil.which("git"), False, False),
        ):
            update_steps(ui, python=sys.executable, root=Path(tmp), dry_run=True, skip_deps=True, verify=False)
        ui.finish("Comprobación")
        output = buffer.getvalue()
        self.assertIn("No se detectó un checkout de git", output)
        self.assertIn("Modo de comprobación: pip no se ejecuta", output)

    def test_local_scripts_and_commands_use_phased_ui(self):
        for rel in (
            "scripts/install_windows.ps1",
            "scripts/install_macos_linux.sh",
            "scripts/start_windows.ps1",
            "scripts/start_macos_linux.sh",
        ):
            text = (Path(settings.BASE_DIR) / rel).read_text(encoding="utf-8")
            self.assertIn("setup_runner.py", text, rel)
        self.assertTrue((Path(settings.BASE_DIR) / "scripts" / "setup_runner.py").is_file())
        for rel in (
            "studio/management/commands/studio_update.py",
            "studio/management/commands/studio_start.py",
            "studio/services/console_ui.py",
        ):
            text = (Path(settings.BASE_DIR) / rel).read_text(encoding="utf-8")
            self.assertIn("ConsoleUI", text, rel)

    def test_pip_environment_is_project_local_and_merged(self):
        from .services.console_ui import ConsoleUI
        from .services.setup_steps import pip_environment

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = pip_environment(root)
            for key in ("TEMP", "TMP", "TMPDIR", "PIP_CACHE_DIR"):
                self.assertIn(key, env)
                self.assertTrue(Path(env[key]).is_dir(), f"{key} no existe")
                self.assertTrue(Path(env[key]).is_relative_to(root.resolve()), key)
            buffer = io.StringIO()
            ui = ConsoleUI("Entorno", notebook=False, stream=buffer, total=1)
            with ui.phase("Variables"):
                ui.run(
                    [sys.executable, "-c", "import os; print('ENV_OK=' + os.environ.get('STUDIO_TEST_ENV', ''))"],
                    env={"STUDIO_TEST_ENV": "ok"},
                    check=True,
                )
            self.assertIn("ENV_OK=ok", buffer.getvalue())

    def test_start_uses_install_marker_and_only_reinstalls_when_needed(self):
        from .services.setup_steps import (
            installation_marker_path,
            installation_ready,
            read_installation_marker,
            write_installation_marker,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements.txt").write_text("Django>=5.2\n", encoding="utf-8")
            (root / "requirements-extra.txt").write_text("# extras\n", encoding="utf-8")
            self.assertFalse(installation_ready(root), "sin marcador no debe considerarse instalado")
            marker_path = write_installation_marker(root, extras=False)
            self.assertTrue(marker_path.is_file())
            self.assertTrue(installation_ready(root))
            marker = read_installation_marker(root)
            self.assertEqual(marker.get("schema"), 1)
            self.assertFalse(marker.get("extras"))
            (root / "requirements.txt").write_text("Django>=5.3\n", encoding="utf-8")
            self.assertFalse(installation_ready(root), "requirements cambiados deben pedir instalación")
            write_installation_marker(root, extras=True)
            self.assertTrue(installation_ready(root))
            self.assertTrue(installation_ready(root, extras=True))
            (root / "requirements-extra.txt").write_text("numpy\n", encoding="utf-8")
            self.assertTrue(installation_ready(root), "el núcleo sigue vigente sin extras")
            self.assertFalse(installation_ready(root, extras=True), "extras cambiados deben pedir instalación")
            self.assertTrue(installation_marker_path(root).is_relative_to(root.resolve()))

        base = Path(settings.BASE_DIR)
        for rel in ("scripts/start_windows.ps1", "scripts/start_macos_linux.sh"):
            text = (base / rel).read_text(encoding="utf-8")
            self.assertIn("ensure", text, rel)
            self.assertIn("STUDIO_FORCE_INSTALL", text, rel)
            self.assertIn("STUDIO_SKIP_INSTALL", text, rel)
        runner = (base / "scripts" / "setup_runner.py").read_text(encoding="utf-8")
        self.assertIn("installation_ready", runner)
        self.assertIn("write_installation_marker", runner)
        update = (base / "studio" / "management" / "commands" / "studio_update.py").read_text(encoding="utf-8")
        self.assertIn("write_installation_marker", update)

    def test_cross_platform_direct_entrypoints(self):
        base = Path(settings.BASE_DIR)
        windows = {
            "install-sd-prompter.bat": "install_windows.ps1",
            "update-sd-prompter.bat": "update_windows.ps1",
            "start-sd-prompter.bat": "start_windows.ps1",
        }
        for name, target in windows.items():
            text = (base / name).read_text(encoding="utf-8")
            self.assertIn("powershell", text.lower(), name)
            self.assertIn(target, text, name)
            self.assertIn("%*", text, name)
        posix = {
            "install-sd-prompter.sh": "install_macos_linux.sh",
            "update-sd-prompter.sh": "update_macos_linux.sh",
            "start-sd-prompter.sh": "start_macos_linux.sh",
            "install-sd-prompter.command": "install_macos_linux.sh",
            "update-sd-prompter.command": "update_macos_linux.sh",
            "start-sd-prompter.command": "start_macos_linux.sh",
        }
        for name, target in posix.items():
            path = base / name
            self.assertTrue(path.is_file(), name)
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("#!/usr/bin/env bash"), name)
            self.assertIn(target, text, name)
            self.assertIn('"$@"', text, name)
            if os.name != "nt":
                self.assertTrue(os.access(path, os.X_OK), f"{name} sin permiso de ejecución")
        if os.name != "nt":
            for rel in (
                "scripts/install_macos_linux.sh",
                "scripts/update_macos_linux.sh",
                "scripts/start_macos_linux.sh",
            ):
                self.assertTrue(os.access(base / rel, os.X_OK), rel)
        attrs = (base / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("*.command text eol=lf", attrs)


class ResourceOptimizerTests(StudioTestBase):
    def _hardware(self, *, total=16, available=8, cpu=12, devices=("cpu",)):
        return {
            "cpu_count": cpu,
            "ram": {"total_gb": total, "available_gb": available, "percent": 50},
            "supported_devices": list(devices),
            "tpu": {"detected": "tpu" in devices},
            "npu": {"available": "npu" in devices},
            "torch": {},
        }

    def test_resource_profiles_adapt_to_hardware(self):
        from .services import resources

        prefs = {"low_memory": "auto", "device": "auto", "download_concurrency": 1, "worker_threads": 0}
        eco = resources.resource_report("eco", preferences=prefs, hardware=self._hardware())
        self.assertEqual(eco["recommended"]["low_memory"], "on")
        self.assertEqual(eco["recommended"]["device"], "cpu")
        self.assertEqual(eco["recommended"]["download_concurrency"], 1)
        balanced = resources.resource_report("balanced", preferences=prefs, hardware=self._hardware(cpu=12))
        self.assertEqual(balanced["recommended"]["device"], "auto")
        self.assertEqual(balanced["recommended"]["download_concurrency"], 2)
        performance = resources.resource_report("performance", preferences=prefs, hardware=self._hardware(cpu=8))
        self.assertEqual(performance["recommended"]["low_memory"], "off")
        self.assertEqual(performance["recommended"]["worker_threads"], 8)
        low_auto = resources.resource_report("auto", preferences=prefs, hardware=self._hardware(total=4, available=1, cpu=2))
        self.assertEqual(low_auto["profile_resolved"], "eco")
        high_auto = resources.resource_report("auto", preferences=prefs, hardware=self._hardware(total=32, available=16, cpu=16))
        self.assertEqual(high_auto["profile_resolved"], "balanced")

    def test_apply_profile_saves_worker_environment(self):
        from .services import resources
        from .services.settings_store import load_settings

        with patch("studio.services.resources.hardware_report", return_value=self._hardware(cpu=8)):
            result = resources.apply_resource_profile("eco")
        self.assertTrue(result["applied"])
        saved = load_settings()
        self.assertEqual(saved["low_memory"], "on")
        self.assertEqual(saved["device"], "cpu")
        self.assertEqual(saved["download_concurrency"], 1)
        self.assertEqual(saved["worker_threads"], result["recommended"]["worker_threads"])
        env = resources.worker_environment(saved)
        self.assertEqual(env["OMP_NUM_THREADS"], str(saved["worker_threads"]))
        self.assertEqual(env["OPENBLAS_NUM_THREADS"], str(saved["worker_threads"]))
        self.assertEqual(env["STUDIO_WORKER_THREADS"], str(saved["worker_threads"]))

    def test_resource_optimizer_api_and_settings_controls(self):
        from .services.settings_store import load_settings

        hardware = self._hardware(cpu=12, devices=("cpu", "cuda"))
        with patch("studio.services.resources.hardware_report", return_value=hardware):
            preview = self.client.get("/api/resources/optimize/?profile=balanced")
            self.assertEqual(preview.status_code, 200)
            self.assertEqual(preview.json()["profile_requested"], "balanced")
            self.assertEqual(preview.json()["hardware"]["accelerators"]["gpu"], ["CUDA"])
            applied = self.post_json("/api/resources/optimize/", {"profile": "eco"})
            self.assertEqual(applied.status_code, 200, applied.content)
            self.assertTrue(applied.json()["applied"])
            invalid = self.post_json("/api/resources/optimize/", {"profile": "bogus"})
            self.assertEqual(invalid.status_code, 400)
        self.assertEqual(load_settings()["low_memory"], "on")
        page = self.client.get("/settings/")
        for marker in ("resource-optimizer-card", "settings-resource-profile", "optimize-resources", "resource-optimizer-report"):
            self.assertContains(page, marker)
        settings_js = (Path(settings.BASE_DIR) / "studio" / "static" / "studio" / "settings.js").read_text(encoding="utf-8")
        for marker in ("loadResourceOptimizer", "optimizeResources", "resourcesOptimize", "resourceReportHtml"):
            self.assertIn(marker, settings_js)

    def test_onnx_session_applies_thread_and_low_memory_limits(self):
        from .services import ort_providers
        from .services.settings_store import save_settings

        save_settings({"worker_threads": 3, "low_memory": "on"})

        class FakeOptions:
            def __init__(self):
                self.intra_op_num_threads = 0
                self.inter_op_num_threads = 0
                self.enable_cpu_mem_arena = True
                self.enable_mem_pattern = True

        class FakeOrt:
            @staticmethod
            def SessionOptions():
                return FakeOptions()

            @staticmethod
            def InferenceSession(path, providers=None, provider_options=None, sess_options=None):
                return {"providers": providers, "sess_options": sess_options}

        config = {"device": "cpu", "providers": ["CPUExecutionProvider"], "provider_options": [{}]}
        with patch("studio.services.ort_providers.resolve_onnx_session_config", return_value=config):
            session = ort_providers.create_onnx_session(FakeOrt, "model.onnx")
        self.assertEqual(session["providers"], ["CPUExecutionProvider"])
        self.assertEqual(session["sess_options"].intra_op_num_threads, 3)
        self.assertEqual(session["sess_options"].inter_op_num_threads, 1)
        self.assertFalse(session["sess_options"].enable_cpu_mem_arena)
        self.assertFalse(session["sess_options"].enable_mem_pattern)


class ComfyTemplateAndFeaturesTests(StudioTestBase):
    def _project(self, *, template="", adetailer="", upscaler=""):
        project = self.create_project(title="Comfy templates")
        project["recipe"] = {
            "checkpoint": "model.safetensors",
            "sampler": "euler_a",
            "scheduler": "karras",
            "steps": 28,
            "cfg": 7,
            "seed": 42,
            "width": 1024,
            "height": 1024,
            "workflow_template": template,
            "adetailer": adetailer,
            "upscaler": upscaler,
        }
        project["raw_positive"] = "1girl, smile"
        return project

    def test_hires_template_uses_native_upscale_and_second_sampler(self):
        from .services.comfy import build_comfyui_workflow, comfyui_export_files

        project = self._project(template="hires")
        compiled = compile_project(project)
        recipe = resolve_recipe(project)
        self.assertEqual(recipe.get("workflow_template"), "hires")
        built = build_comfyui_workflow(project, compiled, recipe)
        types = [node["type"] for node in built["workflow"]["nodes"]]
        self.assertEqual(types.count("KSampler"), 2)
        self.assertIn("LatentUpscaleBy", types)
        self.assertEqual(built["template"], "hires")
        self.assertEqual(built["api"]["31"]["inputs"]["latent_image"], ["30", 0])
        self.assertEqual(built["api"]["30"]["inputs"]["samples"], ["3", 0])
        self.assertEqual(built["api"]["3"]["inputs"]["denoise"], 1.0)
        self.assertEqual(built["api"]["31"]["inputs"]["denoise"], 0.45)
        upscale = next(node for node in built["workflow"]["nodes"] if node["type"] == "LatentUpscaleBy")
        self.assertEqual(upscale["inputs"]["scale_by"], 1.5)
        self.assertIn("30", built["api"])
        self.assertIn("31", built["api"])
        decode = next(node for node in built["workflow"]["nodes"] if node["type"] == "VAEDecode")
        self.assertEqual(decode["inputs"]["samples"], [31, 0])
        files = comfyui_export_files(project, compiled, recipe)
        self.assertIn("comfy/features.json", files)
        self.assertIn(b"LatentUpscaleBy", files["comfy/workflow.json"])

    def test_hires_combination_templates_chain_native_pipelines(self):
        from .services.comfy import build_comfyui_workflow, comfyui_export_files

        img2img = self._project(template="img2img_hires")
        img2img["recipe"].update({"init_image": "init.png", "denoise": 0.55})
        built = build_comfyui_workflow(img2img, compile_project(img2img), resolve_recipe(img2img))
        types = [node["type"] for node in built["workflow"]["nodes"]]
        self.assertEqual(types.count("KSampler"), 2)
        self.assertIn("LatentUpscaleBy", types)
        self.assertIn("VAEEncode", types)
        self.assertEqual(built["template"], "img2img_hires")
        self.assertEqual(built["base_template"], "img2img")
        self.assertTrue(built["hires_stage"])
        api = built["api"]
        self.assertEqual(api["3"]["inputs"]["latent_image"], ["33", 0])
        self.assertEqual(api["3"]["inputs"]["denoise"], 0.55)
        self.assertEqual(api["30"]["inputs"]["samples"], ["3", 0])
        self.assertEqual(api["31"]["inputs"]["latent_image"], ["30", 0])
        self.assertEqual(api["8"]["inputs"]["samples"], ["31", 0])
        self.assertTrue(any("Etapa hires" in note for note in built["notes"]))
        features_file = json.loads(comfyui_export_files(img2img, compile_project(img2img), resolve_recipe(img2img))["comfy/features.json"])
        self.assertEqual(features_file["template"], "img2img_hires")
        self.assertEqual(features_file["base_template"], "img2img")
        self.assertTrue(features_file["hires_stage"])
        self.assertEqual(features_file["workflow_version"], 0.4)

        inpaint = self._project(template="inpaint_hires")
        inpaint["recipe"].update({"init_image": "init.png", "init_mask": "mask.png", "mask_grow": 7, "denoise": 0.8})
        built_inpaint = build_comfyui_workflow(inpaint, compile_project(inpaint), resolve_recipe(inpaint))
        inpaint_types = [node["type"] for node in built_inpaint["workflow"]["nodes"]]
        self.assertEqual(inpaint_types.count("KSampler"), 2)
        self.assertIn("VAEEncodeForInpaint", inpaint_types)
        self.assertIn("LoadImageMask", inpaint_types)
        self.assertEqual(built_inpaint["base_template"], "inpaint")
        self.assertEqual(built_inpaint["api"]["3"]["inputs"]["latent_image"], ["33", 0])
        self.assertEqual(built_inpaint["api"]["3"]["inputs"]["denoise"], 0.8)
        self.assertEqual(built_inpaint["api"]["8"]["inputs"]["samples"], ["31", 0])

        def with_regions(project):
            project["characters"] = []
            project["regions"] = [
                {"id": "r1", "name": "Hero", "x": 0.0, "y": 0.0, "width": 0.5, "height": 1.0, "prompt": "1girl, smile", "weight": 1.0},
                {"id": "r2", "name": "Background", "x": 0.5, "y": 0.0, "width": 0.5, "height": 1.0, "prompt": "forest background", "weight": 1.0},
            ]
            return project

        regional = with_regions(self._project(template="regional_hires"))
        built_regional = build_comfyui_workflow(regional, compile_project(regional), resolve_recipe(regional))
        regional_types = [node["type"] for node in built_regional["workflow"]["nodes"]]
        self.assertEqual(regional_types.count("KSampler"), 2)
        self.assertEqual(regional_types.count("ConditioningSetArea"), 2)
        self.assertEqual(built_regional["base_template"], "regional")
        self.assertTrue(built_regional["hires_stage"])
        self.assertEqual(built_regional["api"]["8"]["inputs"]["samples"], ["31", 0])

        regional_mask = with_regions(self._project(template="regional_mask_hires"))
        built_mask = build_comfyui_workflow(regional_mask, compile_project(regional_mask), resolve_recipe(regional_mask))
        mask_types = [node["type"] for node in built_mask["workflow"]["nodes"]]
        self.assertEqual(mask_types.count("KSampler"), 2)
        self.assertEqual(mask_types.count("SolidMask"), 4)
        self.assertEqual(mask_types.count("ConditioningSetMask"), 2)
        self.assertEqual(built_mask["base_template"], "regional_mask")
        self.assertEqual(built_mask["api"]["8"]["inputs"]["samples"], ["31", 0])

        no_regions = self._project(template="regional_hires")
        built_fallback = build_comfyui_workflow(no_regions, compile_project(no_regions), resolve_recipe(no_regions))
        self.assertEqual(built_fallback["template"], "hires")
        self.assertEqual(built_fallback["base_template"], "standard")
        self.assertEqual([node["type"] for node in built_fallback["workflow"]["nodes"]].count("KSampler"), 2)
        self.assertIn("sin regiones", "\n".join(built_fallback["notes"]))

    def test_adetailer_example_matches_extended_contract(self):
        example = json.loads(Path("docs/comfy_extensions_adetailer.example.json").read_text(encoding="utf-8"))
        extension = example["extensions"][0]
        self.assertIn("Impact-Subpack", extension["requires"])
        self.assertEqual(extension["upstream_contract"]["impact_pack"], "9.6.1")
        nodes = extension["nodes"]
        self.assertEqual(nodes["90"]["class_type"], "UltralyticsDetectorProvider")
        self.assertEqual(nodes["91"]["class_type"], "SAMLoader")
        self.assertEqual(nodes["91"]["inputs"]["device_mode"], "AUTO")
        face = nodes["92"]["inputs"]
        required = {
            "image", "model", "clip", "vae", "guide_size", "guide_size_for", "max_size", "seed", "steps", "cfg",
            "sampler_name", "scheduler", "positive", "negative", "denoise", "feather", "noise_mask", "force_inpaint",
            "bbox_threshold", "bbox_dilation", "bbox_crop_factor", "sam_detection_hint", "sam_dilation", "sam_threshold",
            "sam_bbox_expansion", "sam_mask_hint_threshold", "sam_mask_hint_use_negative", "drop_size", "bbox_detector",
            "wildcard", "cycle",
        }
        self.assertTrue(required.issubset(face.keys()))
        self.assertEqual(face["image"], "__IMAGE__")
        self.assertEqual(face["bbox_detector"], ["90", "0"])
        self.assertEqual(face["sam_model_opt"], ["91", "0"])

    def test_features_declare_unsupported_third_party_nodes(self):
        from .services.comfy import build_comfyui_workflow

        project = self._project(adetailer="face_yolov8n.pt", upscaler="4x-UltraSharp")
        project["regions"] = [{"id": "r1"}]
        project["pages"] = [{"id": "p1"}]
        compiled = compile_project(project)
        recipe = resolve_recipe(project)
        built = build_comfyui_workflow(project, compiled, recipe)
        types = {node["type"] for node in built["workflow"]["nodes"]}
        self.assertNotIn("FaceDetailer", types)
        features = {item["feature"]: item for item in built["features"]}
        self.assertFalse(features["adetailer"]["supported"])
        self.assertTrue(features["regional_prompts"]["supported"])
        self.assertTrue(features["regional_masks"]["supported"])
        self.assertFalse(features["upscaler_models"]["supported"])
        self.assertFalse(features["pages"]["supported"])
        self.assertTrue(features["controlnet"]["supported"])
        self.assertTrue(features["hires_upscale"]["supported"])
        notes = "\n".join(built["notes"])
        self.assertIn("ADetailer", notes)
        self.assertIn("Upscaler", notes)
        self.assertIn("regional", notes)
        self.assertIn("Páginas", notes)

    def test_project_recipe_template_select_renders(self):
        project = self.create_project()
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertContains(page, 'id="recipe-workflow-template"')
        self.assertContains(page, 'id="recipe-checkpoint-hint"')
        self.assertIn("Recetas por checkpoint", page.content.decode("utf-8"))
        self.assertContains(page, "workflow_template")
        self.assertContains(page, "regional_mask")
        self.assertContains(page, "inpaint")
        self.assertContains(page, "upscale")
        self.assertContains(page, "img2img_hires")
        self.assertContains(page, "inpaint_hires")
        self.assertContains(page, "regional_hires")
        self.assertContains(page, "regional_mask_hires")
        self.assertContains(page, 'id="recipe-regional-backend"')
        self.assertContains(page, 'id="recipe-init-mask"')
        self.assertContains(page, 'id="recipe-mask-grow"')
        self.assertContains(page, 'id="recipe-upscale-factor"')
        self.assertContains(page, 'id="open-swarmui"')

    def test_regional_mask_template_builds_native_mask_nodes(self):
        from .services.comfy import build_comfyui_workflow

        project = self._project(template="regional_mask")
        project["characters"] = []
        project["regions"] = [
            {"id": "r1", "name": "Hero", "x": 0.0, "y": 0.0, "width": 0.5, "height": 1.0, "prompt": "1girl, smile", "weight": 1.0},
            {"id": "r2", "name": "Background", "x": 0.5, "y": 0.0, "width": 0.5, "height": 1.0, "prompt": "forest background", "weight": 1.0},
        ]
        compiled = compile_project(project)
        built = build_comfyui_workflow(project, compiled, resolve_recipe(project))
        types = [node["type"] for node in built["workflow"]["nodes"]]
        self.assertEqual(built["template"], "regional_mask")
        self.assertEqual(types.count("SolidMask"), 4)
        self.assertEqual(types.count("MaskComposite"), 2)
        self.assertEqual(types.count("ConditioningSetMask"), 2)
        self.assertNotIn("ConditioningSetArea", types)
        api = built["api"]
        self.assertEqual(api["41"]["class_type"], "SolidMask")
        self.assertEqual(api["41"]["inputs"], {"value": 0.0, "width": 1024, "height": 1024})
        self.assertEqual(api["42"]["inputs"], {"value": 1.0, "width": 512, "height": 1024})
        self.assertEqual(api["43"]["inputs"]["destination"], ["41", 0])
        self.assertEqual(api["43"]["inputs"]["source"], ["42", 0])
        self.assertEqual(api["43"]["inputs"]["operation"], "or")
        self.assertEqual(api["44"]["inputs"]["conditioning"], ["40", 0])
        self.assertEqual(api["44"]["inputs"]["mask"], ["43", 0])
        self.assertEqual(api["44"]["inputs"]["set_cond_area"], "default")
        self.assertEqual(api["45"]["inputs"]["conditioning_2"], ["44", 0])
        self.assertEqual(api["3"]["inputs"]["positive"], ["51", 0])
        self.assertIn("regional_mask", "\n".join(built["notes"]))

    def test_inpaint_and_upscale_templates_build_native_pipelines(self):
        from .services.comfy import build_comfyui_workflow

        project = self._project(template="inpaint")
        project["recipe"].update({"init_image": "init.png", "init_mask": "mask.png", "mask_grow": 9, "denoise": 0.8})
        recipe = resolve_recipe(project)
        self.assertEqual(recipe.get("init_mask"), "mask.png")
        self.assertEqual(recipe.get("mask_grow"), 9)
        built = build_comfyui_workflow(project, compile_project(project), recipe)
        types = {node["type"] for node in built["workflow"]["nodes"]}
        self.assertEqual(built["template"], "inpaint")
        self.assertIn("LoadImageMask", types)
        self.assertIn("VAEEncodeForInpaint", types)
        self.assertNotIn("EmptyLatentImage", types)
        api = built["api"]
        self.assertEqual(api["34"]["inputs"], {"image": "mask.png", "channel": "red"})
        self.assertEqual(api["33"]["inputs"]["pixels"], ["32", 0])
        self.assertEqual(api["33"]["inputs"]["mask"], ["34", 0])
        self.assertEqual(api["33"]["inputs"]["grow_mask_by"], 9)
        self.assertEqual(api["3"]["inputs"]["latent_image"], ["33", 0])
        self.assertEqual(api["3"]["inputs"]["denoise"], 0.8)
        upscale = self._project(template="upscale")
        upscale["recipe"].update({"init_image": "init.png", "upscale_factor": 3.0, "denoise": 0.2})
        built_up = build_comfyui_workflow(upscale, compile_project(upscale), resolve_recipe(upscale))
        self.assertEqual(built_up["template"], "upscale")
        upscale_types = {node["type"] for node in built_up["workflow"]["nodes"]}
        self.assertIn("ImageScaleBy", upscale_types)
        self.assertNotIn("EmptyLatentImage", upscale_types)
        upscale_api = built_up["api"]
        self.assertEqual(upscale_api["35"]["inputs"]["scale_by"], 3.0)
        self.assertEqual(upscale_api["35"]["inputs"]["upscale_method"], "lanczos")
        self.assertEqual(upscale_api["33"]["inputs"]["pixels"], ["35", 0])
        self.assertEqual(upscale_api["3"]["inputs"]["denoise"], 0.2)
        features = {item["feature"]: item for item in built_up["features"]}
        self.assertTrue(features["inpaint"]["supported"])
        self.assertTrue(features["image_upscale"]["supported"])

    def test_img2img_template_uses_init_image_and_denoise(self):
        from .services.comfy import build_comfyui_workflow

        project = self._project(template="img2img")
        project["recipe"]["init_image"] = "init.png"
        project["recipe"]["denoise"] = 0.55
        compiled = compile_project(project)
        recipe = resolve_recipe(project)
        self.assertEqual(recipe.get("init_image"), "init.png")
        self.assertEqual(recipe.get("denoise"), 0.55)
        built = build_comfyui_workflow(project, compiled, recipe)
        types = {node["type"] for node in built["workflow"]["nodes"]}
        self.assertIn("LoadImage", types)
        self.assertIn("VAEEncode", types)
        self.assertNotIn("EmptyLatentImage", types)
        self.assertEqual(built["api"]["32"]["inputs"]["image"], "init.png")
        self.assertEqual(built["api"]["33"]["inputs"]["vae"], ["4", 2])
        self.assertEqual(built["api"]["3"]["inputs"]["latent_image"], ["33", 0])
        self.assertEqual(built["api"]["3"]["inputs"]["denoise"], 0.55)
        self.assertIn("Plantilla img2img", "\n".join(built["notes"]))

    def test_operator_extensions_apply_only_to_api_when_enabled(self):
        from .services.comfy import build_comfyui_workflow

        base = Path(settings.STUDIO_CONFIG_DIR)
        extension = {
            "extensions": [
                {
                    "name": "fake_detailer",
                    "requires": "FakePack",
                    "nodes": {
                        "80": {
                            "class_type": "FakeDetailer",
                            "inputs": {"image": "__IMAGE__", "model": ["4", "0"], "cfg": 5},
                        }
                    },
                    "image_output": {"node": "80", "slot": 0, "type": "IMAGE"},
                }
            ]
        }
        (base / "comfy_extensions.json").write_text(json.dumps(extension), encoding="utf-8")
        project = self._project()
        compiled = compile_project(project)
        recipe = resolve_recipe(project)
        disabled = build_comfyui_workflow(project, compiled, recipe)
        self.assertNotIn("80", disabled["api"])
        save_settings({"comfy_extensions_enabled": True})
        self.assertContains(self.client.get("/settings/"), 'id="settings-comfy-extensions"')
        enabled = build_comfyui_workflow(project, compiled, recipe)
        self.assertIn("80", enabled["api"])
        self.assertEqual(enabled["api"]["80"]["inputs"]["image"], ["8", 0])
        self.assertEqual(enabled["api"]["9"]["inputs"]["images"], ["80", 0])
        self.assertEqual(enabled["extensions"][0]["name"], "fake_detailer")
        self.assertIn("Extensión ComfyUI aplicada", "\n".join(enabled["notes"]))
        self.assertNotIn("FakeDetailer", {node["type"] for node in enabled["workflow"]["nodes"]})
        features = {item["feature"]: item for item in enabled["features"]}
        self.assertTrue(features["custom_extensions"]["supported"])
        collision = {
            "extensions": [
                {
                    "name": "collides",
                    "nodes": {"8": {"class_type": "FakeDetailer", "inputs": {"image": "__IMAGE__"}}},
                    "image_output": {"node": "8", "slot": 0, "type": "IMAGE"},
                }
            ]
        }
        (base / "comfy_extensions.json").write_text(json.dumps(collision), encoding="utf-8")
        collided = build_comfyui_workflow(project, compiled, recipe)
        self.assertEqual(collided["extensions"], [])
        self.assertIn("colisión", "\n".join(collided["notes"]))

    def test_regional_template_builds_native_area_nodes(self):
        from .services.comfy import build_comfyui_workflow

        project = self._project(template="regional")
        project["characters"] = []
        project["regions"] = [
            {"id": "r1", "name": "Hero", "x": 0.0, "y": 0.0, "width": 0.5, "height": 1.0, "prompt": "1girl, smile", "weight": 1.0},
            {"id": "r2", "name": "Background", "x": 0.5, "y": 0.0, "width": 0.5, "height": 1.0, "prompt": "forest background", "weight": 1.0},
        ]
        compiled = compile_project(project)
        recipe = resolve_recipe(project)
        built = build_comfyui_workflow(project, compiled, recipe)
        types = [node["type"] for node in built["workflow"]["nodes"]]
        self.assertEqual(built["template"], "regional")
        self.assertEqual(types.count("ConditioningSetArea"), 2)
        self.assertEqual(types.count("ConditioningCombine"), 2)
        self.assertEqual(types.count("CLIPTextEncode"), 4)
        api = built["api"]
        self.assertEqual(api["40"]["inputs"]["text"], "1girl, smile")
        self.assertEqual(api["43"]["inputs"]["text"], "forest background")
        self.assertEqual(api["41"]["inputs"]["width"], 512)
        self.assertEqual(api["44"]["inputs"]["x"], 512)
        self.assertEqual(api["42"]["inputs"]["conditioning_2"], ["41", 0])
        self.assertEqual(api["3"]["inputs"]["positive"], ["45", 0])
        self.assertGreaterEqual(built["workflow"]["last_node_id"], 45)
        notes = "\n".join(built["notes"])
        self.assertIn("Plantilla regional", notes)

    def test_regional_template_falls_back_without_regions_and_blocks_unsafe_region(self):
        from .services.comfy import build_comfyui_workflow

        project = self._project(template="regional")
        project["regions"] = []
        compiled = compile_project(project)
        built = build_comfyui_workflow(project, compiled, resolve_recipe(project))
        self.assertEqual(built["template"], "standard")
        self.assertIn("sin regiones", "\n".join(built["notes"]))
        unsafe = self._project(template="regional")
        unsafe["content_mode"] = "nsfw"
        unsafe["content_rating"] = "explicit"
        unsafe["characters"] = [
            {"id": "c1", "name": "Hero", "gender": "female", "age_class": "adult", "options": ["age_adult"]}
        ]
        unsafe["regions"] = [
            {"id": "r1", "name": "Bad", "x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0, "prompt": "loli, child", "weight": 1.0}
        ]
        compiled_unsafe = compile_project(unsafe)
        with self.assertRaises(ValueError):
            build_comfyui_workflow(unsafe, compiled_unsafe, resolve_recipe(unsafe))


class ComfySwarmExportTests(StudioTestBase):
    def _project_with_lora(self) -> dict:
        project = self.create_project(title="Comfy export")
        project["recipe"] = {
            "checkpoint": "noobaiXLVpred1.0.safetensors",
            "sampler": "euler_a",
            "scheduler": "karras",
            "steps": 24,
            "cfg": 5.5,
            "seed": 12345,
            "width": 832,
            "height": 1216,
            "prediction": "v_pred",
            "loras": [{"name": "detail.safetensors", "weight": 0.8, "trigger": "detail"}],
            "embeddings": [{"name": "easynegative", "weight": 1.0}],
        }
        project["raw_positive"] = "1girl, solo, <lora:detail:0.8>"
        project["raw_negative"] = "lowres"
        project["scene"]["options"] = ["style_anime"]
        return project

    def test_comfy_workflow_is_deterministic_and_valid(self):
        from .services.comfy import build_comfyui_workflow

        project = self._project_with_lora()
        compiled = compile_project(project)
        recipe = resolve_recipe(project)
        first = build_comfyui_workflow(project, compiled, recipe)
        second = build_comfyui_workflow(project, compiled, recipe)
        self.assertEqual(first, second)
        nodes = first["workflow"]["nodes"]
        ids = [node["id"] for node in nodes]
        self.assertEqual(len(ids), len(set(ids)))
        types = {node["type"] for node in nodes}
        for expected in ("KSampler", "CheckpointLoaderSimple", "LoraLoader", "VAEDecode", "SaveImage"):
            self.assertIn(expected, types)
        sampler = next(node for node in nodes if node["type"] == "KSampler")
        self.assertEqual(sampler["inputs"]["steps"], 24)
        self.assertEqual(sampler["inputs"]["cfg"], 5.5)
        self.assertEqual(sampler["inputs"]["seed"], 12345)
        self.assertEqual(sampler["inputs"]["sampler_name"], "euler_ancestral")
        self.assertEqual(sampler["inputs"]["scheduler"], "karras")
        positive = next(node for node in nodes if node.get("_meta", {}).get("title") == "Prompt positivo")
        self.assertNotIn("<lora:", positive["inputs"]["text"])
        self.assertIn("easynegative", positive["inputs"]["text"])
        self.assertEqual(first["api"]["3"]["class_type"], "KSampler")
        links = first["workflow"]["links"]
        self.assertTrue(links)
        self.assertEqual(len(links), len({tuple(link) for link in links}))

    def test_comfy_workflow_includes_controlnet_and_api_links(self):
        from .services.comfy import build_comfyui_workflow

        project = self._project_with_lora()
        project["recipe"]["controlnet"] = "control_v11p_sd15_canny"
        compiled = compile_project(project)
        recipe = resolve_recipe(project)
        built = build_comfyui_workflow(project, compiled, recipe)
        nodes = {node["id"]: node for node in built["workflow"]["nodes"]}
        self.assertEqual(nodes[20]["type"], "LoadImage")
        self.assertEqual(nodes[21]["type"], "ControlNetLoader")
        self.assertEqual(nodes[21]["inputs"]["control_net_name"], "control_v11p_sd15_canny")
        self.assertEqual(nodes[22]["type"], "ControlNetApplyAdvanced")
        sampler = next(node for node in built["workflow"]["nodes"] if node["type"] == "KSampler")
        self.assertEqual(sampler["inputs"]["positive"], [22, 0])
        self.assertEqual(sampler["inputs"]["negative"], [22, 1])
        node_ids = set(nodes)
        for link in built["workflow"]["links"]:
            self.assertIn(link[1], node_ids)
            self.assertIn(link[3], node_ids)
        self.assertEqual(built["api"]["22"]["inputs"]["positive"], ["6", 0])
        self.assertEqual(built["api"]["22"]["inputs"]["control_net"], ["21", 0])
        self.assertEqual(built["api"]["22"]["inputs"]["image"], ["20", 0])
        self.assertEqual(built["api"]["3"]["inputs"]["positive"], ["22", 0])
        self.assertTrue(any("ControlNet" in note for note in built["notes"]))

    def test_swarmui_recipe_fields(self):
        from .services.swarmui import build_swarmui_recipe

        project = self._project_with_lora()
        compiled = compile_project(project)
        recipe = resolve_recipe(project)
        payload = build_swarmui_recipe(project, compiled, recipe)
        self.assertEqual(payload["status"], "experimental")
        self.assertEqual(payload["model"], "noobaiXLVpred1.0.safetensors")
        self.assertEqual(payload["steps"], 24)
        self.assertEqual(payload["loras"][0]["weight"], 0.8)
        self.assertTrue(payload["prompt"])

    def test_export_zip_includes_comfy_and_swarmui(self):
        project = self._project_with_lora()
        data, _filename = export_project_zip(project, ("a1111", "comfy", "swarmui"))
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            self.assertIn("comfy/workflow.json", names)
            self.assertIn("comfy/workflow_api.json", names)
            self.assertIn("swarmui/recipe.json", names)
            self.assertIn("swarmui/prompt.txt", names)
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["interfaces"]["comfy"], "comfy/workflow.json")
            self.assertEqual(manifest["interfaces"]["swarmui"], "swarmui/recipe.json")
            workflow = json.loads(archive.read("comfy/workflow.json"))
            self.assertTrue(workflow["nodes"])

    def test_export_endpoint_interfaces_param(self):
        project = self._project_with_lora()
        saved = self.put_json(f"/api/projects/{project['id']}/", project)
        self.assertEqual(saved.status_code, 200, saved.content)
        response = self.client.get(f"/api/projects/{project['id']}/export/?interfaces=comfy,swarmui")
        self.assertEqual(response.status_code, 200, response.content)
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        names = set(archive.namelist())
        self.assertIn("comfy/workflow.json", names)
        self.assertIn("swarmui/recipe.json", names)
        bad = self.client.get(f"/api/projects/{project['id']}/export/?interfaces=bogus")
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.json()["code"], "invalid_interfaces")


class BodyShapeTests(StudioTestBase):
    def test_body_shape_emits_weighted_tags_and_respects_explicit_option(self):
        project = new_project("Body shape")
        project["profile"] = "sdxl_illustrious"
        project["characters"] = [
            {
                "id": "c1",
                "name": "Hero",
                "gender": "female",
                "age_class": "adult",
                "options": [],
                "body_shape": {"fit": 0.6, "curvy": 0.4, "thin": 0.1, "soft": 0.0},
            }
        ]
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"], compiled["diagnostics"])
        positive = compiled["positive"]
        self.assertIn("(athletic:1.2)", positive)
        self.assertIn("(curvy:1.1)", positive)
        self.assertNotIn("slender", positive)
        self.assertNotIn("soft features", positive)
        project2 = new_project("Body shape explicit")
        project2["profile"] = "sdxl_illustrious"
        project2["characters"] = [
            {
                "id": "c1",
                "name": "Hero",
                "gender": "female",
                "age_class": "adult",
                "options": ["build_curvy"],
                "body_shape": {"curvy": 0.8, "fit": 0.4},
            }
        ]
        compiled2 = compile_project(project2)
        self.assertEqual(compiled2["positive"].count("curvy"), 1)
        self.assertIn("(athletic:1.1)", compiled2["positive"])

    def test_body_shape_nl_profile_uses_phrases(self):
        project = new_project("Body shape nl")
        project["profile"] = "flux"
        project["characters"] = [
            {
                "id": "c1",
                "name": "Hero",
                "gender": "female",
                "age_class": "adult",
                "options": [],
                "body_shape": {"fit": 0.4, "soft": 0.4},
            }
        ]
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"], compiled["diagnostics"])
        self.assertIn("an athletic build", compiled["positive"])
        self.assertIn("soft features", compiled["positive"])

    def test_project_editor_renders_body_shape_panel(self):
        project = self.create_project()
        response = self.client.get(f"/projects/{project['id']}/")
        self.assertEqual(response.status_code, 200, response.content)
        content = response.content.decode("utf-8")
        self.assertIn('id="body-shape-panel"', content)
        self.assertIn('id="body-shape-chart"', content)
        self.assertIn('id="body-fit"', content)


class HardwareMatrixTests(StudioTestBase):
    def test_matrix_report_marks_support_by_os_and_device(self):
        from .services.hardware_matrix import matrix_report

        mac = matrix_report(
            {
                "os": "Darwin",
                "machine": "arm64",
                "ram": {},
                "torch": {"available": False, "cuda": False, "rocm": False, "xpu": False, "mps": False},
                "tpu": {"detected": False},
            }
        )
        by_id = {row["id"]: row for row in mac["devices"]}
        self.assertTrue(by_id["cpu"]["available"])
        self.assertTrue(by_id["mps"]["supported_on_this_os"])
        self.assertFalse(by_id["mps"]["available"])
        self.assertFalse(by_id["cuda"]["supported_on_this_os"])
        self.assertFalse(by_id["tpu"]["supported_on_this_os"])
        self.assertIn("TPU", by_id["tpu"]["reason"])

        windows = matrix_report(
            {
                "os": "Windows",
                "machine": "AMD64",
                "ram": {},
                "torch": {"available": True, "cuda": True, "rocm": False, "xpu": False, "mps": False},
                "tpu": {"detected": False},
            }
        )
        by_id = {row["id"]: row for row in windows["devices"]}
        self.assertTrue(by_id["cuda"]["supported_on_this_os"])
        self.assertTrue(by_id["cuda"]["available"])
        self.assertFalse(by_id["mps"]["supported_on_this_os"])
        self.assertFalse(by_id["rocm"]["supported_on_this_os"])
        self.assertFalse(by_id["tpu"]["supported_on_this_os"])
        analyzers = {item["id"]: item for item in windows["analyzers"]}
        self.assertEqual(analyzers["core"]["ram_gb"], 4)
        self.assertEqual(analyzers["depth_pose"]["ram_gb"], 8)

    def test_hardware_matrix_api_and_settings(self):
        response = self.client.get("/api/hardware/matrix/")
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertTrue(any(row["id"] == "cpu" and row["available"] for row in data["devices"]))
        self.assertTrue(any(item["id"] == "core" for item in data["analyzers"]))
        page = self.client.get("/settings/")
        self.assertContains(page, "hardware-matrix")


class NpuSupportTests(StudioTestBase):
    def test_npu_info_requires_hardware_and_runtime(self):
        from .services import npu

        env = {"STUDIO_NPU_DEVICE": "", "STUDIO_NPU_PROVIDER": ""}
        with patch("studio.services.npu._detect_npu_devices", return_value=("Intel(R) AI Boost",)), patch(
            "studio.services.npu._runtime_provider_hints", return_value=("OpenVINOExecutionProvider",)
        ), patch.dict(os.environ, env, clear=False):
            info = npu.npu_info()
        self.assertTrue(info["available"])
        self.assertTrue(info["detected"])
        self.assertEqual(info["devices"], ["Intel(R) AI Boost"])
        self.assertEqual(info["providers"], ["OpenVINOExecutionProvider"])
        self.assertEqual(info["reason"], "")

        with patch("studio.services.npu._detect_npu_devices", return_value=("AMD IPU Device",)), patch(
            "studio.services.npu._runtime_provider_hints", return_value=()
        ), patch.dict(os.environ, env, clear=False):
            no_runtime = npu.npu_info()
        self.assertFalse(no_runtime["available"])
        self.assertIn("hardware NPU", no_runtime["reason"])
        self.assertIn("wheel", no_runtime["reason"])

        with patch("studio.services.npu._detect_npu_devices", return_value=()), patch(
            "studio.services.npu._runtime_provider_hints", return_value=("CoreMLExecutionProvider",)
        ), patch.dict(os.environ, env, clear=False):
            no_harness = npu.npu_info()
        self.assertFalse(no_harness["available"])
        self.assertIn("no se detectó hardware NPU", no_harness["reason"])

    def test_npu_info_runtime_probe_uses_onnxruntime_providers(self):
        from .services import npu

        probed = (
            ["QNNExecutionProvider"],
            ["QNNExecutionProvider", "CPUExecutionProvider"],
            True,
        )
        with patch("studio.services.npu._detect_npu_devices", return_value=("NPU Compute Accelerator Device",)), patch(
            "studio.services.npu._runtime_provider_hints", return_value=()
        ), patch("studio.services.npu._onnxruntime_npu_providers", return_value=probed), patch.dict(
            os.environ, {"STUDIO_NPU_DEVICE": "", "STUDIO_NPU_PROVIDER": ""}, clear=False
        ):
            info = npu.npu_info(probe_runtime=True)
        self.assertTrue(info["available"])
        self.assertEqual(info["runtime_source"], "onnxruntime")
        self.assertEqual(info["providers"], ["QNNExecutionProvider"])
        self.assertEqual(
            info["onnxruntime_available_providers"],
            ["QNNExecutionProvider", "CPUExecutionProvider"],
        )

    def test_matrix_and_settings_include_npu_device(self):
        from .services.hardware_matrix import matrix_report
        from .services.settings_store import load_settings, save_settings

        hardware = {
            "os": "Windows",
            "machine": "ARM64",
            "ram": {},
            "torch": {"available": True, "cuda": False, "rocm": False, "xpu": False, "mps": False},
            "tpu": {"detected": False},
            "npu": {
                "detected": True,
                "devices": ["NPU Compute Accelerator Device"],
                "providers": ["QNNExecutionProvider"],
                "available": True,
                "reason": "",
            },
        }
        report = matrix_report(hardware)
        by_id = {row["id"]: row for row in report["devices"]}
        self.assertTrue(by_id["npu"]["local"])
        self.assertTrue(by_id["npu"]["supported_on_this_os"])
        self.assertTrue(by_id["npu"]["available"])
        hardware["npu"] = {"detected": False, "devices": [], "providers": [], "available": False, "reason": "sin NPU"}
        unavailable = {row["id"]: row for row in matrix_report(hardware)["devices"]}
        self.assertFalse(unavailable["npu"]["available"])
        self.assertEqual(unavailable["npu"]["reason"], "sin NPU")
        page = self.client.get("/settings/")
        self.assertContains(page, 'value="npu"')
        save_settings({"device": "npu"})
        self.assertEqual(load_settings()["device"], "npu")


class GitLabBitbucketProviderTests(StudioTestBase):
    def test_search_gitlab_and_bitbucket_use_tokens(self):
        from .services.hub import search_provider

        save_provider_secrets({"gitlab_token": "gl-secret", "bitbucket_token": "bb-secret"})
        gitlab_response = Mock()
        gitlab_response.raise_for_status.return_value = None
        gitlab_response.json.return_value = [
            {
                "id": 42,
                "path_with_namespace": "group/models",
                "name": "models",
                "namespace": {"path": "group"},
                "web_url": "https://gitlab.com/group/models",
                "default_branch": "main",
                "description": "Model repo",
                "star_count": 5,
            }
        ]
        with patch("studio.services.hub.requests.get", return_value=gitlab_response) as fake_get:
            result = search_provider("gitlab", "models")
        self.assertEqual(result["provider"], "gitlab")
        self.assertEqual(result["results"][0]["title"], "group/models")
        self.assertEqual(result["results"][0]["source"], "GitLab")
        self.assertEqual(fake_get.call_args.kwargs["headers"].get("PRIVATE-TOKEN"), "gl-secret")
        bitbucket_response = Mock()
        bitbucket_response.raise_for_status.return_value = None
        bitbucket_response.json.return_value = {
            "values": [
                {
                    "full_name": "ws/repo",
                    "owner": {"username": "ws"},
                    "links": {"html": {"href": "https://bitbucket.org/ws/repo"}},
                    "mainbranch": {"name": "main"},
                    "description": "repo",
                }
            ]
        }
        with patch("studio.services.hub.requests.get", return_value=bitbucket_response) as fake_get:
            result = search_provider("bitbucket", "repo")
        self.assertEqual(result["results"][0]["id"], "ws/repo")
        self.assertEqual(fake_get.call_args.kwargs["headers"].get("Authorization"), "Bearer bb-secret")
        self.assertEqual(fake_get.call_args.kwargs["params"]["pagelen"], 10)

    def test_resolve_gitlab_download(self):
        from .services.hub import resolve_provider_download

        save_provider_secrets({"gitlab_token": "gl-secret"})
        project_response = Mock()
        project_response.raise_for_status.return_value = None
        project_response.json.return_value = {
            "id": 42,
            "path_with_namespace": "group/models",
            "default_branch": "main",
            "license": {"name": "MIT License"},
        }
        tree_response = Mock()
        tree_response.raise_for_status.return_value = None
        tree_response.headers = {}
        tree_response.json.return_value = [
            {"type": "blob", "path": "README.md"},
            {"type": "blob", "path": "models/model.safetensors"},
        ]
        with patch("studio.services.hub.requests.get", side_effect=[project_response, tree_response]):
            resolved = resolve_provider_download("gitlab", {"id": "42", "title": "group/models"})
        self.assertEqual(resolved["provider"], "gitlab")
        self.assertEqual(resolved["filename"], "model.safetensors")
        self.assertIn("/projects/42/repository/files/models%2Fmodel.safetensors/raw", resolved["url"])
        self.assertEqual(resolved["license"], "MIT License")

    def test_resolve_bitbucket_download(self):
        from .services.hub import resolve_provider_download

        save_provider_secrets({"bitbucket_token": "bb-secret"})
        repo_response = Mock()
        repo_response.raise_for_status.return_value = None
        repo_response.json.return_value = {"mainbranch": {"name": "main"}}
        list_response = Mock()
        list_response.raise_for_status.return_value = None
        list_response.json.return_value = {"values": [{"path": "readme.txt"}, {"path": "model.safetensors"}], "next": ""}
        with patch("studio.services.hub.requests.get", side_effect=[repo_response, list_response]) as fake_get:
            resolved = resolve_provider_download("bitbucket", {"id": "ws/repo", "title": "ws/repo"})
        self.assertEqual(resolved["provider"], "bitbucket")
        self.assertEqual(resolved["filename"], "model.safetensors")
        self.assertIn("api.bitbucket.org/2.0/repositories/ws/repo/src/main/model.safetensors", resolved["url"])
        self.assertEqual(fake_get.call_args_list[0].kwargs["headers"].get("Authorization"), "Bearer bb-secret")

    def test_open_download_attaches_gitlab_and_bitbucket_auth(self):
        save_provider_secrets({"gitlab_token": "gl-secret", "bitbucket_token": "bb-secret"})

        class FakeStream:
            status_code = 200

            def __init__(self):
                self.headers = {"Content-Type": "application/octet-stream"}

            def iter_content(self, chunk_size=65536):
                return iter([b"data"])

            def close(self):
                return None

            def raise_for_status(self):
                return None

            @property
            def text(self):
                return ""

        class FakeSession:
            def __init__(self):
                self.calls = []

            def get(self, url, **kwargs):
                self.calls.append((url, kwargs.get("headers") or {}))
                return FakeStream()

            def close(self):
                pass

        session = FakeSession()
        with patch("studio.services.hub._validate_download_url", return_value=None), patch(
            "studio.services.hub.requests.Session", return_value=session
        ):
            response = hub_open_download("https://gitlab.com/api/v4/projects/42/repository/files/model.safetensors/raw?ref=main")
            self.assertEqual(response.status_code, 200)
            gitlab_headers = session.calls[0][1]
            self.assertEqual(gitlab_headers.get("PRIVATE-TOKEN"), "gl-secret")
            self.assertNotIn("Accept", gitlab_headers)
            second = hub_open_download("https://api.bitbucket.org/2.0/repositories/ws/repo/src/main/model.safetensors")
            self.assertEqual(second.status_code, 200)
            bitbucket_headers = session.calls[-1][1]
            self.assertEqual(bitbucket_headers.get("Authorization"), "Bearer bb-secret")
            self.assertNotIn("Accept", bitbucket_headers)


class HubLinkAssistantTests(StudioTestBase):
    def test_detect_link_routes(self):
        from .services.links import detect_link

        civitai = detect_link("https://civitai.com/models/123")
        self.assertEqual(civitai["provider"], "civitai")
        self.assertEqual(civitai["route"], "api")
        self.assertTrue(civitai["suggest_search"])
        hf = detect_link("https://huggingface.co/org/model/resolve/main/model.safetensors")
        self.assertEqual(hf["provider"], "huggingface")
        self.assertEqual(hf["route"], "api")
        self.assertEqual(hf["credential_provider"], "huggingface")
        gh = detect_link("https://github.com/org/repo/releases/download/v1/model.safetensors")
        self.assertEqual(gh["provider"], "github")
        ia = detect_link("https://archive.org/download/item/model.safetensors")
        self.assertEqual(ia["provider"], "internetarchive")
        drive = detect_link("https://drive.google.com/file/d/ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/view")
        self.assertEqual(drive["provider"], "googledrive")
        self.assertEqual(drive["route"], "share_url")
        self.assertIn("uc?export=download", drive["resolved_url"])
        dropbox = detect_link("https://www.dropbox.com/s/abc123/model.safetensors")
        self.assertEqual(dropbox["provider"], "dropbox")
        self.assertIn("dl.dropboxusercontent.com", dropbox["resolved_url"])
        mega = detect_link("https://mega.nz/folder/abc")
        self.assertEqual(mega["provider"], "mega")
        self.assertEqual(mega["route"], "authorized_link")
        self.assertIn("MEGA", mega["guidance"]["es"])
        discord = detect_link("https://cdn.discordapp.com/attachments/1/2/model.safetensors")
        self.assertEqual(discord["provider"], "discord")
        gitlab = detect_link("https://gitlab.com/group/models")
        self.assertEqual(gitlab["route"], "api")
        self.assertTrue(gitlab["suggest_search"])
        bitbucket = detect_link("https://bitbucket.org/ws/repo")
        self.assertEqual(bitbucket["route"], "api")
        self.assertTrue(bitbucket["suggest_search"])
        unknown = detect_link("https://example.com/file.safetensors")
        self.assertFalse(unknown["recognized"])
        self.assertEqual(unknown["provider"], "generic")
        with self.assertRaises(ValueError):
            detect_link("")
        with self.assertRaises(ValueError):
            detect_link("ftp://example.com/file")

    def test_discord_and_twitter_links_resolve_with_saved_tokens(self):
        from .services.links import detect_link, resolve_link_via_api

        discord_link = "https://discord.com/channels/111/222/333"
        detection = detect_link(discord_link)
        self.assertEqual(detection["api_resolver"], "discord")
        twitter_link = "https://x.com/someone/status/987654321"
        self.assertEqual(detect_link(twitter_link)["api_resolver"], "twitter")
        self.assertEqual(detect_link("https://x.com/someone")["api_resolver"], "")
        with self.assertRaises(ValueError):
            resolve_link_via_api(discord_link)
        save_provider_secrets({"discord_token": "bot-token", "twitter_token": "x-token"})
        message_response = Mock(status_code=200)
        message_response.raise_for_status.return_value = None
        message_response.json.return_value = {
            "attachments": [
                {"filename": "readme.txt", "url": "https://cdn.discordapp.com/attachments/1/2/readme.txt"},
                {"filename": "model.safetensors", "url": "https://cdn.discordapp.com/attachments/1/2/model.safetensors"},
            ]
        }
        with patch("studio.services.links.requests.get", return_value=message_response) as fake_get:
            resolved = resolve_link_via_api(discord_link)
        self.assertEqual(resolved["provider"], "discord")
        self.assertEqual(resolved["filename"], "model.safetensors")
        self.assertIn("cdn.discordapp.com", resolved["url"])
        self.assertEqual(fake_get.call_args.kwargs["headers"].get("Authorization"), "Bot bot-token")
        tweet_response = Mock(status_code=200)
        tweet_response.raise_for_status.return_value = None
        tweet_response.json.return_value = {
            "includes": {"media": [{"type": "photo", "url": "https://pbs.twimg.com/media/abc123.jpg"}]}
        }
        with patch("studio.services.links.requests.get", return_value=tweet_response) as fake_get:
            resolved = resolve_link_via_api(twitter_link)
        self.assertEqual(resolved["provider"], "twitter")
        self.assertEqual(resolved["filename"], "abc123.jpg")
        self.assertEqual(fake_get.call_args.kwargs["headers"].get("Authorization"), "Bearer x-token")
        denied = Mock(status_code=401)
        with patch("studio.services.links.requests.get", return_value=denied):
            with self.assertRaises(ValueError):
                resolve_link_via_api(discord_link)

    def test_gumroad_product_resolves_with_token(self):
        from .services.links import detect_link, resolve_link_via_api

        link = "https://creator.gumroad.com/l/hero-pack"
        self.assertEqual(detect_link(link)["api_resolver"], "gumroad")
        save_provider_secrets({"gumroad_token": "gum-token"})
        listing = Mock(status_code=200)
        listing.raise_for_status.return_value = None
        listing.json.return_value = {
            "success": True,
            "products": [{"id": "pid1", "permalink": "hero-pack", "custom_permalink": ""}],
        }
        detail = Mock(status_code=200)
        detail.raise_for_status.return_value = None
        detail.json.return_value = {
            "success": True,
            "product": {
                "files": [
                    {"name": "readme.txt", "url": "https://example.test/readme.txt"},
                    {"name": "hero.safetensors", "url": "https://gamcdn.com/hero.safetensors"},
                ]
            },
        }
        with patch("studio.services.links.requests.get", side_effect=[listing, detail]) as fake_get:
            resolved = resolve_link_via_api(link)
        self.assertEqual(resolved["provider"], "gumroad")
        self.assertEqual(resolved["filename"], "hero.safetensors")
        self.assertEqual(resolved["url"], "https://gamcdn.com/hero.safetensors")
        first = fake_get.call_args_list[0]
        self.assertTrue(first.args[0].endswith("/v2/products"))
        self.assertEqual(first.kwargs["params"]["access_token"], "gum-token")
        self.assertIn("Bearer gum-token", first.kwargs["headers"]["Authorization"])
        self.assertTrue(fake_get.call_args_list[1].args[0].endswith("/v2/products/pid1"))

    def test_gumroad_requires_token_and_handles_errors(self):
        from .services.links import resolve_link_via_api

        link = "https://gumroad.com/l/hero-pack"
        with self.assertRaises(ValueError):
            resolve_link_via_api(link)
        save_provider_secrets({"gumroad_token": "gum-token"})
        denied = Mock(status_code=401)
        with patch("studio.services.links.requests.get", return_value=denied):
            with self.assertRaises(ValueError) as context:
                resolve_link_via_api(link)
        self.assertIn("rechazó el token", str(context.exception))
        empty = Mock(status_code=200)
        empty.raise_for_status.return_value = None
        empty.json.return_value = {"success": True, "products": []}
        with patch("studio.services.links.requests.get", return_value=empty):
            with self.assertRaises(ValueError) as context:
                resolve_link_via_api(link)
        self.assertIn("no encontró ese producto", str(context.exception))

    def test_discord_resolve_endpoint_enqueues(self):
        resolved = {
            "provider": "discord",
            "url": "https://cdn.discordapp.com/attachments/1/2/model.safetensors",
            "filename": "model.safetensors",
            "display_name": "Discord · model.safetensors",
            "license": "",
            "adult": False,
        }
        manager = Mock()
        manager.enqueue.return_value = {"id": "dl_1", "display_name": "Discord · model.safetensors"}
        with patch("studio.api_views.resolve_link_via_api", return_value=resolved), patch(
            "studio.api_views.get_download_manager", return_value=manager
        ):
            response = self.post_json(
                "/api/hub/link/resolve/",
                {"url": "https://discord.com/channels/1/2/3", "asset_type": "checkpoint"},
            )
        self.assertEqual(response.status_code, 201, response.content)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["job"]["id"], "dl_1")
        self.assertNotIn("url", payload["resolved"])
        enqueued = manager.enqueue.call_args
        self.assertEqual(enqueued.args[0], resolved["url"])
        self.assertEqual(enqueued.kwargs["asset_type"], "checkpoint")

    def test_hub_link_api_and_ui(self):
        response = self.client.get("/api/hub/link/?url=" + quote("https://mega.nz/file/abc", safe=""))
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["provider"], "mega")
        self.assertEqual(payload["route"], "authorized_link")
        bad = self.client.get("/api/hub/link/?url=not-a-url")
        self.assertEqual(bad.status_code, 400)
        page = self.client.get("/hub/")
        self.assertEqual(page.status_code, 200, page.content)
        self.assertContains(page, 'id="download-url-source"')
        hub_js = Path(settings.BASE_DIR, "studio", "static", "studio", "hub.js").read_text(encoding="utf-8")
        for marker in ("hubLink", "download-url-source", "link_route_"):
            self.assertIn(marker, hub_js)


class SettingsTokenManagerTests(StudioTestBase):
    def test_settings_api_exposes_all_token_definitions(self):
        from .services.settings_store import SECRET_KEYS, TOKEN_DEFINITIONS

        data = self.client.get("/api/settings/").json()
        defs = data["token_defs"]
        keys = {item["key"] for item in defs}
        self.assertEqual(keys, set(SECRET_KEYS.values()))
        self.assertEqual(len(defs), len(TOKEN_DEFINITIONS))
        providers = {item["provider"] for item in defs}
        for provider in ("civitai", "huggingface", "github", "vision", "llm", "danbooru_user", "danbooru_api_key"):
            self.assertIn(provider, providers)
        for item in defs:
            self.assertIn("label", item)
            self.assertIn("usage", item)
            self.assertIn("group", item)
            self.assertTrue(item["key"])

    def test_all_tokens_saved_once_and_used_by_services(self):
        payload = {
            "civitai_api_key": "civ-token",
            "huggingface_token": "hf-token",
            "github_token": "gh-token",
            "gitlab_token": "gl-token",
            "bitbucket_token": "bb-token",
            "patreon_token": "pat-token",
            "gumroad_token": "gum-token",
            "google_drive_token": "drive-token",
            "dropbox_token": "dbx-token",
            "discord_token": "dc-token",
            "twitter_token": "tw-token",
            "vision_api_key": "vision-token",
            "llm_api_key": "llm-token",
            "danbooru_user": "duser",
            "danbooru_api_key": "dkey",
        }
        response = self.post_json("/api/settings/secrets/", payload)
        self.assertEqual(response.status_code, 200, response.content)
        presence = response.json()["secret_presence"]
        for provider in ("civitai", "huggingface", "github", "vision", "llm", "danbooru_user", "danbooru_api_key"):
            self.assertTrue(presence[provider], provider)
        credentials = provider_credentials()
        self.assertEqual(credentials["civitai_api_key"], "civ-token")
        self.assertEqual(credentials["huggingface_token"], "hf-token")
        self.assertEqual(credentials["vision_api_key"], "vision-token")
        self.assertEqual(credentials["llm_api_key"], "llm-token")
        from .services.hub import _api_headers

        self.assertEqual(_api_headers("civitai")["Authorization"], "Bearer civ-token")
        self.assertEqual(_api_headers("huggingface")["Authorization"], "Bearer hf-token")
        self.assertEqual(_api_headers("github")["Authorization"], "Bearer gh-token")
        cleared = self.post_json("/api/settings/secrets/clear/", {"provider": "civitai"})
        self.assertEqual(cleared.status_code, 200)
        self.assertFalse(cleared.json()["secret_presence"]["civitai"])
        self.assertTrue(cleared.json()["secret_presence"]["huggingface"])
        self.assertEqual(provider_credentials()["civitai_api_key"], "")

    def test_settings_page_renders_token_manager_and_js_markers(self):
        page = self.client.get("/settings/")
        self.assertEqual(page.status_code, 200, page.content)
        self.assertContains(page, 'id="provider-token-fields"')
        self.assertContains(page, 'id="settings-llm-endpoint"')
        self.assertContains(page, 'id="settings-llm-model"')
        self.assertContains(page, 'id="settings-whisper-model"')
        settings_js = Path(settings.BASE_DIR, "studio", "static", "studio", "settings.js").read_text(encoding="utf-8")
        for marker in ("token_defs", "data-token-clear", "data-token-toggle", "providerSecretClear", "settings.token_group_"):
            self.assertIn(marker, settings_js)


class ProviderRateLimitAndLicenseTests(StudioTestBase):
    def test_provider_rate_limit_sets_cooldown(self):
        from .services import hub

        hub._RATE_LIMITS.clear()
        response = Mock(status_code=429)
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        with patch("studio.services.hub.requests.get", return_value=response):
            with self.assertRaises(ValueError) as context:
                hub.search_provider("github", "model")
        self.assertIn("429", str(context.exception))
        with patch("studio.services.hub.requests.get") as fake_get:
            with self.assertRaises(ValueError) as context:
                hub.search_provider("github", "model")
        fake_get.assert_not_called()
        self.assertIn("espera", str(context.exception))
        hub._RATE_LIMITS.clear()

    def test_export_manifest_includes_asset_license_report(self):
        upload = SimpleUploadedFile("licensed.safetensors", b"licensed-model", content_type="application/octet-stream")
        response = self.client.post(
            "/api/hub/upload/",
            {"file": upload, "asset_type": "checkpoint", "name": "licensed.safetensors", "license": "MIT"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        project = self.create_project(profile="sdxl_illustrious")
        project["recipe"] = {"checkpoint": "licensed.safetensors"}
        saved = self.put_json(f"/api/projects/{project['id']}/", project)
        self.assertEqual(saved.status_code, 200, saved.content)
        export = self.client.get(f"/api/projects/{project['id']}/export/")
        self.assertEqual(export.status_code, 200, export.content)
        archive = zipfile.ZipFile(io.BytesIO(export.content))
        manifest = json.loads(archive.read("manifest.json"))
        self.assertTrue(manifest["licenses"])
        entry = manifest["licenses"][0]
        self.assertEqual(entry["asset"], "licensed.safetensors")
        self.assertEqual(entry["license"], "MIT")


class PromptReaderTests(StudioTestBase):
    def test_prompt_reader_api_detects_positive_and_negative(self):
        positive = "anime style, (anime style:1.2), <lora:detail:0.8>, embedding:badhand, BREAK, highly detailed, artist:someone"
        negative = "lowres, bad anatomy, lowres"
        response = self.post_json(
            "/api/prompts/analyze/",
            {"positive": positive, "negative": negative, "source_ui": "a1111"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        analysis = response.json()["analysis"]
        positive_items = analysis["items"]["positive"]
        self.assertEqual(len(positive_items), 6)
        first = positive_items[0]
        self.assertTrue(first["known"])
        self.assertIn("style_anime", {match["option"] for match in first["taxonomy"]})
        lora = next(item for item in positive_items if item["kind"] == "lora")
        self.assertEqual(lora["name"], "detail")
        self.assertAlmostEqual(lora["weight"], 0.8)
        embedding = next(item for item in positive_items if item["kind"] == "embedding")
        self.assertEqual(embedding["name"], "badhand")
        artist = next(item for item in positive_items if item["kind"] == "artist")
        self.assertEqual(artist["name"], "someone")
        self.assertEqual(positive_items[-1]["segment"], 1)
        summary = analysis["summary"]
        self.assertEqual(summary["positive_entries"], 6)
        self.assertEqual(summary["negative_entries"], 3)
        self.assertEqual(summary["positive_segments"], 2)
        self.assertEqual(summary["loras"], 1)
        self.assertEqual(summary["embeddings"], 1)
        self.assertEqual(summary["artists"], 1)
        self.assertGreaterEqual(summary["known"], 2)
        codes = {item["code"] for item in analysis["diagnostics"]}
        self.assertIn("duplicate_tag", codes)
        self.assertIn("duplicate_negative", codes)
        self.assertIn("BREAK", analysis["clean_positive"])
        self.assertEqual(analysis["clean_negative"].count("lowres"), 1)

    def test_prompt_reader_api_parses_a1111_infotext(self):
        text = (
            "masterpiece, (anime style:1.2)\n"
            "Negative prompt: lowres, bad anatomy\n"
            "Steps: 20, Sampler: Euler a, CFG scale: 7, Seed: 123, Size: 512x512"
        )
        response = self.post_json("/api/prompts/analyze/", {"positive": text, "source_ui": "a1111"})
        self.assertEqual(response.status_code, 200, response.content)
        analysis = response.json()["analysis"]
        self.assertEqual(analysis["settings"].get("steps"), "20")
        self.assertEqual(analysis["settings"].get("sampler"), "Euler a")
        self.assertGreaterEqual(len(analysis["items"]["positive"]), 2)
        self.assertGreaterEqual(len(analysis["items"]["negative"]), 2)
        self.assertIn("lowres", analysis["clean_negative"])

    def test_prompt_reader_includes_attribute_configuration(self):
        response = self.post_json("/api/prompts/analyze/", {"positive": "blue hair, round eyes"})
        self.assertEqual(response.status_code, 200, response.content)
        items = response.json()["analysis"]["items"]["positive"]
        self.assertEqual(items[0]["taxonomy"][0]["color"], "#3b82f6")
        self.assertEqual(items[1]["taxonomy"][0]["shape"], "round")

    def test_prompt_reader_api_validation_and_editor_ui(self):
        empty = self.post_json("/api/prompts/analyze/", {"positive": "", "negative": ""})
        self.assertEqual(empty.status_code, 400, empty.content)
        self.assertIn("Pega un prompt", empty.json()["error"])
        bad_source = self.post_json("/api/prompts/analyze/", {"positive": "tag", "source_ui": "unknown"})
        self.assertEqual(bad_source.status_code, 400, bad_source.content)
        self.assertIn("Interfaz", bad_source.json()["error"])
        long_text = self.post_json("/api/prompts/analyze/", {"positive": "x" * 200001})
        self.assertEqual(long_text.status_code, 400, long_text.content)
        project = self.create_project()
        page = self.client.get(f"/projects/{project['id']}/")
        for marker in (
            'id="prompt-reader-open"',
            'id="prompt-reader-modal"',
            'id="prompt-reader-positive"',
            'id="prompt-reader-negative"',
            'id="prompt-reader-apply-button"',
            'id="copy-both-prompts"',
            'data-clipboard-target="#compiled-positive"',
            'data-clipboard-target="#compiled-negative"',
        ):
            self.assertContains(page, marker)
        project_js = Path(settings.BASE_DIR, "studio", "static", "studio", "project.js").read_text(encoding="utf-8")
        for marker in ("initPromptReader", "analyzeReader", "renderAnalysis", "window.STUDIO.urls.promptAnalyze", "appendOrReplace"):
            self.assertIn(marker, project_js)
        base_html = Path(settings.BASE_DIR, "studio", "templates", "studio", "base.html").read_text(encoding="utf-8")
        self.assertIn("promptAnalyze", base_html)


class LocalAnalyzerTests(StudioTestBase):
    def _hand_observation(self, count=2, confidence=0.95):
        hands = [
            {
                "handedness": "Left" if index == 0 else "Right",
                "score": confidence,
                "landmarks": [[0.1, 0.2, 0.0]] * 21,
                "landmark_count": 21,
            }
            for index in range(count)
        ]
        return {"ok": True, "kind": "hands", "count": count, "hands": hands, "confidence": confidence, "max_hands": 4, "min_confidence": 0.5}

    def _anatomy_observation(self):
        return {
            "ok": True,
            "kind": "anatomy",
            "labels": 1876,
            "tags": [{"tag": "bad anatomy", "score": 0.91, "threshold": 0.6}],
            "scores": [{"tag": "bad anatomy", "score": 0.91, "threshold": 0.6}],
            "model": "anomaly_tagger.onnx",
        }

    def test_local_availability_requires_models_and_packages(self):
        from .services import anatomy, hands

        self.assertFalse(hands.hands_availability()["available"])
        self.assertFalse(anatomy.anatomy_availability()["available"])
        base = Path(settings.STUDIO_CONFIG_DIR)
        (base / "hand_landmarker.task").write_bytes(b"fake-hand-model")
        (base / "anomaly_tagger.onnx").write_bytes(b"fake-anatomy-model")
        (base / "anomaly_labels.json").write_text(json.dumps(["bad anatomy"]), encoding="utf-8")
        (base / "anomaly_meta.json").write_text(json.dumps({"label_thresholds": {"bad anatomy": 0.6}}), encoding="utf-8")
        with patch("studio.services.hands._module_available", side_effect=lambda name: name in {"mediapipe", "numpy"}), patch(
            "studio.services.anatomy._module_available", side_effect=lambda name: name in {"onnxruntime", "numpy"}
        ):
            hand_info = hands.hands_availability()
            anatomy_info = anatomy.anatomy_availability()
        self.assertTrue(hand_info["available"])
        self.assertTrue(anatomy_info["available"])
        self.assertEqual(anatomy_info["image_size"], 576)
        with patch("studio.services.anatomy._module_available", return_value=False):
            self.assertIn("onnxruntime", anatomy.anatomy_availability()["reason"])

    def test_worker_subprocesses_and_error_propagation(self):
        from .services import anatomy, hands

        with patch("studio.services.hands.hands_availability", return_value={"available": True}), patch(
            "studio.services.hands.subprocess.run",
            return_value=Mock(returncode=0, stdout=json.dumps(self._hand_observation()), stderr=""),
        ) as fake_run:
            hand_result = hands.analyze_hands(b"image", max_hands=4, min_confidence=0.4)
        self.assertEqual(hand_result["count"], 2)
        hand_command = fake_run.call_args.args[0]
        self.assertEqual(hand_command[2], "studio_hands")
        self.assertEqual(hand_command[hand_command.index("--max-hands") + 1], "4")
        self.assertEqual(hand_command[hand_command.index("--confidence") + 1], "0.4")
        with patch("studio.services.hands.hands_availability", return_value={"available": True}), patch(
            "studio.services.hands.subprocess.run",
            return_value=Mock(returncode=1, stdout="", stderr="CommandError: fallo de manos\n"),
        ):
            with self.assertRaises(ValueError) as context:
                hands.analyze_hands(b"image")
        self.assertIn("fallo de manos", str(context.exception))
        with patch("studio.services.anatomy.anatomy_availability", return_value={"available": True}), patch(
            "studio.services.anatomy.subprocess.run",
            return_value=Mock(returncode=0, stdout=json.dumps(self._anatomy_observation()), stderr=""),
        ) as fake_run:
            anatomy_result = anatomy.analyze_anatomy(b"image")
        self.assertEqual(anatomy_result["tags"][0]["tag"], "bad anatomy")
        anatomy_command = fake_run.call_args.args[0]
        self.assertEqual(anatomy_command[2], "studio_anatomy")
        with patch("studio.services.anatomy.anatomy_availability", return_value={"available": True}), patch(
            "studio.services.anatomy.subprocess.run",
            return_value=Mock(returncode=1, stdout="", stderr="CommandError: fallo de anatomía\n"),
        ):
            with self.assertRaises(ValueError) as context:
                anatomy.analyze_anatomy(b"image")
        self.assertIn("fallo de anatomía", str(context.exception))

    def test_local_analyzer_findings(self):
        from .services import anatomy, hands

        findings = hands.hand_findings(self._hand_observation(count=3), "es")
        self.assertEqual(findings[0]["code"], "hands_multiple")
        self.assertEqual(findings[0]["severity"], "warning")
        two = hands.hand_findings(self._hand_observation(count=2), "es")
        self.assertEqual(two[0]["code"], "hands_two")
        incomplete = hands.hand_findings(
            {"count": 2, "hands": [{"landmarks": [[0, 0, 0]] * 20}], "confidence": 0.9, "max_hands": 4}, "es"
        )
        self.assertEqual(incomplete[-1]["code"], "hands_incomplete_landmarks")
        limited = hands.hand_findings(self._hand_observation(count=4), "es")
        self.assertIn("hands_limit", {item["code"] for item in limited})
        low = hands.hand_findings(self._hand_observation(count=2, confidence=0.5), "es")
        self.assertIn("hands_low_confidence", {item["code"] for item in low})
        anatomy_items = anatomy.anatomy_findings(self._anatomy_observation(), "es")
        self.assertEqual(anatomy_items[0]["title"], "Anatomía incorrecta")
        self.assertEqual(anatomy_items[0]["source"], "local_anomaly_tagger")
        english = anatomy.anatomy_findings(self._anatomy_observation(), "en")
        self.assertEqual(english[0]["title"], "Bad anatomy")

    def test_onnx_provider_selection_and_worker_usage(self):
        from .services.ort_providers import (
            normalize_device,
            resolve_onnx_providers,
            resolve_onnx_session_config,
        )

        cpu = "CPUExecutionProvider"
        cuda = "CUDAExecutionProvider"
        qnn = "QNNExecutionProvider"
        vitis = "VitisAIExecutionProvider"
        openvino = "OpenVINOExecutionProvider"
        coreml = "CoreMLExecutionProvider"
        self.assertEqual(normalize_device("bogus"), "auto")
        self.assertEqual(normalize_device("npu"), "npu")
        self.assertEqual(resolve_onnx_providers("cpu", [cuda, cpu]), [cpu])
        self.assertEqual(resolve_onnx_providers("cuda", [cuda, cpu]), [cuda, cpu])
        self.assertEqual(resolve_onnx_providers("cuda", [cpu]), [cpu])
        self.assertEqual(resolve_onnx_providers("cuda", []), [cpu])
        self.assertEqual(resolve_onnx_providers("auto", [cuda, cpu]), [cuda, cpu])
        self.assertEqual(resolve_onnx_providers("auto", [cpu]), [cpu])
        self.assertEqual(resolve_onnx_providers("auto", [qnn, cpu]), [qnn, cpu])
        self.assertEqual(
            resolve_onnx_providers("rocm", ["ROCMExecutionProvider", cpu]),
            ["ROCMExecutionProvider", cpu],
        )
        self.assertEqual(
            resolve_onnx_providers("xpu", [openvino, cpu]),
            [openvino, cpu],
        )
        self.assertEqual(
            resolve_onnx_providers("mps", [coreml, cpu]),
            [coreml, cpu],
        )
        self.assertEqual(
            resolve_onnx_providers("npu", [openvino, qnn, vitis, coreml, cpu]),
            [qnn, vitis, openvino, coreml, cpu],
        )
        self.assertEqual(resolve_onnx_providers("npu", [cuda, cpu]), [cpu])
        # No local ONNX Runtime TPU provider is integrated: it must fall back to CPU.
        self.assertEqual(resolve_onnx_providers("tpu", [cuda, cpu]), [cpu])
        npu_config = resolve_onnx_session_config("npu", [openvino, cpu])
        self.assertEqual(npu_config["providers"], [openvino, cpu])
        self.assertEqual(npu_config["provider_options"], [{"device_type": "NPU"}, {}])
        coreml_config = resolve_onnx_session_config("npu", [coreml, cpu])
        self.assertEqual(coreml_config["provider_options"], [{"MLComputeUnits": "CPUAndNeuralEngine"}, {}])
        self.assertEqual(resolve_onnx_session_config("npu", [cpu])["provider_options"], [{}])
        # Auto lets the provider choose (OpenVINO AUTO/CoreML ALL/QNN HTP).
        self.assertEqual(resolve_onnx_session_config("auto", [openvino, cpu])["provider_options"], [{}, {}])
        for name in ("tagger.py", "guides_runtime.py", "anatomy_runtime.py"):
            source = Path(settings.BASE_DIR, "studio", "services", name).read_text(encoding="utf-8")
            self.assertIn("create_onnx_session", source)
            self.assertNotIn('providers=["CPUExecutionProvider"]', source)

    def test_create_onnx_session_falls_back_to_cpu(self):
        from .services import ort_providers

        calls = []

        class FakeSession:
            def __init__(self, path, providers=None, provider_options=None):
                self.path = path
                self.providers = providers
                self.provider_options = provider_options

        class FakeOrt:
            @staticmethod
            def InferenceSession(path, providers=None, provider_options=None):
                calls.append((path, providers, provider_options))
                if "QNNExecutionProvider" in (providers or []):
                    raise RuntimeError("NPU unavailable")
                return FakeSession(path, providers=providers, provider_options=provider_options)

        config = {
            "device": "npu",
            "providers": ["QNNExecutionProvider", "CPUExecutionProvider"],
            "provider_options": [{}, {}],
        }
        with patch("studio.services.ort_providers.resolve_onnx_session_config", return_value=config):
            session = ort_providers.create_onnx_session(FakeOrt, "model.onnx")
        self.assertEqual(session.providers, ["CPUExecutionProvider"])
        self.assertEqual(calls[0][1], ["QNNExecutionProvider", "CPUExecutionProvider"])
        self.assertEqual(calls[1][1], ["CPUExecutionProvider"])

    def test_anatomy_metadata_helpers(self):
        from .services.anatomy_runtime import load_labels, load_thresholds, summarize_anatomy_scores

        base = Path(settings.STUDIO_CONFIG_DIR)
        labels_path = base / "labels.json"
        labels_path.write_text(json.dumps({"labels": ["a", "b"]}), encoding="utf-8")
        self.assertEqual(load_labels(labels_path), ["a", "b"])
        labels_path.write_text(json.dumps(["x", "y"]), encoding="utf-8")
        self.assertEqual(load_labels(labels_path), ["x", "y"])
        meta_path = base / "meta.json"
        meta_path.write_text(json.dumps({"label_thresholds": {"x": 0.5, "bad": "nope"}}), encoding="utf-8")
        self.assertEqual(load_thresholds(meta_path), {"x": 0.5})
        meta_path.write_text(json.dumps({"label_thresholds": {}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_thresholds(meta_path)
        summary = summarize_anatomy_scores(
            ["malformed hand", "1girl", "bad anatomy", "noise"],
            [2.0, 3.0, 0.0, 1.0],
            {"malformed hand": 0.6, "1girl": 0.5, "bad anatomy": 0.9, "noise": 0.5},
        )
        self.assertEqual(summary["labels"], 4)
        self.assertEqual(summary["thresholds"], 3)
        self.assertEqual({item["tag"] for item in summary["tags"]}, {"malformed hand", "noise"})
        self.assertEqual({item["tag"] for item in summary["scores"]}, {"malformed hand", "bad anatomy", "noise"})
        self.assertEqual(len(summary["documented_tags"]), 14)
        with self.assertRaises(ValueError):
            summarize_anatomy_scores(["malformed hand"], [0.0, 0.0], {"malformed hand": 0.5})

    def test_diagnose_page_has_unique_ids_and_result_targets(self):
        from collections import Counter
        import re

        page = self.client.get("/diagnose/").content.decode("utf-8")
        ids = re.findall(r'\bid="([^"]+)"', page)
        duplicates = [identifier for identifier, count in Counter(ids).items() if count > 1]
        self.assertEqual(duplicates, [])
        for target in ("diagnose-hands-result", "diagnose-anatomy-result", "diagnose-semantic-result"):
            self.assertIn(f'id="{target}"', page)
        diagnose_js = Path(settings.BASE_DIR, "studio", "static", "studio", "diagnose.js").read_text(encoding="utf-8")
        for target in ("diagnose-hands-result", "diagnose-anatomy-result", "diagnose-semantic-result"):
            self.assertIn(f'byId("{target}")', diagnose_js)
        self.assertIn('form.append("hands"', diagnose_js)
        self.assertIn('form.append("anatomy"', diagnose_js)
        self.assertIn("Diagnóstico avanzado", page)

    def test_diagnose_api_and_page_include_local_analyzers(self):
        from .services import anatomy, hands

        with patch("studio.services.hands.hands_availability", return_value={"available": True}), patch(
            "studio.services.anatomy.anatomy_availability", return_value={"available": True}
        ):
            page = self.client.get("/diagnose/")
        self.assertContains(page, 'id="diagnose-hands" checked')
        self.assertContains(page, 'id="diagnose-anatomy" checked')
        self.assertContains(page, 'id="diagnose-anatomy-wrap"')
        buffer = io.BytesIO()
        Image.new("RGB", (64, 64), (90, 110, 130)).save(buffer, format="PNG")
        upload = SimpleUploadedFile("local.png", buffer.getvalue(), content_type="image/png")
        with patch("studio.services.diagnosis.hands_availability", return_value={"available": True}), patch(
            "studio.services.diagnosis.analyze_hands", return_value=self._hand_observation(count=2)
        ), patch("studio.services.diagnosis.anatomy_availability", return_value={"available": True}), patch(
            "studio.services.diagnosis.analyze_anatomy", return_value=self._anatomy_observation()
        ):
            response = self.client.post("/api/diagnose/", {"image": upload, "hands": "1", "anatomy": "1"})
        self.assertEqual(response.status_code, 200, response.content)
        report = response.json()["diagnosis"]
        self.assertEqual(report["hands"]["count"], 2)
        self.assertEqual(report["hands"]["findings"][0]["code"], "hands_two")
        self.assertEqual(report["anatomy"]["findings"][0]["title"], "Anatomía incorrecta")
        diagnose_js = Path(settings.BASE_DIR, "studio", "static", "studio", "diagnose.js").read_text(encoding="utf-8")
        for marker in ("renderHands", "renderAnatomy", 'form.append("hands"', 'form.append("anatomy"'):
            self.assertIn(marker, diagnose_js)


class SwarmUIPresetTests(StudioTestBase):
    def test_send_preset_uses_official_api_and_maps_params(self):
        from .services.swarmui import send_swarmui_preset

        save_settings({"swarmui_url": "http://127.0.0.1:7801/"})
        save_provider_secrets({"swarmui_token": "swarm-token"})
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs))
            response = Mock(status_code=200)
            response.raise_for_status.return_value = None
            if url.endswith("/API/GetNewSession"):
                response.json.return_value = {"session_id": "sess-1", "permissions": ["manage_presets"]}
            elif url.endswith("/API/ListT2IParams"):
                response.json.return_value = {
                    "list": [
                        {"id": "prompt"},
                        {"id": "negativeprompt"},
                        {"id": "model"},
                        {"id": "vae"},
                        {"id": "steps"},
                        {"id": "cfgscale"},
                        {"id": "seed"},
                        {"id": "width"},
                        {"id": "height"},
                        {"id": "sampler"},
                        {"id": "scheduler"},
                    ]
                }
            else:
                response.json.return_value = {"success": True}
            return response

        project = {"id": "p1", "title": "Hero portrait", "profile": "sdxl_illustrious"}
        prompt = {"positive": "1girl, smile", "negative": "lowres"}
        recipe = {
            "checkpoint": "models/hero.safetensors",
            "vae": "vae.safetensors",
            "steps": 28,
            "cfg": 5.5,
            "seed": 42,
            "width": 1024,
            "height": 1024,
            "sampler": "euler_a",
            "scheduler": "karras",
            "loras": [{"name": "detail.safetensors"}],
        }
        with patch("studio.services.swarmui.requests.post", side_effect=fake_post):
            result = send_swarmui_preset(project, prompt, recipe)
        self.assertEqual(result["preset_title"], "SDPS · Hero portrait")
        self.assertTrue(result["auth_cookie"])
        self.assertEqual([call[0].rsplit("/", 1)[-1] for call in calls], ["GetNewSession", "ListT2IParams", "AddNewPreset"])
        for _url, kwargs in calls:
            self.assertEqual(kwargs.get("cookies"), {"swarm_token": "swarm-token"})
        add_payload = calls[2][1]["json"]
        param_map = add_payload["raw"]["param_map"]
        self.assertEqual(param_map["prompt"], "1girl, smile")
        self.assertEqual(param_map["negativeprompt"], "lowres")
        self.assertEqual(param_map["model"], "models/hero.safetensors")
        self.assertEqual(param_map["cfgscale"], 5.5)
        self.assertEqual(param_map["steps"], 28)
        self.assertEqual(param_map["seed"], 42)
        self.assertEqual(add_payload["session_id"], "sess-1")
        self.assertTrue(add_payload["is_edit"])
        self.assertEqual(add_payload["editing"], add_payload["title"])
        self.assertTrue(any("loras" in item for item in result["params_skipped"]))

    def test_send_preset_requires_url_and_reports_server_failures(self):
        from .services.swarmui import send_swarmui_preset

        with self.assertRaises(ValueError):
            send_swarmui_preset({"title": "x"}, {"positive": "a"}, {"steps": 1})
        save_settings({"swarmui_url": "http://127.0.0.1:7801"})
        session = Mock(status_code=200)
        session.json.return_value = {"session_id": "s"}
        params = Mock(status_code=200)
        params.json.return_value = {"list": [{"id": "prompt"}]}
        preset = Mock(status_code=200)
        preset.json.return_value = {"preset_fail": "A preset with that title already exists."}
        with patch("studio.services.swarmui.requests.post", side_effect=[session, params, preset]):
            with self.assertRaises(ValueError) as context:
                send_swarmui_preset({"title": "x"}, {"positive": "a"}, {"steps": 1})
        self.assertIn("A preset with that title already exists", str(context.exception))

    def test_project_swarmui_endpoint_and_button(self):
        project = self.create_project()
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertContains(page, 'id="send-swarmui"')
        with patch(
            "studio.api_views.send_swarmui_preset",
            return_value={
                "preset_title": "SDPS · Test project",
                "params_sent": ["prompt"],
                "params_skipped": [],
                "auth_cookie": False,
                "server": "http://127.0.0.1:7801",
            },
        ):
            response = self.post_json(f"/api/projects/{project['id']}/swarmui/", {})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["ok"])
        self.assertEqual(response.json()["preset_title"], "SDPS · Test project")
        project_js = Path(settings.BASE_DIR, "studio", "static", "studio", "project.js").read_text(encoding="utf-8")
        self.assertIn("sendSwarmUIPreset", project_js)


class SemanticDiagnosisTests(StudioTestBase):
    def test_semantic_requires_configuration(self):
        from .services.diagnosis import analyze_semantics

        result = analyze_semantics(b"img", "PNG")
        self.assertFalse(result["configured"])
        self.assertTrue(result["error"])
        self.assertEqual(result["findings"], [])

    def test_semantic_parses_findings_and_api_flag(self):
        from .services.diagnosis import analyze_semantics

        save_settings({"vision_endpoint": "http://127.0.0.1:9/v1/chat/completions", "vision_model": "vlm"})
        save_provider_secrets({"vision_api_key": "key"})
        response = Mock(status_code=200)
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "summary": "Hands are malformed.",
                                "findings": [
                                    {"code": "bad hands", "severity": "error", "title": "Hands", "detail": "six fingers"},
                                    {"code": "x", "severity": "bogus", "title": "T", "detail": "D"},
                                ],
                            }
                        )
                    }
                }
            ]
        }
        with patch("studio.services.diagnosis.requests.post", return_value=response) as fake_post:
            result = analyze_semantics(b"img", "PNG", language="es")
        self.assertEqual(result["error"], "")
        self.assertEqual(result["summary"], "Hands are malformed.")
        self.assertEqual(result["findings"][0]["code"], "bad_hands")
        self.assertEqual(result["findings"][0]["severity"], "error")
        self.assertEqual(result["findings"][1]["severity"], "info")
        self.assertEqual(fake_post.call_args.kwargs["headers"].get("Authorization"), "Bearer key")
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), (10, 20, 30)).save(buffer, format="PNG")
        uploaded = SimpleUploadedFile("x.png", buffer.getvalue(), content_type="image/png")
        with patch("studio.services.diagnosis.requests.post", return_value=response):
            api_response = self.client.post("/api/diagnose/", {"image": uploaded, "semantic": "1"})
        self.assertEqual(api_response.status_code, 200, api_response.content)
        self.assertIn("semantic", api_response.json()["diagnosis"])
        page = self.client.get("/diagnose/")
        self.assertContains(page, 'id="diagnose-semantic"')
        diagnose_js = Path(settings.BASE_DIR, "studio", "static", "studio", "diagnose.js").read_text(encoding="utf-8")
        self.assertIn("renderSemantic", diagnose_js)
        self.assertIn('form.append("semantic"', diagnose_js)


class DiagnosisCorrectionTests(StudioTestBase):
    def test_extended_anatomy_labels_cover_requested_areas(self):
        from .services.anatomy import anatomy_findings
        from .services.anatomy_runtime import summarize_anatomy_scores

        labels = [
            "malformed foot",
            "extra troe",
            "bad clothing",
            "asymmetrical hair",
            "fused jewelry",
            "malformed face",
        ]
        summary = summarize_anatomy_scores(labels, [2.0] * len(labels), {label: 0.5 for label in labels})
        self.assertEqual(len(summary["documented_tags"]), 14)
        self.assertIn("bad clothing", summary["extended_tags"])
        self.assertTrue(set(labels).issubset({item["tag"] for item in summary["tags"]}))
        findings = anatomy_findings({"tags": summary["tags"]}, "es")
        by_tag = {item["tag"]: item for item in findings}
        self.assertEqual(by_tag["malformed foot"]["area"], "feet")
        self.assertTrue(by_tag["malformed foot"]["documented"])
        self.assertEqual(by_tag["bad clothing"]["area"], "clothing")
        self.assertFalse(by_tag["bad clothing"]["documented"])
        self.assertEqual(by_tag["asymmetrical hair"]["area"], "hair")
        self.assertEqual(by_tag["fused jewelry"]["area"], "accessories")
        self.assertEqual(by_tag["malformed face"]["area"], "face")
        self.assertEqual(by_tag["extra troe"]["area"], "feet")

        descriptive = summarize_anatomy_scores(
            ["shoes", "1girl"], [9.0, 9.0], {"shoes": 0.5, "1girl": 0.5}
        )
        self.assertEqual(descriptive["tags"], [])
        self.assertEqual(descriptive["scores"], [])

    def test_negative_presets_cover_feet_hair_accessories_and_objects(self):
        from .services.negatives import negative_presets

        groups = {group["id"]: group for group in negative_presets(1)["groups"]}
        for group_id in ("hair", "accessories", "objects"):
            self.assertIn(group_id, groups)
        anatomy_options = {option["id"]: option for option in groups["anatomy"]["options"]}
        self.assertIn("anatomy_feet", anatomy_options)
        self.assertIn("anatomy_skin", anatomy_options)
        self.assertIn("bad feet", anatomy_options["anatomy_feet"]["tags"])
        self.assertTrue(anatomy_options["anatomy_feet"]["recommended"])
        self.assertTrue(anatomy_options["anatomy_face"]["recommended"])
        self.assertIn("floating hair", groups["hair"]["options"][0]["tags"])
        self.assertIn("fused accessories", groups["accessories"]["options"][0]["tags"])

    def test_build_correction_plan_aggregates_areas_and_tags(self):
        from .services.corrections import build_correction_plan

        report = {
            "findings": [
                {
                    "severity": "warning",
                    "code": "blurry",
                    "title": "Enfoque bajo",
                    "cause": "Bordes bajos",
                    "recommendation": "Prueba más pasos o un upscaler.",
                }
            ],
            "hands": {
                "findings": [
                    {"severity": "info", "code": "hands_two", "title": "Dos manos", "detail": "normal"},
                    {"severity": "warning", "code": "hands_multiple", "title": "Tres manos", "detail": "revisa"},
                ]
            },
            "anatomy": {
                "findings": [
                    {
                        "severity": "warning",
                        "code": "anatomy_malformed_foot",
                        "title": "Pie malformado",
                        "detail": "Puntuación alta",
                        "area": "feet",
                        "tag": "malformed foot",
                    },
                    {
                        "severity": "info",
                        "code": "anatomy_bad_clothing",
                        "title": "Ropa defectuosa",
                        "detail": "Etiqueta extendida",
                        "area": "clothing",
                        "tag": "bad clothing",
                    },
                ]
            },
            "semantic": {
                "findings": [
                    {
                        "severity": "warning",
                        "code": "floating_hair",
                        "title": "Cabello flotante",
                        "detail": "Mechones sueltos",
                        "area": "hair",
                        "negative_tags": ["asymmetrical hair"],
                        "positive_tags": ["detailed hair"],
                        "action": "Repinta el cabello",
                    },
                    {
                        "severity": "info",
                        "code": "wrong_accessory",
                        "title": "Gafas mal colocadas",
                        "detail": "Accesorio flotante",
                        "area": "accessories",
                        "negative_tags": ["unworn eyewear"],
                        "positive_tags": [],
                        "action": "",
                    },
                ]
            },
        }
        plan = build_correction_plan(report, "es")
        self.assertTrue(plan["has_corrections"])
        self.assertEqual(
            {area["id"] for area in plan["areas"]},
            {"hands", "feet", "clothing", "hair", "accessories", "artifacts"},
        )
        negative = set(plan["negative_tags"])
        for tag in ("bad feet", "malformed foot", "bad clothing", "asymmetrical hair", "unworn eyewear", "blurry"):
            self.assertIn(tag, negative)
        self.assertIn("detailed hair", plan["positive_tags"])
        self.assertIn("Repinta el cabello", plan["actions"])
        self.assertNotIn("hands_two", {item["code"] for item in plan["items"]})
        self.assertIn("feet", {area["id"] for area in plan["available_areas"]})
        self.assertIn("clothing", {area["id"] for area in plan["available_areas"]})

    def test_diagnosis_apply_api_merges_negative_tags_and_respects_gate(self):
        from .services.storage import load_project, save_project

        project = self.create_project(title="Diagnosis target")
        existing = self.put_json(f"/api/projects/{project['id']}/", {"negative": "existing tag"})
        self.assertEqual(existing.status_code, 200, existing.content)
        response = self.post_json(
            "/api/diagnosis/apply/",
            {
                "project_id": project["id"],
                "negative_tags": ["bad feet", "blurry", "bad feet", "existing tag"],
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["applied"], 2)
        self.assertEqual(response.json()["negative"], "existing tag, bad feet, blurry")
        saved = self.client.get(f"/api/projects/{project['id']}/").json()["project"]
        self.assertEqual(saved["negative"], "existing tag, bad feet, blurry")
        again = self.post_json(
            "/api/diagnosis/apply/",
            {"project_id": project["id"], "negative_tags": ["bad feet", "blurry"]},
        )
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.json()["applied"], 0)

        missing = self.post_json("/api/diagnosis/apply/", {"negative_tags": ["x"]})
        self.assertEqual(missing.status_code, 400, missing.content)

        gated_project = self.create_project(title="Gated diagnosis")
        stored = load_project(gated_project["id"])
        stored["content_mode"] = "nsfw"
        save_project(stored)
        gated = self.post_json(
            "/api/diagnosis/apply/",
            {"project_id": gated_project["id"], "negative_tags": ["bad clothing"]},
        )
        self.assertEqual(gated.status_code, 403, gated.content)
        self.assertEqual(gated.json()["code"], "nsfw_gate_required")

    def test_diagnose_page_and_api_surface_correction_plan(self):
        project = self.create_project(title="Diagnosis target")
        page = self.client.get("/diagnose/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'id="diagnose-project"')
        self.assertContains(page, 'id="diagnose-correction-wrap"')
        self.assertContains(page, 'id="diagnose-correction-result"')
        self.assertContains(page, "Diagnosis target")
        diagnose_js = Path(settings.BASE_DIR, "studio", "static", "studio", "diagnose.js").read_text(encoding="utf-8")
        for marker in ("renderCorrectionPlan", "applyCorrectionNegatives", "diagnoseApply", "diagnose-correction-result"):
            self.assertIn(marker, diagnose_js)

        buffer = io.BytesIO()
        Image.new("RGB", (96, 96), (70, 90, 110)).save(buffer, format="PNG")
        upload = SimpleUploadedFile("diagnosis.png", buffer.getvalue(), content_type="image/png")
        response = self.client.post("/api/diagnose/", {"image": upload})
        self.assertEqual(response.status_code, 200, response.content)
        report = response.json()["diagnosis"]
        plan = report["correction_plan"]
        self.assertIn("available_areas", plan)
        self.assertEqual(plan["language"], "es")
        self.assertEqual(plan["has_corrections"], bool(plan["items"]))
        area_ids = {item["id"] for item in plan["available_areas"]}
        for area in ("feet", "face", "hair", "clothing", "accessories", "hands"):
            self.assertIn(area, area_ids)

    def test_semantic_prompt_covers_areas_and_returns_corrections(self):
        from .services.diagnosis import analyze_semantics

        save_settings({"vision_endpoint": "http://127.0.0.1:9/v1/chat/completions", "vision_model": "vlm"})
        save_provider_secrets({"vision_api_key": "key"})
        response = Mock(status_code=200)
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "summary": "Ropa y cabello con defectos.",
                                "findings": [
                                    {
                                        "code": "bad_clothing",
                                        "severity": "warning",
                                        "title": "Ropa",
                                        "detail": "Costuras inconsistentes",
                                        "area": "clothing",
                                        "negative_tags": ["bad clothing"],
                                        "positive_tags": ["detailed clothing"],
                                        "action": "Repinta la prenda",
                                    },
                                    {
                                        "code": "floating hair",
                                        "severity": "info",
                                        "title": "Cabello",
                                        "detail": "Mechones sueltos",
                                        "negative_tags": "asymmetrical hair, floating hair",
                                    },
                                ],
                            }
                        )
                    }
                }
            ]
        }
        with patch("studio.services.diagnosis.requests.post", return_value=response) as fake_post:
            result = analyze_semantics(b"img", "PNG", language="es")
        self.assertEqual(result["error"], "")
        self.assertEqual(result["findings"][0]["area"], "clothing")
        self.assertEqual(result["findings"][0]["negative_tags"], ["bad clothing"])
        self.assertEqual(result["findings"][0]["positive_tags"], ["detailed clothing"])
        self.assertEqual(result["findings"][0]["action"], "Repinta la prenda")
        self.assertEqual(result["findings"][1]["area"], "hair")
        self.assertEqual(result["findings"][1]["negative_tags"], ["asymmetrical hair", "floating hair"])
        instruction = fake_post.call_args.kwargs["json"]["messages"][1]["content"][0]["text"]
        for term in ("feet/toes", "face/eyes/teeth", "hair/hairline", "clothing/fabric", "accessories/jewelry", "area"):
            self.assertIn(term, instruction)
        self.assertEqual(fake_post.call_args.kwargs["json"]["max_tokens"], 1600)


class DownloadSizeLimitTests(StudioTestBase):
    def test_configured_limit_marks_oversized_job_as_error(self):
        data = b"x" * 8192
        store = _FakeDownloadStore(data)
        manager = DownloadManager(str(settings.STUDIO_DATA_DIR))
        self.addCleanup(manager.shutdown)
        save_settings({"max_download_mb": 0.001})
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_manager._open_download", side_effect=store.open
        ):
            job = manager.enqueue(
                "https://example.test/big.safetensors", asset_type="checkpoint", display_name="Big"
            )
            finished = manager.wait_for_job(job["id"], timeout=10)
        self.assertEqual(finished["status"], "error", finished)
        self.assertIn("límite", finished.get("error") or "")

    def test_settings_normalizes_download_limit(self):
        data = self.put_json("/api/settings/", {"max_download_mb": -5}).json()
        self.assertEqual(data["settings"]["max_download_mb"], 0)
        data = self.put_json("/api/settings/", {"max_download_mb": "abc"}).json()
        self.assertEqual(data["settings"]["max_download_mb"], 0)
        data = self.put_json("/api/settings/", {"max_download_mb": 2048}).json()
        self.assertEqual(data["settings"]["max_download_mb"], 2048)
        page = self.client.get("/settings/")
        self.assertContains(page, 'id="settings-max-download-mb"')


class ExternalDownloadEngineTests(StudioTestBase):
    def _all_tools(self):
        return {"aria2c": ["aria2c"], "wget": ["wget"], "gdown": ["gdown"]}

    def test_plan_selection_and_fallbacks(self):
        from .services.download_tools import external_engine_plan, normalize_engine

        self.assertEqual(normalize_engine("bogus"), "auto")
        provider_tokens = {"huggingface_token": "hf-test", "github_token": "gh-test"}
        with patch("studio.services.download_tools.tool_commands", return_value=self._all_tools()), patch(
            "studio.services.download_tools.provider_credentials", return_value=provider_tokens
        ):
            self.assertEqual(external_engine_plan("auto", "https://example.test/file.bin")["engine"], "aria2c")
            self.assertEqual(external_engine_plan("wget", "https://example.test/file.bin")["engine"], "wget")
            drive = "https://drive.google.com/uc?export=download&id=1AbCdEfGhIjKlMnOpQrStUv"
            self.assertEqual(external_engine_plan("auto", drive)["engine"], "gdown")
            explicit_drive = external_engine_plan("aria2c", drive)
            self.assertEqual(explicit_drive["engine"], "gdown")
            self.assertIn("gdown", explicit_drive["note"])
            self.assertEqual(
                external_engine_plan("auto", "https://huggingface.co/org/repo/resolve/main/model.safetensors")["engine"],
                "requests",
            )
            auth_note = external_engine_plan("aria2c", "https://github.com/org/repo/releases/download/v1/model.safetensors")
            self.assertEqual(auth_note["engine"], "requests")
            self.assertTrue(auth_note["note"])
            self.assertEqual(external_engine_plan("gdown", "https://example.test/file.bin")["engine"], "requests")
            embedded = external_engine_plan("auto", "https://user:secret@example.test/file.bin")
            self.assertEqual(embedded["engine"], "requests")
            folder = external_engine_plan("auto", "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUv")
            self.assertEqual(folder["engine"], "unsupported")
            self.assertIn("carpetas", folder["note"].lower())
        with patch("studio.services.download_tools.tool_commands", return_value={"aria2c": None, "wget": None, "gdown": None}), patch(
            "studio.services.download_tools.provider_credentials", return_value={}
        ):
            self.assertEqual(external_engine_plan("auto", "https://example.test/file.bin")["engine"], "requests")
            missing = external_engine_plan("aria2c", "https://example.test/file.bin")
            self.assertEqual(missing["engine"], "requests")
            self.assertIn("no está instalado", missing["note"])
            missing_drive = external_engine_plan("gdown", "https://drive.google.com/uc?export=download&id=1AbCdEfGhIjKlMnOpQrStUv")
            self.assertEqual(missing_drive["engine"], "requests")
            self.assertIn("gdown no está instalado", missing_drive["note"])
        with patch("studio.services.download_tools.tool_commands", return_value=self._all_tools()), patch(
            "studio.services.download_tools.provider_credentials", return_value={}
        ):
            public_hf = external_engine_plan("auto", "https://huggingface.co/org/repo/resolve/main/model.safetensors")
            self.assertEqual(public_hf["engine"], "aria2c")
            public_github = external_engine_plan("wget", "https://github.com/org/repo/releases/download/v1/model.safetensors")
            self.assertEqual(public_github["engine"], "wget")

    def test_tool_command_builders(self):
        from .services.download_tools import build_tool_command

        output = (Path(settings.STUDIO_TMP_DIR) / "tools" / "download.part").resolve()
        url = "https://example.test/model.safetensors"
        aria = build_tool_command("aria2c", ["aria2c"], url, output, continue_download=True)
        self.assertEqual(aria[0], "aria2c")
        self.assertIn("--no-conf=true", aria)
        self.assertIn(f"--dir={output.parent}", aria)
        self.assertIn(f"--out={output.name}", aria)
        self.assertIn("--max-connection-per-server=4", aria)
        self.assertEqual(aria[-1], url)
        wget = build_tool_command("wget", ["wget"], url, output, continue_download=True)
        self.assertIn("--continue", wget)
        self.assertIn(f"--output-document={output}", wget)
        self.assertIn("--max-redirect=0", wget)
        self.assertEqual(wget[-1], url)
        self.assertNotIn("--continue", build_tool_command("wget", ["wget"], url, output, continue_download=False))
        gdown = build_tool_command("gdown", ["gdown"], url, output, continue_download=True)
        self.assertIn("--no-cookies", gdown)
        self.assertIn("--quiet", gdown)
        self.assertIn("--continue", gdown)
        self.assertIn(f"--output={output}", gdown)
        self.assertEqual(gdown[-1], url)
        with self.assertRaises(ValueError):
            build_tool_command("aria2c", [], url, output)

    def test_download_engine_setting_and_tool_status(self):
        from .services.download_tools import download_tools_status

        page = self.client.get("/settings/")
        self.assertContains(page, 'id="settings-download-engine"')
        self.assertContains(page, 'id="settings-max-download-mb"')
        saved = self.put_json("/api/settings/", {"download_engine": "aria2c"}).json()
        self.assertEqual(saved["settings"]["download_engine"], "aria2c")
        invalid = self.put_json("/api/settings/", {"download_engine": "bogus"}).json()
        self.assertEqual(invalid["settings"]["download_engine"], "auto")
        save_settings({"download_engine": "wget"})
        with patch(
            "studio.services.download_tools.tool_commands",
            return_value={"aria2c": ["/usr/bin/aria2c"], "wget": None, "gdown": ["/usr/bin/gdown"]},
        ):
            status = download_tools_status()
        self.assertEqual(status["engine"], "wget")
        self.assertTrue(status["aria2c"]["available"])
        self.assertFalse(status["wget"]["available"])
        self.assertTrue(status["gdown"]["available"])

    def test_external_engine_queue_download_registers_asset(self):
        data = b"external-tool-bytes" * 100
        store = _FakeDownloadStore(data, filename="external.safetensors")
        manager = DownloadManager(str(settings.STUDIO_DATA_DIR))
        self.addCleanup(manager.shutdown)
        save_settings({"download_engine": "aria2c"})
        script = Path(settings.STUDIO_TMP_DIR) / "fake_external_downloader.py"
        script.write_text(
            "import pathlib, sys\n"
            "out = ''\n"
            "directory = ''\n"
            "for argument in sys.argv[1:]:\n"
            "    if argument.startswith('--out='):\n"
            "        out = argument.split('=', 1)[1]\n"
            "    if argument.startswith('--dir='):\n"
            "        directory = argument.split('=', 1)[1]\n"
            "pathlib.Path(directory, out).write_bytes(b'external-tool-bytes' * 100)\n",
            encoding="utf-8",
        )
        tools = {"aria2c": [sys.executable, str(script)], "wget": None, "gdown": None}
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_tools.tool_commands", return_value=tools
        ), patch("studio.services.download_manager._open_download", side_effect=store.open):
            job = manager.enqueue("https://example.test/external.safetensors", asset_type="lora", display_name="External")
            finished = manager.wait_for_job(job["id"], timeout=20)
        self.assertEqual(finished["status"], "done", finished)
        self.assertEqual(finished["engine"], "aria2c")
        self.assertEqual(finished["bytes_total"], len(data))
        self.assertEqual(finished["bytes_done"], len(data))
        asset = get_asset(finished["asset_id"])
        self.assertIsNotNone(asset)
        self.assertEqual(asset_path(asset).read_bytes(), data)

    def test_failing_external_tool_falls_back_to_internal_engine(self):
        data = b"fallback-bytes" * 200
        store = _FakeDownloadStore(data, filename="fallback.safetensors")
        manager = DownloadManager(str(settings.STUDIO_DATA_DIR))
        self.addCleanup(manager.shutdown)
        save_settings({"download_engine": "aria2c"})
        tools = {"aria2c": [sys.executable, "-c", "import sys; sys.exit(2)"], "wget": None, "gdown": None}
        with patch("studio.services.download_manager._validate_download_url", return_value=None), patch(
            "studio.services.download_tools.tool_commands", return_value=tools
        ), patch("studio.services.download_manager._open_download", side_effect=store.open):
            job = manager.enqueue("https://example.test/fallback.safetensors", asset_type="lora", display_name="Fallback")
            finished = manager.wait_for_job(job["id"], timeout=20)
        self.assertEqual(finished["status"], "done", finished)
        self.assertEqual(finished["engine"], "requests")
        self.assertIn("falló", finished.get("engine_note") or "")
        asset = get_asset(finished["asset_id"])
        self.assertIsNotNone(asset)
        self.assertEqual(asset_path(asset).read_bytes(), data)


class ReleaseToolingTests(StudioTestBase):
    def test_swarmui_url_setting_and_editor_button(self):
        saved = self.put_json("/api/settings/", {"swarmui_url": "http://127.0.0.1:7801/"})
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertEqual(saved.json()["settings"]["swarmui_url"], "http://127.0.0.1:7801/")
        rejected = self.put_json("/api/settings/", {"swarmui_url": "javascript:alert(1)"})
        self.assertEqual(rejected.status_code, 200)
        self.assertEqual(rejected.json()["settings"]["swarmui_url"], "")
        settings_page = self.client.get("/settings/")
        self.assertContains(settings_page, 'id="settings-swarmui-url"')
        project = self.create_project()
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertContains(page, 'id="open-swarmui"')
        project_js = Path(settings.BASE_DIR, "studio", "static", "studio", "project.js").read_text(encoding="utf-8")
        self.assertIn("openSwarmUI", project_js)
        self.assertIn("swarmui_url", project_js)

    def test_studio_smoke_command_passes(self):
        output = io.StringIO()
        call_command("studio_smoke", "--json", stdout=output)
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["ok"], payload)
        names = {item["name"] for item in payload["checks"]}
        for expected in ("health", "no_database", "no_login", "meta", "taxonomy", "guides_edges", "tagger_optional"):
            self.assertIn(expected, names)
        self.assertIn("page:/", names)
        self.assertIn("page:/settings/", names)

    def test_doctor_reports_analyzers(self):
        output = io.StringIO()
        call_command("studio_doctor", "--json", stdout=output)
        data = json.loads(output.getvalue())
        self.assertIn("analyzers", data)
        self.assertIn("tagger", data["analyzers"])
        kinds = [item["kind"] for item in data["analyzers"]["guides"]["guides"]]
        self.assertEqual(kinds, ["edges", "depth", "pose"])

    def test_queue_worker_lock_prevents_two_workers(self):
        from .management.commands.studio_queue_worker import (
            _acquire_worker_lock,
            _lock_path,
            _release_worker_lock,
        )

        path = _lock_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"pid": 424242}), encoding="utf-8")
        with patch("studio.management.commands.studio_queue_worker._pid_alive", return_value=True):
            with self.assertRaises(RuntimeError):
                _acquire_worker_lock()
        with patch("studio.management.commands.studio_queue_worker._pid_alive", return_value=False):
            acquired = _acquire_worker_lock()
        self.assertEqual(json.loads(acquired.read_text(encoding="utf-8"))["pid"], os.getpid())
        _release_worker_lock(acquired)
        self.assertFalse(acquired.exists())

    def test_deployment_scripts_and_compose_files_exist(self):
        base = Path(settings.BASE_DIR)
        for name in (
            "scripts/smoke.ps1",
            "scripts/smoke.sh",
            "scripts/docker_smoke.sh",
            "scripts/browser_smoke.py",
            "docker-compose.yml",
            "docs/DEPLOYMENT.md",
        ):
            self.assertTrue((base / name).is_file(), name)
        compose = (base / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("studio_queue_worker", compose)
        self.assertIn("STUDIO_QUEUE_MODE", compose)
        self.assertIn("/api/health/", compose)
        docker_smoke = (base / "scripts" / "docker_smoke.sh").read_text(encoding="utf-8")
        self.assertIn("docker build", docker_smoke)
        self.assertIn("studio_smoke", docker_smoke)
        deployment = (base / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
        self.assertIn("studio_smoke", deployment)
        self.assertIn("STUDIO_ALLOWED_HOSTS", deployment)
        self.assertIn("Docker", deployment)
        self.assertIn("MediaPipe", deployment)
        self.assertIn("browser_smoke.py", deployment)
        browser_smoke = (base / "scripts" / "browser_smoke.py").read_text(encoding="utf-8")
        self.assertIn("tag-bank-open", browser_smoke)
        self.assertIn("restored_to_trigger", browser_smoke)
        self.assertIn("prompt-reader-analyze", browser_smoke)
        self.assertIn("390", browser_smoke)
        workflow = (base / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("studio_smoke", workflow)
        self.assertIn("docker build", workflow)
        self.assertIn("windows-latest", workflow)


class I18nCoverageTests(StudioTestBase):
    def test_template_and_js_i18n_keys_exist_in_both_packs(self):
        from .services.i18n import get_translations

        base = Path(settings.BASE_DIR)
        keys = set()
        for path in (base / "studio" / "templates").rglob("*.html"):
            keys |= set(re.findall(r'\{%\s*tr\s+"([^"]+)"', path.read_text(encoding="utf-8")))
        for path in (base / "studio" / "static" / "studio").glob("*.js"):
            keys |= set(re.findall(r'\bT\(\s*"([^"]+)"', path.read_text(encoding="utf-8")))
        keys = {key for key in keys if not key.endswith(("_", "."))}
        self.assertGreater(len(keys), 100)
        for language in ("es", "en"):
            translations = get_translations(language)
            missing = sorted(key for key in keys if key not in translations)
            self.assertFalse(missing, f"{language}: {missing}")

    def test_mobile_css_has_small_screen_rules(self):
        css = (Path(settings.BASE_DIR) / "studio" / "static" / "studio" / "studio.css").read_text(encoding="utf-8")
        self.assertIn("@media (max-width: 576px)", css)
        self.assertIn("studio-page-head", css)


class AccessibilityShortcutTests(StudioTestBase):
    def test_pages_have_skip_link_main_landmark_and_shortcuts(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        for marker in (
            'id="main-content"',
            "studio-skip-link",
            'id="shortcuts-modal"',
            'id="open-shortcuts"',
            'aria-label="Atajos de teclado"',
        ):
            self.assertContains(response, marker)
        project = self.create_project()
        editor = self.client.get(f"/projects/{project['id']}/")
        self.assertEqual(editor.status_code, 200, editor.content)
        self.assertContains(editor, 'aria-live="polite"')
        self.assertContains(editor, 'id="shortcuts-modal"')

    def test_shortcuts_js_wiring_and_i18n(self):
        from .services.i18n import get_translations

        studio_js = Path(settings.BASE_DIR, "studio", "static", "studio", "studio.js").read_text(encoding="utf-8")
        project_js = Path(settings.BASE_DIR, "studio", "static", "studio", "project.js").read_text(encoding="utf-8")
        self.assertIn("shortcuts-modal", studio_js)
        self.assertIn('event.key === "?"', studio_js)
        self.assertIn("enhanceModals", studio_js)
        self.assertIn("shown.bs.modal", studio_js)
        self.assertIn('openTagBank("all")', project_js)
        self.assertIn('event.key.toLowerCase() === "k"', project_js)
        for language in ("es", "en"):
            translations = get_translations(language)
            self.assertIn("a11y.skip_to_content", translations)
            self.assertIn("a11y.shortcut_tag_bank", translations)
            self.assertIn("nav.main", translations)

    def test_accessible_names_labels_and_datatables(self):
        project = self.create_project(title="A11y project")
        home = self.client.get("/")
        self.assertContains(home, 'aria-label="SD Prompter Studio"')
        self.assertContains(home, 'aria-current="page"')
        home_html = home.content.decode("utf-8")
        brand_html = home_html.split('class="navbar-brand', 1)[1].split("</a>", 1)[0]
        self.assertNotIn("v0.1", brand_html)
        self.assertIn('aria-hidden="true"', brand_html)
        self.assertContains(home, 'title="Editar"')
        self.assertContains(home, 'aria-label="Editar"')
        editor = self.client.get(f"/projects/{project['id']}/")
        for marker in (
            'aria-label="Volver"',
            'id="raw-positive" aria-label="Texto positivo extra"',
            'id="negative" aria-label="Prompt negativo"',
            'id="raw-negative" aria-label="Texto negativo extra"',
            'id="compiled-positive" aria-label="Prompt compilado"',
            'id="compiled-negative" aria-label="Prompt negativo"',
            'data-select-target="#compiled-positive" title="Seleccionar todo" aria-label="Seleccionar todo"',
        ):
            self.assertContains(editor, marker)
        hub = self.client.get("/hub/")
        self.assertContains(
            hub,
            'id="refresh-assets" type="button" title="Actualizar catálogo" aria-label="Actualizar catálogo"',
        )
        self.assertContains(
            hub,
            'id="refresh-queue" type="button" title="Actualizar cola de descargas" aria-label="Actualizar cola de descargas"',
        )
        import_page = self.client.get("/import/")
        self.assertContains(import_page, 'id="import-png-file" aria-label="Leer metadatos PNG"')
        css = Path(settings.BASE_DIR, "studio", "static", "studio", "studio.css").read_text(encoding="utf-8")
        self.assertIn('html[data-bs-theme="dark"] .text-secondary', css)
        studio_js = Path(settings.BASE_DIR, "studio", "static", "studio", "studio.js").read_text(encoding="utf-8")
        for marker in ("labelDataTables", 'select[id^="dt-length-"]', "common.dt_orderable", "common.dt_first"):
            self.assertIn(marker, studio_js)
        hub_js = Path(settings.BASE_DIR, "studio", "static", "studio", "hub.js").read_text(encoding="utf-8")
        for marker in ("labelDataTables()", "common.dt_orderable", "common.dt_first"):
            self.assertIn(marker, hub_js)


class EditorStyleNegativeTests(StudioTestBase):
    def test_artists_and_theme_options_compile(self):
        from .services.taxonomy import get_taxonomy, validate_taxonomy

        taxonomy = get_taxonomy()
        validate_taxonomy(taxonomy)
        options = {
            option["id"]
            for scope in taxonomy["scope"].values()
            for category in scope
            for option in category["options"]
        }
        for theme in ("theme_anime", "theme_toon", "theme_semi_realistic"):
            self.assertIn(theme, options)
        project = new_project("Artists")
        project["profile"] = "sdxl_illustrious"
        project["artists"] = ["alice_artist", "bob artist"]
        project["scene"]["options"] = ["quality_high", "theme_toon"]
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"], compiled["diagnostics"])
        self.assertIn("alice_artist", compiled["positive"])
        self.assertIn("bob artist", compiled["positive"])
        self.assertIn("toon", compiled["positive"])
        self.assertIn("best quality", compiled["positive"])
        anima = new_project("Anima artist")
        anima["profile"] = "anima"
        anima["artists"] = ["alice_artist"]
        self.assertIn("@alice_artist", compile_project(anima)["positive"])
        flux = new_project("Flux artist")
        flux["profile"] = "flux"
        flux["artists"] = ["alice_artist"]
        self.assertIn("in the style of alice_artist", compile_project(flux)["positive"])

    def test_quality_and_detail_modes(self):
        project = new_project("Quality")
        project["profile"] = "sdxl_illustrious"
        project["scene"]["options"] = ["quality_standard"]
        standard = compile_project(project)
        self.assertIn("masterpiece", standard["positive"])
        self.assertNotIn("best quality", standard["positive"])
        project["scene"]["options"] = ["quality_low"]
        low = compile_project(project)
        self.assertNotIn("masterpiece", low["positive"])
        self.assertNotIn("best quality", low["positive"])
        project["scene"]["options"] = ["quality_high", "detail_high"]
        high = compile_project(project)
        self.assertIn("best quality", high["positive"])
        self.assertIn("highly detailed", high["positive"])

    def test_negative_presets_service_endpoint_and_compile(self):
        from .services.negatives import negative_presets

        single = negative_presets(1)
        self.assertFalse(single["multi_character"])
        groups = {group["id"]: group for group in single["groups"]}
        for group_id in ("anatomy", "clothing", "background", "artifacts", "multi_character", "framing", "quality"):
            self.assertIn(group_id, groups)
        self.assertFalse(groups["multi_character"]["applies"])
        self.assertNotIn("merged bodies", single["recommended_tags"])
        multi = negative_presets(2)
        self.assertTrue(multi["multi_character"])
        self.assertIn("merged bodies", multi["recommended_tags"])
        response = self.client.get("/api/negatives/presets/?characters=2")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["multi_character"])
        project = new_project("Negative preset")
        project["profile"] = "sdxl_illustrious"
        project["negative"] = "bad anatomy, merged bodies"
        compiled = compile_project(project)
        self.assertIn("bad anatomy", compiled["negative"])
        self.assertIn("merged bodies", compiled["negative"])

    def test_project_artists_api_and_editor_controls(self):
        project = self.create_project()
        response = self.put_json(
            f"/api/projects/{project['id']}/",
            {"title": project["title"], "artists": ["alice", " alice ", "bob", ""]},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["project"]["artists"], ["alice", "bob"])
        bad = self.put_json(f"/api/projects/{project['id']}/", {"artists": {"not": "a list"}})
        self.assertEqual(bad.status_code, 400)
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertEqual(page.status_code, 200, page.content)
        for marker in ("artist-input", "negative-presets", "quality-mode", "detail-mode", "negative-assistant"):
            self.assertContains(page, marker)


class RecipeImportTests(StudioTestBase):
    def _swarmui_recipe(self, **overrides):
        payload = {
            "format": "sd-prompter-studio-swarmui-recipe",
            "format_version": 1,
            "project_id": "orig",
            "title": "From SwarmUI",
            "profile": "sdxl_illustrious",
            "prompt": "1girl, smile, <lora:x:0.8>",
            "negative_prompt": "lowres",
            "model": "model.safetensors",
            "vae": "vae.safetensors",
            "prediction": "v_pred",
            "seed": 123,
            "steps": 30,
            "cfg": 5.5,
            "width": 1024,
            "height": 1024,
            "sampler": "Euler a",
            "scheduler": "Karras",
            "loras": [{"name": "x.safetensors", "weight": 0.8, "trigger": "x"}],
            "embeddings": [{"name": "easynegative", "weight": 1.0}],
        }
        payload.update(overrides)
        return payload

    def test_parse_swarmui_recipe_and_warnings(self):
        from .services.recipe_import import parse_recipe_import

        parsed = parse_recipe_import(json.dumps(self._swarmui_recipe()))
        self.assertEqual(parsed["kind"], "swarmui_recipe")
        self.assertEqual(parsed["profile"], "sdxl_illustrious")
        self.assertEqual(parsed["positive"], "1girl, smile, <lora:x:0.8>")
        self.assertEqual(parsed["recipe"]["checkpoint"], "model.safetensors")
        self.assertEqual(parsed["recipe"]["steps"], 30)
        self.assertEqual(parsed["recipe"]["cfg"], 5.5)
        self.assertEqual(parsed["recipe"]["loras"][0]["name"], "x.safetensors")
        self.assertEqual(parsed["recipe"]["embeddings"][0]["name"], "easynegative")
        parsed2 = parse_recipe_import(
            json.dumps(self._swarmui_recipe(steps=9999, cfg="bad", prediction="weird", seed="oops"))
        )
        self.assertNotIn("steps", parsed2["recipe"])
        self.assertNotIn("cfg", parsed2["recipe"])
        self.assertNotIn("prediction", parsed2["recipe"])
        self.assertNotIn("seed", parsed2["recipe"])
        self.assertTrue(any("steps" in warning for warning in parsed2["warnings"]))
        self.assertTrue(any("cfg" in warning for warning in parsed2["warnings"]))
        with self.assertRaises(ValueError):
            parse_recipe_import("{}")
        with self.assertRaises(ValueError):
            parse_recipe_import("not json")
        with self.assertRaises(ValueError):
            parse_recipe_import("")

    def test_apply_recipe_api_replace_and_append(self):
        project = self.create_project()
        response = self.post_json(
            "/api/import/recipe/",
            {"project_id": project["id"], "recipe": json.dumps(self._swarmui_recipe()), "mode": "replace"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual(payload["kind"], "swarmui_recipe")
        saved = payload["project"]
        self.assertEqual(saved["raw_positive"], "1girl, smile, <lora:x:0.8>")
        self.assertEqual(saved["raw_negative"], "lowres")
        self.assertEqual(saved["recipe"]["checkpoint"], "model.safetensors")
        self.assertEqual(saved["recipe"]["steps"], 30)
        self.assertEqual(saved["recipe"]["seed"], 123)
        self.assertEqual(saved["profile"], "sdxl_illustrious")
        append_payload = self._swarmui_recipe(steps=12, seed=9)
        response2 = self.post_json(
            "/api/import/recipe/",
            {"project_id": project["id"], "recipe": json.dumps(append_payload), "mode": "append"},
        )
        self.assertEqual(response2.status_code, 200, response2.content)
        saved2 = response2.json()["project"]
        self.assertEqual(saved2["recipe"]["steps"], 30)
        self.assertEqual(saved2["raw_positive"].count("1girl, smile"), 2)
        bad = self.post_json("/api/import/recipe/", {"project_id": project["id"], "recipe": "{}"})
        self.assertEqual(bad.status_code, 400)
        missing = self.post_json("/api/import/recipe/", {"recipe": json.dumps(self._swarmui_recipe())})
        self.assertEqual(missing.status_code, 400)

    def test_studio_project_json_import_and_ui(self):
        from .services.recipe_import import parse_recipe_import

        payload = {
            "schema_version": "0.1",
            "title": "Studio project",
            "profile": "sdxl_noobai",
            "raw_positive": "1girl",
            "negative": "lowres",
            "recipe": {"checkpoint": "x.safetensors", "steps": 28, "sampler": "euler_a"},
            "scene": {"options": []},
            "characters": [],
        }
        parsed = parse_recipe_import(json.dumps(payload))
        self.assertEqual(parsed["kind"], "studio_project")
        self.assertEqual(parsed["positive"], "1girl")
        self.assertEqual(parsed["negative"], "lowres")
        self.assertEqual(parsed["recipe"]["checkpoint"], "x.safetensors")
        self.assertTrue(parsed["warnings"])
        page = self.client.get("/import/")
        self.assertEqual(page.status_code, 200, page.content)
        self.assertContains(page, 'id="recipe-import-text"')
        self.assertContains(page, 'id="apply-recipe-import"')
        import_js = Path(settings.BASE_DIR, "studio", "static", "studio", "import.js").read_text(encoding="utf-8")
        for marker in ("importRecipe", "recipe-import-project", "apply-recipe-import", "applyRecipeImport"):
            self.assertIn(marker, import_js)


class ProfileVariantTests(StudioTestBase):
    def test_illustrious_and_anima_variants(self):
        from .services.profiles import PROFILE_MAP, profile_defaults

        self.assertEqual(PROFILE_MAP["sdxl_illustrious"]["label"], "Illustrious XL 0.1")
        self.assertEqual(PROFILE_MAP["sdxl_illustrious_v2"]["label"], "Illustrious XL 2.0")
        for variant in ("anima", "anima_aesthetic", "anima_turbo"):
            self.assertIn(variant, PROFILE_MAP)
        self.assertIn("Aesthetic", PROFILE_MAP["anima_aesthetic"]["label"])
        self.assertIn("Turbo", PROFILE_MAP["anima_turbo"]["label"])
        self.assertLess(profile_defaults("anima_turbo")["steps"], profile_defaults("anima")["steps"])
        self.assertLess(profile_defaults("anima_turbo")["cfg"], profile_defaults("anima")["cfg"])
        ids = {profile["id"] for profile in self.client.get("/api/meta/").json()["profiles"]}
        for variant in ("sdxl_illustrious", "sdxl_illustrious_v2", "anima", "anima_aesthetic", "anima_turbo"):
            self.assertIn(variant, ids)


class CoreAttributeTests(StudioTestBase):
    def setUp(self):
        super().setUp()
        from .services import tag_core

        tag_core.clear_core_cache()

    def tearDown(self):
        from .services import tag_core

        tag_core.clear_core_cache()
        super().tearDown()

    def _install_core_labels(self):
        from .services import tag_core

        folder = Path(settings.STUDIO_CONFIG_DIR) / "taggers" / "wd-eva02-large-tagger-v3"
        folder.mkdir(parents=True, exist_ok=True)
        labels = [
            {"name": "smile", "category": "general", "count": 100},
            {"name": "long_hair", "category": "general", "count": 50},
            {"name": "ganyu_(genshin_impact)", "category": "character", "count": 30},
            {"name": "watercolor", "category": "style", "count": 20},
            {"name": "some_artist", "category": "artist", "count": 10},
        ]
        (folder / "labels.json").write_text(json.dumps({"labels": labels}), encoding="utf-8")
        tag_core.build_core(persist=True)
        tag_core.clear_core_cache()

    def test_normalize_core_attributes_deduplicates_and_rejects_ratings(self):
        from .services import tag_core

        attributes = tag_core.normalize_core_attributes(
            [
                {"key": "long_hair", "category": "general", "label": "ignored label"},
                {"key": "long hair", "category": "general"},
                {"text": "long hair"},
                {"text": "soft rim light"},
                "custom comma, phrase",
            ]
        )
        self.assertEqual(
            attributes,
            [
                {"key": "long_hair", "category": "general", "label": "long hair"},
                {"text": "soft rim light", "label": "soft rim light", "custom": True},
                {"text": "custom comma, phrase", "label": "custom comma, phrase", "custom": True},
            ],
        )
        with self.assertRaises(ValueError):
            tag_core.normalize_core_attributes([{"key": "general", "category": "rating"}])
        with self.assertRaises(ValueError):
            tag_core.normalize_core_attributes([{"text": "x" * 241}])
        with self.assertRaises(ValueError):
            tag_core.normalize_core_attributes("not a list")
        many = tag_core.normalize_core_attributes(
            [{"key": f"tag_{index}", "category": "general"} for index in range(90)]
        )
        self.assertEqual(len(many), 90)
        tagged = tag_core.format_core_attribute(
            attributes[0], {"dialect": "tags", "tag_bank_compatible": True}
        )
        self.assertEqual(tagged, "long hair")
        escaped = tag_core.format_core_attribute(
            {"key": "ganyu_(genshin_impact)", "category": "character"},
            {"dialect": "tags", "tag_bank_compatible": True},
        )
        self.assertEqual(escaped, "ganyu \\(genshin impact\\)")
        phrase = tag_core.format_core_attribute(
            {"key": "ganyu_(genshin_impact)", "category": "character"},
            {"dialect": "nl", "tag_bank_compatible": False},
        )
        self.assertEqual(phrase, "ganyu (genshin impact)")
        self.assertEqual(
            tag_core.format_core_attribute({"text": "soft rim light"}, {"dialect": "nl"}), "soft rim light"
        )
        self.assertEqual(
            tag_core.format_core_attribute(
                {"key": "some_artist", "category": "artist"},
                {"dialect": "tags", "tag_bank_compatible": True, "artist_prefix": "artist:"},
            ),
            "artist:some artist",
        )
        self.assertEqual(
            tag_core.format_core_attribute(
                {"key": "some_artist", "category": "artist"},
                {"dialect": "hybrid", "tag_bank_compatible": True, "artist_prefix": "@"},
            ),
            "@some artist",
        )
        self.assertEqual(
            tag_core.format_core_attribute(
                {"key": "some_artist", "category": "artist"},
                {"dialect": "nl", "tag_bank_compatible": False},
            ),
            "in the style of some artist",
        )

    def test_project_attributes_roundtrip_and_compiler_formatting(self):
        from .services import tag_core

        project = self.create_project(profile="sdxl_illustrious")
        response = self.put_json(
            f"/api/projects/{project['id']}/",
            {
                "profile": "sdxl_illustrious",
                "core_attributes": [
                    {"key": "ganyu_(genshin_impact)", "category": "character"},
                    {"key": "long_hair", "category": "general", "label": "ignored"},
                    {"text": "soft rim light"},
                ],
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        saved = response.json()["project"]
        self.assertEqual(
            [item.get("label") for item in saved["core_attributes"]],
            ["ganyu (genshin impact)", "long hair", "soft rim light"],
        )
        compiled = compile_project(saved)
        self.assertFalse(compiled["blocked"])
        self.assertIn("ganyu \\(genshin impact\\)", compiled["positive"])
        self.assertIn("long hair", compiled["positive"])
        self.assertIn("soft rim light", compiled["positive"])
        self.assertIn("attributes", {segment["id"] for segment in compiled["segments"]})

        compile_response = self.post_json(
            f"/api/projects/{project['id']}/compile/",
            {
                "project": {
                    "core_attributes": [
                        {"key": "ganyu_(genshin_impact)", "category": "character"},
                        {"text": "api compile check"},
                    ]
                }
            },
        )
        self.assertEqual(compile_response.status_code, 200, compile_response.content)
        self.assertIn("ganyu \\(genshin impact\\)", compile_response.json()["positive"])
        self.assertIn("api compile check", compile_response.json()["positive"])

        nl_saved = dict(saved, profile_overrides={"dialect": "nl"})
        nl_compiled = compile_project(nl_saved)
        self.assertFalse(nl_compiled["blocked"])
        self.assertEqual(nl_compiled["profile"], "sdxl_illustrious")
        self.assertIn("ganyu (genshin impact)", nl_compiled["positive"])
        self.assertNotIn("ganyu \\(", nl_compiled["positive"])

        dedupe_project = dict(
            saved,
            raw_positive="1girl, soft rim light",
            core_attributes=[
                {"key": "1girl", "category": "general"},
                {"key": "long_hair", "category": "general"},
                {"text": "soft rim light"},
            ],
        )
        deduped = compile_project(dedupe_project)
        self.assertEqual(deduped["positive"].count("1girl"), 1)
        self.assertEqual(deduped["positive"].count("soft rim light"), 1)
        self.assertIn("long hair", deduped["positive"])
        nl_dedupe = dict(
            saved,
            profile="flux",
            raw_positive="soft rim light",
            core_attributes=[{"text": "soft rim light"}, {"text": "new phrase"}],
        )
        nl_deduped = compile_project(nl_dedupe)
        self.assertEqual(nl_deduped["positive"].count("soft rim light"), 1)
        self.assertIn("new phrase", nl_deduped["positive"])

        bad = self.put_json(
            f"/api/projects/{project['id']}/",
            {"profile": "sdxl_illustrious", "core_attributes": [{"key": "general", "category": "rating"}]},
        )
        self.assertEqual(bad.status_code, 400, bad.content)

        unsafe = dict(saved, content_mode="nsfw")
        unsafe["core_attributes"] = [{"text": "child"}]
        blocked = compile_project(unsafe)
        self.assertTrue(blocked["blocked"])
        self.assertIn("minor_raw_prompt", {item["code"] for item in blocked["diagnostics"]})

    def test_core_browse_api_and_editor_surface(self):
        self._install_core_labels()
        response = self.client.get("/api/tags/browse/?category=character&limit=10&profile=flux")
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertTrue(payload["browse"])
        self.assertFalse(payload["remote"]["used"])
        self.assertGreaterEqual(payload["local"]["category_tag_count"], 1)
        self.assertEqual(payload["profile"]["dialect"], "nl")
        self.assertEqual(payload["tags"][0]["name"], "ganyu_(genshin_impact)")
        self.assertEqual(payload["tags"][0]["prompt"], "ganyu (genshin impact)")
        general = self.client.get("/api/tags/browse/?category=general&limit=50&profile=sdxl_illustrious")
        self.assertEqual(general.status_code, 200, general.content)
        by_name = {tag["name"]: tag for tag in general.json()["tags"]}
        self.assertEqual(by_name["smile"]["prompt"], "smile")
        self.assertEqual(by_name["watercolor"]["category_name"], "style")
        artist = self.client.get(
            "/api/tags/browse/?category=artist&limit=5&profile=sdxl_noobai&attribute=1"
        )
        self.assertEqual(artist.status_code, 200, artist.content)
        self.assertEqual(artist.json()["tags"][0]["prompt"], "artist:some artist")
        artist_flux = self.client.get(
            "/api/tags/browse/?category=artist&limit=5&profile=flux&attribute=1"
        )
        self.assertEqual(artist_flux.json()["tags"][0]["prompt"], "in the style of some artist")
        artist_raw = self.client.get("/api/tags/browse/?category=artist&limit=5&profile=sdxl_noobai")
        self.assertEqual(artist_raw.json()["tags"][0]["prompt"], "some artist")

        project = self.create_project(profile="sdxl_illustrious")
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'data-bs-target="#tab-attributes"')
        self.assertContains(page, 'id="core-attributes-search"')
        self.assertContains(page, 'id="core-attributes-custom-input"')
        self.assertContains(page, 'id="core-attributes-results"')
        self.assertContains(page, 'data-attribute-category="character"')
        self.assertContains(page, "tagCoreBrowse")


class TagCoreTests(StudioTestBase):
    def setUp(self):
        super().setUp()
        from .services import tag_core

        tag_core.clear_core_cache()

    def tearDown(self):
        from .services import tag_core

        tag_core.clear_core_cache()
        super().tearDown()

    def _write_labels(self, model_id: str, labels: list[dict], *, csv: bool = False, profile: dict | None = None) -> Path:
        folder = Path(settings.STUDIO_CONFIG_DIR) / "taggers" / model_id
        folder.mkdir(parents=True, exist_ok=True)
        if csv:
            path = folder / "selected_tags.csv"
            lines = ["tag_id,name,category,count"]
            for index, label in enumerate(labels):
                lines.append(f"{index},{label['name']},{label.get('category', '0')},{label.get('count', 0)}")
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return path
        path = folder / "labels.json"
        payload: dict = {"labels": labels}
        if profile:
            payload["profile"] = profile
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def _install_sources(self):
        self._write_labels(
            "wd-v1-4-moat-tagger-v2",
            [
                {"name": "smile", "category": "0", "count": 10},
                {"name": "long_hair", "category": "0", "count": 5},
                {"name": "general", "category": "9", "count": 50},
            ],
        )
        self._write_labels(
            "wd-v1-4-vit-tagger-v2",
            [
                {"name": "smile", "category": "0", "count": 20},
                {"name": "long_hair", "category": "0", "count": 5},
                {"name": "general", "category": "9", "count": 50},
            ],
            csv=True,
        )
        self._write_labels(
            "wd-eva02-large-tagger-v3",
            [
                {"name": "smile", "category": "general", "count": 5},
                {"name": "long hair", "category": "general", "count": 5},
                {"name": "ganyu_(genshin_impact)", "category": "character", "count": 2},
                {"name": "rating:g", "category": "rating", "count": 2},
            ],
        )
        return tag_core_discover()

    def test_browse_all_categories_with_offset_and_full_tag_editor_controls(self):
        from .services import tag_core

        self._install_sources()
        tag_core.build_core(persist=True)
        tag_core.clear_core_cache()
        first = tag_core.browse_tag_bank(category="all", limit=2, offset=0)
        second = tag_core.browse_tag_bank(category="all", limit=2, offset=2)
        self.assertEqual(first["category"], "all")
        self.assertEqual(first["local"]["category_tag_count"], 3)
        self.assertEqual(first["local"]["offset"], 0)
        self.assertEqual(len(first["tags"]), 2)
        self.assertTrue(first["local"]["has_more"])
        self.assertEqual(second["local"]["offset"], 2)
        self.assertEqual(len(second["tags"]), 1)
        self.assertFalse(second["local"]["has_more"])
        self.assertNotIn("general", {tag["name"] for tag in first["tags"] + second["tags"]})
        api_first = self.client.get("/api/tags/browse/?category=all&limit=2&offset=0")
        self.assertEqual(api_first.status_code, 200, api_first.content)
        self.assertEqual(api_first.json()["local"]["category_tag_count"], 3)
        api_second = self.client.get("/api/tags/browse/?category=all&limit=2&offset=2")
        self.assertEqual(len(api_second.json()["tags"]), 1)

        with patch(
            "studio.services.booru.search_danbooru_tags",
            return_value=[{"name": "ganyu", "prompt": "ganyu", "count": 3, "category": 4}],
        ) as fake_remote:
            result = tag_core.search_tag_bank("ganyu", category="all", limit=5)
        self.assertTrue(fake_remote.called)
        self.assertEqual(fake_remote.call_args.kwargs.get("category"), "all")
        self.assertIn("ganyu_(genshin_impact)", {tag["name"] for tag in result["tags"]})

        project = self.create_project(profile="sdxl_illustrious")
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertEqual(page.status_code, 200)
        for marker in (
            'data-attribute-category="all"',
            'id="core-attributes-load-more"',
            'id="scene-tag-bank"',
            'id="silhouette-tag-bank"',
            'id="silhouette-extra-options"',
            'id="silhouette-character-raw"',
            'id="tag-bank-load-more"',
            'id="tag-bank-summary"',
            '<option value="all" selected>',
        ):
            self.assertContains(page, marker)
        project_js = (Path(settings.BASE_DIR) / "studio" / "static" / "studio" / "project.js").read_text(encoding="utf-8")
        for marker in (
            "SILHOUETTE_EXTRA_CATEGORIES",
            "renderSilhouetteExtraOptions",
            "data-tag-bank-character",
            "tagBankOffset",
            "loadTagBankPage",
            "coreAttributeOffset",
            "core-attributes-load-more",
            "silhouette-extra-options",
        ):
            self.assertIn(marker, project_js)

    def test_profile_compatibility_matrix_covers_all_profiles(self):
        from .services import tag_core
        from .services.profiles import profile_list

        rows = tag_core.profile_compatibility()
        self.assertEqual({row["id"] for row in rows}, {profile["id"] for profile in profile_list()})
        by_id = {row["id"]: row for row in rows}
        self.assertTrue(by_id["sd15"]["tag_bank_compatible"])
        self.assertTrue(by_id["sdxl_pony"]["tag_bank_compatible"])
        self.assertTrue(by_id["sdxl_illustrious"]["tag_bank_compatible"])
        self.assertTrue(by_id["anima"]["tag_bank_compatible"])
        self.assertFalse(by_id["sd3"]["tag_bank_compatible"])
        self.assertFalse(by_id["flux"]["tag_bank_compatible"])
        self.assertFalse(by_id["qwen"]["tag_bank_compatible"])
        self.assertEqual(by_id["flux"]["warning_code"], "nl_profile")

    def test_canonicalization_aliases_kaomoji_and_profile_formatting(self):
        from .services import tag_core
        from .services.parser import normalise_tag

        self.assertEqual(normalise_tag("0_0"), "0_0")
        self.assertEqual(normalise_tag("ganyu_\\(genshin_impact\\)"), "ganyu (genshin impact)")
        self.assertEqual(tag_core.canonical_key("Long_Hair"), "long_hair")
        self.assertEqual(tag_core.canonical_key("long hair"), "long_hair")
        self.assertEqual(tag_core.canonical_key("ganyu_\\(genshin_impact\\)"), "ganyu_(genshin_impact)")
        self.assertEqual(tag_core.prompt_for_key("ganyu_(genshin_impact)"), "ganyu \\(genshin impact\\)")
        self.assertEqual(tag_core.prompt_for_key("long_hair"), "long hair")
        self.assertEqual(tag_core.display_name("0_0"), "0_0")
        self.assertEqual(tag_core.canonical_key("general", "rating"), "rating:general")
        self.assertEqual(tag_core.canonical_key("rating:g", "rating"), "rating:general")
        self.assertEqual(tag_core.canonical_category("4"), "character")
        self.assertEqual(tag_core.canonical_category("style"), "style")
        self.assertEqual(tag_core.category_label("style"), "style")
        tag_prompt, tags_ok = tag_core.format_key_for_profile("ganyu_(genshin_impact)", "character", "sdxl_pony")
        self.assertEqual(tag_prompt, "ganyu \\(genshin impact\\)")
        self.assertTrue(tags_ok)
        nl_prompt, nl_ok = tag_core.format_key_for_profile("ganyu_(genshin_impact)", "character", "flux")
        self.assertEqual(nl_prompt, "ganyu (genshin impact)")
        self.assertFalse(nl_ok)
        self.assertFalse(tag_core.format_key_for_profile("rating:general", "rating", "sdxl")[1])

    def test_build_deduplicates_label_sets_and_tags(self):
        from .services import tag_core

        self._install_sources()
        sources = tag_core.discover_sources()
        self.assertEqual(
            {source["model_id"] for source in sources},
            {"wd-v1-4-moat-tagger-v2", "wd-v1-4-vit-tagger-v2", "wd-eva02-large-tagger-v3"},
        )
        core = tag_core.build_core(persist=True, sources=sources)
        self.assertEqual(core["stats"]["raw_label_count"], 10)
        self.assertEqual(core["stats"]["unique_tag_count"], 4)
        self.assertEqual(core["stats"]["label_set_count"], 2)
        self.assertEqual(core["stats"]["model_count"], 3)
        self.assertEqual(len(core["tags"]), 4)
        self.assertEqual(len({tag["key"] for tag in core["tags"]}), 4)
        by_key = {tag["key"]: tag for tag in core["tags"]}
        self.assertEqual(by_key["long_hair"]["models"], [
            "wd-eva02-large-tagger-v3",
            "wd-v1-4-moat-tagger-v2",
            "wd-v1-4-vit-tagger-v2",
        ])
        self.assertIn("long hair", by_key["long_hair"]["aliases"])
        self.assertEqual(by_key["long_hair"]["count"], 5)
        self.assertEqual(by_key["smile"]["count"], 20)
        self.assertEqual(by_key["rating:general"]["category"], "rating")
        self.assertEqual(by_key["ganyu_(genshin_impact)"]["category"], "character")
        self.assertTrue(tag_core.core_path().is_file())
        tag_core.clear_core_cache()
        loaded = tag_core.get_core()
        self.assertEqual(loaded["_loaded_from"], "persisted")
        self.assertEqual(len(loaded["tags"]), 4)
        status = tag_core.tag_core_status("sdxl_pony")
        self.assertTrue(status["persisted"])
        self.assertEqual(status["tag_count"], 4)
        self.assertEqual(status["model_count"], 3)
        self.assertEqual(status["profile"]["tag_bank_compatible"], True)

    def test_search_merges_local_and_remote_and_formats_by_profile(self):
        from .services import tag_core

        self._install_sources()
        tag_core.build_core(persist=True)
        tag_core.clear_core_cache()
        remote = [
            {"name": "smile", "prompt": "smile", "count": 100, "category": 0},
            {"name": "smileys", "prompt": "smileys", "count": 50, "category": 0},
        ]
        with patch("studio.services.booru.search_danbooru_tags", return_value=remote) as fake_remote:
            result = tag_core.search_tag_bank("smile", category="general", limit=5, profile_id="sdxl_pony")
            self.assertTrue(fake_remote.called)
            no_remote = tag_core.search_tag_bank(
                "ganyu", category="character", limit=5, profile_id="sdxl_pony", include_remote=False
            )
        self.assertTrue(result["remote"]["used"])
        self.assertEqual(result["remote"]["error"], "")
        by_name = {tag["name"]: tag for tag in result["tags"]}
        self.assertEqual(by_name["smile"]["count"], 100)
        self.assertEqual(by_name["smile"]["prompt"], "smile")
        self.assertIn("Danbooru", by_name["smile"]["source_summary"])
        self.assertIn("wd-v1-4-moat-tagger-v2", by_name["smile"]["models"])
        self.assertEqual(by_name["smile"]["category_name"], "general")
        self.assertEqual(by_name["smileys"]["source_summary"], "Danbooru")
        self.assertEqual(result["profile"]["tag_bank_compatible"], True)
        ganyu = no_remote["tags"][0]
        self.assertEqual(ganyu["name"], "ganyu_(genshin_impact)")
        self.assertEqual(ganyu["prompt"], "ganyu \\(genshin impact\\)")
        self.assertTrue(ganyu["compatible"])
        flux = tag_core.search_tag_bank(
            "ganyu", category="character", limit=5, profile_id="flux", include_remote=False
        )
        self.assertFalse(flux["profile"]["tag_bank_compatible"])
        self.assertEqual(flux["tags"][0]["prompt"], "ganyu (genshin impact)")
        self.assertFalse(flux["tags"][0]["compatible"])
        self.assertEqual(flux["tags"][0]["warning_code"], "nl_profile")
        with patch(
            "studio.services.booru.search_danbooru_tags",
            return_value=[{"name": "ganyu", "prompt": "ganyu", "count": 0, "category": 4}],
        ):
            mixed = tag_core.search_tag_bank("ganyu", category="character", limit=5, profile_id="sdxl_pony")
        self.assertEqual(mixed["tags"][0]["name"], "ganyu_(genshin_impact)")
        self.assertEqual(mixed["tags"][-1]["name"], "ganyu")
        with self.assertRaises(ValueError):
            tag_core.search_tag_bank("s")

    def test_remote_failure_keeps_local_results_or_raises_without_them(self):
        from .services import tag_core

        self._install_sources()
        tag_core.build_core(persist=True)
        tag_core.clear_core_cache()
        with patch("studio.services.booru.search_danbooru_tags", side_effect=ValueError("Danbooru no responde")):
            result = tag_core.search_tag_bank("smile", category="general", limit=5)
        self.assertEqual(result["remote"]["error"], "Danbooru no responde")
        self.assertTrue(result["tags"])
        self.assertEqual(result["tags"][0]["name"], "smile")
        with patch("studio.services.booru.search_danbooru_tags", side_effect=ValueError("Danbooru no responde")):
            with self.assertRaises(ValueError):
                tag_core.search_tag_bank("zzzz", category="general", limit=5)

    def test_enrich_tagger_result_for_tag_and_nl_profiles(self):
        from .services import tag_core

        raw = {
            "tags": ["smile", "ganyu_(genshin_impact)"],
            "details": [
                {"name": "smile", "score": 0.9, "category": "0", "category_label": "general"},
                {"name": "ganyu_(genshin_impact)", "score": 0.8, "category": "4", "category_label": "character"},
                {"name": "general", "score": 0.7, "category": "9", "category_label": "rating"},
            ],
        }
        tag_result = tag_core.enrich_tagger_result(raw, "sdxl_pony")
        self.assertEqual(tag_result["tags"], raw["tags"])
        self.assertEqual(tag_result["prompt_tags"], ["smile", "ganyu \\(genshin impact\\)"])
        self.assertEqual(tag_result["details"][0]["key"], "smile")
        self.assertEqual(tag_result["details"][1]["canonical_category"], "character")
        self.assertEqual(tag_result["details"][2]["key"], "rating:general")
        self.assertTrue(tag_result["profile"]["tag_bank_compatible"])
        nl_result = tag_core.enrich_tagger_result(raw, "flux")
        self.assertEqual(nl_result["prompt_tags"], ["smile", "ganyu (genshin impact)"])
        self.assertFalse(nl_result["profile"]["tag_bank_compatible"])

    def test_tag_extensions_and_core_status_surface_in_templates(self):
        project = self.create_project(profile="flux")
        project_page = self.client.get(f"/projects/{project['id']}/")
        self.assertEqual(project_page.status_code, 200)
        self.assertContains(project_page, "tagCoreSearch")
        self.assertContains(project_page, 'value="style"')
        reference_page = self.client.get("/reference/")
        self.assertEqual(reference_page.status_code, 200)
        self.assertContains(reference_page, 'data-profile="flux"')

    def test_project_profile_overrides_change_tag_core_formatting(self):
        from .services import tag_core

        info = tag_core.profile_info("sdxl_illustrious", {"dialect": "nl"})
        self.assertTrue(info["overrides_applied"])
        self.assertFalse(info["tag_bank_compatible"])
        self.assertEqual(info["dialect"], "nl")
        invalid = tag_core.profile_info("sdxl_illustrious", {"dialect": "invalid"})
        self.assertFalse(invalid["overrides_applied"])
        self.assertTrue(invalid["overrides_error"])
        self.assertTrue(invalid["tag_bank_compatible"])
        prompt, compatible = tag_core.format_key_for_profile(
            "ganyu_(genshin_impact)", "character", "sdxl_illustrious", {"dialect": "nl"}
        )
        self.assertEqual(prompt, "ganyu (genshin impact)")
        self.assertFalse(compatible)

        self._install_sources()
        tag_core.build_core(persist=True)
        tag_core.clear_core_cache()
        project = self.create_project(profile="sdxl_illustrious")
        updated = self.put_json(
            f"/api/projects/{project['id']}/",
            {"profile": "sdxl_illustrious", "profile_overrides": {"dialect": "nl"}},
        )
        self.assertEqual(updated.status_code, 200, updated.content)
        with patch("studio.services.booru.search_danbooru_tags", return_value=[]):
            response = self.client.get(
                f"/api/tags/search/?q=ganyu&category=character&project={project['id']}"
            )
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertFalse(payload["profile"]["tag_bank_compatible"])
        self.assertEqual(payload["profile"]["dialect"], "nl")
        self.assertTrue(payload["profile"]["overrides_applied"])
        self.assertEqual(payload["tags"][0]["prompt"], "ganyu (genshin impact)")
        self.assertFalse(payload["tags"][0]["compatible"])
        status = self.client.get(f"/api/tags/status/?project={project['id']}")
        self.assertEqual(status.status_code, 200, status.content)
        self.assertEqual(status.json()["profile"]["dialect"], "nl")

        explicit = json.dumps({"dialect": "tags"})
        with patch("studio.services.booru.search_danbooru_tags", return_value=[]):
            unsaved = self.client.get(
                f"/api/tags/search/?q=ganyu&category=character&project={project['id']}"
                f"&profile_overrides={quote(explicit)}"
            )
        self.assertEqual(unsaved.status_code, 200, unsaved.content)
        self.assertTrue(unsaved.json()["profile"]["tag_bank_compatible"])
        self.assertTrue(unsaved.json()["profile"]["overrides_applied"])
        self.assertEqual(unsaved.json()["tags"][0]["prompt"], "ganyu \\(genshin impact\\)")

        fake = {
            "tags": ["ganyu_(genshin_impact)"],
            "details": [{"name": "ganyu_(genshin_impact)", "score": 0.9, "category": "4", "category_label": "character"}],
        }
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), (120, 100, 80)).save(buffer, format="PNG")
        upload = SimpleUploadedFile("reference.png", buffer.getvalue(), content_type="image/png")
        with patch("studio.api_views.analyze_tags", return_value=fake):
            tagger_response = self.client.post(
                "/api/reference/tagger/",
                {"image": upload, "project": project["id"]},
            )
        self.assertEqual(tagger_response.status_code, 200, tagger_response.content)
        self.assertEqual(tagger_response.json()["prompt_tags"], ["ganyu (genshin impact)"])
        self.assertFalse(tagger_response.json()["profile"]["tag_bank_compatible"])

    def test_checkpoint_profile_overrides_apply_to_tag_core(self):
        upload = SimpleUploadedFile("dialect-checkpoint.safetensors", b"fake-model", content_type="application/octet-stream")
        upload_response = self.client.post(
            "/api/hub/upload/",
            {"file": upload, "asset_type": "checkpoint", "name": "Dialect Checkpoint"},
        )
        self.assertEqual(upload_response.status_code, 200, upload_response.content)
        asset = upload_response.json()["asset"]
        profile_response = self.put_json(
            f"/api/assets/{asset['id']}/profile/",
            {"profile_overrides": {"dialect": "nl"}},
        )
        self.assertEqual(profile_response.status_code, 200, profile_response.content)
        project = self.create_project(profile="sdxl_illustrious")
        updated = self.put_json(
            f"/api/projects/{project['id']}/",
            {"profile": "sdxl_illustrious", "recipe": {"checkpoint": "Dialect Checkpoint"}},
        )
        self.assertEqual(updated.status_code, 200, updated.content)
        status = self.client.get(f"/api/tags/status/?project={project['id']}")
        self.assertEqual(status.status_code, 200, status.content)
        profile = status.json()["profile"]
        self.assertEqual(profile["dialect"], "nl")
        self.assertFalse(profile["tag_bank_compatible"])
        self.assertTrue(profile["overrides_applied"])

        project_override = self.put_json(
            f"/api/projects/{project['id']}/",
            {"profile": "sdxl_illustrious", "profile_overrides": {"dialect": "tags"}},
        )
        self.assertEqual(project_override.status_code, 200, project_override.content)
        project_status = self.client.get(f"/api/tags/status/?project={project['id']}")
        self.assertTrue(project_status.json()["profile"]["tag_bank_compatible"])

    def test_tag_core_cli_and_reference_tagger_profile(self):
        from io import StringIO

        self._install_sources()
        tag_core_clear()
        output = StringIO()
        call_command("studio_tag_core", "--build", "--json", stdout=output)
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["built"])
        self.assertEqual(payload["unique_tag_count"], 4)
        self.assertEqual(payload["label_set_count"], 2)
        self.assertTrue(payload["persisted"])

        fake = {
            "tags": ["ganyu_(genshin_impact)"],
            "details": [{"name": "ganyu_(genshin_impact)", "score": 0.9, "category": "4", "category_label": "character"}],
        }
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), (120, 100, 80)).save(buffer, format="PNG")
        upload = SimpleUploadedFile("reference.png", buffer.getvalue(), content_type="image/png")
        with patch("studio.api_views.analyze_tags", return_value=fake):
            response = self.client.post("/api/reference/tagger/", {"image": upload, "profile": "sdxl_pony"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["prompt_tags"], ["ganyu \\(genshin impact\\)"])
        self.assertEqual(response.json()["profile"]["id"], "sdxl_pony")


def tag_core_discover():
    from .services import tag_core

    return tag_core.discover_sources()


def tag_core_clear():
    from .services import tag_core

    tag_core.clear_core_cache()


class BooruTagBankTests(StudioTestBase):
    def setUp(self):
        super().setUp()
        from .services import booru

        booru.clear_booru_cache()

    def test_danbooru_search_normalizes_tags_sends_credentials_and_caches(self):
        from .services import booru

        save_provider_secrets({"danbooru_user": "alice", "danbooru_api_key": "secret"})
        response = Mock(status_code=200)
        response.json.return_value = [
            {"name": "long_hair", "post_count": 123, "category": 0},
            {"name": "smile", "post_count": 50, "category": 0},
        ]
        with patch("studio.services.booru.requests.get", return_value=response) as fake_get:
            tags = booru.search_danbooru_tags("hair", category="general", limit=10)
        self.assertEqual([tag["name"] for tag in tags], ["long_hair", "smile"])
        self.assertEqual(tags[0]["prompt"], "long hair")
        self.assertEqual(tags[0]["count"], 123)
        params = fake_get.call_args.kwargs["params"]
        self.assertEqual(params["search[name_matches]"], "*hair*")
        self.assertEqual(params["search[category]"], 0)
        self.assertEqual(params["login"], "alice")
        self.assertEqual(params["api_key"], "secret")
        with patch("studio.services.booru.requests.get") as cached_get:
            booru.search_danbooru_tags("hair", category="general", limit=10)
        cached_get.assert_not_called()

    def test_danbooru_errors_and_dialect_detection(self):
        from .services import booru

        with self.assertRaises(ValueError):
            booru.search_danbooru_tags("h")
        denied = Mock(status_code=403)
        with patch("studio.services.booru.requests.get", return_value=denied):
            with self.assertRaises(ValueError):
                booru.search_danbooru_tags("smile")
        limited = Mock(status_code=429)
        with patch("studio.services.booru.requests.get", return_value=limited):
            with self.assertRaises(ValueError):
                booru.search_danbooru_tags("smile", category="weird")
        self.assertTrue(booru.profile_uses_booru_tags({"dialect": "tags"}))
        self.assertTrue(booru.profile_uses_booru_tags({"dialect": "hybrid"}))
        self.assertFalse(booru.profile_uses_booru_tags({"dialect": "nl"}))

    def test_booru_api_endpoint_editor_modal_and_tokens(self):
        with patch(
            "studio.services.booru.search_danbooru_tags",
            return_value=[{"name": "smile", "prompt": "smile", "count": 10, "category": 0}],
        ):
            response = self.client.get("/api/tags/search/?q=smile&category=general")
            legacy = self.client.get("/api/booru/tags/?q=smile&category=general")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["provider"], "tag-core")
        self.assertEqual(response.json()["tags"][0]["prompt"], "smile")
        self.assertEqual(legacy.status_code, 200, legacy.content)
        bad = self.client.get("/api/booru/tags/?q=s")
        self.assertEqual(bad.status_code, 400)
        status = self.client.get("/api/tags/status/")
        self.assertEqual(status.status_code, 200, status.content)
        self.assertEqual(status.json()["provider"], "tag-core")
        self.assertIn("remote", status.json())
        project = self.create_project()
        page = self.client.get(f"/projects/{project['id']}/")
        self.assertContains(page, "tag-bank-modal")
        self.assertContains(page, "tag-bank-open")
        settings = self.post_json("/api/settings/secrets/", {"danbooru_user": "u", "danbooru_api_key": "k"})
        self.assertEqual(settings.status_code, 200)
        self.assertTrue(settings.json()["secret_presence"]["danbooru_user"])
        self.assertTrue(settings.json()["secret_presence"]["danbooru_api_key"])


class TaxonomyExpansionTests(StudioTestBase):
    def test_taxonomy_includes_extended_character_and_scene_categories(self):
        from .services.taxonomy import get_taxonomy, validate_taxonomy

        taxonomy = get_taxonomy()
        validate_taxonomy(taxonomy)  # no duplicate ids, valid structure
        character_ids = {category["id"] for category in taxonomy["scope"]["character"]}
        for expected in ("neck", "anatomy_mouth", "footwear", "hosiery", "jewelry", "body_state", "clothing", "hair"):
            self.assertIn(expected, character_ids)
        scene_ids = {category["id"] for category in taxonomy["scope"]["scene"]}
        for expected in ("era", "env_interior", "env_exterior", "env_class", "env_decor", "camera", "lighting"):
            self.assertIn(expected, scene_ids)
        options = {}
        for scope in taxonomy["scope"].values():
            for category in scope:
                for option in category["options"]:
                    options[option["id"]] = option
        for option_id in ("cloth_nude", "cloth_underwear", "cloth_bikini", "cloth_bra", "cloth_panties", "bust_large", "ho_pantyhose", "fw_boots", "jew_choker", "lips_full", "neck_collarbone", "int_bedroom", "ext_rooftop", "era_victorian", "class_luxury", "decor_chandelier", "cam_birdseye", "light_godrays", "style_cel"):
            self.assertIn(option_id, options)
        self.assertTrue(options["cloth_nude"].get("adult"))
        self.assertTrue(options["cloth_bikini"].get("adult"))
        self.assertTrue(options["bust_large"].get("adult"))
        self.assertFalse(options["fw_boots"].get("adult"))
        self.assertFalse(options["ho_pantyhose"].get("adult"))

    def test_ocean_is_only_compiled_when_selected_as_a_scene_option(self):
        project = new_project("Ocean scene")
        project["scene"]["options"] = ["env_beach"]
        compiled = compile_project(project)
        self.assertIn("beach", compiled["positive"])
        self.assertNotIn("ocean", compiled["positive"])

        project["scene"]["options"] = ["env_underwater"]
        compiled = compile_project(project)
        self.assertIn("underwater", compiled["positive"])
        self.assertNotIn("ocean", compiled["positive"])

        project["scene"]["options"] = ["env_ocean"]
        compiled = compile_project(project)
        self.assertIn("ocean", compiled["positive"])

        project["profile"] = "flux"
        compiled = compile_project(project)
        self.assertIn("ocean", compiled["positive"])

    def test_adult_option_implies_sexual_content_and_warns_in_sfw(self):
        from .services.safety import is_sexual_content

        project = new_project("Adult option sfw")
        project["profile"] = "sdxl_illustrious"
        project["characters"] = [
            {"id": "c1", "name": "Hero", "gender": "female", "age_class": "adult", "options": ["age_adult", "cloth_nude"]}
        ]
        self.assertTrue(is_sexual_content(project))
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"], compiled["diagnostics"])
        codes = {item["code"] for item in compiled["diagnostics"]}
        self.assertIn("adult_option_sfw", codes)
        self.assertIn("nude", compiled["positive"])
        unknown = new_project("Adult option unknown age")
        unknown["profile"] = "sdxl_illustrious"
        unknown["characters"] = [
            {"id": "c1", "name": "Stranger", "gender": "other", "age_class": "unknown", "options": ["cloth_nude"]}
        ]
        blocked = compile_project(unknown)
        self.assertTrue(blocked["blocked"], blocked["diagnostics"])
        self.assertIn("minor_age_class", {item["code"] for item in blocked["diagnostics"]})

    def test_adult_option_nsfw_adult_character_compiles(self):
        project = new_project("Adult option nsfw")
        project["profile"] = "sdxl_illustrious"
        project["content_mode"] = "nsfw"
        project["content_rating"] = "explicit"
        project["characters"] = [
            {"id": "c1", "name": "Hero", "gender": "female", "age_class": "adult", "options": ["age_adult", "cloth_nude"]}
        ]
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"], compiled["diagnostics"])
        self.assertNotIn("adult_option_sfw", {item["code"] for item in compiled["diagnostics"]})
        self.assertIn("nude", compiled["positive"])

    def test_adult_option_nl_profile_warns_in_sfw(self):
        project = new_project("Adult option nl")
        project["profile"] = "flux"
        project["characters"] = [
            {"id": "c1", "name": "Hero", "gender": "female", "age_class": "adult", "options": ["age_adult", "cloth_nude"]}
        ]
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"], compiled["diagnostics"])
        self.assertIn("adult_option_sfw", {item["code"] for item in compiled["diagnostics"]})
        self.assertIn("nude", compiled["positive"])

    def test_editor_has_neck_zone(self):
        project = self.create_project()
        response = self.client.get(f"/projects/{project['id']}/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertContains(response, 'data-zone="neck"')

    def test_extended_anatomy_fluids_and_pregnancy_options_exist(self):
        from .services.taxonomy import get_taxonomy, validate_taxonomy

        taxonomy = get_taxonomy()
        validate_taxonomy(taxonomy)
        options = {}
        for scope in taxonomy["scope"].values():
            for category in scope:
                for option in category["options"]:
                    options[option["id"]] = option
        for option_id in (
            "back_visible", "back_bare", "nape", "glutes", "glutes_exposed", "perineum", "anus",
            "genitalia_female", "genitalia_male", "cloth_underwear_visible", "cloth_nipple_covered",
            "cloth_nipple_slip", "fluid_saliva", "fluid_sweat", "fluid_semen", "fluid_vaginal",
            "fluid_precum", "fluid_blood", "fluid_breath", "preg_visible", "preg_late",
        ):
            self.assertIn(option_id, options)
        self.assertTrue(options["perineum"].get("adult"))
        self.assertTrue(options["anus"].get("adult"))
        self.assertTrue(options["cloth_nipple_covered"].get("adult"))
        self.assertTrue(options["fluid_semen"].get("extreme"))
        self.assertTrue(options["fluid_vaginal"].get("extreme"))
        self.assertTrue(options["fluid_semen"].get("adult"))
        self.assertFalse(options["preg_visible"].get("adult"))
        self.assertFalse(options["preg_visible"].get("extreme"))

    def test_identity_species_relationships_and_extreme_kinks(self):
        from .services.taxonomy import get_taxonomy, validate_taxonomy

        taxonomy = get_taxonomy()
        validate_taxonomy(taxonomy)
        options = {}
        categories = {}
        for scope in taxonomy["scope"].values():
            for category in scope:
                categories[category["id"]] = category
                for option in category["options"]:
                    options[option["id"]] = option
        for category_id in ("identity", "species", "extreme_kinks", "relationships"):
            self.assertIn(category_id, categories)
        for option_id in (
            "id_lesbian", "id_gay", "id_femboy", "id_trans_woman", "id_futan_trans", "id_pansexual",
            "species_anthro", "species_xeno", "species_robot", "species_mecha",
            "species_pokemon", "species_digimon", "species_gijinka", "species_dragon", "species_slime",
            "species_fairy", "species_mermaid", "species_yokai",
            "rel_incest", "rel_group_sex", "rel_group_sfw", "rel_family_mother_son", "rel_human_anthro", "rel_interracial",
            "rel_family_grandparents", "rel_family_great_grandparents", "rel_family_great_great_grandparents", "rel_family_ancestors",
            "ext_bdsm", "ext_coprophilia", "ext_diapers", "ext_inflation", "ext_obesity", "ext_urophilia",
            "ext_exaggeration", "ext_stained_panties", "ext_prolapse", "ext_menstruation",
        ):
            self.assertIn(option_id, options)
        self.assertTrue(options["rel_incest"].get("adult"))
        self.assertTrue(options["rel_group_sex"].get("adult"))
        self.assertFalse(options["rel_group_sfw"].get("adult"))
        self.assertFalse(options["rel_family_mother_son"].get("adult"))
        self.assertFalse(options["rel_family_grandparents"].get("adult"))
        self.assertFalse(options["rel_family_great_grandparents"].get("adult"))
        self.assertFalse(options["rel_family_ancestors"].get("adult"))
        self.assertTrue(options["ext_bdsm"].get("adult") and options["ext_bdsm"].get("extreme"))
        for option_id in (
            "ext_coprophilia", "ext_diapers", "ext_inflation", "ext_obesity", "ext_urophilia",
            "ext_exaggeration", "ext_stained_panties", "ext_prolapse", "ext_menstruation",
        ):
            self.assertTrue(options[option_id].get("adult"), option_id)
            self.assertTrue(options[option_id].get("extreme"), option_id)

    def test_extreme_option_warns_and_pregnancy_compiles_sfw(self):
        project = new_project("Extreme option")
        project["profile"] = "sdxl_illustrious"
        project["content_mode"] = "nsfw"
        project["content_rating"] = "explicit"
        project["characters"] = [
            {"id": "c1", "name": "Hero", "gender": "female", "age_class": "adult", "options": ["age_adult", "fluid_semen"]}
        ]
        compiled = compile_project(project)
        self.assertFalse(compiled["blocked"], compiled["diagnostics"])
        codes = {item["code"] for item in compiled["diagnostics"]}
        self.assertIn("extreme_option", codes)
        self.assertIn("semen", compiled["positive"])
        pregnancy = new_project("Pregnancy sfw")
        pregnancy["profile"] = "sdxl_illustrious"
        pregnancy["characters"] = [
            {"id": "c1", "name": "Hero", "gender": "female", "age_class": "adult", "options": ["preg_visible"]}
        ]
        compiled_preg = compile_project(pregnancy)
        self.assertFalse(compiled_preg["blocked"], compiled_preg["diagnostics"])
        self.assertIn("pregnant", compiled_preg["positive"])

    def test_extreme_consent_api_requires_age_gate_and_persists(self):
        denied = self.post_json("/api/nsfw/extreme/", {"accept": True})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["code"], "nsfw_gate_required")
        self.ack_nsfw()
        accepted = self.post_json("/api/nsfw/extreme/", {"accept": True})
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertTrue(accepted.json()["extreme_consent"])
        self.assertTrue(load_settings().get("extreme_consent"))
        self.assertEqual(load_settings().get("extreme_consent_version"), EXTREME_DISCLAIMER_VERSION)
        disclaimer = self.client.get("/api/nsfw/extreme/disclaimer/")
        self.assertEqual(disclaimer.status_code, 200)
        self.assertTrue(disclaimer.json()["ok"])
        self.assertIn("version", disclaimer.json()["payload"])
        page = self.client.get("/")
        self.assertIn("extremeConsent: true", page.content.decode("utf-8"))
        revoked = self.post_json("/api/nsfw/extreme/", {"accept": False})
        self.assertEqual(revoked.status_code, 200)
        self.assertFalse(revoked.json()["extreme_consent"])
        self.assertEqual(load_settings().get("extreme_consent_version"), "")


class TaxonomyAttributeConfigTests(StudioTestBase):
    def _taxonomy_from_api(self) -> dict:
        response = self.client.get("/api/taxonomy/")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_builtin_taxonomy_exposes_attribute_configuration_and_coverage(self):
        payload = self._taxonomy_from_api()
        taxonomy = payload["taxonomy"]
        categories = {
            category["id"]
            for scope_name in ("scene", "character")
            for category in taxonomy["scope"][scope_name]
        }
        options = {
            option["id"]: option
            for scope_name in ("scene", "character")
            for category in taxonomy["scope"][scope_name]
            for option in category["options"]
        }
        self.assertEqual(options["hair_blue"]["color"], "#3b82f6")
        self.assertEqual(options["hair_brown"]["color"], "#6b4423")
        self.assertEqual(options["eyes_round"]["shape"], "round")
        self.assertEqual(options["eyes_large"]["size"], "large")
        self.assertEqual(options["height_very_tall"]["size"], "very tall")
        self.assertEqual(options["outfit_color_red"]["color"], "#dc2626")
        for category_id in ("outfit_colors", "outfit_patterns", "outfit_fit", "outfit_style", "outfit_shape"):
            self.assertIn(category_id, categories)
        self.assertGreaterEqual(sum(1 for option in options.values() if option.get("color")), 60)
        self.assertGreaterEqual(sum(1 for option in options.values() if option.get("size")), 35)
        self.assertGreaterEqual(sum(1 for option in options.values() if option.get("shape")), 40)
        self.assertGreaterEqual(len(options), 700)

    def test_custom_attribute_metadata_roundtrip_and_suggested_weight(self):
        data = self._taxonomy_from_api()
        old_version = data["version"]
        taxonomy = data["taxonomy"]
        style = next(category for category in taxonomy["scope"]["scene"] if category["id"] == "style")
        style["options"].append(
            {
                "id": "style_config_custom",
                "label": {"es": "Estilo configurable", "en": "Configurable style"},
                "tags": ["configurable style"],
                "nl": "a configurable style",
                "color": "#112233",
                "weight": "1.2",
                "size": "large",
                "style": "layered",
                "shape": "rounded",
                "x_editor_note": {"keep": True},
            }
        )
        response = self.put_json("/api/taxonomy/", taxonomy)
        self.assertEqual(response.status_code, 200, response.content)
        saved = response.json()
        self.assertNotEqual(saved["version"], old_version)
        option = next(
            option
            for option in next(
                category for category in saved["taxonomy"]["scope"]["scene"] if category["id"] == "style"
            )["options"]
            if option["id"] == "style_config_custom"
        )
        self.assertEqual(option["color"], "#112233")
        self.assertEqual(option["weight"], 1.2)
        self.assertEqual(option["size"], "large")
        self.assertEqual(option["style"], "layered")
        self.assertEqual(option["shape"], "rounded")
        self.assertEqual(option["x_editor_note"], {"keep": True})
        project = self.create_project(profile="sdxl")
        project["scene"]["options"] = ["style_config_custom"]
        compiled = self.post_json(f"/api/projects/{project['id']}/compile/", {"project": project})
        self.assertEqual(compiled.status_code, 200, compiled.content)
        self.assertIn("(configurable style:1.2)", compiled.json()["positive"])
        project["weights"] = {"scene:style_config_custom": 1.1}
        override = self.post_json(f"/api/projects/{project['id']}/compile/", {"project": project})
        self.assertEqual(override.status_code, 200, override.content)
        self.assertIn("(configurable style:1.1)", override.json()["positive"])

    def test_invalid_attribute_metadata_is_rejected(self):
        cases = (
            ("color", "red", "color inválido"),
            ("color", "#12", "color inválido"),
            ("weight", "abc", "weight inválido"),
            ("weight", 5, "weight fuera de rango"),
            ("size", 123, "size"),
        )
        for field, value, fragment in cases:
            taxonomy = self._taxonomy_from_api()["taxonomy"]
            style = next(category for category in taxonomy["scope"]["scene"] if category["id"] == "style")
            style["options"].append(
                {
                    "id": "style_bad_meta",
                    "label": {"es": "Mal", "en": "Bad"},
                    "tags": ["bad style"],
                    "nl": "a bad style",
                    field: value,
                }
            )
            response = self.put_json("/api/taxonomy/", taxonomy)
            self.assertEqual(response.status_code, 400, response.content)
            self.assertIn(fragment, response.json()["error"])

    def test_attribute_configuration_ui_markers(self):
        settings_js = Path(settings.BASE_DIR, "studio", "static", "studio", "settings.js").read_text(encoding="utf-8")
        for marker in (
            'data-opt-field="color"',
            'data-opt-field="weight"',
            'data-opt-field="size"',
            'data-opt-field="style"',
            'data-opt-field="shape"',
            'data-opt-field="adult"',
            'data-opt-field="extreme"',
            "data-opt-extra",
            "data-cat-extra",
            "taxonomySwatchStyle",
        ):
            self.assertIn(marker, settings_js)
        project_js = Path(settings.BASE_DIR, "studio", "static", "studio", "project.js").read_text(encoding="utf-8")
        for marker in ("optionDefaultWeight", "optionConfigParts", "data-option-color", "data-option-size", "data-option-shape"):
            self.assertIn(marker, project_js)


class TaxonomyTests(StudioTestBase):
    def _taxonomy_from_api(self) -> dict:
        response = self.client.get("/api/taxonomy/")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_custom_taxonomy_option_compiles_and_resets(self):
        data = self._taxonomy_from_api()
        old_version = data["version"]
        taxonomy = data["taxonomy"]
        style_category = next(category for category in taxonomy["scope"]["scene"] if category["id"] == "style")
        style_category["options"].append(
            {
                "id": "style_test_custom",
                "label": {"es": "Estilo de prueba", "en": "Test style"},
                "tags": ["test style tag"],
                "nl": "a test style",
            }
        )
        response = self.put_json("/api/taxonomy/", taxonomy)
        self.assertEqual(response.status_code, 200, response.content)
        saved = response.json()
        self.assertEqual(saved["source"], "custom")
        self.assertNotEqual(saved["version"], old_version)
        self.assertTrue(any(option["id"] == "style_test_custom" for option in next(c for c in saved["taxonomy"]["scope"]["scene"] if c["id"] == "style")["options"]))

        project = self.create_project()
        project["scene"]["options"] = ["style_test_custom"]
        compiled = self.post_json(f"/api/projects/{project['id']}/compile/", {"project": project})
        self.assertEqual(compiled.status_code, 200, compiled.content)
        self.assertIn("test style tag", compiled.json()["positive"])

        reset = self.post_json("/api/taxonomy/reset/", {})
        self.assertEqual(reset.status_code, 200, reset.content)
        self.assertEqual(reset.json()["source"], "default")
        reset_taxonomy_ids = {
            option["id"]
            for category in reset.json()["taxonomy"]["scope"]["scene"]
            for option in category["options"]
        }
        self.assertNotIn("style_test_custom", reset_taxonomy_ids)

    def test_taxonomy_editor_blocks_removing_safety_ids(self):
        data = self._taxonomy_from_api()
        taxonomy = data["taxonomy"]
        age_category = next(category for category in taxonomy["scope"]["character"] if category["id"] == "age_presentation")
        age_category["options"] = [option for option in age_category["options"] if option["id"] != "age_child"]
        response = self.put_json("/api/taxonomy/", taxonomy)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("age_child", response.json()["error"])

    def test_custom_taxonomy_cannot_bypass_hard_safety_rule(self):
        data = self._taxonomy_from_api()
        taxonomy = data["taxonomy"]
        distinctive = next(category for category in taxonomy["scope"]["character"] if category["id"] == "distinctive")
        distinctive["options"].append(
            {
                "id": "custom_child_presentation",
                "label": {"es": "Presentación infantil", "en": "Child presentation"},
                "tags": ["child"],
                "nl": "a child",
            }
        )
        response = self.put_json("/api/taxonomy/", taxonomy)
        self.assertEqual(response.status_code, 200, response.content)
        project = new_project("Custom safety")
        project["content_mode"] = "nsfw"
        project["content_rating"] = "explicit"
        project["characters"] = [
            {
                "id": "c1",
                "name": "Adult metadata",
                "gender": "female",
                "age_class": "adult",
                "options": ["custom_child_presentation"],
            }
        ]
        compiled = compile_project(project)
        self.assertTrue(compiled["blocked"], compiled["diagnostics"])
        self.assertIn("minor_presentation", {item["code"] for item in compiled["diagnostics"]})

    def test_taxonomy_history_snapshots_diff_and_restore(self):
        data = self._taxonomy_from_api()
        base = json.loads(json.dumps(data["taxonomy"]))

        first = json.loads(json.dumps(base))
        first["scope"]["scene"][0]["options"].append(
            {"id": "quality_test", "label": {"es": "Prueba", "en": "Test"}, "tags": ["test tag"], "nl": "test"}
        )
        saved_first = self.put_json("/api/taxonomy/", first)
        self.assertEqual(saved_first.status_code, 200, saved_first.content)
        first_history = self.client.get("/api/taxonomy/history/").json()["snapshots"]
        self.assertTrue(first_history)
        self.assertTrue(first_history[0]["options"])

        second = json.loads(json.dumps(first))
        second["scope"]["scene"][1]["options"] = second["scope"]["scene"][1]["options"][1:]
        second["scope"]["scene"][0]["options"].append(
            {"id": "quality_test2", "label": {"es": "Prueba 2", "en": "Test 2"}, "tags": [], "nl": ""}
        )
        saved_second = self.put_json("/api/taxonomy/", second)
        self.assertEqual(saved_second.status_code, 200, saved_second.content)

        history = self.client.get("/api/taxonomy/history/").json()
        self.assertTrue(history["ok"])
        self.assertTrue(history["snapshots"])
        snapshot_id = history["snapshots"][0]["id"]
        detail = self.client.get(f"/api/taxonomy/history/{snapshot_id}/").json()
        self.assertEqual(detail["ok"], True)
        added = {item["id"] for item in detail["diff"]["added_options"]}
        removed = {item["id"] for item in detail["diff"]["removed_options"]}
        self.assertIn("quality_test2", added)
        self.assertIn("detail_minimal", removed)

        restored = self.post_json(f"/api/taxonomy/history/{snapshot_id}/restore/", {})
        self.assertEqual(restored.status_code, 200, restored.content)
        taxonomy = restored.json()["taxonomy"]
        scene_ids = {option["id"] for category in taxonomy["scope"]["scene"] for option in category["options"]}
        self.assertIn("quality_test", scene_ids)
        self.assertNotIn("quality_test2", scene_ids)
        self.assertIn("detail_minimal", scene_ids)

        missing = self.post_json("/api/taxonomy/history/does-not-exist/restore/", {})
        self.assertEqual(missing.status_code, 404)
        missing_detail = self.client.get("/api/taxonomy/history/does-not-exist/")
        self.assertEqual(missing_detail.status_code, 404)

    def test_taxonomy_history_respects_limit(self):
        data = self._taxonomy_from_api()
        base = json.loads(json.dumps(data["taxonomy"]))
        with patch("studio.services.taxonomy.HISTORY_LIMIT", 3):
            for index in range(5):
                variant = json.loads(json.dumps(base))
                variant["scope"]["scene"][0]["options"].append(
                    {"id": f"quality_extra_{index}", "label": {"es": "X", "en": "X"}, "tags": [], "nl": ""}
                )
                save_taxonomy(variant)
            self.assertLessEqual(len(taxonomy_history()), 3)

    def test_settings_page_renders_taxonomy_tree_and_history(self):
        response = self.client.get("/settings/")
        self.assertEqual(response.status_code, 200, response.content)
        content = response.content.decode("utf-8")
        self.assertIn('id="taxonomy-tree"', content)
        self.assertIn('id="taxonomy-history"', content)
        self.assertIn('id="save-taxonomy-visual"', content)
        self.assertIn('id="taxonomy-import-file"', content)

    def test_taxonomy_preview_returns_diff_without_saving(self):
        data = self._taxonomy_from_api()
        current = json.loads(json.dumps(data["taxonomy"]))
        candidate = json.loads(json.dumps(current))
        candidate["scope"]["scene"][0]["options"].append(
            {"id": "quality_imported", "label": {"es": "Importada", "en": "Imported"}, "tags": ["imported"], "nl": "imported"}
        )
        preview = self.post_json("/api/taxonomy/preview/", candidate)
        self.assertEqual(preview.status_code, 200, preview.content)
        payload = preview.json()
        self.assertIn("quality_imported", {item["id"] for item in payload["diff"]["added_options"]})
        self.assertIn(
            "quality_imported",
            {option["id"] for category in payload["taxonomy"]["scope"]["scene"] for option in category["options"]},
        )
        after = self._taxonomy_from_api()
        self.assertNotIn(
            "quality_imported",
            {option["id"] for category in after["taxonomy"]["scope"]["scene"] for option in category["options"]},
        )
        self.assertEqual(after["source"], "default")
        bad = json.loads(json.dumps(current))
        age_category = next(category for category in bad["scope"]["character"] if category["id"] == "age_presentation")
        age_category["options"] = [option for option in age_category["options"] if option["id"] != "age_child"]
        rejected = self.post_json("/api/taxonomy/preview/", bad)
        self.assertEqual(rejected.status_code, 400)
        self.assertIn("age_child", rejected.json()["error"])


class GuideBackendTests(StudioTestBase):
    def _depth_model(self):
        (Path(settings.STUDIO_CONFIG_DIR) / "depth_model.onnx").write_bytes(b"fake-depth-model")

    def test_availability_when_extras_present_and_depth_model_missing(self):
        from .services import guides

        with patch("studio.services.guides._module_available", return_value=True), patch(
            "studio.services.guides._mediapipe_legacy_pose", return_value=True
        ):
            by_kind = {item["kind"]: item for item in guides.guide_availability()["guides"]}
        self.assertFalse(by_kind["depth"]["available"])
        self.assertIn("modelo ONNX de profundidad", by_kind["depth"]["reason"])
        self.assertTrue(by_kind["pose"]["available"])
        self.assertEqual(by_kind["pose"]["reason"], "")
        self._depth_model()
        with patch("studio.services.guides._module_available", return_value=True), patch(
            "studio.services.guides._mediapipe_legacy_pose", return_value=True
        ):
            by_kind = {item["kind"]: item for item in guides.guide_availability()["guides"]}
        self.assertTrue(by_kind["depth"]["available"])
        self.assertEqual(by_kind["depth"]["reason"], "")

    def test_build_guide_runs_worker_for_depth_and_pose(self):
        from .services import guides

        self._depth_model()
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), (90, 120, 150)).save(buffer, format="PNG")
        image_bytes = buffer.getvalue()
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            output_path = command[command.index("--output") + 1]
            Path(output_path).write_bytes(b"fake-png-bytes")
            return Mock(returncode=0, stdout='{"ok": true}', stderr="")

        with patch("studio.services.guides._module_available", return_value=True), patch(
            "studio.services.guides._mediapipe_legacy_pose", return_value=True
        ), patch(
            "studio.services.guides.subprocess.run", side_effect=fake_run
        ):
            depth_bytes, mime = guides.build_guide("depth", image_bytes)
            pose_bytes, pose_mime = guides.build_guide("pose", image_bytes)
        self.assertEqual(depth_bytes, b"fake-png-bytes")
        self.assertEqual(mime, "image/png")
        self.assertEqual(pose_bytes, b"fake-png-bytes")
        self.assertEqual(pose_mime, "image/png")
        self.assertEqual(calls[0][2], "studio_guide")
        self.assertEqual(calls[0][calls[0].index("--kind") + 1], "depth")
        self.assertEqual(calls[1][calls[1].index("--kind") + 1], "pose")
        for command in calls:
            input_path = command[command.index("--image") + 1]
            output_path = command[command.index("--output") + 1]
            self.assertFalse(Path(input_path).exists())
            self.assertFalse(Path(output_path).exists())

    def test_build_guide_reports_worker_error(self):
        from .services import guides

        self._depth_model()
        with patch("studio.services.guides._module_available", return_value=True), patch(
            "studio.services.guides._mediapipe_legacy_pose", return_value=True
        ), patch(
            "studio.services.guides.subprocess.run",
            return_value=Mock(returncode=1, stdout="", stderr="CommandError: No se detectó una pose humana en la imagen.\n"),
        ):
            with self.assertRaises(ValueError) as context:
                guides.build_guide("pose", b"img")
        self.assertIn("pose humana", str(context.exception))

    def test_pose_onnx_backend_detection(self):
        from .services import guides

        base = Path(settings.STUDIO_CONFIG_DIR)
        (base / "pose_model.onnx").write_bytes(b"fake-pose")
        with patch("studio.services.guides._module_available", side_effect=lambda name: name in {"onnxruntime", "numpy"}):
            by_kind = {item["kind"]: item for item in guides.guide_availability()["guides"]}
        self.assertTrue(by_kind["pose"]["available"])
        self.assertEqual(by_kind["pose"]["backend"], "onnx")
        (base / "pose_model.onnx").unlink()
        with patch("studio.services.guides._module_available", side_effect=lambda name: name in {"onnxruntime", "numpy"}):
            by_kind = {item["kind"]: item for item in guides.guide_availability()["guides"]}
        self.assertFalse(by_kind["pose"]["available"])
        self.assertIn("requirements-extra.txt", by_kind["pose"]["reason"])
        with patch("studio.services.guides._module_available", side_effect=lambda name: name in {"mediapipe", "numpy"}), patch(
            "studio.services.guides._mediapipe_legacy_pose", return_value=True
        ):
            by_kind = {item["kind"]: item for item in guides.guide_availability()["guides"]}
        self.assertTrue(by_kind["pose"]["available"])
        self.assertEqual(by_kind["pose"]["backend"], "mediapipe")

    def test_mediapipe_tasks_requires_task_model_when_no_legacy_solutions(self):
        from .services import guides

        base = Path(settings.STUDIO_CONFIG_DIR)
        task_model = base / "pose_landmarker.task"
        task_model.write_bytes(b"task")
        modules = lambda name: name in {"mediapipe", "numpy"}
        with patch("studio.services.guides._module_available", side_effect=modules), patch(
            "studio.services.guides._mediapipe_legacy_pose", return_value=False
        ):
            available = {item["kind"]: item for item in guides.guide_availability()["guides"]}
        self.assertTrue(available["pose"]["available"])
        self.assertEqual(available["pose"]["backend"], "mediapipe")
        self.assertIn("pose_landmarker.task", available["pose"]["mediapipe_model_path"])
        task_model.unlink()
        with patch("studio.services.guides._module_available", side_effect=modules), patch(
            "studio.services.guides._mediapipe_legacy_pose", return_value=False
        ):
            unavailable = {item["kind"]: item for item in guides.guide_availability()["guides"]}
        self.assertFalse(unavailable["pose"]["available"])
        self.assertIn("pose_landmarker.task", unavailable["pose"]["reason"])

    def test_run_depth_maps_values_to_grayscale_image(self):
        from .services import guides_runtime

        self._depth_model()
        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (128, 128, 128)).save(buffer, format="PNG")

        class FakeArray:
            def __init__(self, data):
                self._data = list(data)

            def reshape(self, *shape):
                return self

            def tolist(self):
                return list(self._data)

        class FakeNumpy:
            float32 = float

            def asarray(self, value, dtype=None):
                return FakeArray(value)

        class FakeSession:
            def __init__(self, path, providers=None):
                self.path = path

            def get_inputs(self):
                return [Mock(name="pixels")]

            def run(self, output_names, feed):
                return [[index / 63.0 for index in range(64)]]

        fake_ort = types.SimpleNamespace(InferenceSession=FakeSession)
        with patch.dict(sys.modules, {"numpy": FakeNumpy(), "onnxruntime": fake_ort}):
            png = guides_runtime.run_depth(buffer.getvalue(), size=8)
        with Image.open(io.BytesIO(png)) as result:
            self.assertEqual(result.size, (4, 4))
            self.assertEqual(result.mode, "L")

    def test_studio_guide_check_command(self):
        from io import StringIO

        output = StringIO()
        call_command("studio_guide", "--check", stdout=output)
        payload = json.loads(output.getvalue())
        self.assertIn("guides", payload)
        self.assertEqual([item["kind"] for item in payload["guides"]], ["edges", "depth", "pose"])


class TaggerBackendTests(StudioTestBase):
    def _install_fake_model(self):
        base = Path(settings.STUDIO_CONFIG_DIR)
        (base / "tagger_model.onnx").write_bytes(b"fake-onnx-model")
        (base / "tagger_labels.txt").write_text("smile\nblue_sky\n", encoding="utf-8")

    def test_label_file_formats(self):
        from .services.tagger import load_labels

        base = Path(settings.STUDIO_CONFIG_DIR)
        csv_path = base / "labels.csv"
        csv_path.write_text("tag_id,name,category,count\n0,1girl,0,5000\n1,long_hair,0,3000\n", encoding="utf-8")
        self.assertEqual([item["name"] for item in load_labels(csv_path)], ["1girl", "long_hair"])
        json_path = base / "labels.json"
        json_path.write_text(json.dumps([{"name": "smile", "category": "0"}, "blue_sky"]), encoding="utf-8")
        labels = load_labels(json_path)
        self.assertEqual([item["name"] for item in labels], ["smile", "blue_sky"])
        self.assertEqual(labels[0]["category"], "0")
        txt_path = base / "labels.txt"
        txt_path.write_text("# comment\nsolo\nblue_sky\n", encoding="utf-8")
        self.assertEqual([item["name"] for item in load_labels(txt_path)], ["solo", "blue_sky"])
        with self.assertRaises(ValueError):
            load_labels(base / "missing.csv")

    def test_image_input_values_shape_and_normalization(self):
        from .services.tagger import image_input_values

        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (128, 128, 128)).save(buffer, format="PNG")
        values = image_input_values(buffer.getvalue(), size=8)
        self.assertEqual(len(values), 3 * 8 * 8)
        expected_r = ((128 / 255.0) - 0.485) / 0.229
        expected_g = ((128 / 255.0) - 0.456) / 0.224
        expected_b = ((128 / 255.0) - 0.406) / 0.225
        self.assertAlmostEqual(values[0], expected_r, places=5)
        self.assertAlmostEqual(values[64], expected_g, places=5)
        self.assertAlmostEqual(values[128], expected_b, places=5)
        self.assertEqual(values[:64], [expected_r] * 64)

    def test_tagger_input_values_pads_white_and_uses_bgr(self):
        from .services.tagger import tagger_input_values

        buffer = io.BytesIO()
        Image.new("RGB", (4, 2), (0, 0, 255)).save(buffer, format="PNG")
        values = tagger_input_values(buffer.getvalue(), size=8)
        self.assertEqual(len(values), 8 * 8 * 3)
        self.assertEqual(values[0:3], [255.0, 255.0, 255.0])
        self.assertEqual(values[(2 * 8) * 3 : (2 * 8) * 3 + 3], [255.0, 0.0, 0.0])
        self.assertEqual(values[(7 * 8) * 3 : (7 * 8) * 3 + 3], [255.0, 255.0, 255.0])

    def test_availability_requires_model_labels_and_onnxruntime(self):
        from .services import tagger

        base = Path(settings.STUDIO_CONFIG_DIR)
        (base / "tagger_model.onnx").write_bytes(b"fake")
        with patch("studio.services.tagger._onnx_available", return_value=True):
            missing = tagger.tagger_availability()
        self.assertFalse(missing["available"])
        self.assertIn("etiquetas", missing["reason"])
        self.assertFalse(missing["labels_present"])
        self._install_fake_model()
        with patch("studio.services.tagger._onnx_available", return_value=False):
            unavailable = tagger.tagger_availability()
        self.assertFalse(unavailable["available"])
        self.assertIn("onnxruntime", unavailable["reason"])
        self.assertTrue(unavailable["labels_present"])
        with patch("studio.services.tagger._onnx_available", return_value=True):
            available = tagger.tagger_availability()
        self.assertTrue(available["available"])
        self.assertEqual(available["reason"], "")

    def test_availability_rejects_unknown_preprocess_profile(self):
        from .services import tagger

        self._install_fake_model()
        labels_path = Path(settings.STUDIO_CONFIG_DIR) / "tagger_labels.json"
        labels_path.write_text(
            json.dumps({"profile": {"preprocess": "unknown"}, "labels": [{"name": "smile"}]}),
            encoding="utf-8",
        )
        with patch("studio.services.tagger._onnx_available", return_value=True):
            availability = tagger.tagger_availability()
        self.assertFalse(availability["available"])
        self.assertIn("preprocesado", availability["reason"])

    def test_analyze_tags_omits_threshold_to_use_worker_profile(self):
        from .services import tagger

        self._install_fake_model()
        with patch("studio.services.tagger._onnx_available", return_value=True), patch(
            "studio.services.tagger.subprocess.run"
        ) as fake_run:
            fake_run.return_value = Mock(
                returncode=0,
                stdout='{"tags": ["smile"], "details": []}',
                stderr="",
            )
            tagger.analyze_tags(b"image")
        command = fake_run.call_args.args[0]
        self.assertNotIn("--threshold", command)
        self.assertEqual(command[command.index("--limit") + 1], "50")

    def test_analyze_tags_runs_worker_subprocess(self):
        from .services import tagger

        self._install_fake_model()
        with patch("studio.services.tagger._onnx_available", return_value=True), patch(
            "studio.services.tagger.subprocess.run"
        ) as fake_run:
            fake_run.return_value = Mock(
                returncode=0,
                stdout='{"tags": ["smile"], "details": [{"name": "smile", "score": 0.9}]}',
                stderr="",
            )
            result = tagger.analyze_tags(b"image-bytes", threshold=0.4, limit=10)
        self.assertEqual(result["tags"], ["smile"])
        command = fake_run.call_args.args[0]
        self.assertEqual(command[1], str(Path(settings.BASE_DIR) / "manage.py"))
        self.assertEqual(command[2], "studio_tagger")
        self.assertEqual(command[command.index("--threshold") + 1], "0.4")
        self.assertEqual(command[command.index("--limit") + 1], "10")
        image_path = command[command.index("--image") + 1]
        self.assertFalse(Path(image_path).exists())

    def test_analyze_tags_reports_worker_failures(self):
        from .services import tagger

        self._install_fake_model()
        with patch("studio.services.tagger._onnx_available", return_value=True), patch(
            "studio.services.tagger.subprocess.run"
        ) as fake_run:
            fake_run.return_value = Mock(returncode=1, stdout="", stderr="CommandError: Falta el modelo\n")
            with self.assertRaises(ValueError) as context:
                tagger.analyze_tags(b"image")
            self.assertIn("Falta el modelo", str(context.exception))
            fake_run.side_effect = subprocess.TimeoutExpired(cmd="studio_tagger", timeout=300)
            with self.assertRaises(ValueError) as timeout_context:
                tagger.analyze_tags(b"image")
            self.assertIn("demasiado", str(timeout_context.exception))

    def test_run_onnx_inference_maps_scores_and_threshold(self):
        from .services import tagger

        self._install_fake_model()
        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (128, 128, 128)).save(buffer, format="PNG")

        class FakeArray:
            def __init__(self, data):
                self._data = list(data)
                self.size = len(self._data)

            def reshape(self, *shape):
                self.size = len(self._data)
                return self

            def __len__(self):
                return len(self._data)

            def __getitem__(self, index):
                return self._data[index]

        class FakeNumpy:
            float32 = float

            def asarray(self, value, dtype=None):
                return FakeArray(value)

        class FakeSession:
            def __init__(self, path, providers=None):
                self.path = path

            def get_inputs(self):
                return [Mock(name="pixels")]

            def run(self, output_names, feed):
                return [[0.9, 0.2]]

        fake_ort = types.SimpleNamespace(InferenceSession=FakeSession)
        with patch("studio.services.tagger._onnx_available", return_value=True), patch.dict(
            sys.modules, {"numpy": FakeNumpy(), "onnxruntime": fake_ort}
        ):
            result = tagger.run_onnx_inference(buffer.getvalue(), threshold=0.5)
        self.assertEqual(result["tags"], ["smile"])
        self.assertEqual(result["details"][0]["score"], 0.9)
        self.assertEqual(result["labels"], 2)

    def test_label_profile_and_category_metadata(self):
        from .services.tagger import load_label_profile, load_labels

        base = Path(settings.STUDIO_CONFIG_DIR)
        labels_path = base / "profile_labels.json"
        labels_path.write_text(
            json.dumps(
                {
                    "profile": {"preprocess": "pixai", "thresholds": {"general": 0.2}, "default_threshold": 0.4},
                    "labels": [
                        {"name": "cat", "category": "general"},
                        {"name": "general", "category": "9"},
                        {"name": "style", "category": "style", "threshold": 0.1},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        labels = load_labels(labels_path)
        self.assertEqual(labels[0]["category_label"], "general")
        self.assertEqual(labels[1]["category_label"], "rating")
        self.assertEqual(labels[2]["threshold"], 0.1)
        profile = load_label_profile(labels_path)
        self.assertEqual(profile["preprocess"], "pixai")
        self.assertEqual(profile["thresholds"], {"general": 0.2})
        self.assertEqual(profile["default_threshold"], 0.4)
        bad = base / "bad_profile.json"
        bad.write_text(json.dumps({"profile": {"preprocess": "unknown"}, "labels": ["smile"]}), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_label_profile(bad)

    def test_tagger_input_values_profiles(self):
        from .services.tagger import tagger_input_values

        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (255, 0, 0)).save(buffer, format="PNG")
        timm = tagger_input_values(buffer.getvalue(), size=8, preprocess="timm_bgr")
        self.assertEqual(len(timm), 8 * 8 * 3)
        self.assertEqual(timm[:3], [-1.0, -1.0, 1.0])
        buffer = io.BytesIO()
        Image.new("RGB", (8, 4), (255, 0, 0)).save(buffer, format="PNG")
        pixai = tagger_input_values(buffer.getvalue(), size=8, preprocess="pixai")
        self.assertEqual(len(pixai), 8 * 8 * 3)
        self.assertEqual(pixai[:3], [-1.0, -1.0, -1.0])
        self.assertEqual(pixai[(2 * 8) * 3 : (2 * 8) * 3 + 3], [1.0, -1.0, -1.0])
        with self.assertRaises(ValueError):
            tagger_input_values(buffer.getvalue(), size=8, preprocess="desconocido")

    def test_run_onnx_inference_uses_profile_thresholds_and_excludes_ratings(self):
        from .services import tagger

        self._install_fake_model()
        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (128, 128, 128)).save(buffer, format="PNG")
        labels_path = Path(settings.STUDIO_CONFIG_DIR) / "tagger_labels.json"
        labels_path.write_text(
            json.dumps(
                {
                    "profile": {"preprocess": "pixai", "thresholds": {"general": 0.2}},
                    "labels": [
                        {"name": "general", "category": "9"},
                        {"name": "cat", "category": "general"},
                        {"name": "dog", "category": "general", "threshold": 0.8},
                        {"name": "style", "category": "style"},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        class FakeArray:
            def __init__(self, data):
                self._data = list(data)
                self.size = len(self._data)

            def reshape(self, *shape):
                return self

            def __len__(self):
                return len(self._data)

            def __getitem__(self, index):
                return self._data[index]

        class FakeNumpy:
            float32 = float

            def asarray(self, value, dtype=None):
                return FakeArray(value)

        class FakeSession:
            def __init__(self, path, providers=None):
                self.path = path

            def get_inputs(self):
                return [Mock(name="pixels")]

            def run(self, output_names, feed):
                return [[0.95, 0.6, 0.7, 0.4]]

            def get_providers(self):
                return ["CPUExecutionProvider"]

        fake_ort = types.SimpleNamespace(InferenceSession=FakeSession)
        with patch("studio.services.tagger._onnx_available", return_value=True), patch(
            "studio.services.tagger._labels_path", return_value=labels_path
        ), patch.dict(sys.modules, {"numpy": FakeNumpy(), "onnxruntime": fake_ort}):
            result = tagger.run_onnx_inference(buffer.getvalue(), limit=10)
        self.assertEqual(result["tags"], ["cat", "style"])
        self.assertEqual(result["ratings"][0]["name"], "general")
        self.assertEqual(result["threshold_mode"], "profile")
        self.assertEqual(result["preprocess"], "pixai")
        self.assertEqual(result["details"][0]["threshold"], 0.2)
        self.assertNotIn("general", result["tags"])

    def test_run_onnx_inference_reads_nchw_spatial_dimensions(self):
        from .services import tagger

        self._install_fake_model()
        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (128, 128, 128)).save(buffer, format="PNG")

        class FakeArray:
            def __init__(self, data):
                self._data = list(data)
                self.size = len(self._data)

            def reshape(self, *shape):
                return self

            def transpose(self, *axes):
                return self

            def __getitem__(self, index):
                return self._data[index]

        class FakeNumpy:
            float32 = float

            def asarray(self, value, dtype=None):
                return FakeArray(value)

        class FakeSession:
            def __init__(self, path, providers=None):
                self.path = path

            def get_inputs(self):
                return [Mock(name="pixels", shape=[1, 3, 16, 16])]

            def run(self, output_names, feed):
                return [[0.9, 0.2]]

            def get_providers(self):
                return ["CPUExecutionProvider"]

        fake_ort = types.SimpleNamespace(InferenceSession=FakeSession)
        with patch("studio.services.tagger._onnx_available", return_value=True), patch.dict(
            sys.modules, {"numpy": FakeNumpy(), "onnxruntime": fake_ort}
        ):
            result = tagger.run_onnx_inference(buffer.getvalue(), threshold=0.5)
        self.assertEqual(result["tags"], ["smile"])
        self.assertEqual(result["input_layout"], "NCHW")

    def test_script_label_builders(self):
        import importlib.util

        def load_script(name: str):
            path = Path(settings.BASE_DIR) / "scripts" / name
            spec = importlib.util.spec_from_file_location(f"studio_script_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module

        pixai = load_script("prepare_pixai_tagger.py")
        labels = pixai.build_labels(
            {
                "tags": ["solo", "1girl", "rating:g", "rating:s"],
                "tags_split": [["general", 2], ["rating", 2]],
                "category_best_threshold": {"general": 0.17, "rating": 0.41},
            }
        )
        self.assertEqual([item["name"] for item in labels], ["solo", "1girl", "rating:g", "rating:s"])
        self.assertEqual([item["category"] for item in labels], ["general", "general", "rating", "rating"])
        self.assertEqual(labels[0]["threshold"], 0.17)
        self.assertEqual(labels[2]["threshold"], 0.41)
        with self.assertRaises(ValueError):
            pixai.build_labels({"tags": ["a"], "tags_split": [["general", 2]]})

        timm_script = load_script("convert_timm_tagger.py")
        base = Path(settings.STUDIO_CONFIG_DIR)
        csv_path = base / "conversion_tags.csv"
        csv_path.write_text("tag_id,name,category,count\n1,smile,0,10\n2,solo,0,8\n3,general,9,7\n", encoding="utf-8")
        converted = timm_script.read_labels(csv_path)
        self.assertEqual([item["name"] for item in converted], ["smile", "solo", "general"])
        self.assertEqual(converted[2]["category_label"], "rating")
        self.assertEqual(converted[0]["count"], 10)

    def test_studio_tagger_models_command_lists_requested_repos(self):
        from io import StringIO

        output = StringIO()
        call_command("studio_tagger", "--models", stdout=output)
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["ok"])
        repos = {item["repo"] for item in payload["models"]}
        self.assertIn("SmilingWolf/wd-eva02-large-tagger-v3", repos)
        self.assertIn("SmilingWolf/wd-vit-large-tagger-v3", repos)
        self.assertIn("ashen-sensored/wd-eva02-tagger-2026-canary", repos)
        self.assertIn("pixai-labs/pixai-tagger-v1.0", repos)
        by_repo = {item["repo"]: item for item in payload["models"]}
        for repo in (
            "SmilingWolf/wd-eva02-large-tagger-v3",
            "SmilingWolf/wd-vit-large-tagger-v3",
            "ashen-sensored/wd-eva02-tagger-2026-canary",
            "pixai-labs/pixai-tagger-v1.0",
        ):
            self.assertTrue(by_repo[repo]["validated"], repo)
        self.assertEqual(by_repo["ashen-sensored/wd-eva02-tagger-2026-canary"]["preprocess"], "timm_bgr")
        self.assertEqual(by_repo["pixai-labs/pixai-tagger-v1.0"]["preprocess"], "pixai")
        self.assertIn("wd14", payload["preprocess_profiles"])
        self.assertIn("pixai", payload["preprocess_profiles"])

    def test_studio_tagger_check_command(self):
        from io import StringIO

        self._install_fake_model()
        output = StringIO()
        with patch("studio.services.tagger._onnx_available", return_value=True):
            call_command("studio_tagger", "--check", stdout=output)
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["available"])

    def test_tagger_endpoint_uses_worker_result(self):
        self._install_fake_model()
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), (120, 100, 80)).save(buffer, format="PNG")
        uploaded = SimpleUploadedFile("reference.png", buffer.getvalue(), content_type="image/png")
        with patch("studio.services.tagger._onnx_available", return_value=True), patch(
            "studio.api_views.analyze_tags", return_value={"tags": ["smile"], "details": []}
        ):
            response = self.client.post("/api/reference/tagger/", {"image": uploaded})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["tags"], ["smile"])


class ReferenceAnalysisTests(StudioTestBase):
    def _gradient_image(self) -> bytes:
        image = Image.new("RGB", (240, 320))
        pixels = image.load()
        for y in range(320):
            for x in range(240):
                pixels[x, y] = (int(80 + 150 * x / 240), int(50 + 80 * y / 320), int(20 + 40 * y / 320))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def test_reference_page_and_local_analysis(self):
        page = self.client.get("/reference/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "reference-file")
        self.assertContains(page, "reference-preview-stage")
        self.assertContains(page, "guide-edges")
        self.assertContains(page, "reference-guide-overlay")
        self.assertContains(page, "tagger-local")
        self.assertContains(page, "Descifrado avanzado")
        self.assertContains(page, 'id="reference-diagnosis-hint"')
        uploaded = SimpleUploadedFile("reference.png", self._gradient_image(), content_type="image/png")
        response = self.client.post("/api/reference/analyze/", {"image": uploaded, "use_external": "0"})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertFalse(data["semantic"]["requested"])
        self.assertEqual(data["heuristics"]["metrics"]["width"], 240)
        self.assertEqual(data["heuristics"]["metrics"]["orientation"], "portrait")
        self.assertIn("pal_warm", {item["option_id"] for item in data["heuristics"]["suggestions"]})

    def _shapes_image(self) -> bytes:
        image = Image.new("RGB", (200, 100), (255, 255, 255))
        pixels = image.load()
        for y in range(30, 70):
            for x in range(60, 140):
                pixels[x, y] = (0, 0, 0)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def test_edge_map_guide_is_deterministic_png(self):
        from .services.guides import build_edge_map

        payload = self._shapes_image()
        first = build_edge_map(payload)
        second = build_edge_map(payload)
        self.assertEqual(first, second)
        image = Image.open(io.BytesIO(first))
        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.size, (200, 100))
        values = set(image.convert("L").getdata())
        self.assertGreater(len(values), 1)  # edges present, background black
        self.assertIn(255, values)

    def test_guide_availability_reports_optional_kinds(self):
        from .services.guides import guide_availability

        availability = guide_availability()
        by_kind = {item["kind"]: item for item in availability["guides"]}
        self.assertTrue(by_kind["edges"]["available"])
        self.assertFalse(by_kind["depth"]["available"])
        self.assertFalse(by_kind["pose"]["available"])
        self.assertIn("requirements-extra.txt", by_kind["depth"]["reason"])

    def test_local_tagger_reports_availability_and_rejects_without_extras(self):
        with patch("studio.services.tagger._onnx_available", return_value=False):
            availability = self.client.get("/api/reference/tagger/availability/")
            self.assertEqual(availability.status_code, 200, availability.content)
            payload = availability.json()
            self.assertTrue(payload["ok"])
            self.assertFalse(payload["available"])
            self.assertIn("requirements-extra.txt", payload["reason"])
            uploaded = SimpleUploadedFile("reference.png", self._gradient_image(), content_type="image/png")
            response = self.client.post("/api/reference/tagger/", {"image": uploaded})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "tagger_unavailable")

    def test_guides_api_edges_and_unavailable_kinds(self):
        uploaded = SimpleUploadedFile("reference.png", self._shapes_image(), content_type="image/png")
        response = self.client.post("/api/reference/guides/", {"image": uploaded, "kind": "edges"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Content-Type"], "image/png")
        Image.open(io.BytesIO(response.content)).verify()
        uploaded2 = SimpleUploadedFile("reference.png", self._gradient_image(), content_type="image/png")
        depth = self.client.post("/api/reference/guides/", {"image": uploaded2, "kind": "depth"})
        self.assertEqual(depth.status_code, 400)
        self.assertEqual(depth.json()["code"], "guide_unavailable")
        uploaded3 = SimpleUploadedFile("reference.png", self._gradient_image(), content_type="image/png")
        unknown = self.client.post("/api/reference/guides/", {"image": uploaded3, "kind": "bogus"})
        self.assertEqual(unknown.status_code, 400)
        self.assertEqual(unknown.json()["code"], "guide_unavailable")
        availability = self.client.get("/api/reference/guides/availability/")
        self.assertEqual(availability.status_code, 200)
        self.assertTrue(availability.json()["ok"])

    def test_reference_analyze_crop_changes_metrics(self):
        image = Image.new("RGB", (200, 100))
        pixels = image.load()
        for y in range(100):
            for x in range(200):
                pixels[x, y] = (255, 0, 0) if x < 150 else (0, 0, 255)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        payload = buffer.getvalue()
        full_upload = SimpleUploadedFile("half.png", payload, content_type="image/png")
        full = self.client.post("/api/reference/analyze/", {"image": full_upload, "use_external": "0"}).json()
        self.assertGreater(full["heuristics"]["metrics"]["warmth"], 0)
        self.assertIsNone(full["crop"])
        crop_upload = SimpleUploadedFile("half.png", payload, content_type="image/png")
        cropped = self.client.post(
            "/api/reference/analyze/",
            {"image": crop_upload, "use_external": "0", "crop": "0.75,0,0.25,1"},
        )
        self.assertEqual(cropped.status_code, 200, cropped.content)
        data = cropped.json()
        self.assertEqual(data["crop"]["pixel_box"], [150, 0, 200, 100])
        self.assertEqual(data["heuristics"]["metrics"]["width"], 50)
        self.assertLess(data["heuristics"]["metrics"]["warmth"], 0)

    def test_reference_analyze_invalid_crop_rejected(self):
        uploaded = SimpleUploadedFile("reference.png", self._gradient_image(), content_type="image/png")
        bad = self.client.post("/api/reference/analyze/", {"image": uploaded, "crop": "0.9,0,0.5,0.5"})
        self.assertEqual(bad.status_code, 400, bad.content)
        uploaded2 = SimpleUploadedFile("reference.png", self._gradient_image(), content_type="image/png")
        bad2 = self.client.post("/api/reference/analyze/", {"image": uploaded2, "crop": "a,b,c,d"})
        self.assertEqual(bad2.status_code, 400, bad2.content)

    def test_reference_external_adapter_and_taxonomy_mapping(self):
        save_settings(
            {
                "vision_endpoint": "http://vision.test/v1/chat/completions",
                "vision_model": "test-vlm",
            }
        )

        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "caption": "a woman with long blue hair in a forest at night, warm colors",
                                        "tags": ["blue hair", "forest", "night", "warm colors"],
                                    }
                                )
                            }
                        }
                    ]
                }

        uploaded = SimpleUploadedFile("reference.png", self._gradient_image(), content_type="image/png")
        with patch("studio.services.reference_analysis.requests.post", return_value=FakeResponse()) as post:
            response = self.client.post("/api/reference/analyze/", {"image": uploaded, "use_external": "1"})
            self.assertEqual(response.status_code, 200, response.content)
            data = response.json()
            self.assertTrue(data["semantic"]["requested"])
            self.assertEqual(data["semantic"]["caption"], "a woman with long blue hair in a forest at night, warm colors")
            self.assertIn("blue hair", data["semantic"]["tags"])
            suggested = {item["option_id"] for item in data["semantic"]["suggestions"]}
            self.assertIn("env_forest", suggested)
            self.assertIn("light_night", suggested)
            self.assertIn("pal_warm", suggested)
            self.assertTrue(post.called)
            request_body = post.call_args.kwargs["json"]
            self.assertEqual(request_body["model"], "test-vlm")
            image_url = request_body["messages"][1]["content"][1]["image_url"]["url"]
            self.assertTrue(image_url.startswith("data:image/png;base64,"))

    def test_reference_apply_adds_controls_and_raw_tags(self):
        project = self.create_project(title="Reference target")
        response = self.post_json(
            "/api/reference/apply/",
            {
                "project_id": project["id"],
                "option_ids": ["pal_warm", "light_night"],
                "raw_tags": ["blue hair", "forest", "blue hair"],
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        updated = response.json()["project"]
        self.assertIn("pal_warm", updated["scene"]["options"])
        self.assertIn("light_night", updated["scene"]["options"])
        self.assertIn("blue hair", updated["raw_positive"])
        self.assertEqual(response.json()["applied"]["raw_tags"], ["blue hair", "forest"])
        self.assertEqual(response.json()["applied"]["option_ids"], ["pal_warm", "light_night"])


class DescriptionEngineTests(StudioTestBase):
    @staticmethod
    def _fake_llm_response(payload: dict):
        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": json.dumps(payload)}}]}

        return FakeResponse()

    @staticmethod
    def _fake_ollama_response(payload: dict):
        class FakeResponse:
            status_code = 200

            def json(self):
                return {"message": {"role": "assistant", "content": json.dumps(payload)}, "done": True}

        return FakeResponse()

    def _llm_payload(self, **overrides) -> dict:
        payload = {
            "summary": "Un hombre con cabello blanco y túnica blanca.",
            "language": "es",
            "content_mode": "sfw",
            "characters": [
                {
                    "name": "Hombre",
                    "gender": "male",
                    "age_class": "adult",
                    "identity": "",
                    "hair": ["white hair"],
                    "eyes": ["blue eyes"],
                    "skin": [],
                    "body": [],
                    "face": [],
                    "makeup": [],
                    "clothing": ["white tunic"],
                    "accessories": [],
                    "pose": ["standing"],
                    "expression": [],
                    "activity": [],
                    "other": [],
                    "nudity": "none",
                    "sexual_activity": "none",
                }
            ],
            "scene": {
                "environment": ["white background"],
                "lighting": [],
                "camera": ["full body"],
                "style": [],
                "other": [],
            },
            "negative": ["duplicate", "signature"],
            "notes": ["nota de prueba"],
        }
        payload.update(overrides)
        return payload

    def test_local_description_compiles_structured_project(self):
        description = (
            "quiero un chico albino, que esté solo, de cabello blanco cabello largo, flequillos dividido de coletas doble, "
            "ojos azules sin maquillaje con una cruz como collar, cuerpo atlético y brazos gruesos, manos normales, "
            "una túnica blanca larga y ancha estilo jesucristo y capucha arriba con las manos juntas y mirando hacia abajo, "
            "en ángulo hacia arriba, cuerpo completo y descalzos y pies normales; y de frente, arrodillado, en fondo blanco y simple; "
            "evitando siempre duplicidad, que no haya malformaciones en su anatomía, manos ni pies, que no esté censurada, "
            "no tenga firmas ni nada, así"
        )
        response = self.post_json(
            "/api/describe/",
            {
                "description": description,
                "profile": "anima",
                "interface": "swarmui",
                "content_mode": "auto",
                "title": "Albino test",
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["engine"], "local")
        self.assertEqual(data["content_mode"], "sfw")
        self.assertFalse(data["compiled"]["blocked"])
        self.assertEqual(data["project"]["title"], "Albino test")
        self.assertEqual(data["project"]["profile"], "anima")
        self.assertEqual(data["project"]["interface"], "swarmui")
        positive = data["compiled"]["positive"]
        for tag in (
            "1boy",
            "solo",
            "white hair",
            "long hair",
            "twintails",
            "split bangs",
            "blue eyes",
            "albino",
            "thick arms",
            "no makeup",
            "white tunic",
            "long tunic",
            "loose tunic",
            "hood up",
            "cross necklace",
            "kneeling",
            "own hands together",
            "looking down",
            "barefoot",
            "white background",
            "simple background",
            "full body",
            "facing viewer",
            "from below",
        ):
            self.assertIn(tag, positive)
        negative = data["compiled"]["negative"]
        for tag in (
            "duplicate",
            "multiple views",
            "bad anatomy",
            "bad hands",
            "bad feet",
            "censored",
            "signature",
            "watermark",
            "text",
        ):
            self.assertIn(tag, negative)
        parts = [part.strip() for part in positive.split(",") if part.strip()]
        self.assertEqual(len(parts), len({part.casefold() for part in parts}))
        character = data["fields"]["characters"][0]
        self.assertEqual(character["gender"], "male")
        self.assertEqual(character["nudity"], "none")
        self.assertEqual(character["sexual_activity"], "none")
        self.assertEqual(character["age_class"], "unknown")
        self.assertNotIn("1boy", character["tags"])
        self.assertEqual(data["project"]["characters"][0]["raw_tags"].count("solo"), 1)
        self.assertNotIn("1boy", data["project"]["characters"][0]["raw_tags"])
        self.assertEqual(data["fields"]["notes"], [])
        self.assertEqual(data["summary"], "Descripción interpretada con el analizador local determinista.")

    def test_llm_description_uses_json_result_and_compiles(self):
        save_settings(
            {
                "llm_endpoint": "http://llm.test/v1/chat/completions",
                "llm_model": "stub-llm",
            }
        )
        description = "un hombre adulto con cabello blanco y una túnica blanca, de pie, fondo blanco"
        with patch(
            "studio.services.description_engine.requests.post",
            return_value=self._fake_llm_response(self._llm_payload()),
        ) as post:
            response = self.post_json(
                "/api/describe/",
                {
                    "description": description,
                    "profile": "anima",
                    "interface": "swarmui",
                    "content_mode": "auto",
                    "title": "LLM test",
                },
            )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["engine"], "llm")
        self.assertTrue(data["llm_used"])
        self.assertEqual(data["engine_source"], "description")
        self.assertEqual(data["content_mode"], "sfw")
        self.assertFalse(data["compiled"]["blocked"])
        self.assertEqual(data["project"]["title"], "LLM test")
        self.assertIn("white hair", data["compiled"]["positive"])
        self.assertIn("white tunic", data["compiled"]["positive"])
        self.assertIn("1boy", data["compiled"]["positive"])
        self.assertNotIn("duplicate", data["compiled"]["positive"])
        self.assertIn("duplicate", data["compiled"]["negative"])
        self.assertEqual(data["fields"]["notes"], ["nota de prueba"])
        self.assertEqual(post.call_count, 1)
        request_body = post.call_args.kwargs["json"]
        self.assertEqual(request_body["model"], "stub-llm")
        self.assertIn(description, request_body["messages"][1]["content"])
        self.assertIn("Return only valid JSON", request_body["messages"][0]["content"])

    def test_beach_description_does_not_infer_ocean_for_local_or_llm(self):
        local_response = self.post_json(
            "/api/describe/",
            {"description": "un paisaje de playa", "profile": "anima", "content_mode": "sfw"},
        )
        self.assertEqual(local_response.status_code, 200, local_response.content)
        local_data = local_response.json()
        self.assertEqual(local_data["engine"], "local")
        self.assertIn("beach", local_data["compiled"]["positive"])
        self.assertNotIn("ocean", local_data["compiled"]["positive"])

        save_settings(
            {
                "llm_endpoint": "http://llm.test/v1/chat/completions",
                "llm_model": "stub-llm",
            }
        )
        llm_payload = self._llm_payload(
            scene={"environment": ["beach"], "lighting": [], "camera": [], "style": [], "other": []}
        )
        with patch(
            "studio.services.description_engine.requests.post",
            return_value=self._fake_llm_response(llm_payload),
        ):
            llm_response = self.post_json(
                "/api/describe/",
                {
                    "description": "un hombre adulto en una playa",
                    "profile": "anima",
                    "content_mode": "sfw",
                },
            )
        self.assertEqual(llm_response.status_code, 200, llm_response.content)
        llm_data = llm_response.json()
        self.assertEqual(llm_data["engine"], "llm")
        self.assertIn("beach", llm_data["compiled"]["positive"])
        self.assertNotIn("ocean", llm_data["compiled"]["positive"])

    def test_native_ollama_endpoint_uses_mmap_and_merges_local_negatives(self):
        save_settings(
            {
                "llm_endpoint": "http://127.0.0.1:11434/api/chat",
                "llm_model": "qwen2.5:7b",
            }
        )
        description = (
            "un hombre adulto con cabello blanco y una túnica blanca, de pie, fondo blanco; "
            "brazos gruesos, solo, de frente, en ángulo hacia arriba, sin firmas, sin censura"
        )
        payload = self._llm_payload()
        payload["negative"] = ["negative duplicate", "negative censored"]
        with patch(
            "studio.services.description_engine.requests.post",
            return_value=self._fake_ollama_response(payload),
        ) as post:
            response = self.post_json(
                "/api/describe/",
                {"description": description, "content_mode": "auto"},
            )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["engine"], "llm")
        self.assertFalse(data["compiled"]["blocked"])
        self.assertIn("white hair", data["compiled"]["positive"])
        self.assertIn("thick arms", data["compiled"]["positive"])
        self.assertIn("solo", data["compiled"]["positive"])
        self.assertIn("facing viewer", data["compiled"]["positive"])
        self.assertIn("from below", data["compiled"]["positive"])
        self.assertTrue(any("completaron" in warning for warning in data["warnings"]))
        self.assertIn("signature", data["compiled"]["negative"])
        self.assertIn("censored", data["compiled"]["negative"])
        self.assertNotIn("negative duplicate", data["compiled"]["negative"])
        self.assertNotIn("negative censored", data["compiled"]["negative"])
        self.assertIn("duplicate", data["compiled"]["negative"])
        self.assertIn("NUNCA copies palabras en español", post.call_args.kwargs["json"]["messages"][0]["content"])
        request_body = post.call_args.kwargs["json"]
        self.assertEqual(post.call_args.args[0], "http://127.0.0.1:11434/api/chat")
        self.assertFalse(request_body["stream"])
        self.assertTrue(request_body["options"]["use_mmap"])
        self.assertEqual(request_body["options"]["num_predict"], 1600)
        self.assertNotIn("max_tokens", request_body)

    def test_llm_uses_vision_endpoint_as_configured_fallback(self):
        save_settings(
            {
                "vision_endpoint": "http://vision.test/v1/chat/completions",
                "vision_model": "test-vlm",
            }
        )
        with patch(
            "studio.services.description_engine.requests.post",
            return_value=self._fake_llm_response(self._llm_payload()),
        ) as post:
            response = self.post_json(
                "/api/describe/",
                {"description": "un hombre adulto con cabello blanco, de pie", "content_mode": "auto"},
            )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["engine"], "llm")
        self.assertEqual(data["engine_source"], "vision")
        self.assertEqual(post.call_args.args[0], "http://vision.test/v1/chat/completions")

    def test_llm_failure_falls_back_to_local_analyzer(self):
        save_settings(
            {
                "llm_endpoint": "http://llm.test/v1/chat/completions",
                "llm_model": "stub-llm",
            }
        )
        with patch(
            "studio.services.description_engine.requests.post",
            side_effect=requests.ConnectionError("sin conexión"),
        ):
            response = self.post_json(
                "/api/describe/",
                {"description": "un chico con cabello blanco y una túnica blanca, de pie", "content_mode": "auto"},
            )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["engine"], "local")
        self.assertFalse(data["llm_used"])
        self.assertTrue(any("No se pudo usar el LLM" in warning for warning in data["warnings"]))
        self.assertIn("white hair", data["compiled"]["positive"])

    def test_nsfw_requires_adult_confirmation_blocks_minors_and_sfw_strips(self):
        adult_description = "mujer adulta desnuda, de pie, fondo simple"
        refused = self.post_json(
            "/api/describe/",
            {"description": adult_description, "content_mode": "auto"},
        )
        self.assertEqual(refused.status_code, 400)
        self.assertIn("NSFW", refused.json()["error"])

        accepted = self.post_json(
            "/api/describe/",
            {"description": adult_description, "content_mode": "auto", "adult_confirmed": True},
        )
        self.assertEqual(accepted.status_code, 403)
        self.assertEqual(accepted.json()["code"], "nsfw_gate_required")
        self.ack_nsfw()
        accepted = self.post_json(
            "/api/describe/",
            {"description": adult_description, "content_mode": "auto", "adult_confirmed": True},
        )
        self.assertEqual(accepted.status_code, 200, accepted.content)
        data = accepted.json()
        self.assertEqual(data["content_mode"], "nsfw")
        self.assertIn("nude", data["compiled"]["positive"])
        self.assertEqual(data["fields"]["characters"][0]["age_class"], "adult")
        self.assertEqual(data["fields"]["characters"][0]["nudity"], "full")
        self.assertFalse(data["compiled"]["blocked"])

        minor = self.post_json(
            "/api/describe/",
            {"description": "niña desnuda, de pie, fondo simple", "content_mode": "auto", "adult_confirmed": True},
        )
        self.assertEqual(minor.status_code, 400)
        self.assertIn("menores", minor.json()["error"])

        sfw = self.post_json(
            "/api/describe/",
            {"description": adult_description, "content_mode": "sfw"},
        )
        self.assertEqual(sfw.status_code, 200, sfw.content)
        sfw_data = sfw.json()
        self.assertEqual(sfw_data["content_mode"], "sfw")
        self.assertNotIn("nude", sfw_data["compiled"]["positive"])
        self.assertTrue(sfw_data["warnings"])

    def test_llm_nsfw_output_with_minor_age_or_tags_is_rejected(self):
        save_settings(
            {
                "llm_endpoint": "http://llm.test/v1/chat/completions",
                "llm_model": "stub-llm",
            }
        )
        self.ack_nsfw()
        description = "un hombre adulto con cabello blanco y una túnica blanca, de pie, fondo blanco"
        adult_payload = self._llm_payload(content_mode="nsfw")
        adult_payload["characters"][0]["age_class"] = "unknown"
        adult_payload["characters"][0]["nudity"] = "full"
        adult_payload["characters"][0]["other"] = ["nude"]
        with patch(
            "studio.services.description_engine.requests.post",
            return_value=self._fake_llm_response(adult_payload),
        ):
            accepted = self.post_json(
                "/api/describe/",
                {"description": description, "content_mode": "auto", "adult_confirmed": True},
            )
        self.assertEqual(accepted.status_code, 200, accepted.content)
        accepted_data = accepted.json()
        self.assertEqual(accepted_data["content_mode"], "nsfw")
        self.assertEqual(accepted_data["fields"]["characters"][0]["age_class"], "adult")
        self.assertIn("nude", accepted_data["compiled"]["positive"])
        self.assertFalse(accepted_data["compiled"]["blocked"])

        minor_age_payload = self._llm_payload(content_mode="nsfw")
        minor_age_payload["characters"][0]["age_class"] = "minor"
        minor_age_payload["characters"][0]["nudity"] = "full"
        minor_age_payload["characters"][0]["other"] = ["nude"]
        with patch(
            "studio.services.description_engine.requests.post",
            return_value=self._fake_llm_response(minor_age_payload),
        ):
            response = self.post_json(
                "/api/describe/",
                {"description": description, "content_mode": "auto", "adult_confirmed": True},
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("menores", response.json()["error"])

        minor_tag_payload = self._llm_payload(content_mode="nsfw")
        minor_tag_payload["characters"][0]["nudity"] = "full"
        minor_tag_payload["characters"][0]["other"] = ["childlike", "nude"]
        with patch(
            "studio.services.description_engine.requests.post",
            return_value=self._fake_llm_response(minor_tag_payload),
        ):
            response = self.post_json(
                "/api/describe/",
                {"description": description, "content_mode": "auto", "adult_confirmed": True},
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("menores", response.json()["error"])

    def _upload_checkpoint(self, filename: str, name: str = "", content: bytes = b"fake-model") -> dict:
        upload = SimpleUploadedFile(filename, content, content_type="application/octet-stream")
        response = self.client.post(
            "/api/hub/upload/",
            {"file": upload, "asset_type": "checkpoint", "name": name},
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["asset"]

    def test_checkpoint_selects_recommended_profile_and_applies_overrides(self):
        asset = self._upload_checkpoint("NoobAI-XL 1.1.safetensors", "Mi NoobAI")
        response = self.post_json(
            "/api/describe/",
            {
                "description": "un chico albino con una túnica blanca, de pie, fondo blanco",
                "profile": "",
                "interface": "swarmui",
                "content_mode": "auto",
                "checkpoint": "Mi NoobAI",
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["project"]["profile"], "sdxl_noobai")
        self.assertEqual(data["project"]["recipe"]["checkpoint"], "Mi NoobAI")
        page = self.client.get("/describe/")
        self.assertContains(page, "Mi NoobAI")
        self.assertContains(page, "sdxl_noobai")

        override = self.put_json(
            f"/api/assets/{asset['id']}/profile/",
            {
                "profile_overrides": {
                    "quality_tags": ["checkpoint quality"],
                    "negative_defaults": ["checkpoint negative"],
                }
            },
        )
        self.assertEqual(override.status_code, 200, override.content)
        response = self.post_json(
            "/api/describe/",
            {
                "description": "un chico albino con una túnica blanca, de pie, fondo blanco",
                "profile": "sdxl_noobai",
                "interface": "swarmui",
                "content_mode": "auto",
                "checkpoint": "Mi NoobAI",
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertIn("checkpoint quality", data["compiled"]["positive"])
        self.assertIn("checkpoint negative", data["compiled"]["negative"])
        self.assertEqual(data["project"]["recipe"]["checkpoint"], "Mi NoobAI")

    def test_attachment_context_is_used_as_extra_engine_input(self):
        response = self.post_json(
            "/api/describe/",
            {
                "description": "genera el prompt",
                "profile": "anima",
                "interface": "swarmui",
                "content_mode": "auto",
                "attachment_text": (
                    "[Adjunto: nota.txt | text | texto]\n"
                    "Un chico albino con túnica blanca, capucha arriba, arrodillado y fondo blanco."
                ),
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertIn("white tunic", data["compiled"]["positive"])
        self.assertIn("hood up", data["compiled"]["positive"])
        self.assertIn("kneeling", data["compiled"]["positive"])

    def test_describe_page_and_endpoint_validation(self):
        page = self.client.get("/describe/")
        self.assertEqual(page.status_code, 200, page.content)
        for marker in (
            'id="describe-text"',
            'id="describe-profile"',
            'id="describe-interface"',
            'id="describe-content-mode"',
            'id="describe-checkpoint"',
            'id="describe-files"',
            'id="describe-read-attachments"',
            'id="describe-record-voice"',
            'id="describe-attachments-text"',
            'data-cut-target="#describe-attachments-text"',
            'id="describe-use-llm"',
            'id="describe-adult-confirm"',
            'id="describe-generate"',
            'id="describe-create-project"',
            'data-select-target="#describe-positive"',
            'id="describe-checkpoint-data"',
            "studio/describe.js",
        ):
            self.assertContains(page, marker)
        self.assertContains(page, "nav-link active")
        empty = self.post_json("/api/describe/", {"description": "   "})
        self.assertEqual(empty.status_code, 400)
        self.assertIn("descripción", empty.json()["error"])
        untitled = self.post_json(
            "/api/describe/",
            {"description": "un chico con cabello blanco y una túnica blanca, de pie"},
        )
        self.assertEqual(untitled.status_code, 200, untitled.content)
        self.assertTrue(untitled.json()["project"]["title"].startswith("un chico con cabello blanco"))
        unknown = self.post_json(
            "/api/describe/",
            {"description": "un chico con cabello blanco", "profile": "no-existe"},
        )
        self.assertEqual(unknown.status_code, 400)
        self.assertIn("Perfil", unknown.json()["error"])


class AttachmentReaderTests(StudioTestBase):
    @staticmethod
    def _png_bytes() -> bytes:
        buffer = io.BytesIO()
        Image.new("RGB", (32, 32), (200, 30, 30)).save(buffer, format="PNG")
        return buffer.getvalue()

    @staticmethod
    def _docx_bytes(text: str = "Documento de prueba") -> bytes:
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", xml)
        return buffer.getvalue()

    @staticmethod
    def _pdf_bytes(text: str = "Hello PDF") -> bytes:
        content = f"BT /F1 24 Tf 30 100 Td ({text}) Tj ET".encode("latin-1")
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
            b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]
        output = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for index, obj in enumerate(objects, start=1):
            offsets.append(len(output))
            output.extend(f"{index} 0 obj\n".encode())
            output.extend(obj)
            output.extend(b"\nendobj\n")
        xref = len(output)
        output.extend(f"xref\n0 {len(objects) + 1}\n".encode())
        output.extend(b"0000000000 65535 f \n")
        for offset in offsets[1:]:
            output.extend(f"{offset:010d} 00000 n \n".encode())
        output.extend(
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        )
        return bytes(output)

    def test_attachment_api_reads_text_pdf_docx_image_and_reports_binary(self):
        files = [
            SimpleUploadedFile("nota.txt", "Hola texto".encode("utf-8")),
            SimpleUploadedFile("documento.pdf", self._pdf_bytes()),
            SimpleUploadedFile("documento.docx", self._docx_bytes()),
            SimpleUploadedFile("imagen.png", self._png_bytes()),
            SimpleUploadedFile("misterio.bin", b"\x00\x01\x02\xff" * 16),
        ]
        with patch(
            "studio.services.attachments.tagger_availability",
            return_value={"available": False, "reason": "tagger de prueba"},
        ):
            response = self.client.post("/api/describe/attachments/", {"files": files})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(
            [item["kind"] for item in data["files"]],
            ["text", "pdf", "office", "image", "unknown"],
        )
        self.assertIn("Hola texto", data["text"])
        self.assertIn("Hello PDF", data["text"])
        self.assertIn("Documento de prueba", data["text"])
        self.assertIn("Imagen PNG de 32×32", data["text"])
        self.assertTrue(any("no parece texto" in warning for warning in data["files"][4]["warnings"]))
        self.assertTrue(any("No hay lector visual local activo" in warning for warning in data["files"][3]["warnings"]))

    def test_image_attachment_uses_available_local_tagger(self):
        from .services.attachments import extract_attachment

        with patch("studio.services.attachments.tagger_availability", return_value={"available": True}), patch(
            "studio.services.attachments.analyze_tags",
            return_value={"details": [{"name": "blue_hair"}, {"name": "smile"}]},
        ):
            result = extract_attachment("ref.png", self._png_bytes())
        self.assertEqual(result["kind"], "image")
        self.assertIn("blue hair", result["text"])
        self.assertIn("smile", result["text"])
        self.assertIn("tagger local", result["method"])

    def test_audio_and_video_use_optional_workers(self):
        from .services import attachments

        files = [
            SimpleUploadedFile("voz.wav", b"fake audio"),
            SimpleUploadedFile("clip.mp4", b"fake video"),
        ]
        availability = {"available": True, "reason": "", "model": "small"}
        with patch.object(attachments, "transcription_availability", return_value=availability), patch.object(
            attachments,
            "transcribe_audio_bytes",
            return_value={"text": "hola voz", "model": "small"},
        ), patch.object(
            attachments,
            "transcribe_audio_path",
            return_value={"text": "hola video", "model": "small"},
        ), patch.object(
            attachments,
            "_video_first_frame",
            return_value=self._png_bytes(),
        ), patch.object(
            attachments,
            "tagger_availability",
            return_value={"available": False, "reason": "tagger de prueba"},
        ):
            response = self.client.post("/api/describe/attachments/", {"files": files})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual({item["kind"] for item in data["files"]}, {"audio", "video"})
        self.assertIn("hola voz", data["text"])
        self.assertIn("hola video", data["text"])
        self.assertIn("Primer fotograma del video", data["text"])
        self.assertIn("Imagen PNG de 32×32", data["text"])


class CloudLLMTests(StudioTestBase):
    def test_studio_llm_prepare_installs_starts_pulls_and_configures(self):
        output = io.StringIO()
        with patch(
            "studio.services.cloud_llm.prepare_local_llm", return_value=(True, "")
        ) as prepare:
            call_command(
                "studio_llm",
                "--prepare",
                "--model",
                "qwen2.5:7b",
                stdout=output,
            )
        self.assertIn("LLM local listo", output.getvalue())
        prepare.assert_called_once()
        self.assertEqual(str(prepare.call_args.args[0]), str(settings.STUDIO_DATA_DIR))
        self.assertEqual(prepare.call_args.args[1], "qwen2.5:7b")
        prefs = load_settings()
        self.assertEqual(prefs.get("llm_endpoint"), "http://127.0.0.1:11434/api/chat")
        self.assertEqual(prefs.get("llm_model"), "qwen2.5:7b")

    def test_studio_llm_prepare_failure_does_not_configure(self):
        from django.core.management.base import CommandError

        with patch(
            "studio.services.cloud_llm.prepare_local_llm",
            return_value=(False, "fallo simulado"),
        ):
            with self.assertRaises(CommandError):
                call_command("studio_llm", "--prepare", stdout=io.StringIO())
        self.assertEqual(load_settings().get("llm_model"), "")

    def test_studio_llm_status_reports_server_and_models(self):
        output = io.StringIO()
        with patch(
            "studio.services.cloud_llm.ollama_binary", return_value="/usr/bin/ollama"
        ), patch("studio.services.cloud_llm.server_ready", return_value=True), patch(
            "studio.services.cloud_llm.installed_models", return_value=["qwen2.5:7b"]
        ):
            call_command("studio_llm", "--status", stdout=output)
        text = output.getvalue()
        self.assertIn("/usr/bin/ollama", text)
        self.assertIn("servidor: activo", text)
        self.assertIn("qwen2.5:7b", text)

    def test_cloud_llm_installer_extracts_portable_runtime_without_root(self):
        from .services import cloud_llm

        def fake_download(url, target, log=None):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"fake-zst")
            return True, ""

        def fake_extract(archive, destination, data_dir, log=None):
            binary = destination / "bin" / "ollama"
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            return True, ""

        with patch(
            "studio.services.cloud_llm.ollama_binary", return_value=None
        ), patch(
            "studio.services.cloud_llm.platform.system", return_value="Linux"
        ), patch(
            "studio.services.cloud_llm.platform.machine", return_value="x86_64"
        ), patch(
            "studio.services.cloud_llm._download_archive", side_effect=fake_download
        ) as download, patch(
            "studio.services.cloud_llm._extract_archive", side_effect=fake_extract
        ) as extract:
            ok, error = cloud_llm.install_ollama(settings.STUDIO_DATA_DIR)
        self.assertTrue(ok, error)
        download.assert_called_once()
        self.assertEqual(
            download.call_args.args[0],
            cloud_llm.OLLAMA_DOWNLOAD_URL.format(arch="amd64"),
        )
        extract.assert_called_once()
        runtime_binary = (
            Path(settings.STUDIO_DATA_DIR) / "ollama" / "runtime" / "bin" / "ollama"
        )
        self.assertTrue(runtime_binary.is_file())
        archive = Path(settings.STUDIO_DATA_DIR) / "ollama" / "ollama-linux-amd64.tar.zst"
        self.assertFalse(archive.exists())

    def test_cloud_llm_extracts_tar_zst_without_system_zstd(self):
        import io
        import tarfile

        from .services import cloud_llm

        payload = io.BytesIO()
        with tarfile.open(fileobj=payload, mode="w") as archive:
            data = b"#!/bin/sh\nexit 0\n"
            info = tarfile.TarInfo("bin/ollama")
            info.size = len(data)
            info.mode = 0o755
            archive.addfile(info, io.BytesIO(data))
        compressed_bytes = payload.getvalue()

        class FakeReader:
            def stream_reader(self, _source):
                return io.BytesIO(compressed_bytes)

        fake_zstandard = types.SimpleNamespace(ZstdDecompressor=FakeReader)
        base = Path(settings.STUDIO_DATA_DIR) / "ollama"
        base.mkdir(parents=True, exist_ok=True)
        archive_path = base / "fake.tar.zst"
        archive_path.write_bytes(b"fake")
        destination = base / "extract-test"
        with patch(
            "studio.services.cloud_llm._zstandard_module",
            return_value=fake_zstandard,
        ), patch("studio.services.cloud_llm.shutil.which", return_value=None):
            ok, error = cloud_llm._extract_archive(
                archive_path, destination, settings.STUDIO_DATA_DIR
            )
        self.assertTrue(ok, error)
        self.assertTrue((destination / "bin" / "ollama").is_file())

    def test_cloud_llm_starts_detached_server_with_data_model_dir(self):
        from .services import cloud_llm

        process = Mock()
        process.pid = 4321
        process.poll.return_value = None
        with patch(
            "studio.services.cloud_llm.server_ready", side_effect=[False, True]
        ), patch(
            "studio.services.cloud_llm.ollama_binary", return_value="/usr/bin/ollama"
        ), patch(
            "studio.services.cloud_llm.subprocess.Popen", return_value=process
        ) as popen:
            ok, error = cloud_llm.ensure_server(settings.STUDIO_DATA_DIR)
        self.assertTrue(ok, error)
        command = popen.call_args.args[0]
        self.assertEqual(command, ["/usr/bin/ollama", "serve"])
        self.assertEqual(popen.call_args.kwargs["env"]["OLLAMA_HOST"], "127.0.0.1:11434")
        self.assertEqual(
            popen.call_args.kwargs["env"]["OLLAMA_MODELS"],
            str(Path(settings.STUDIO_DATA_DIR) / "ollama" / "models"),
        )
        self.assertEqual(popen.call_args.kwargs["start_new_session"], os.name != "nt")


class SystemBackupTests(StudioTestBase):
    def test_backup_exports_projects_settings_taxonomy_and_excludes_secrets_by_default(self):
        from .services.settings_store import load_secrets
        from .services.storage import delete_project, load_project, save_project

        project = self.create_project(title="Backup target")
        project["raw_positive"] = "favorite prompt"
        project["recipe"]["steps"] = 28
        save_project(project)
        save_provider_secrets({"civitai_api_key": "private-token"})
        response = self.client.get("/api/backup/")
        self.assertEqual(response.status_code, 200, response.content)
        backup = response.json()
        self.assertEqual(backup["app"], "SD Prompter Studio")
        self.assertEqual(backup["format"], 1)
        self.assertIn("settings", backup)
        self.assertIn("taxonomy", backup)
        self.assertEqual([item["id"] for item in backup["projects"]], [project["id"]])
        self.assertEqual(backup["projects"][0]["raw_positive"], "favorite prompt")
        self.assertEqual(backup["projects"][0]["recipe"]["steps"], 28)
        self.assertNotIn("secrets", backup)
        self.assertNotIn("extreme_consent", backup["settings"])

        delete_project(project["id"])
        restored = self.post_json("/api/backup/", backup)
        self.assertEqual(restored.status_code, 200, restored.content)
        self.assertEqual(load_project(project["id"])["raw_positive"], "favorite prompt")

        with_secrets = self.client.get("/api/backup/?include_secrets=1")
        self.assertEqual(with_secrets.status_code, 200, with_secrets.content)
        self.assertEqual(with_secrets.json()["secrets"], load_secrets())

    def test_backup_import_merges_projects_and_replaces_matching_ids(self):
        from .services.storage import load_project

        kept_project = self.create_project(title="Keep this project")
        overwritten_project = self.create_project(title="Old title")
        imported_project = self.create_project(title="New project")
        backup = self.client.get("/api/backup/").json()
        backup["projects"] = [
            dict(overwritten_project, title="Restored title"),
            imported_project,
        ]
        backup["settings"]["theme"] = "light"

        response = self.post_json("/api/backup/", backup)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["projects_imported"], 2)
        self.assertEqual(load_project(kept_project["id"])["title"], "Keep this project")
        self.assertEqual(load_project(overwritten_project["id"])["title"], "Restored title")
        self.assertEqual(load_settings()["theme"], "light")

    def test_backup_credentials_are_opt_in_and_replace_only_when_included(self):
        from .services.settings_store import provider_credentials

        save_provider_secrets({"civitai_api_key": "existing-token"})
        backup = self.client.get("/api/backup/").json()
        self.assertNotIn("secrets", backup)
        imported = self.post_json("/api/backup/", backup)
        self.assertEqual(imported.status_code, 200, imported.content)
        self.assertEqual(provider_credentials()["civitai_api_key"], "existing-token")

        backup["secrets"] = {"civitai_api_key": "restored-token"}
        imported_with_secrets = self.post_json("/api/backup/", backup)
        self.assertEqual(imported_with_secrets.status_code, 200, imported_with_secrets.content)
        self.assertEqual(provider_credentials()["civitai_api_key"], "restored-token")

    def test_backup_import_requires_acknowledgement_to_weaken_protections(self):
        backup = self.client.get("/api/backup/").json()
        backup["settings"]["blur_thumbnails"] = False
        response = self.post_json("/api/backup/", backup)
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["code"], "nsfw_disclaimer_required")
        self.assertTrue(load_settings()["blur_thumbnails"])

        self.ack_nsfw()
        accepted = self.post_json("/api/backup/", backup)
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertFalse(load_settings()["blur_thumbnails"])

    def test_invalid_backup_does_not_partially_apply_settings_or_projects(self):
        from .services.storage import load_project

        project = self.create_project(title="Unchanged")
        original_theme = load_settings()["theme"]
        backup = self.client.get("/api/backup/").json()
        backup["settings"]["theme"] = "light" if original_theme != "light" else "dark"
        backup["projects"][0]["profile"] = "not-a-profile"

        response = self.post_json("/api/backup/", backup)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(load_settings()["theme"], original_theme)
        self.assertEqual(load_project(project["id"])["title"], "Unchanged")

    def test_backup_import_requires_existing_risk_gate_for_nsfw_projects(self):
        from .services.storage import save_project

        project = self.create_project(title="NSFW project")
        project["content_mode"] = "nsfw"
        save_project(project)
        denied_export = self.client.get("/api/backup/")
        self.assertEqual(denied_export.status_code, 403, denied_export.content)
        self.assertEqual(denied_export.json()["code"], "nsfw_gate_required")
        self.ack_nsfw()
        backup = self.client.get("/api/backup/").json()

        self.client.cookies.clear()
        response = self.post_json("/api/backup/", backup)
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["code"], "nsfw_gate_required")

        self.ack_nsfw()
        accepted = self.post_json("/api/backup/", backup)
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertEqual(accepted.json()["projects_imported"], 1)
