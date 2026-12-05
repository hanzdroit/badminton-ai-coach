from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class V3ReleaseContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frontend = (ROOT / "index.html").read_text(encoding="utf-8")
        cls.api = (ROOT / "cloudrun-api" / "main.py").read_text(encoding="utf-8")
        cls.worker = (ROOT / "tracknet-worker" / "worker.py").read_text(encoding="utf-8")
        cls.api_build = (ROOT / "cloudbuild-api-v3.yaml").read_text(encoding="utf-8")
        cls.worker_build = (ROOT / "cloudbuild-tracknet-v3.yaml").read_text(encoding="utf-8")
        cls.runbook = (ROOT / "V3_RELEASE_RUNBOOK.md").read_text(encoding="utf-8")

    def test_v3p_upload_queue_and_v3_cloud_calls_enabled(self):
        self.assertRegex(self.frontend, r'const APP_VERSION = "3w"\s*;')
        self.assertRegex(self.frontend, r"const CLOUD_FEATURES_ENABLED = true\s*;")
        self.assertIn("/api/v1/uploads", self.frontend)
        self.assertIn("badminton-cloud-api-v3-330288568190.asia-southeast1.run.app", self.frontend)
        self.assertIn('textContent = "Version 3w"', self.frontend)
        self.assertIn("processUploadQueue", self.frontend)
        self.assertIn("queueStatus", self.frontend)
        self.assertIn("movementData: movementData || null", self.frontend)
        self.assertIn('multiple style="display:none"', self.frontend)

    def test_v3q_match_history_actions_are_present(self):
        self.assertIn("View Results", self.frontend)
        self.assertIn("Download Original Video", self.frontend)
        self.assertIn("viewCloudMatchResult", self.frontend)
        self.assertIn('@app.get("/api/v1/jobs/{job_id}/video")', self.api)
        self.assertIn("def download_original_video(job_id: str):", self.api)

    def test_v3_frontend_cannot_fall_back_to_v2_api(self):
        match = re.search(r'const CLOUD_API_BASE = "([^"]+)"', self.frontend)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "https://badminton-cloud-api-v3-330288568190.asia-southeast1.run.app")
        self.assertNotIn("badminton-cloud-api-330288568190", self.frontend)

    def test_movement_upload_contract_matches_api(self):
        self.assertIn('frames: recordedFrames', self.frontend)
        self.assertIn('movement.get("frames")', self.api)
        self.assertIn('"movement_upload_url"', self.api)

    def test_worker_output_matches_api_result_lookup(self):
        self.assertIn('f"{output_uri}/{Path(input_name).stem}"', self.worker)
        self.assertIn('f"results/{job_id}/{job_id}_trajectory.json"', self.api)
        self.assertIn('"points": points', self.worker)

    def test_source_deletion_is_after_result_verification(self):
        result_route = self.api.split('def job_result(job_id: str):', 1)[1]
        self.assertLess(result_route.index('job["result_verified"] = True'),
                        result_route.index('source_blob.delete()'))
        self.assertIn('"DELETE_SOURCE_AFTER_SUCCESS","value":"false"', self.api)

    def test_cloud_builds_use_isolated_v3_images(self):
        self.assertIn("_IMAGE: badminton-cloud-api-v3", self.api_build)
        self.assertIn("_IMAGE: tracknet-worker-v3", self.worker_build)
        self.assertNotIn("badminton-cloud-api:", self.api_build)
        self.assertNotIn("tracknet-worker:", self.worker_build)

    def test_release_runbook_requires_separate_v3_services(self):
        self.assertIn("badminton-cloud-api-v3", self.runbook)
        self.assertIn('os.getenv("TRACKNET_JOB_NAME", "badminton-tracknet-worker-v3")', self.api)
        self.assertIn('movement.get("version") not in (None,"3a","3b","3c","3d","3e","3f","3g","3h","3i","3j","3k","3l","3m","3n","3s","3t","3u","3v","3w","3.0-dev","2.9b")', self.api)
        self.assertIn("_TAG: v3t", self.api_build)
        self.assertIn("_TAG: v3a", self.worker_build)
        self.assertIn("badminton-tracknet-worker-v3", self.runbook)
        self.assertIn("Do not point it at the existing V2.9b service", self.runbook)
        self.assertIn("gcloud run jobs create badminton-tracknet-worker-v3", self.runbook)


if __name__ == "__main__":
    unittest.main()
