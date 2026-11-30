# V3 Release Runbook

## Isolation and release intent

- Source branch: `v3-development`.
- V2.9b remains on `main` and must not be overwritten during V3 rollout.
- V3 images use separate Artifact Registry image names:
  - `badminton-cloud-api-v3:v3a`
  - `tracknet-worker-v3:v3a`
- The V3 API must be deployed as a separate Cloud Run service, e.g. `badminton-cloud-api-v3`.
- The V3 worker must be a separate Cloud Run Job, e.g. `badminton-tracknet-worker-v3`.
- The V3 API environment must set `TRACKNET_JOB_NAME=badminton-tracknet-worker-v3`.
- The frontend cloud feature guard remains disabled until the V3 API and worker are deployed and verified.

## Build

From the repository root in the intended GCP project:

```bash
gcloud builds submit --config cloudbuild-api-v3.yaml .
gcloud builds submit --config cloudbuild-tracknet-v3.yaml .
```

These configurations only build and push images. They do not deploy or modify existing services.

## Separate Cloud Run deployment requirements

Deploy the API image to a new service, not `badminton-cloud-api`. Configure the same required environment variables and service account permissions as the existing API, but set:

- `TRACKNET_JOB_NAME=badminton-tracknet-worker-v3`
- `GCS_BUCKET=badminton-ai-temp-488b8f09`
- `GCP_REGION=asia-southeast1`
- `GCP_PROJECT_ID` to the project ID.

Create a new Cloud Run Job named `badminton-tracknet-worker-v3` using the V3 worker image and preserve the existing checkpoint URIs, memory/CPU settings, timeout, task count and service account unless reviewed.

The V3 frontend must use the new API URL. Do not point it at the existing V2.9b service.

## Mandatory release gates

1. Build both V3 images successfully.
2. Deploy separate V3 service and job; confirm API `/health` reports V3 version.
3. Confirm API can create a session and resumable upload.
4. Upload a short MP4 and a phone-originated WebM/MOV sample.
5. Confirm worker normalizes video and emits TrackNet trajectory JSON.
6. Confirm movement JSON and shuttle result are both readable through the result endpoint.
7. Confirm source deletion happens only after result verification; test failed jobs retain the source.
8. Verify audio survives the original and AI-overlay MP4 paths.
9. Test singles and doubles recordings, player IDs, calibration and heatmaps.
10. Compare shuttle speed estimates with an independent reference. Keep all speed and shot labels explicitly experimental until validated.
11. Test the complete flow on a Samsung phone over mobile data and Wi-Fi.
12. Only after all gates pass, enable cloud features in the V3 frontend and publish it on a separate V3 URL.

## Rollback

If V3 fails, keep the V3 frontend pointed away from production and continue using the existing V2.9b site/service. Do not roll back by changing V2.9b images or service configuration.

## Deployment commands (run manually after both builds pass)

Set the project first:

```bash
gcloud config set project project-488b8f09-7f1b-4d58-a6f
gcloud config set run/region asia-southeast1
```

Build and push the isolated V3a images:

```bash
gcloud builds submit --config cloudbuild-api-v3.yaml .
gcloud builds submit --config cloudbuild-tracknet-v3.yaml .
```

Create the V3 worker job using the existing checkpoint object URIs and reviewed resource settings. Replace the two checkpoint placeholders with the exact current `gs://` object URIs:

```bash
gcloud run jobs create badminton-tracknet-worker-v3 \
  --image asia-southeast1-docker.pkg.dev/project-488b8f09-7f1b-4d58-a6f/badminton-ai/tracknet-worker-v3:v3a \
  --region asia-southeast1 \
  --service-account YOUR_EXISTING_WORKER_RUNTIME_SERVICE_ACCOUNT \
  --set-env-vars TRACKNET_CHECKPOINT_URI=gs://YOUR_BUCKET/YOUR_TRACKNET_CHECKPOINT,INPAINTNET_CHECKPOINT_URI=gs://YOUR_BUCKET/YOUR_INPAINTNET_CHECKPOINT,DELETE_SOURCE_AFTER_SUCCESS=false \
  --memory 16Gi --cpu 4 --task-timeout 3600s --max-retries 0
```

The resource values above are a starting point only; confirm they match the existing worker's proven settings and the current video workload before creating the job. If the job already exists, update only the new V3 job with `gcloud run jobs update badminton-tracknet-worker-v3`; never update the V2 job.

Deploy the API as a new service. Replace the service-account placeholder with the existing API runtime identity that has access to the V3 bucket and permission to execute the V3 job:

```bash
gcloud run deploy badminton-cloud-api-v3 \
  --image asia-southeast1-docker.pkg.dev/project-488b8f09-7f1b-4d58-a6f/badminton-ai/badminton-cloud-api-v3:v3a \
  --region asia-southeast1 \
  --service-account YOUR_EXISTING_API_RUNTIME_SERVICE_ACCOUNT \
  --allow-unauthenticated \
  --set-env-vars GCP_PROJECT_ID=project-488b8f09-7f1b-4d58-a6f,GCP_REGION=asia-southeast1,GCS_BUCKET=badminton-ai-temp-488b8f09,TRACKNET_JOB_NAME=badminton-tracknet-worker-v3,UPLOAD_LIMIT_MB=500,ALLOWED_ORIGINS=https://hanzdroit.github.io \
  --memory 1Gi --cpu 1 --timeout 300s
```

Before deploying, ensure the API runtime identity can read/write objects in the bucket and has `roles/run.invoker` on the V3 worker job. The worker runtime identity needs bucket object read/write permissions for input, checkpoints and results. Use attached runtime identities; do not create or download service-account JSON keys. Confirm the exact bucket CORS configuration permits resumable uploads from `https://hanzdroit.github.io`.

After deploy, test `/health`, then a small test upload and a full short-match analysis. Keep `CLOUD_FEATURES_ENABLED=false` until the result endpoint returns verified shuttle and movement data. Only then set the V3 frontend API URL and enable cloud features in a separate, reviewed frontend commit.
